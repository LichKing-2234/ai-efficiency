package relay

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"

	"github.com/google/uuid"
)

const (
	AutoWonderTaskMaxRequestBytes = 2 << 20
	autoWonderReplayReadLimit     = 16 << 10
	autoWonderOperationHeader     = "X-Relay-Operation-ID"
	autoWonderOriginalIDHeader    = "X-Relay-Original-Request-ID"
	autoWonderClientIDHeader      = "X-Client-Request-ID"
)

var (
	ErrAutoWonderTaskRequestInvalid = errors.New("relay: invalid protected AutoWonder request")
	ErrAutoWonderTaskOutcomeUnknown = errors.New("relay: protected AutoWonder request outcome is unknown")
)

// AutoWonderTaskTransport is available on the uncached employee Relay client.
// The broker owns authorization, operation persistence and reconciliation.
type AutoWonderTaskTransport interface {
	InferAutoWonderTask(context.Context, AutoWonderTaskRequest) (*AutoWonderTaskResponse, error)
}

type AutoWonderTaskRequest struct {
	Protocol       string
	ApprovedOrigin string
	OperationID    string
	Body           []byte
}

// A new admission exposes the upstream body to the caller, who must close it.
// A replay only recovers the original correlation ID. Neither is a billing receipt.
type AutoWonderTaskResponse struct {
	StatusCode        int
	ContentType       string
	Body              io.ReadCloser
	ClientRequestID   string
	OriginalRequestID string
}

var _ AutoWonderTaskTransport = (*sub2apiRelay)(nil)

// ForAutoWonderTaskAuthorization preserves the configured authority while
// preventing sensitive authorization and catalog reads from following redirects.
func (s *sub2apiRelay) ForAutoWonderTaskAuthorization() Provider {
	if s.client == nil || !s.matchesAutoWonderOrigin(s.adminURL) {
		return nil
	}
	s.mu.RLock()
	defer s.mu.RUnlock()
	return NewSub2apiProvider(autoWonderHTTPClient(s.client), s.adminURL, s.apiKey, s.model, s.logger)
}

func (s *sub2apiRelay) InferAutoWonderTask(ctx context.Context, input AutoWonderTaskRequest) (*AutoWonderTaskResponse, error) {
	endpoint := autoWonderTaskEndpoint(input.Protocol)
	if endpoint == "" || !s.matchesAutoWonderOrigin(input.ApprovedOrigin) ||
		!canonicalAutoWonderUUID(input.OperationID, 7) ||
		!ValidAutoWonderTaskPayload(input.Body, s.inferenceModel()) {
		return nil, ErrAutoWonderTaskRequestInvalid
	}
	key := s.inferenceAPIKey()
	if s.client == nil || key == "" {
		return nil, ErrAutoWonderTaskRequestInvalid
	}

	target := input.ApprovedOrigin + endpoint
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, target, bytes.NewReader(input.Body))
	if err != nil {
		return nil, ErrAutoWonderTaskRequestInvalid
	}
	req.GetBody = nil
	req.Header.Set("Authorization", "Bearer "+key)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json, text/event-stream")
	req.Header.Set(autoWonderOperationHeader, input.OperationID)
	if input.Protocol == ProtocolMessages {
		req.Header.Set("x-api-key", key)
		req.Header.Set("anthropic-version", "2023-06-01")
	}

	resp, err := autoWonderHTTPClient(s.client).Do(req)
	if err != nil {
		return nil, ErrAutoWonderTaskOutcomeUnknown
	}
	if resp.Request == nil || resp.Request.Method != http.MethodPost || resp.Request.URL == nil ||
		resp.Request.URL.String() != target ||
		(resp.StatusCode >= 300 && resp.StatusCode < 400) {
		resp.Body.Close()
		return nil, ErrAutoWonderTaskOutcomeUnknown
	}
	if echoed := resp.Header.Values(autoWonderOperationHeader); len(echoed) == 1 &&
		echoed[0] == input.OperationID && len(resp.Header.Values(autoWonderOriginalIDHeader)) == 0 {
		if id := autoWonderRequestID(resp.Header, autoWonderClientIDHeader, key); id != "" {
			return &AutoWonderTaskResponse{
				StatusCode: resp.StatusCode, ContentType: resp.Header.Get("Content-Type"),
				Body: resp.Body, ClientRequestID: id,
			}, nil
		}
	}
	defer resp.Body.Close()
	if resp.StatusCode == http.StatusConflict && len(resp.Header.Values(autoWonderOperationHeader)) == 0 {
		if id := autoWonderRequestID(resp.Header, autoWonderOriginalIDHeader, key); id != "" && autoWonderRelayReplay(resp.Body) {
			return &AutoWonderTaskResponse{StatusCode: resp.StatusCode, OriginalRequestID: id}, nil
		}
	}
	return nil, fmt.Errorf("%w (HTTP %d)", ErrAutoWonderTaskOutcomeUnknown, resp.StatusCode)
}

func autoWonderHTTPClient(client *http.Client) *http.Client {
	copy := *client
	copy.Jar = nil
	copy.CheckRedirect = func(*http.Request, []*http.Request) error {
		return http.ErrUseLastResponse
	}
	return &copy
}

func (s *sub2apiRelay) matchesAutoWonderOrigin(origin string) bool {
	parsed, err := url.Parse(origin)
	return err == nil && parsed.Scheme == "https" && parsed.Hostname() != "" &&
		parsed.User == nil && parsed.Path == "" && parsed.RawPath == "" &&
		!strings.ContainsAny(origin, "?#") && parsed.String() == origin &&
		s.adminURL == origin && s.baseURL == origin+"/v1"
}

func autoWonderTaskEndpoint(protocol string) string {
	switch protocol {
	case ProtocolChatCompletions:
		return "/v1/chat/completions"
	case ProtocolMessages:
		return "/v1/messages"
	case ProtocolResponses:
		return "/v1/responses"
	default:
		return ""
	}
}

// ValidAutoWonderTaskPayload checks the approved model and unambiguous request
// shape before the broker reserves budget or the transport forwards it.
func ValidAutoWonderTaskPayload(body []byte, model string) bool {
	if len(body) == 0 || len(body) > AutoWonderTaskMaxRequestBytes || model == "" {
		return false
	}
	decoder := json.NewDecoder(bytes.NewReader(body))
	open, err := decoder.Token()
	if err != nil || open != json.Delim('{') {
		return false
	}
	fields := make(map[string]bool)
	var requestedModel string
	for decoder.More() {
		token, err := decoder.Token()
		name, ok := token.(string)
		folded := strings.ToLower(name)
		if err != nil || !ok || fields[folded] {
			return false
		}
		fields[folded] = true
		if folded == "model" {
			if name != "model" || decoder.Decode(&requestedModel) != nil {
				return false
			}
		} else {
			var raw json.RawMessage
			if decoder.Decode(&raw) != nil {
				return false
			}
		}
	}
	if _, err := decoder.Token(); err != nil {
		return false
	}
	_, err = decoder.Token()
	return err == io.EOF && requestedModel == model
}

func canonicalAutoWonderUUID(raw string, version uuid.Version) bool {
	id, err := uuid.Parse(raw)
	return err == nil && id.String() == raw && id.Version() == version && id.Variant() == uuid.RFC4122
}

func autoWonderRequestID(headers http.Header, name, key string) string {
	values := headers.Values(name)
	if len(values) != 1 || values[0] == key || !canonicalAutoWonderUUID(values[0], 4) {
		return ""
	}
	return values[0]
}

func autoWonderRelayReplay(body io.Reader) bool {
	raw, err := io.ReadAll(io.LimitReader(body, autoWonderReplayReadLimit+1))
	if err != nil || len(raw) > autoWonderReplayReadLimit {
		return false
	}
	var replay struct {
		Type  string
		Error struct {
			Type string
			Code string
		}
	}
	return json.Unmarshal(raw, &replay) == nil && replay.Type == "error" &&
		replay.Error.Type == "api_error" && replay.Error.Code == "MODEL_OPERATION_ALREADY_ADMITTED"
}
