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
	"os"
	"regexp"
	"slices"
	"strings"
)

var (
	ErrScopedAccountWriteRejected = errors.New("Relay rejected the scoped account write")
	scopedAdminKeyFormat          = regexp.MustCompile("^adm_sc_[a-f0-9]{24}_[a-f0-9]{64}$")
)

// ScopedAccountWriters contains operator-provisioned Sub2API restricted admin
// keys. It is separate from the provider's general administrator credential.
type ScopedAccountWriters struct {
	entries []*ScopedAccountWriter
}

type scopedAccountWriterConfig struct {
	ProviderID        int     `json:"provider_id"`
	Origin            string  `json:"origin"`
	Platform          string  `json:"platform"`
	GroupIDs          []int64 `json:"group_ids"`
	CreateKey         string  `json:"create_key"`
	PoolKey           string  `json:"pool_key"`
	PoolSubmitEnabled bool    `json:"pool_submit_enabled,omitempty"`
}

type ScopedAccountWriter struct {
	config scopedAccountWriterConfig
	client *http.Client
}

// LoadScopedAccountWriters reads a server-only secret file. Each key must be
// provisioned in Relay for exactly the groups and operation documented here.
func LoadScopedAccountWriters(path string, client *http.Client) (*ScopedAccountWriters, error) {
	if path == "" {
		return nil, nil
	}
	file, err := os.Open(path)
	if err != nil {
		return nil, fmt.Errorf("open Relay representative writer file")
	}
	defer file.Close()
	if client == nil {
		return nil, fmt.Errorf("Relay representative writer HTTP client is required")
	}
	body, err := io.ReadAll(io.LimitReader(file, 1<<20+1))
	if err != nil || len(body) > 1<<20 {
		return nil, fmt.Errorf("read Relay representative writer file")
	}
	var entries []scopedAccountWriterConfig
	decoder := json.NewDecoder(bytes.NewReader(body))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&entries); err != nil || decoder.Decode(new(any)) != io.EOF || entries == nil {
		return nil, fmt.Errorf("invalid Relay representative writer configuration")
	}

	isolatedClient := *client
	isolatedClient.Jar = nil
	isolatedClient.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	writers := &ScopedAccountWriters{}
	type groupKey struct {
		provider int
		group    int64
	}
	seenCreateGroups := map[groupKey]bool{}
	seenPoolGroups := map[groupKey]bool{}
	seenKeys := map[string]bool{}
	for index, entry := range entries {
		entry.Origin = scopedAccountOrigin(entry.Origin)
		entry.Platform = strings.ToLower(strings.TrimSpace(entry.Platform))
		if entry.ProviderID <= 0 || entry.Origin == "" || entry.Platform == "" || entry.Platform == "composite" ||
			len(entry.GroupIDs) == 0 || len(entry.GroupIDs) > 100 || entry.CreateKey == "" && entry.PoolKey == "" ||
			entry.PoolSubmitEnabled && entry.PoolKey == "" {
			return nil, fmt.Errorf("invalid Relay representative writer entry %d", index+1)
		}
		for _, enrollment := range []struct {
			secret string
			groups map[groupKey]bool
		}{{entry.CreateKey, seenCreateGroups}, {entry.PoolKey, seenPoolGroups}} {
			if enrollment.secret == "" {
				continue
			}
			if !scopedAdminKeyFormat.MatchString(enrollment.secret) {
				return nil, fmt.Errorf("invalid restricted key format at Relay representative writer entry %d", index+1)
			}
			keyID := enrollment.secret[len("adm_sc_") : len("adm_sc_")+24]
			if seenKeys[keyID] {
				return nil, fmt.Errorf("reused restricted key at Relay representative writer entry %d", index+1)
			}
			seenKeys[keyID] = true
			for _, groupID := range entry.GroupIDs {
				key := groupKey{entry.ProviderID, groupID}
				if groupID <= 0 || enrollment.groups[key] {
					return nil, fmt.Errorf("invalid or overlapping group at Relay representative writer entry %d", index+1)
				}
				enrollment.groups[key] = true
			}
		}
		writers.entries = append(writers.entries, &ScopedAccountWriter{config: entry, client: &isolatedClient})
	}
	return writers, nil
}

func scopedAccountOrigin(raw string) string {
	origin, err := url.Parse(strings.TrimRight(strings.TrimSpace(raw), "/"))
	if err != nil || origin.Scheme != "https" || origin.Host == "" || origin.User != nil ||
		origin.RawQuery != "" || origin.ForceQuery || origin.Fragment != "" || origin.RawPath != "" ||
		(origin.Path != "" && origin.Path != "/v1") {
		return ""
	}
	origin.Path = ""
	return origin.String()
}

func (w *ScopedAccountWriters) ForGroup(providerID int, origin, platform string, groupID int64) *ScopedAccountWriter {
	if w == nil {
		return nil
	}
	origin = scopedAccountOrigin(origin)
	for _, writer := range w.entries {
		entry := writer.config
		if writer.CanCreate() && entry.ProviderID == providerID && entry.Origin == origin && entry.Platform == platform && slices.Contains(entry.GroupIDs, groupID) {
			return writer
		}
	}
	return nil
}

func (w *ScopedAccountWriter) GroupIDs() []int64 { return slices.Clone(w.config.GroupIDs) }

func (w *ScopedAccountWriter) CanCreate() bool {
	// These platforms use their own default API endpoint for an API-key account.
	// This surface accepts no caller-selected origin, proxy, or OAuth login.
	return w.config.CreateKey != "" && slices.Contains([]string{"openai", "anthropic", "gemini"}, w.config.Platform)
}

func (w *ScopedAccountWriter) CreateAPIKeyAccount(ctx context.Context, groupID int64, name, apiKey string) (int64, error) {
	if !w.CanCreate() || !slices.Contains(w.config.GroupIDs, groupID) {
		return 0, ErrScopedAccountWriteRejected
	}
	return w.create(ctx, map[string]any{
		"name": name, "platform": w.config.Platform, "type": "apikey",
		"group_ids": []int64{groupID}, "credentials": map[string]string{"api_key": apiKey},
		"concurrency": 1, "priority": 50,
	})
}

func (w *ScopedAccountWriter) create(ctx context.Context, payload map[string]any) (int64, error) {
	body, err := json.Marshal(payload)
	if err != nil {
		return 0, ErrScopedAccountWriteRejected
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, w.config.Origin+"/api/v1/admin/accounts", bytes.NewReader(body))
	if err != nil {
		return 0, ErrScopedAccountWriteRejected
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-API-Key", w.config.CreateKey)
	res, err := w.client.Do(req)
	if err != nil {
		return 0, ErrUpstreamOutcomeUnknown
	}
	defer res.Body.Close()
	switch res.StatusCode {
	case http.StatusBadRequest, http.StatusUnauthorized, http.StatusForbidden, http.StatusNotFound, http.StatusConflict, http.StatusUnprocessableEntity, http.StatusLocked, http.StatusTooManyRequests:
		return 0, ErrScopedAccountWriteRejected
	case http.StatusOK, http.StatusCreated:
	default:
		return 0, ErrUpstreamOutcomeUnknown
	}
	// The restricted route returns only ID and status. A general administrator
	// response or unexpected acknowledgement is not a verified write.
	var envelope struct {
		envelopeStatus
		Data map[string]json.RawMessage `json:"data"`
	}
	if err := json.NewDecoder(io.LimitReader(res.Body, 16<<10)).Decode(&envelope); err != nil || !envelope.ok() || len(envelope.Data) != 2 || envelope.Data["status"] == nil {
		return 0, ErrUpstreamOutcomeUnknown
	}
	var id int64
	if json.Unmarshal(envelope.Data["id"], &id) != nil || id <= 0 {
		return 0, ErrUpstreamOutcomeUnknown
	}
	return id, nil
}
