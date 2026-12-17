package relay_test

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
	"go.uber.org/zap"
)

const (
	taskOperationID = "019b294c-2020-7000-8000-1234567890ab"
	taskOriginalID  = "c671e628-8a34-4708-822e-d66ae2f00641"
	taskCurrentID   = "792ccd4a-9e6d-4438-8f8f-a77134a44bc2"
	taskModelKey    = "synthetic-personal-model-key"
	taskInput       = `{ "model" : "bound-model", "stream": true, "input":["preserve whitespace"] }`
)

func taskRequest(origin string) relay.AutoWonderTaskRequest {
	return relay.AutoWonderTaskRequest{
		Protocol: relay.ProtocolResponses, ApprovedOrigin: origin, OperationID: taskOperationID,
		Body: []byte(taskInput),
	}
}

func newTaskTransport(server *httptest.Server, base string) relay.AutoWonderTaskTransport {
	return relay.NewSub2apiProvider(server.Client(), base, taskModelKey, "bound-model", zap.NewNop()).(relay.AutoWonderTaskTransport)
}

func TestAutoWonderTaskTransportRoutesAndStreamsWithoutBuffering(t *testing.T) {
	for _, tc := range []struct {
		protocol string
		path     string
	}{
		{relay.ProtocolChatCompletions, "/v1/chat/completions"},
		{relay.ProtocolMessages, "/v1/messages"},
		{relay.ProtocolResponses, "/v1/responses"},
	} {
		t.Run(tc.protocol, func(t *testing.T) {
			continueResponse := make(chan struct{})
			release := sync.OnceFunc(func() { close(continueResponse) })
			server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
				if req.Method != http.MethodPost || req.URL.Path != tc.path || req.URL.RawQuery != "" {
					t.Errorf("unexpected upstream request %s %s", req.Method, req.URL)
				}
				if req.Header.Get("Authorization") != "Bearer "+taskModelKey ||
					req.Header.Get("X-Relay-Operation-ID") != taskOperationID {
					t.Error("missing exact employee key and operation ID")
				}
				if tc.protocol == relay.ProtocolMessages &&
					(req.Header.Get("x-api-key") != taskModelKey || req.Header.Get("anthropic-version") != "2023-06-01") {
					t.Error("missing Anthropic protocol headers")
				}
				body, err := io.ReadAll(req.Body)
				if err != nil || string(body) != taskInput {
					t.Errorf("body altered or unreadable, err=%v", err)
				}
				w.Header().Set("X-Relay-Operation-ID", taskOperationID)
				w.Header().Set("X-Client-Request-ID", taskCurrentID)
				w.Header().Set("Content-Type", "text/event-stream")
				fmt.Fprint(w, "data: one\n\n")
				w.(http.Flusher).Flush()
				select {
				case <-continueResponse:
					fmt.Fprint(w, "data: two\n\n")
				case <-req.Context().Done():
				}
			}))
			t.Cleanup(server.Close)

			transport := newTaskTransport(server, server.URL+"/v1")
			input := taskRequest(server.URL)
			input.Protocol = tc.protocol
			ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
			defer cancel()
			defer release()
			result, err := transport.InferAutoWonderTask(ctx, input)
			if err != nil || result == nil || result.Body == nil {
				t.Fatalf("could not return a streaming response before upstream completion: %v", err)
			}
			defer result.Body.Close()
			if result.StatusCode != http.StatusOK || result.ContentType != "text/event-stream" ||
				result.ClientRequestID != taskCurrentID || result.OriginalRequestID != "" {
				t.Fatalf("unexpected first response metadata: %+v", result)
			}
			first := make([]byte, len("data: one\n\n"))
			if _, err := io.ReadFull(result.Body, first); err != nil || string(first) != "data: one\n\n" {
				t.Fatalf("unexpected first chunk: %q, %v", first, err)
			}
			release()
			second, err := io.ReadAll(result.Body)
			if err != nil || string(second) != "data: two\n\n" {
				t.Fatalf("unexpected second chunk: %q, %v", second, err)
			}
		})
	}
}

func TestAutoWonderTaskTransportConfirmsOnlyExpectedReceipts(t *testing.T) {
	replayBody := `{"type":"error","error":{"type":"api_error","code":"MODEL_OPERATION_ALREADY_ADMITTED"}}`
	for _, tc := range []struct {
		name           string
		status         int
		operation      []string
		current        []string
		original       []string
		body           string
		expectCurrent  bool
		expectOriginal bool
	}{
		{name: "admitted failure keeps receipt", status: 502, operation: []string{taskOperationID}, current: []string{taskCurrentID}, body: "provider error", expectCurrent: true},
		{name: "relay replay", status: 409, current: []string{taskCurrentID}, original: []string{taskOriginalID}, body: replayBody, expectOriginal: true},
		{name: "invalid replay body", status: 409, original: []string{taskOriginalID}, body: strings.ReplaceAll(replayBody, "ALREADY_ADMITTED", "CONFLICT")},
		{name: "incomplete replay", status: 409, original: []string{taskOriginalID}, body: replayBody[:len(replayBody)-1]},
		{name: "oversized replay", status: 409, original: []string{taskOriginalID}, body: replayBody + strings.Repeat(" ", 16<<10)},
		{name: "duplicate replay ID", status: 409, original: []string{taskOriginalID, taskOriginalID}, body: replayBody},
		{name: "wrong replay status", status: 502, original: []string{taskOriginalID}, body: replayBody},
		{name: "missing operation echo", status: 200, current: []string{taskCurrentID}},
		{name: "wrong operation echo", status: 200, operation: []string{taskOriginalID}, current: []string{taskCurrentID}},
		{name: "duplicate operation echo", status: 200, operation: []string{taskOperationID, taskOperationID}, current: []string{taskCurrentID}},
		{name: "duplicate request ID", status: 200, operation: []string{taskOperationID}, current: []string{taskCurrentID, taskCurrentID}},
		{name: "wrong request ID version", status: 200, operation: []string{taskOperationID}, current: []string{taskOperationID}},
		{name: "mixed first and replay headers", status: 409, operation: []string{taskOperationID}, current: []string{taskCurrentID}, original: []string{taskOriginalID}, body: replayBody},
	} {
		t.Run(tc.name, func(t *testing.T) {
			server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
				for header, values := range map[string][]string{
					"X-Relay-Operation-ID": tc.operation, "X-Client-Request-ID": tc.current, "X-Relay-Original-Request-ID": tc.original,
				} {
					for _, value := range values {
						w.Header().Add(header, value)
					}
				}
				w.WriteHeader(tc.status)
				fmt.Fprint(w, tc.body)
			}))
			defer server.Close()
			response, err := newTaskTransport(server, server.URL).InferAutoWonderTask(context.Background(), taskRequest(server.URL))
			switch {
			case tc.expectCurrent:
				if err != nil || response == nil || response.ClientRequestID != taskCurrentID ||
					response.OriginalRequestID != "" || response.Body == nil || response.StatusCode != tc.status {
					t.Fatalf("wrong current receipt: %+v, %v", response, err)
				}
				defer response.Body.Close()
				body, err := io.ReadAll(response.Body)
				if err != nil || string(body) != tc.body {
					t.Fatalf("could not recover the admitted response body: %q, %v", body, err)
				}
			case tc.expectOriginal:
				if err != nil || response == nil || response.ClientRequestID != "" ||
					response.OriginalRequestID != taskOriginalID || response.Body != nil || response.StatusCode != http.StatusConflict {
					t.Fatalf("wrong original receipt: %+v, %v", response, err)
				}
			default:
				if response != nil || !errors.Is(err, relay.ErrAutoWonderTaskOutcomeUnknown) {
					t.Fatalf("unverified response was not ambiguous: %+v, %v", response, err)
				}
			}
		})
	}
}

func TestAutoWonderTaskTransportRejectsBadRequestsBeforeSend(t *testing.T) {
	var calls atomic.Int32
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		calls.Add(1)
		w.WriteHeader(http.StatusInternalServerError)
	}))
	defer server.Close()
	for _, tc := range []struct {
		name   string
		base   string
		mutate func(*relay.AutoWonderTaskRequest)
	}{
		{name: "origin path", mutate: func(in *relay.AutoWonderTaskRequest) { in.ApprovedOrigin += "/v1" }},
		{name: "origin HTTP", mutate: func(in *relay.AutoWonderTaskRequest) {
			in.ApprovedOrigin = strings.Replace(in.ApprovedOrigin, "https://", "http://", 1)
		}},
		{name: "configured alias", base: "/anthropic/v1"},
		{name: "configured query", base: "/v1?path=other"},
		{name: "unsupported protocol", mutate: func(in *relay.AutoWonderTaskRequest) { in.Protocol = relay.ProtocolGenerateContent }},
		{name: "UUIDv4 operation", mutate: func(in *relay.AutoWonderTaskRequest) { in.OperationID = taskOriginalID }},
		{name: "model changed", mutate: func(in *relay.AutoWonderTaskRequest) { in.Body = []byte(`{"model":"other-model"}`) }},
		{name: "model may be ambiguous", mutate: func(in *relay.AutoWonderTaskRequest) {
			in.Body = []byte(`{"model":"bound-model","MODEL":"other-model"}`)
		}},
		{name: "model alternate case", mutate: func(in *relay.AutoWonderTaskRequest) { in.Body = []byte(`{"Model":"bound-model"}`) }},
		{name: "trailing data", mutate: func(in *relay.AutoWonderTaskRequest) { in.Body = append(in.Body, []byte(`{}`)...) }},
		{name: "request too large", mutate: func(in *relay.AutoWonderTaskRequest) { in.Body = make([]byte, relay.AutoWonderTaskMaxRequestBytes+1) }},
	} {
		t.Run(tc.name, func(t *testing.T) {
			input := taskRequest(server.URL)
			if tc.mutate != nil {
				tc.mutate(&input)
			}
			result, err := newTaskTransport(server, server.URL+tc.base).InferAutoWonderTask(context.Background(), input)
			if result != nil || !errors.Is(err, relay.ErrAutoWonderTaskRequestInvalid) {
				t.Fatalf("invalid request got %+v, %v", result, err)
			}
		})
	}
	if calls.Load() != 0 {
		t.Fatal("invalid task reached Relay")
	}
}

func TestAutoWonderTaskAuthorizationAndInferenceNeverFollowRedirect(t *testing.T) {
	var unexpected atomic.Int32
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
		switch req.URL.Path {
		case "/v1/responses", "/api/v1/admin/users/42":
			w.Header().Set("X-Relay-Operation-ID", taskOperationID)
			w.Header().Set("X-Client-Request-ID", taskCurrentID)
			http.Redirect(w, req, "/destination", http.StatusTemporaryRedirect)
		default:
			unexpected.Add(1)
			w.WriteHeader(http.StatusInternalServerError)
		}
	}))
	defer server.Close()
	provider := relay.NewSub2apiProvider(server.Client(), server.URL, taskModelKey, "bound-model", zap.NewNop())
	clone := provider.(interface{ ForAutoWonderTaskAuthorization() relay.Provider }).ForAutoWonderTaskAuthorization()
	if clone == nil {
		t.Fatal("could not clone verified authorization origin")
	}
	if _, err := clone.GetUser(context.Background(), 42); err == nil {
		t.Fatal("redirected authorization read succeeded")
	}
	result, err := provider.(relay.AutoWonderTaskTransport).InferAutoWonderTask(context.Background(), taskRequest(server.URL))
	if result != nil || !errors.Is(err, relay.ErrAutoWonderTaskOutcomeUnknown) {
		t.Fatalf("redirect should yield an unknown outcome: %+v, %v", result, err)
	}
	if unexpected.Load() != 0 {
		t.Fatal("a request escaped its exact approved route")
	}
}

type autoWonderRoundTripperFunc func(*http.Request) (*http.Response, error)

func (f autoWonderRoundTripperFunc) RoundTrip(req *http.Request) (*http.Response, error) {
	return f(req)
}

func TestAutoWonderTaskRejectsReceiptOnChangedPathAndTransportFailure(t *testing.T) {
	const origin = "https://allocated-relay.invalid"
	for _, tc := range []struct {
		name        string
		doRoundTrip autoWonderRoundTripperFunc
	}{
		{
			name: "same host but rewritten path",
			doRoundTrip: func(req *http.Request) (*http.Response, error) {
				req.URL.Path = "/v1/messages"
				return &http.Response{
					StatusCode: http.StatusOK, Request: req, Body: io.NopCloser(strings.NewReader("ignored")),
					Header: http.Header{
						"X-Relay-Operation-Id": {taskOperationID}, "X-Client-Request-Id": {taskCurrentID},
					},
				}, nil
			},
		},
		{
			name: "transport failure after attempted request",
			doRoundTrip: func(*http.Request) (*http.Response, error) {
				return nil, fmt.Errorf("detail that might contain a credential %s", taskModelKey)
			},
		},
	} {
		t.Run(tc.name, func(t *testing.T) {
			calls := 0
			client := &http.Client{Transport: autoWonderRoundTripperFunc(func(req *http.Request) (*http.Response, error) {
				calls++
				return tc.doRoundTrip(req)
			})}
			provider := relay.NewSub2apiProvider(client, origin, taskModelKey, "bound-model", zap.NewNop())
			result, err := provider.(relay.AutoWonderTaskTransport).InferAutoWonderTask(context.Background(), taskRequest(origin))
			if result != nil || !errors.Is(err, relay.ErrAutoWonderTaskOutcomeUnknown) ||
				strings.Contains(err.Error(), taskModelKey) || calls != 1 {
				t.Fatalf("uncertain transport was replayed or exposed details: status=%v err=%v calls=%d", result, err, calls)
			}
		})
	}
}
