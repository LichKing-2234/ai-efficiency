package relay_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/google/go-cmp/cmp"
	"github.com/google/uuid"
	"go.uber.org/zap"
)

func newTestProvider(t *testing.T, handler http.Handler) relay.Provider {
	t.Helper()
	srv := httptest.NewServer(handler)
	t.Cleanup(srv.Close)
	p := relay.NewSub2apiProvider(srv.Client(), srv.URL+"/v1", "test-llm-key", "test-model", zap.NewNop())
	if setter, ok := p.(interface{ SetAdminAPIKey(string) }); ok {
		setter.SetAdminAPIKey("test-admin-key")
	}
	return p
}

func paddedJSONBody(t *testing.T, raw string, size int) []byte {
	t.Helper()
	if len(raw) > size {
		t.Fatalf("JSON fixture size = %d, exceeds requested size %d", len(raw), size)
	}
	body := make([]byte, size)
	copy(body, raw)
	for index := len(raw); index < len(body); index++ {
		body[index] = ' '
	}
	return body
}

func TestProviderSourceRejectionKindsAreClosed(t *testing.T) {
	sentinel := errors.New("dynamic source detail")
	err := relay.NewProviderSourceRejection(relay.ProviderSourceRejectionKind("unknown"), sentinel)
	if !errors.Is(err, sentinel) {
		t.Fatalf("NewProviderSourceRejection() error = %v, want wrapped sentinel", err)
	}
	if kind, ok := relay.ProviderSourceRejectionKindOf(err); ok || kind != "" {
		t.Fatalf("ProviderSourceRejectionKindOf() = %q/%v, want empty/false", kind, ok)
	}
}

func TestName(t *testing.T) {
	p := newTestProvider(t, http.NewServeMux())
	if p.Name() != "sub2api" {
		t.Fatalf("expected name 'sub2api', got %q", p.Name())
	}
}

func TestNewSub2apiProviderNormalizesInferenceBaseURL(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/chat/completions", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"choices": []any{
				map[string]any{
					"message": map[string]any{"content": "pong"},
				},
			},
			"usage": map[string]any{"total_tokens": 5},
		})
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()

	p := relay.NewSub2apiProvider(srv.Client(), srv.URL, "test-llm-key", "gpt-5.4", zap.NewNop())
	resp, err := p.ChatCompletion(context.Background(), relay.ChatCompletionRequest{
		Messages: []relay.ChatMessage{{Role: "user", Content: "ping"}},
	})
	if err != nil {
		t.Fatalf("ChatCompletion() unexpected error: %v", err)
	}
	if resp.Content != "pong" || resp.TokensUsed != 5 {
		t.Fatalf("unexpected response: %+v", resp)
	}
}

func TestProtocolProbeReturnsCompleteUpstreamError(t *testing.T) {
	const upstreamBody = `{"error":{"message":"upstream failed","code":"terminal_event_missing","details":{"reason":"response.completed was not received"}}}`
	const clientRequestID = "b21390b8-84f9-43bb-8b8b-a14d477fccc5"
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/responses", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.Header().Set("X-Client-Request-ID", clientRequestID)
		w.WriteHeader(http.StatusBadGateway)
		_, _ = w.Write([]byte(upstreamBody))
	})

	p := newTestProvider(t, mux).(relay.ProtocolCompleter)
	_, err := p.CompletionForProtocol(context.Background(), "openai", relay.ProtocolResponses, relay.ChatCompletionRequest{
		Model:    "gpt-5.4",
		Messages: []relay.ChatMessage{{Role: "user", Content: "Reply with OK"}},
	})
	if err == nil {
		t.Fatal("CompletionForProtocol() error = nil, want upstream error")
	}
	if !strings.Contains(err.Error(), upstreamBody) {
		t.Fatalf("CompletionForProtocol() error = %q, want complete upstream body %q", err, upstreamBody)
	}
	if got := relay.CompletionClientRequestID(nil, err); got != clientRequestID {
		t.Fatalf("CompletionClientRequestID() = %q, want %q", got, clientRequestID)
	}
}

func TestProtocolProbeCorrelatesOnlyOneValidRelayResponseHeader(t *testing.T) {
	const terminal = `{"status":"completed","output":[{"type":"message","role":"assistant","content":[{"type":"output_text","text":"OK"}]}]}`
	const clientRequestID = "08de2fbe-9826-416a-8e29-e031989fa890"
	for _, tc := range []struct {
		name      string
		headers   []string
		body      string
		wantID    string
		wantError string
	}{
		{name: "malformed response", headers: []string{clientRequestID}, body: "{", wantID: clientRequestID, wantError: "decode"},
		{name: "no header", body: terminal},
		{name: "invalid characters", headers: []string{"invalid id"}, body: terminal},
		{name: "arbitrary token", headers: []string{"test-admin-key"}, body: terminal},
		{name: "non-canonical uuid", headers: []string{strings.ToUpper(clientRequestID)}, body: terminal},
		{name: "other uuid version", headers: []string{"08de2fbe-9826-716a-8e29-e031989fa890"}, body: terminal},
		{name: "too long", headers: []string{strings.Repeat("x", 65)}, body: terminal},
		{name: "repeated header", headers: []string{clientRequestID, clientRequestID}, body: terminal},
		{name: "coalesced header", headers: []string{clientRequestID + ", second"}, body: terminal},
	} {
		t.Run(tc.name, func(t *testing.T) {
			provider := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
				if req.Header.Get("X-Client-Request-ID") != "" {
					t.Error("unexpected caller-supplied Relay Client Request ID")
				}
				w.Header().Set("X-Request-ID", "an-unrelated-request-id")
				for _, value := range tc.headers {
					w.Header().Add("X-Client-Request-ID", value)
				}
				_, _ = io.WriteString(w, tc.body)
			})).(relay.ProtocolCompleter)
			response, err := provider.CompletionForProtocol(context.Background(), "openai", relay.ProtocolResponses, relay.ChatCompletionRequest{})
			if tc.wantError != "" {
				if err == nil || !strings.Contains(err.Error(), tc.wantError) {
					t.Fatalf("CompletionForProtocol() error = %v, want %q", err, tc.wantError)
				}
			} else if err != nil || response == nil || response.Content != "OK" {
				t.Fatalf("CompletionForProtocol() = %v, %v, want OK", response, err)
			}
			if got := relay.CompletionClientRequestID(response, err); got != tc.wantID {
				t.Fatalf("CompletionClientRequestID() = %q, want %q", got, tc.wantID)
			}
		})
	}
}

func TestProtocolProbeHasNoCorrelationBeforeRelayResponds(t *testing.T) {
	provider := newTestProvider(t, http.HandlerFunc(func(http.ResponseWriter, *http.Request) {
		t.Error("canceled request unexpectedly reached Relay")
	})).(relay.ProtocolCompleter)
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	response, err := provider.CompletionForProtocol(ctx, "openai", relay.ProtocolResponses, relay.ChatCompletionRequest{})
	if !errors.Is(err, context.Canceled) || relay.CompletionClientRequestID(response, err) != "" {
		t.Fatalf("CompletionForProtocol() = %v, %v, want cancellation without a Relay ID", response, err)
	}
}

func TestProtocolProbeDoesNotFollowRedirectsWithPersonalKeys(t *testing.T) {
	var destinationRequests atomic.Int32
	destination := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		destinationRequests.Add(1)
		w.WriteHeader(http.StatusOK)
	}))
	defer destination.Close()
	provider := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Client-Request-ID", "34f85b2f-ab63-416c-84f2-800cd9e60d36")
		http.Redirect(w, r, destination.URL, http.StatusTemporaryRedirect)
	})).(relay.ProtocolCompleter)

	for _, probe := range []struct{ platform, protocol string }{
		{"anthropic", relay.ProtocolMessages},
		{"gemini", relay.ProtocolGenerateContent},
	} {
		result, err := provider.CompletionForProtocol(context.Background(), probe.platform, probe.protocol,
			relay.ChatCompletionRequest{})
		if err == nil || !strings.Contains(err.Error(), "unexpected status 307") ||
			relay.CompletionClientRequestID(result, err) != "" {
			t.Fatalf("%s result = %v, %v, want redirect error without correlation", probe.protocol, result, err)
		}
	}
	if calls := destinationRequests.Load(); calls != 0 {
		t.Fatalf("redirect target received %d requests, want none", calls)
	}
}

func TestClaudeMessagesProtocolProbeCarriesClientIdentityProfile(t *testing.T) {
	type capturedRequest struct {
		header http.Header
		body   map[string]any
	}
	captured := make(chan capturedRequest, 1)
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/messages", func(w http.ResponseWriter, r *http.Request) {
		var body map[string]any
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Errorf("decode request: %v", err)
		}
		captured <- capturedRequest{header: r.Header.Clone(), body: body}
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, `{"content":[{"type":"text","text":"OK"}],"stop_reason":"end_turn","usage":{"input_tokens":2,"output_tokens":1}}`)
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()

	p := relay.NewSub2apiProvider(srv.Client(), srv.URL+"/v1", "test-user-key", "selected-model", zap.NewNop()).(relay.ProtocolCompleter)
	maxTokens := 16
	response, err := p.CompletionForProtocol(context.Background(), "anthropic", relay.ProtocolMessages, relay.ChatCompletionRequest{
		Model:     "selected-model",
		Messages:  []relay.ChatMessage{{Role: "user", Content: "Reply with OK"}},
		MaxTokens: &maxTokens,
	})
	if err != nil {
		t.Fatalf("CompletionForProtocol() error = %v", err)
	}
	if response.Content != "OK" || response.TokensUsed != 3 {
		t.Fatalf("CompletionForProtocol() response = %+v, want content OK and 3 tokens", response)
	}

	request := <-captured
	if got := request.header.Get("Authorization"); got != "Bearer test-user-key" {
		t.Errorf("Authorization = %q, want selected user credential", got)
	}
	if got := request.header.Get("x-api-key"); got != "test-user-key" {
		t.Errorf("x-api-key = %q, want selected user credential", got)
	}
	for name, want := range map[string]string{
		"User-Agent":        "claude-cli/2.1.220 (external, cli)",
		"X-App":             "cli",
		"anthropic-beta":    "claude-code-20250219",
		"anthropic-version": "2023-06-01",
	} {
		if got := request.header.Get(name); got != want {
			t.Errorf("%s = %q, want %q", name, got, want)
		}
	}
	if request.body["model"] != "selected-model" || request.body["stream"] != false || request.body["max_tokens"] != float64(16) {
		t.Errorf("messages request controls = %#v", request.body)
	}
	if diff := cmp.Diff([]any{map[string]any{"role": "user", "content": "Reply with OK"}}, request.body["messages"]); diff != "" {
		t.Errorf("messages mismatch (-want +got):\n%s", diff)
	}
	if diff := cmp.Diff([]any{map[string]any{
		"type": "text",
		"text": "You are Claude Code, Anthropic's official CLI for Claude.",
	}}, request.body["system"]); diff != "" {
		t.Errorf("system mismatch (-want +got):\n%s", diff)
	}
	wantMetadata := map[string]any{
		"user_id": `{"device_id":"0000000000000000000000000000000000000000000000000000000000000000","account_uuid":"","session_id":"00000000-0000-0000-0000-000000000000"}`,
	}
	if diff := cmp.Diff(wantMetadata, request.body["metadata"]); diff != "" {
		t.Errorf("metadata mismatch (-want +got):\n%s", diff)
	}
}

func TestNonClaudeMessagesProtocolProbeOmitsClaudeClientIdentityProfile(t *testing.T) {
	tests := []struct {
		platform string
		path     string
	}{
		{platform: "openai", path: "/v1/messages"},
		{platform: "antigravity", path: "/antigravity/v1/messages"},
		{platform: "grok", path: "/v1/messages"},
		{platform: "composite", path: "/v1/messages"},
	}

	for _, tt := range tests {
		t.Run(tt.platform, func(t *testing.T) {
			mux := http.NewServeMux()
			mux.HandleFunc(tt.path, func(w http.ResponseWriter, r *http.Request) {
				if got := r.Header.Get("Authorization"); got != "Bearer test-user-key" {
					t.Errorf("Authorization = %q, want selected user credential", got)
				}
				if got := r.Header.Get("x-api-key"); got != "test-user-key" {
					t.Errorf("x-api-key = %q, want selected user credential", got)
				}
				if got := r.Header.Get("User-Agent"); strings.HasPrefix(got, "claude-cli/") {
					t.Errorf("User-Agent = %q, want no Claude CLI identity", got)
				}
				for _, name := range []string{"X-App", "anthropic-beta"} {
					if got := r.Header.Get(name); got != "" {
						t.Errorf("%s = %q, want empty", name, got)
					}
				}

				var body map[string]any
				if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
					t.Fatalf("decode request: %v", err)
				}
				if body["model"] != "selected-model" || body["stream"] != false || body["max_tokens"] != float64(16) {
					t.Errorf("messages request controls = %#v", body)
				}
				for _, field := range []string{"system", "metadata"} {
					if _, ok := body[field]; ok {
						t.Errorf("messages request contains Claude identity field %q: %#v", field, body[field])
					}
				}

				w.Header().Set("Content-Type", "application/json")
				_, _ = io.WriteString(w, `{"content":[{"type":"text","text":"OK"}],"stop_reason":"end_turn","usage":{"input_tokens":2,"output_tokens":1}}`)
			})
			srv := httptest.NewServer(mux)
			t.Cleanup(srv.Close)

			p := relay.NewSub2apiProvider(srv.Client(), srv.URL+"/v1", "test-user-key", "selected-model", zap.NewNop()).(relay.ProtocolCompleter)
			maxTokens := 16
			response, err := p.CompletionForProtocol(context.Background(), tt.platform, relay.ProtocolMessages, relay.ChatCompletionRequest{
				Model:     "selected-model",
				Messages:  []relay.ChatMessage{{Role: "user", Content: "Reply with OK"}},
				MaxTokens: &maxTokens,
			})
			if err != nil {
				t.Fatalf("CompletionForProtocol() error = %v", err)
			}
			if response.Content != "OK" || response.TokensUsed != 3 {
				t.Fatalf("CompletionForProtocol() response = %+v, want content OK and 3 tokens", response)
			}
		})
	}
}

func TestProtocolCompleterScopesCodexIdentityToOpenAIResponses(t *testing.T) {
	const (
		codexUserAgent  = "codex-tui/0.146.0 (Ubuntu 22.4.0; x86_64) xterm-256color"
		codexOriginator = "codex-tui"
		codexVersion    = "0.146.0"
	)
	tests := []struct {
		name              string
		platform          string
		protocol          string
		route             string
		responseBody      string
		wantCodexIdentity bool
	}{
		{
			name:              "Codex Responses",
			platform:          "openai",
			protocol:          relay.ProtocolResponses,
			route:             "/v1/responses",
			responseBody:      `{"status":"completed","output":[{"type":"message","role":"assistant","content":[{"type":"output_text","text":"OK"}]}]}`,
			wantCodexIdentity: true,
		},
		{
			name:         "Grok Responses",
			platform:     "grok",
			protocol:     relay.ProtocolResponses,
			route:        "/v1/responses",
			responseBody: `{"status":"completed","output":[{"type":"message","role":"assistant","content":[{"type":"output_text","text":"OK"}]}]}`,
		},
		{
			name:         "OpenAI Chat Completions",
			platform:     "openai",
			protocol:     relay.ProtocolChatCompletions,
			route:        "/v1/chat/completions",
			responseBody: `{"choices":[{"message":{"content":"OK"},"finish_reason":"stop"}]}`,
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			seenWindowIDs := make(map[string]struct{})
			mux := http.NewServeMux()
			mux.HandleFunc(tt.route, func(w http.ResponseWriter, r *http.Request) {
				if tt.wantCodexIdentity {
					if got := r.Header.Get("User-Agent"); got != codexUserAgent {
						t.Errorf("User-Agent = %q, want %q", got, codexUserAgent)
					}
					if got := r.Header.Get("Originator"); got != codexOriginator {
						t.Errorf("Originator = %q, want %q", got, codexOriginator)
					}
					if got := r.Header.Get("Version"); got != codexVersion {
						t.Errorf("Version = %q, want %q", got, codexVersion)
					}
					windowID := strings.TrimSpace(r.Header.Get("X-Codex-Window-ID"))
					if parsed, err := uuid.Parse(windowID); err != nil || parsed.String() != windowID {
						t.Errorf("X-Codex-Window-ID = %q, want canonical UUID", windowID)
					} else if _, exists := seenWindowIDs[windowID]; exists {
						t.Errorf("X-Codex-Window-ID = %q was reused", windowID)
					} else {
						seenWindowIDs[windowID] = struct{}{}
					}
				} else {
					if got := r.Header.Get("User-Agent"); got == codexUserAgent {
						t.Errorf("User-Agent unexpectedly carries Codex identity: %q", got)
					}
					for _, header := range []string{"Originator", "Version", "X-Codex-Window-ID"} {
						if got := r.Header.Get(header); got != "" {
							t.Errorf("%s = %q, want empty", header, got)
						}
					}
				}
				w.Header().Set("Content-Type", "application/json")
				_, _ = io.WriteString(w, tt.responseBody)
			})

			p := newTestProvider(t, mux).(relay.ProtocolCompleter)
			for range 2 {
				response, err := p.CompletionForProtocol(context.Background(), tt.platform, tt.protocol, relay.ChatCompletionRequest{
					Model:    "gpt-5.4",
					Messages: []relay.ChatMessage{{Role: "user", Content: "Reply with OK"}},
				})
				if err != nil {
					t.Fatalf("CompletionForProtocol() error = %v", err)
				}
				if response.Content != "OK" {
					t.Fatalf("CompletionForProtocol() content = %q, want OK", response.Content)
				}
			}
		})
	}
}

func TestProtocolCompleterUsesStableRoutes(t *testing.T) {
	const clientRequestID = "46e4be04-ba34-4d2f-b73d-e0f81360359e"
	tests := []struct {
		name     string
		platform string
		protocol string
		path     string
	}{
		{name: "openai responses", platform: "openai", protocol: relay.ProtocolResponses, path: "/v1/responses"},
		{name: "openai chat", platform: "openai", protocol: relay.ProtocolChatCompletions, path: "/v1/chat/completions"},
		{name: "openai messages", platform: "openai", protocol: relay.ProtocolMessages, path: "/v1/messages"},
		{name: "anthropic messages", platform: "anthropic", protocol: relay.ProtocolMessages, path: "/v1/messages"},
		{name: "anthropic responses", platform: "anthropic", protocol: relay.ProtocolResponses, path: "/v1/responses"},
		{name: "anthropic chat", platform: "anthropic", protocol: relay.ProtocolChatCompletions, path: "/v1/chat/completions"},
		{name: "gemini native", platform: "gemini", protocol: relay.ProtocolGenerateContent, path: "/v1beta/models/test-model:generateContent"},
		{name: "gemini chat", platform: "gemini", protocol: relay.ProtocolChatCompletions, path: "/v1/chat/completions"},
		{name: "antigravity messages", platform: "antigravity", protocol: relay.ProtocolMessages, path: "/antigravity/v1/messages"},
		{name: "antigravity native", platform: "antigravity", protocol: relay.ProtocolAntigravityGenerateContent, path: "/antigravity/v1beta/models/test-model:generateContent"},
		{name: "grok responses", platform: "grok", protocol: relay.ProtocolResponses, path: "/v1/responses"},
		{name: "grok chat", platform: "grok", protocol: relay.ProtocolChatCompletions, path: "/v1/chat/completions"},
		{name: "grok messages", platform: "grok", protocol: relay.ProtocolMessages, path: "/v1/messages"},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			mux := http.NewServeMux()
			mux.HandleFunc(tt.path, func(w http.ResponseWriter, r *http.Request) {
				if r.Header.Get("Authorization") != "Bearer test-admin-key" {
					t.Fatalf("authorization = %q, want configured API key", r.Header.Get("Authorization"))
				}
				var body map[string]any
				if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
					t.Fatalf("decode request: %v", err)
				}
				if tt.protocol != relay.ProtocolGenerateContent && tt.protocol != relay.ProtocolAntigravityGenerateContent && body["model"] != "test-model" {
					t.Fatalf("model = %v, want test-model", body["model"])
				}
				switch tt.protocol {
				case relay.ProtocolResponses:
					if body["stream"] != false || body["max_output_tokens"] != float64(16) || len(body["input"].([]any)) != 1 {
						t.Fatalf("responses payload = %#v", body)
					}
				case relay.ProtocolChatCompletions:
					if body["stream"] != false || body["max_tokens"] != float64(16) || len(body["messages"].([]any)) != 1 {
						t.Fatalf("chat payload = %#v", body)
					}
				case relay.ProtocolMessages:
					if body["stream"] != false || body["max_tokens"] != float64(16) || len(body["messages"].([]any)) != 1 {
						t.Fatalf("messages payload = %#v", body)
					}
					if r.Header.Get("x-api-key") != "test-admin-key" || r.Header.Get("anthropic-version") != "2023-06-01" {
						t.Fatalf("messages headers = %#v", r.Header)
					}
				case relay.ProtocolGenerateContent, relay.ProtocolAntigravityGenerateContent:
					config, ok := body["generationConfig"].(map[string]any)
					if !ok || config["maxOutputTokens"] != float64(16) || len(body["contents"].([]any)) != 1 {
						t.Fatalf("generate content payload = %#v", body)
					}
					if r.Header.Get("x-goog-api-key") != "test-admin-key" {
						t.Fatalf("x-goog-api-key = %q, want configured API key", r.Header.Get("x-goog-api-key"))
					}
				}
				w.Header().Set("Content-Type", "application/json")
				w.Header().Set("X-Client-Request-ID", clientRequestID)
				switch tt.protocol {
				case relay.ProtocolResponses:
					_, _ = io.WriteString(w, `{"id":"resp_test","object":"response","status":"completed","output":[{"type":"message","role":"assistant","content":[{"type":"output_text","text":"OK"}]}],"usage":{"total_tokens":3}}`)
				case relay.ProtocolChatCompletions:
					_, _ = io.WriteString(w, `{"choices":[{"message":{"content":"OK"},"finish_reason":"stop"}],"usage":{"total_tokens":3}}`)
				case relay.ProtocolMessages:
					_, _ = io.WriteString(w, `{"content":[{"type":"text","text":"OK"}],"stop_reason":"end_turn","usage":{"input_tokens":2,"output_tokens":1}}`)
				case relay.ProtocolGenerateContent, relay.ProtocolAntigravityGenerateContent:
					_, _ = io.WriteString(w, `{"candidates":[{"content":{"parts":[{"text":"OK"}]},"finishReason":"STOP"}],"usageMetadata":{"totalTokenCount":3}}`)
				}
			})

			maxTokens := 16
			p := newTestProvider(t, mux).(relay.ProtocolCompleter)
			response, err := p.CompletionForProtocol(context.Background(), tt.platform, tt.protocol, relay.ChatCompletionRequest{
				Model:     "requested-model",
				Messages:  []relay.ChatMessage{{Role: "user", Content: "Reply with OK"}},
				MaxTokens: &maxTokens,
			})
			if err != nil {
				t.Fatalf("CompletionForProtocol() error = %v", err)
			}
			if response.Content != "OK" {
				t.Fatalf("CompletionForProtocol() content = %q, want OK", response.Content)
			}
			if got := relay.CompletionClientRequestID(response, err); got != clientRequestID {
				t.Fatalf("CompletionClientRequestID() = %q, want %q", got, clientRequestID)
			}
		})
	}
}

func TestProtocolCompleterRejectsMissingTerminalResponse(t *testing.T) {
	tests := []struct {
		name     string
		platform string
		protocol string
		path     string
		body     string
		want     string
	}{
		{
			name: "chat", platform: "openai", protocol: relay.ProtocolChatCompletions,
			path: "/v1/chat/completions", body: `{"choices":[{"message":{"content":"partial"}}]}`,
			want: "missing terminal finish_reason",
		},
		{
			name: "messages", platform: "anthropic", protocol: relay.ProtocolMessages,
			path: "/v1/messages", body: `{"content":[{"type":"text","text":"partial"}]}`,
			want: "missing terminal stop_reason",
		},
		{
			name: "gemini", platform: "gemini", protocol: relay.ProtocolGenerateContent,
			path: "/v1beta/models/test-model:generateContent", body: `{"candidates":[{"content":{"parts":[{"text":"partial"}]}}]}`,
			want: "missing terminal finishReason",
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			mux := http.NewServeMux()
			mux.HandleFunc(tt.path, func(w http.ResponseWriter, _ *http.Request) {
				w.Header().Set("Content-Type", "application/json")
				_, _ = io.WriteString(w, tt.body)
			})
			p := newTestProvider(t, mux).(relay.ProtocolCompleter)
			_, err := p.CompletionForProtocol(context.Background(), tt.platform, tt.protocol, relay.ChatCompletionRequest{
				Messages: []relay.ChatMessage{{Role: "user", Content: "Reply with OK"}},
			})
			if err == nil || !strings.Contains(err.Error(), tt.want) {
				t.Fatalf("CompletionForProtocol() error = %v, want %q", err, tt.want)
			}
		})
	}
}

func TestProtocolCompleterIgnoresNonTextMessagesContent(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/messages", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, `{"content":[{"type":"tool_use","text":"not assistant text"}],"stop_reason":"tool_use"}`)
	})
	p := newTestProvider(t, mux).(relay.ProtocolCompleter)
	response, err := p.CompletionForProtocol(context.Background(), "anthropic", relay.ProtocolMessages, relay.ChatCompletionRequest{
		Messages: []relay.ChatMessage{{Role: "user", Content: "Reply with OK"}},
	})
	if err != nil {
		t.Fatalf("CompletionForProtocol() error = %v", err)
	}
	if response.Content != "" {
		t.Fatalf("CompletionForProtocol() content = %q, want empty for non-text block", response.Content)
	}
}

func TestPing(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		w.WriteHeader(http.StatusOK)
	})
	p := newTestProvider(t, mux)
	if err := p.Ping(context.Background()); err != nil {
		t.Fatalf("Ping() unexpected error: %v", err)
	}
}

func TestPingDrainsBoundedBodyAndReusesConnection(t *testing.T) {
	var connectionMu sync.Mutex
	newConnections := 0
	server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		_, _ = io.WriteString(w, strings.Repeat("h", 128))
	}))
	server.Config.ConnState = func(_ net.Conn, state http.ConnState) {
		if state == http.StateNew {
			connectionMu.Lock()
			newConnections++
			connectionMu.Unlock()
		}
	}
	server.Start()
	t.Cleanup(server.Close)

	client := server.Client()
	t.Cleanup(client.CloseIdleConnections)
	provider := relay.NewSub2apiProvider(client, server.URL, "test-key", "test-model", zap.NewNop())
	for index := 0; index < 2; index++ {
		if err := provider.Ping(context.Background()); err != nil {
			t.Fatalf("Ping() call %d error = %v", index+1, err)
		}
	}

	connectionMu.Lock()
	gotConnections := newConnections
	connectionMu.Unlock()
	if gotConnections != 1 {
		t.Fatalf("new connections = %d, want 1 across two sequential pings", gotConnections)
	}
}

func TestPingUnreachable(t *testing.T) {
	// Create a server and immediately close it so the URL is unreachable.
	srv := httptest.NewServer(http.NewServeMux())
	url := srv.URL
	client := srv.Client()
	srv.Close()

	p := relay.NewSub2apiProvider(client, url+"/v1", "key", "model", zap.NewNop())
	if err := p.Ping(context.Background()); err == nil {
		t.Fatal("Ping() expected error for unreachable server, got nil")
	}
}

func TestPingNon200(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusServiceUnavailable)
	})
	p := newTestProvider(t, mux)
	if err := p.Ping(context.Background()); err == nil {
		t.Fatal("Ping() expected error for non-200 status, got nil")
	}
}

func TestAuthenticate(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/auth/login", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		var body struct {
			Email    string `json:"email"`
			Password string `json:"password"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Errorf("failed to decode login body: %v", err)
		}
		if body.Email != "alice@example.com" || body.Password != "secret" {
			w.WriteHeader(http.StatusUnauthorized)
			json.NewEncoder(w).Encode(map[string]any{"code": 401, "message": "invalid credentials"})
			return
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"access_token": "session-token-123"},
		})
	})
	mux.HandleFunc("/api/v1/auth/me", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		auth := r.Header.Get("Authorization")
		if auth != "Bearer session-token-123" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       1,
				"email":    "alice@example.com",
				"username": "alice",
				"role":     "user",
			},
		})
	})

	p := newTestProvider(t, mux)
	user, err := p.Authenticate(context.Background(), "alice@example.com", "secret")
	if err != nil {
		t.Fatalf("Authenticate() unexpected error: %v", err)
	}
	if user.ID != 1 || user.Email != "alice@example.com" || user.Username != "alice" || user.Role != "user" {
		t.Fatalf("Authenticate() unexpected user: %+v", user)
	}
}

func TestAuthenticateEmptyUsername(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/auth/login", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"access_token": "tok-123"},
		})
	})
	mux.HandleFunc("/api/v1/auth/me", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       2,
				"email":    "bob@example.com",
				"username": "",
				"role":     "user",
			},
		})
	})

	p := newTestProvider(t, mux)
	user, err := p.Authenticate(context.Background(), "bob@example.com", "pass")
	if err != nil {
		t.Fatalf("Authenticate() unexpected error: %v", err)
	}
	if user.Username != "bob@example.com" {
		t.Fatalf("expected username fallback to email 'bob@example.com', got %q", user.Username)
	}
}

func TestAuthenticateInvalidCredentials(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/auth/login", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusUnauthorized)
		json.NewEncoder(w).Encode(map[string]any{"success": false, "message": "invalid credentials"})
	})

	p := newTestProvider(t, mux)
	_, err := p.Authenticate(context.Background(), "bad", "creds")
	if err != relay.ErrInvalidCredentials {
		t.Fatalf("expected ErrInvalidCredentials, got %v", err)
	}
}

func TestAuthenticateExtraVerification(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/auth/login", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
		json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data":    map[string]any{"requires_2fa": true},
		})
	})

	p := newTestProvider(t, mux)
	_, err := p.Authenticate(context.Background(), "user", "pass")
	if err != relay.ErrExtraVerificationRequired {
		t.Fatalf("expected ErrExtraVerificationRequired, got %v", err)
	}
}

func TestAuthenticateTurnstile(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/auth/login", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
		json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data":    map[string]any{"turnstile": "required"},
		})
	})

	p := newTestProvider(t, mux)
	_, err := p.Authenticate(context.Background(), "user", "pass")
	if err != relay.ErrExtraVerificationRequired {
		t.Fatalf("expected ErrExtraVerificationRequired, got %v", err)
	}
}

func TestGetUser(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/42", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		if r.Header.Get("X-API-Key") != "test-admin-key" {
			t.Errorf("expected admin API key in X-API-Key header")
		}
		if got := r.Header.Get("Authorization"); got != "" {
			t.Errorf("expected Authorization header to be empty, got %q", got)
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"id":       42,
				"email":    "bob@example.com",
				"username": "bob",
				"role":     "admin",
			},
		})
	})

	p := newTestProvider(t, mux)
	user, err := p.GetUser(context.Background(), 42)
	if err != nil {
		t.Fatalf("GetUser() unexpected error: %v", err)
	}
	if user.ID != 42 || user.Email != "bob@example.com" || user.Username != "bob" || user.Role != "admin" {
		t.Fatalf("GetUser() unexpected user: %+v", user)
	}
}

func TestGetUserReturnsNilWhenNotFound(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/42", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusNotFound)
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": false,
			"message": "not found",
		})
	})

	p := newTestProvider(t, mux)
	user, err := p.GetUser(context.Background(), 42)
	if err != nil {
		t.Fatalf("GetUser() unexpected error: %v", err)
	}
	if user != nil {
		t.Fatalf("GetUser() user = %+v, want nil", user)
	}
}

func TestGetUserIncludesSubscribedGroups(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/1", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       1,
				"email":    "alice@example.com",
				"username": "alice@example.com",
				"role":     "admin",
				"subscriptions": []any{
					map[string]any{
						"id":       101,
						"user_id":  1,
						"group_id": 6,
						"status":   "active",
						"group":    map[string]any{"id": 6, "name": "Group Alpha", "platform": "openai", "allow_messages_dispatch": true},
					},
					map[string]any{
						"id":       102,
						"user_id":  1,
						"group_id": 10,
						"status":   "active",
						"group":    map[string]any{"id": 10, "name": "Group Delta", "platform": "gemini"},
					},
				},
			},
		})
	})

	p := newTestProvider(t, mux)
	user, err := p.GetUser(context.Background(), 1)
	if err != nil {
		t.Fatalf("GetUser() unexpected error: %v", err)
	}
	if diff := cmp.Diff([]relay.Group{
		{ID: 6, Name: "Group Alpha", Platform: "openai", AllowMessagesDispatch: true},
		{ID: 10, Name: "Group Delta", Platform: "gemini"},
	}, user.AllowedGroups); diff != "" {
		t.Fatalf("subscribed groups mismatch (-want +got):\n%s", diff)
	}
}

func TestListAllowedGroupsForUserUsesActiveSubscriptions(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/1", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       1,
				"email":    "alice@example.com",
				"username": "alice@example.com",
				"role":     "admin",
				"subscriptions": []any{
					map[string]any{
						"id":       201,
						"user_id":  1,
						"group_id": 5,
						"status":   "active",
						"group":    map[string]any{"id": 5, "name": "Group Gamma", "platform": "anthropic"},
					},
					map[string]any{
						"id":       202,
						"user_id":  1,
						"group_id": 6,
						"status":   "active",
						"group":    map[string]any{"id": 6, "name": "Group Alpha", "platform": "openai"},
					},
					map[string]any{
						"id":       203,
						"user_id":  1,
						"group_id": 7,
						"status":   "inactive",
						"group":    map[string]any{"id": 7, "name": "Inactive", "platform": "openai"},
					},
				},
			},
		})
	})

	p := newTestProvider(t, mux)
	lister, ok := p.(interface {
		ListAllowedGroupsForUser(context.Context, int64) ([]relay.Group, error)
	})
	if !ok {
		t.Fatal("provider does not implement ListAllowedGroupsForUser")
	}
	groups, err := lister.ListAllowedGroupsForUser(context.Background(), 1)
	if err != nil {
		t.Fatalf("ListAllowedGroupsForUser() unexpected error: %v", err)
	}
	if diff := cmp.Diff([]relay.Group{
		{ID: 5, Name: "Group Gamma", Platform: "anthropic"},
		{ID: 6, Name: "Group Alpha", Platform: "openai"},
	}, groups); diff != "" {
		t.Fatalf("subscribed groups mismatch (-want +got):\n%s", diff)
	}
}

func TestListAllowedGroupsForUserFallsBackToAdminListWhenDetailOmitsSubscriptions(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/1", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       1,
				"email":    "alice@example.org",
				"username": "",
				"role":     "admin",
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"items": []any{
					map[string]any{
						"id":       2,
						"email":    "other@example.org",
						"username": "other",
						"role":     "user",
					},
					map[string]any{
						"id":       1,
						"email":    "alice@example.org",
						"username": "",
						"role":     "admin",
						"subscriptions": []any{
							map[string]any{
								"id":       301,
								"user_id":  1,
								"group_id": 5,
								"status":   "active",
								"group": map[string]any{
									"id":                5,
									"name":              "Group Gamma",
									"platform":          "anthropic",
									"subscription_type": "subscription",
								},
							},
						},
					},
				},
				"page":  1,
				"pages": 1,
			},
		})
	})

	p := newTestProvider(t, mux)
	groups, err := p.ListAllowedGroupsForUser(context.Background(), 1)
	if err != nil {
		t.Fatalf("ListAllowedGroupsForUser() unexpected error: %v", err)
	}
	if diff := cmp.Diff([]relay.Group{
		{ID: 5, Name: "Group Gamma", Platform: "anthropic", SubscriptionType: "subscription"},
	}, groups); diff != "" {
		t.Fatalf("allowed groups mismatch (-want +got):\n%s", diff)
	}
}

func TestListAllowedGroupsForUserUsesAllowedGroupObjectsWithoutGroupList(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/1", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       1,
				"email":    "alice@example.com",
				"username": "alice",
				"role":     "user",
				"allowed_groups": []any{
					map[string]any{
						"id":       6,
						"name":     "Group Alpha",
						"platform": "openai",
					},
				},
			},
		})
	})

	p := newTestProvider(t, mux)
	groups, err := p.ListAllowedGroupsForUser(context.Background(), 1)
	if err != nil {
		t.Fatalf("ListAllowedGroupsForUser() unexpected error: %v", err)
	}
	if diff := cmp.Diff([]relay.Group{
		{ID: 6, Name: "Group Alpha", Platform: "openai"},
	}, groups); diff != "" {
		t.Fatalf("allowed groups mismatch (-want +got):\n%s", diff)
	}
}

func TestListAllowedGroupsForUserUsesUserFactsAndGroupDetails(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/1", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":             1,
				"email":          "alice@example.com",
				"username":       "alice",
				"role":           "user",
				"allowed_groups": []int64{6},
				"subscriptions": []any{
					map[string]any{
						"id":       201,
						"user_id":  1,
						"group_id": 5,
						"status":   "active",
						"group": map[string]any{
							"id":                      5,
							"name":                    "Group Gamma",
							"platform":                "anthropic",
							"subscription_type":       "subscription",
							"allow_messages_dispatch": true,
						},
					},
					map[string]any{
						"id":       202,
						"user_id":  1,
						"group_id": 8,
						"status":   "inactive",
						"group":    map[string]any{"id": 8, "name": "Inactive", "platform": "openai"},
					},
				},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/groups", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"items": []any{
					map[string]any{
						"id":                6,
						"name":              "Group Alpha",
						"platform":          "openai",
						"status":            "active",
						"is_exclusive":      true,
						"subscription_type": "standard",
					},
					map[string]any{
						"id":                9,
						"name":              "Other",
						"platform":          "gemini",
						"status":            "active",
						"subscription_type": "standard",
					},
				},
				"page":  1,
				"pages": 1,
			},
		})
	})

	p := newTestProvider(t, mux)
	groups, err := p.ListAllowedGroupsForUser(context.Background(), 1)
	if err != nil {
		t.Fatalf("ListAllowedGroupsForUser() unexpected error: %v", err)
	}
	if diff := cmp.Diff([]relay.Group{
		{ID: 5, Name: "Group Gamma", Platform: "anthropic", SubscriptionType: "subscription", AllowMessagesDispatch: true},
		{ID: 6, Name: "Group Alpha", Platform: "openai", IsExclusive: true, SubscriptionType: "standard", Status: "active"},
	}, groups); diff != "" {
		t.Fatalf("allowed groups mismatch (-want +got):\n%s", diff)
	}
}

func TestFindUserByEmail(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		email := r.URL.Query().Get("search")
		if got := r.URL.Query().Get("email"); got != "" {
			t.Errorf("expected email query to be empty, got %q", got)
		}
		if email == "notfound@example.com" {
			w.Header().Set("Content-Type", "application/json")
			json.NewEncoder(w).Encode(map[string]any{
				"success": true,
				"data":    []any{},
			})
			return
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": []any{
				map[string]any{
					"id":       10,
					"email":    email,
					"username": "found",
					"role":     "user",
				},
			},
		})
	})

	p := newTestProvider(t, mux)

	// Found case
	user, err := p.FindUserByEmail(context.Background(), "found@example.com")
	if err != nil {
		t.Fatalf("FindUserByEmail() unexpected error: %v", err)
	}
	if user == nil || user.ID != 10 {
		t.Fatalf("FindUserByEmail() expected user with ID 10, got %+v", user)
	}

	// Not found case
	user, err = p.FindUserByEmail(context.Background(), "notfound@example.com")
	if err != nil {
		t.Fatalf("FindUserByEmail() unexpected error: %v", err)
	}
	if user != nil {
		t.Fatalf("FindUserByEmail() expected nil for not found, got %+v", user)
	}
}

func TestFindUserByEmailSuccessFalse(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"success": false,
			"message": "permission denied",
			"data":    []any{},
		})
	})

	p := newTestProvider(t, mux)
	_, err := p.FindUserByEmail(context.Background(), "any@example.com")
	if err == nil {
		t.Fatal("FindUserByEmail() expected error for success=false, got nil")
	}
}

func TestFindUserByUsername(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		if r.Header.Get("X-API-Key") != "test-admin-key" {
			t.Errorf("expected admin API key in X-API-Key header")
		}
		if got := r.Header.Get("Authorization"); got != "" {
			t.Errorf("expected Authorization header to be empty, got %q", got)
		}

		username := r.URL.Query().Get("search")
		if got := r.URL.Query().Get("username"); got != "" {
			t.Errorf("expected username query to be empty, got %q", got)
		}
		w.Header().Set("Content-Type", "application/json")
		if username == "missing" {
			json.NewEncoder(w).Encode(map[string]any{"success": true, "data": []any{}})
			return
		}
		json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": []any{
				map[string]any{
					"id":       11,
					"email":    "u@example.com",
					"username": username,
					"role":     "user",
				},
			},
		})
	})

	p := newTestProvider(t, mux)

	user, err := p.FindUserByUsername(context.Background(), "alice")
	if err != nil {
		t.Fatalf("FindUserByUsername() unexpected error: %v", err)
	}
	if user == nil || user.ID != 11 || user.Username != "alice" {
		t.Fatalf("FindUserByUsername() unexpected user: %+v", user)
	}

	user, err = p.FindUserByUsername(context.Background(), "missing")
	if err != nil {
		t.Fatalf("FindUserByUsername() unexpected error: %v", err)
	}
	if user != nil {
		t.Fatalf("FindUserByUsername() expected nil for not found, got %+v", user)
	}
}

func TestFindUserByUsernameSuccessFalse(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"success": false,
			"message": "permission denied",
			"data":    []any{},
		})
	})

	p := newTestProvider(t, mux)
	_, err := p.FindUserByUsername(context.Background(), "alice")
	if err == nil {
		t.Fatal("FindUserByUsername() expected error for success=false, got nil")
	}
}

func TestListUsersFetchesAllAdminPages(t *testing.T) {
	mux := http.NewServeMux()
	var pages []string
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("page_size") != "200" {
			t.Fatalf("page_size = %q, want 200", r.URL.Query().Get("page_size"))
		}
		page := r.URL.Query().Get("page")
		pages = append(pages, page)
		w.Header().Set("Content-Type", "application/json")
		switch page {
		case "1":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"success": true,
				"data": map[string]any{
					"items": []any{
						map[string]any{"id": 11, "email": "alice@example.com", "username": "alice", "role": "user"},
					},
					"page":      1,
					"page_size": 200,
					"pages":     2,
					"total":     2,
				},
			})
		case "2":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"success": true,
				"data": map[string]any{
					"items": []any{
						map[string]any{"id": 12, "email": "bob@example.org", "username": "bob", "role": "admin"},
					},
					"page":      2,
					"page_size": 200,
					"pages":     2,
					"total":     2,
				},
			})
		default:
			t.Fatalf("unexpected page %q", page)
		}
	})

	p := newTestProvider(t, mux)
	lister, ok := p.(relay.UserDirectoryProvider)
	if !ok {
		t.Fatal("provider does not implement UserDirectoryProvider")
	}
	users, err := lister.ListUsers(context.Background())
	if err != nil {
		t.Fatalf("ListUsers() unexpected error: %v", err)
	}
	if got, want := pages, []string{"1", "2"}; !cmp.Equal(got, want) {
		t.Fatalf("pages = %#v, want %#v", got, want)
	}
	if got, want := []int64{users[0].ID, users[1].ID}, []int64{11, 12}; !cmp.Equal(got, want) {
		t.Fatalf("user ids = %#v, want %#v", got, want)
	}
	if users[1].Role != "admin" {
		t.Fatalf("second user role = %q, want admin", users[1].Role)
	}
}

func TestListUsersWithActiveSubscriptionsUsesBatchDirectoryFacts(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		if got := r.URL.Query().Get("include_subscriptions"); got != "true" {
			t.Fatalf("include_subscriptions = %q, want true", got)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"items": []any{
					map[string]any{
						"id": 11, "email": "alice@example.com", "username": "alice", "role": "user",
						"subscriptions": []any{
							map[string]any{"status": "active", "group_id": 101, "group": map[string]any{"id": 101, "name": "Group Alpha", "platform": "openai"}},
							map[string]any{"status": "expired", "group_id": 102, "group": map[string]any{"id": 102, "name": "Group Beta", "platform": "openai"}},
						},
					},
				},
				"page": 1, "page_size": 200, "pages": 1, "total": 1,
			},
		})
	})

	provider := newTestProvider(t, mux)
	directory, ok := provider.(relay.UserSubscriptionDirectoryProvider)
	if !ok {
		t.Fatal("provider does not implement UserSubscriptionDirectoryProvider")
	}
	users, activeGroups, err := directory.ListUsersWithActiveSubscriptions(context.Background())
	if err != nil {
		t.Fatalf("ListUsersWithActiveSubscriptions() error = %v", err)
	}
	if len(users) != 1 || users[0].ID != 11 {
		t.Fatalf("users = %#v, want user 11", users)
	}
	if got, want := activeGroups[11], []int64{101}; !cmp.Equal(got, want) {
		t.Fatalf("active subscription groups = %#v, want %#v", got, want)
	}
}

func TestListUserRelationshipsReadsEveryPageAndPreservesCompleteSubscriptions(t *testing.T) {
	pages := make([]string, 0, 2)
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		if got := r.URL.Query().Get("include_subscriptions"); got != "true" {
			t.Fatalf("include_subscriptions = %q, want true", got)
		}
		page := r.URL.Query().Get("page")
		pages = append(pages, page)
		pageNumber := 1
		item := map[string]any{
			"id": 11, "email": "alice@example.com", "username": "alice", "role": "user",
			"subscriptions": []any{
				map[string]any{"id": 71, "user_id": 11, "status": "active", "group_id": 101, "expires_at": "2026-09-01T00:00:00Z", "group": map[string]any{"id": 101, "name": "Group Alpha", "platform": "openai"}},
				map[string]any{"id": 72, "user_id": 11, "status": "suspended", "group_id": 102, "expires_at": "2026-10-01T00:00:00Z"},
			},
		}
		if page == "2" {
			pageNumber = 2
			item = map[string]any{
				"id": 12, "email": "bob@example.org", "username": "bob", "role": "admin",
				"subscriptions": []any{map[string]any{"id": 73, "user_id": 12, "status": "expired", "group_id": 103, "expires_at": "2026-08-01T00:00:00Z"}},
			}
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data":    map[string]any{"items": []any{item}, "page": pageNumber, "page_size": 200, "pages": 2, "total": 2},
		})
	})

	provider := newTestProvider(t, mux)
	reader, ok := provider.(relay.UserRelationshipSnapshotReader)
	if !ok {
		t.Fatal("provider does not implement UserRelationshipSnapshotReader")
	}
	relationships, err := reader.ListUserRelationships(context.Background())
	if err != nil {
		t.Fatalf("ListUserRelationships() error = %v", err)
	}
	if got, want := pages, []string{"1", "2"}; !cmp.Equal(got, want) {
		t.Fatalf("pages = %#v, want %#v", got, want)
	}
	want := []relay.UserRelationship{
		{User: relay.User{ID: 11, Email: "alice@example.com", Username: "alice", Role: "user", AllowedGroups: []relay.Group{{ID: 101, Name: "Group Alpha", Platform: "openai"}}}, Subscriptions: []relay.UserSubscription{
			{ID: 71, UserID: 11, GroupID: 101, Status: "active", ExpiresAt: time.Date(2026, time.September, 1, 0, 0, 0, 0, time.UTC), Group: &relay.Group{ID: 101, Name: "Group Alpha", Platform: "openai"}},
			{ID: 72, UserID: 11, GroupID: 102, Status: "suspended", ExpiresAt: time.Date(2026, time.October, 1, 0, 0, 0, 0, time.UTC)},
		}},
		{User: relay.User{ID: 12, Email: "bob@example.org", Username: "bob", Role: "admin", AllowedGroups: []relay.Group{}}, Subscriptions: []relay.UserSubscription{
			{ID: 73, UserID: 12, GroupID: 103, Status: "expired", ExpiresAt: time.Date(2026, time.August, 1, 0, 0, 0, 0, time.UTC)},
		}},
	}
	for _, relationship := range want {
		for i := range relationship.Subscriptions {
			sub := &relationship.Subscriptions[i]
			sub.DailyUsageMissing, sub.WeeklyUsageMissing, sub.MonthlyUsageMissing = true, true, true
		}
	}
	if !cmp.Equal(relationships, want) {
		t.Fatalf("relationships mismatch (-want +got):\n%s", cmp.Diff(want, relationships))
	}
}

func TestListUserSubscriptionsPreservesRenewalRelationshipFacts(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/11/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Fatalf("method = %s, want GET", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"success":true,"data":[{"id":71,"user_id":11,"group_id":101,"status":"active","starts_at":"2026-08-01T00:00:00Z","expires_at":"2026-09-01T00:00:00Z","notes":"provider-private"}]}`))
	})

	provider := newTestProvider(t, mux)
	lister, ok := provider.(relay.UserSubscriptionLister)
	if !ok {
		t.Fatal("provider does not implement UserSubscriptionLister")
	}
	subscriptions, err := lister.ListUserSubscriptions(context.Background(), 11)
	if err != nil {
		t.Fatalf("ListUserSubscriptions() error = %v", err)
	}
	expiresAt := time.Date(2026, time.September, 1, 0, 0, 0, 0, time.UTC)
	want := []relay.UserSubscription{{
		ID: 71, UserID: 11, GroupID: 101, Status: "active", ExpiresAt: expiresAt,
		StartsAt:          time.Date(2026, time.August, 1, 0, 0, 0, 0, time.UTC),
		DailyUsageMissing: true, WeeklyUsageMissing: true, MonthlyUsageMissing: true,
	}}
	if got := subscriptions; !cmp.Equal(got, want) {
		t.Fatalf("subscriptions mismatch (-want +got):\n%s", cmp.Diff(want, got))
	}
	if raw, err := json.Marshal(subscriptions); err != nil || strings.Contains(string(raw), "starts_at") || strings.Contains(string(raw), "StartsAt") {
		t.Fatalf("start date should stay internal, got %s (err %v)", raw, err)
	}
}

func TestProviderWideDirectoryContractUsesFixedQueryAndAuthoritativePages(t *testing.T) {
	pageBodies := map[string][]byte{
		"1": []byte(`{"success":true,"data":{"items":[{"id":11},{"id":12}],"page":1,"page_size":1000,"pages":2,"total":3}}`),
		"2": []byte(`{"success":true,"data":{"items":[{"id":13}],"page":2,"page_size":1000,"pages":2,"total":3}}`),
	}
	var pages []string
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Fatalf("method = %s, want GET", r.Method)
		}
		page := r.URL.Query().Get("page")
		pages = append(pages, page)
		if diff := cmp.Diff(map[string][]string{
			"page":                  {page},
			"page_size":             {"1000"},
			"include_subscriptions": {"false"},
			"sort_by":               {"id"},
			"sort_order":            {"asc"},
		}, map[string][]string(r.URL.Query())); diff != "" {
			t.Fatalf("directory query mismatch (-want +got):\n%s", diff)
		}
		body, ok := pageBodies[page]
		if !ok {
			t.Fatalf("unexpected page %q", page)
		}
		_, _ = w.Write(body)
	})

	provider := newTestProvider(t, mux)
	directory, ok := provider.(relay.ProviderWideTeamUsageProvider)
	if !ok {
		t.Fatal("provider does not implement ProviderWideTeamUsageProvider")
	}
	got, err := directory.GetProviderUserIDs(context.Background())
	if err != nil {
		t.Fatalf("GetProviderUserIDs() error = %v", err)
	}
	if diff := cmp.Diff([]int64{11, 12, 13}, got.UserIDs); diff != "" {
		t.Fatalf("provider user IDs mismatch (-want +got):\n%s", diff)
	}
	if diff := cmp.Diff([]string{"1", "2"}, pages); diff != "" {
		t.Fatalf("requested pages mismatch (-want +got):\n%s", diff)
	}
	if got.PageCount != 2 {
		t.Fatalf("page count = %d, want 2", got.PageCount)
	}
	wantBytes := int64(len(pageBodies["1"]) + len(pageBodies["2"]))
	if got.ResponseBytes != wantBytes {
		t.Fatalf("response bytes = %d, want %d", got.ResponseBytes, wantBytes)
	}
}

func TestProviderWideDirectoryContractRejectsInvalidPaginationAndIDs(t *testing.T) {
	tests := []struct {
		name  string
		pages map[string]string
	}{
		{
			name: "cross-page order",
			pages: map[string]string{
				"1": `{"success":true,"data":{"items":[{"id":11}],"page":1,"page_size":1000,"pages":2,"total":2}}`,
				"2": `{"success":true,"data":{"items":[{"id":10}],"page":2,"page_size":1000,"pages":2,"total":2}}`,
			},
		},
		{
			name: "duplicate ID",
			pages: map[string]string{
				"1": `{"success":true,"data":{"items":[{"id":11},{"id":11}],"page":1,"page_size":1000,"pages":1,"total":2}}`,
			},
		},
		{
			name: "non-positive ID",
			pages: map[string]string{
				"1": `{"success":true,"data":{"items":[{"id":0}],"page":1,"page_size":1000,"pages":1,"total":1}}`,
			},
		},
		{
			name: "response page mismatch",
			pages: map[string]string{
				"1": `{"success":true,"data":{"items":[{"id":11}],"page":2,"page_size":1000,"pages":1,"total":1}}`,
			},
		},
		{
			name: "page size mismatch",
			pages: map[string]string{
				"1": `{"success":true,"data":{"items":[{"id":11}],"page":1,"page_size":200,"pages":1,"total":1}}`,
			},
		},
		{
			name: "missing total pages",
			pages: map[string]string{
				"1": `{"success":true,"data":{"items":[{"id":11}],"page":1,"page_size":1000,"total":1}}`,
			},
		},
		{
			name: "changing total",
			pages: map[string]string{
				"1": `{"success":true,"data":{"items":[{"id":11}],"page":1,"page_size":1000,"pages":2,"total":2}}`,
				"2": `{"success":true,"data":{"items":[{"id":12}],"page":2,"page_size":1000,"pages":2,"total":3}}`,
			},
		},
		{
			name: "empty nonterminal page",
			pages: map[string]string{
				"1": `{"success":true,"data":{"items":[],"page":1,"page_size":1000,"pages":2,"total":1}}`,
			},
		},
		{
			name: "final count mismatch",
			pages: map[string]string{
				"1": `{"success":true,"data":{"items":[{"id":11}],"page":1,"page_size":1000,"pages":1,"total":2}}`,
			},
		},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
				body, ok := test.pages[r.URL.Query().Get("page")]
				if !ok {
					t.Fatalf("unexpected page %q", r.URL.Query().Get("page"))
				}
				_, _ = io.WriteString(w, body)
			})
			provider := newTestProvider(t, mux)
			directory := provider.(relay.ProviderWideTeamUsageProvider)
			if _, err := directory.GetProviderUserIDs(context.Background()); err == nil {
				t.Fatalf("GetProviderUserIDs() error = nil, want %s rejection", test.name)
			}
		})
	}
}

func TestProviderWideDirectoryContractRejectsExactUserAndBodyBounds(t *testing.T) {
	t.Run("5000 users", func(t *testing.T) {
		mux := http.NewServeMux()
		mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
			page, err := strconv.Atoi(r.URL.Query().Get("page"))
			if err != nil || page < 1 || page > 5 {
				t.Fatalf("unexpected page %q", r.URL.Query().Get("page"))
			}
			items := make([]map[string]int64, 1000)
			for index := range items {
				items[index] = map[string]int64{"id": int64((page-1)*1000 + index + 1)}
			}
			_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "data": map[string]any{
				"items": items, "page": page, "page_size": 1000, "pages": 5, "total": 5000,
			}})
		})
		provider := newTestProvider(t, mux)
		directory := provider.(relay.ProviderWideTeamUsageProvider)
		if _, err := directory.GetProviderUserIDs(context.Background()); err == nil {
			t.Fatal("GetProviderUserIDs() error = nil, want exact-5000 rejection")
		} else {
			requireProviderSourceRejectionKind(t, err, relay.ProviderSourceRejectionProviderIDBound)
		}
	})

	const directoryBodyLimit = 16 << 20
	const validEmptyDirectory = `{"success":true,"data":{"items":[],"page":1,"page_size":1000,"pages":1,"total":0}}`
	for _, test := range []struct {
		name    string
		size    int
		wantErr bool
	}{
		{name: "below 16 MiB", size: directoryBodyLimit - 1},
		{name: "exactly 16 MiB", size: directoryBodyLimit, wantErr: true},
		{name: "over 16 MiB", size: directoryBodyLimit + 1, wantErr: true},
	} {
		t.Run(test.name, func(t *testing.T) {
			body := paddedJSONBody(t, validEmptyDirectory, test.size)
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, _ *http.Request) {
				_, _ = w.Write(body)
			})
			provider := newTestProvider(t, mux)
			directory := provider.(relay.ProviderWideTeamUsageProvider)
			got, err := directory.GetProviderUserIDs(context.Background())
			if test.wantErr {
				if err == nil || !strings.Contains(err.Error(), "16777216-byte limit") {
					t.Fatalf("GetProviderUserIDs() error = %v, want pre-decode body limit rejection", err)
				}
				return
			}
			if err != nil {
				t.Fatalf("GetProviderUserIDs() error = %v, want below-limit acceptance", err)
			}
			if got.ResponseBytes != int64(test.size) || got.PageCount != 1 || len(got.UserIDs) != 0 {
				t.Fatalf("directory result = %#v, want accepted %d-byte empty page", got, test.size)
			}
		})
	}
}

func TestProviderWideCurrentStatsContractUsesOneBoundedExactChunk(t *testing.T) {
	response := []byte(`{"success":true,"data":{"stats":{"101":{"user_id":101,"today_actual_cost":1.25,"total_actual_cost":10.5,"total_tokens":123},"102":{"user_id":102,"today_actual_cost":0,"total_actual_cost":0}}}}`)
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/users-usage", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Fatalf("method = %s, want POST", r.Method)
		}
		var payload map[string]json.RawMessage
		if err := json.NewDecoder(r.Body).Decode(&payload); err != nil {
			t.Fatalf("decode request: %v", err)
		}
		if len(payload) != 1 {
			t.Fatalf("request fields = %v, want only user_ids", payload)
		}
		var ids []int64
		if err := json.Unmarshal(payload["user_ids"], &ids); err != nil {
			t.Fatalf("decode user_ids: %v", err)
		}
		if diff := cmp.Diff([]int64{101, 102}, ids); diff != "" {
			t.Fatalf("user_ids mismatch (-want +got):\n%s", diff)
		}
		_, _ = w.Write(response)
	})

	provider := newTestProvider(t, mux)
	statsProvider := provider.(relay.ProviderWideTeamUsageProvider)
	got, err := statsProvider.GetProviderCurrentUsageStats(context.Background(), []int64{101, 102})
	if err != nil {
		t.Fatalf("GetProviderCurrentUsageStats() error = %v", err)
	}
	if got.ResponseBytes != int64(len(response)) {
		t.Fatalf("response bytes = %d, want %d", got.ResponseBytes, len(response))
	}
	if len(got.Stats) != 2 || got.Stats[101].TotalActualCost != 10.5 || got.Stats[102].UserID != 102 {
		t.Fatalf("stats = %#v, want exact records for 101 and 102", got.Stats)
	}
}

func TestProviderWideCurrentStatsContractAcceptsExactly500RequestedIDs(t *testing.T) {
	requested := make([]int64, 500)
	stats := make(map[string]any, len(requested))
	for index := range requested {
		userID := int64(index + 1)
		requested[index] = userID
		stats[strconv.FormatInt(userID, 10)] = map[string]any{
			"user_id": userID, "today_actual_cost": float64(index), "total_actual_cost": float64(index + 1),
		}
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/users-usage", func(w http.ResponseWriter, r *http.Request) {
		var payload struct {
			UserIDs []int64 `json:"user_ids"`
		}
		if err := json.NewDecoder(r.Body).Decode(&payload); err != nil {
			t.Fatalf("decode request: %v", err)
		}
		if diff := cmp.Diff(requested, payload.UserIDs); diff != "" {
			t.Fatalf("500-ID request mismatch (-want +got):\n%s", diff)
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "data": map[string]any{"stats": stats}})
	})
	provider := newTestProvider(t, mux)
	wide := provider.(relay.ProviderWideTeamUsageProvider)
	got, err := wide.GetProviderCurrentUsageStats(context.Background(), requested)
	if err != nil {
		t.Fatalf("GetProviderCurrentUsageStats() error = %v", err)
	}
	if len(got.Stats) != 500 {
		t.Fatalf("stats count = %d, want 500", len(got.Stats))
	}
}

func TestProviderWideCurrentStatsContractRejectsRequestAndCoverageViolations(t *testing.T) {
	validRecord := `{"user_id":101,"today_actual_cost":1,"total_actual_cost":2}`
	tests := []struct {
		name string
		ids  []int64
		body string
	}{
		{name: "empty request", ids: nil, body: `{}`},
		{name: "non-positive request", ids: []int64{0}, body: `{}`},
		{name: "duplicate request", ids: []int64{101, 101}, body: `{}`},
		{name: "missing record", ids: []int64{101, 102}, body: `{"success":true,"data":{"stats":{"101":` + validRecord + `}}}`},
		{name: "extra record", ids: []int64{101}, body: `{"success":true,"data":{"stats":{"101":` + validRecord + `,"102":{"user_id":102}}}}`},
		{name: "embedded ID mismatch", ids: []int64{101}, body: `{"success":true,"data":{"stats":{"101":{"user_id":102}}}}`},
		{name: "duplicate JSON key", ids: []int64{101}, body: `{"success":true,"data":{"stats":{"101":` + validRecord + `,"101":` + validRecord + `}}}`},
		{name: "negative cost", ids: []int64{101}, body: `{"success":true,"data":{"stats":{"101":{"user_id":101,"today_actual_cost":-1,"total_actual_cost":2}}}}`},
		{name: "negative tokens", ids: []int64{101}, body: `{"success":true,"data":{"stats":{"101":{"user_id":101,"today_actual_cost":1,"total_actual_cost":2,"total_tokens":-1}}}}`},
	}
	tooMany := make([]int64, 501)
	for index := range tooMany {
		tooMany[index] = int64(index + 1)
	}
	tests = append(tests, struct {
		name string
		ids  []int64
		body string
	}{name: "501 requested IDs", ids: tooMany, body: `{}`})

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			var calls int
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/dashboard/users-usage", func(w http.ResponseWriter, _ *http.Request) {
				calls++
				_, _ = io.WriteString(w, test.body)
			})
			provider := newTestProvider(t, mux)
			statsProvider := provider.(relay.ProviderWideTeamUsageProvider)
			if _, err := statsProvider.GetProviderCurrentUsageStats(context.Background(), test.ids); err == nil {
				t.Fatalf("GetProviderCurrentUsageStats() error = nil, want %s rejection", test.name)
			} else if test.name == "missing record" || test.name == "extra record" || test.name == "embedded ID mismatch" || test.name == "duplicate JSON key" {
				requireProviderSourceRejectionKind(t, err, relay.ProviderSourceRejectionStatsExactCoverage)
			}
			if (test.name == "empty request" || test.name == "non-positive request" || test.name == "duplicate request" || test.name == "501 requested IDs") && calls != 0 {
				t.Fatalf("HTTP calls = %d, want validation before request", calls)
			}
		})
	}
}

func requireProviderSourceRejectionKind(t *testing.T, err error, want relay.ProviderSourceRejectionKind) {
	t.Helper()
	got, ok := relay.ProviderSourceRejectionKindOf(err)
	if !ok || got != want {
		t.Fatalf("ProviderSourceRejectionKindOf(%v) = %q/%v, want %q/true", err, got, ok, want)
	}
}

func TestProviderWideCurrentStatsContractEnforcesBodyLimitBeforeDecode(t *testing.T) {
	const statsBodyLimit = 2 << 20
	const validStats = `{"success":true,"data":{"stats":{"101":{"user_id":101,"today_actual_cost":1,"total_actual_cost":2}}}}`
	for _, test := range []struct {
		name    string
		size    int
		wantErr bool
	}{
		{name: "below 2 MiB", size: statsBodyLimit - 1},
		{name: "exactly 2 MiB", size: statsBodyLimit, wantErr: true},
		{name: "over 2 MiB", size: statsBodyLimit + 1, wantErr: true},
	} {
		t.Run(test.name, func(t *testing.T) {
			body := paddedJSONBody(t, validStats, test.size)
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/dashboard/users-usage", func(w http.ResponseWriter, _ *http.Request) {
				_, _ = w.Write(body)
			})
			provider := newTestProvider(t, mux)
			statsProvider := provider.(relay.ProviderWideTeamUsageProvider)
			got, err := statsProvider.GetProviderCurrentUsageStats(context.Background(), []int64{101})
			if test.wantErr {
				if err == nil || !strings.Contains(err.Error(), "2097152-byte limit") {
					t.Fatalf("GetProviderCurrentUsageStats() error = %v, want pre-decode body limit rejection", err)
				}
				return
			}
			if err != nil {
				t.Fatalf("GetProviderCurrentUsageStats() error = %v, want below-limit acceptance", err)
			}
			if got.ResponseBytes != int64(test.size) || len(got.Stats) != 1 {
				t.Fatalf("stats result = %#v, want accepted %d-byte response", got, test.size)
			}
		})
	}
}

func TestProviderWideUsageSourcesDoNotExposeUpstreamIdentityMessages(t *testing.T) {
	const upstreamMessage = "alice@example.com secret response text"
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, _ *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{"success": false, "message": upstreamMessage})
	})
	mux.HandleFunc("/api/v1/admin/dashboard/users-usage", func(w http.ResponseWriter, _ *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{"success": false, "message": upstreamMessage})
	})
	provider := newTestProvider(t, mux)
	wide := provider.(relay.ProviderWideTeamUsageProvider)

	_, directoryErr := wide.GetProviderUserIDs(context.Background())
	_, statsErr := wide.GetProviderCurrentUsageStats(context.Background(), []int64{101})
	for name, err := range map[string]error{"directory": directoryErr, "stats": statsErr} {
		if err == nil {
			t.Fatalf("%s error = nil, want failed envelope rejection", name)
		}
		if strings.Contains(err.Error(), upstreamMessage) || strings.Contains(err.Error(), "alice@example.com") {
			t.Fatalf("%s error exposed upstream identity text: %v", name, err)
		}
	}
}

func TestCreateUser(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		if r.Header.Get("X-API-Key") != "test-admin-key" {
			t.Errorf("expected admin API key in X-API-Key header")
		}
		if got := r.Header.Get("Authorization"); got != "" {
			t.Errorf("expected Authorization header to be empty, got %q", got)
		}

		var body relay.CreateUserRequest
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("failed to decode create user body: %v", err)
		}
		if body.Username != "newuser" || body.Email != "newuser@example.com" || body.Password != "pw" || body.Concurrency != 5 {
			t.Fatalf("unexpected body: %+v", body)
		}

		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"id":       123,
				"email":    body.Email,
				"username": body.Username,
				"role":     "user",
			},
		})
	})

	p := newTestProvider(t, mux)
	u, err := p.CreateUser(context.Background(), relay.CreateUserRequest{
		Username:    "newuser",
		Email:       "newuser@example.com",
		Password:    "pw",
		Notes:       "test",
		Concurrency: 5,
	})
	if err != nil {
		t.Fatalf("CreateUser() unexpected error: %v", err)
	}
	if u == nil || u.ID != 123 || u.Username != "newuser" {
		t.Fatalf("CreateUser() unexpected user: %+v", u)
	}
}

func TestCreateUserAssignsDefaultSubscriptionsFromRelaySettings(t *testing.T) {
	var assignBodies []map[string]any

	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       123,
				"email":    "newuser@example.com",
				"username": "newuser",
				"role":     "user",
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/settings", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"default_subscriptions": []any{
					map[string]any{"group_id": 5, "validity_days": 30},
					map[string]any{"group_id": 6, "validity_days": 60},
				},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/subscriptions/assign", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		var body map[string]any
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("decode assign body: %v", err)
		}
		assignBodies = append(assignBodies, body)
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"id": len(assignBodies), "status": "active"},
		})
	})

	p := newTestProvider(t, mux)
	_, err := p.CreateUser(context.Background(), relay.CreateUserRequest{
		Username:    "newuser",
		Email:       "newuser@example.com",
		Password:    "pw",
		Notes:       "test",
		Concurrency: 5,
	})
	if err != nil {
		t.Fatalf("CreateUser() unexpected error: %v", err)
	}
	if len(assignBodies) != 2 {
		t.Fatalf("assigned subscriptions = %d, want 2", len(assignBodies))
	}
	if assignBodies[0]["user_id"] != float64(123) || assignBodies[0]["group_id"] != float64(5) || assignBodies[0]["validity_days"] != float64(30) {
		t.Fatalf("unexpected first assign body: %+v", assignBodies[0])
	}
	if assignBodies[1]["user_id"] != float64(123) || assignBodies[1]["group_id"] != float64(6) || assignBodies[1]["validity_days"] != float64(60) {
		t.Fatalf("unexpected second assign body: %+v", assignBodies[1])
	}
}

func TestCreateUserSkipsDefaultSubscriptionAlreadyAssignedByRelay(t *testing.T) {
	var assignCalls int

	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       123,
				"email":    "newuser@example.com",
				"username": "newuser",
				"role":     "user",
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/settings", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"default_subscriptions": []any{
					map[string]any{"group_id": 5, "validity_days": 365},
				},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/users/123/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": []any{
				map[string]any{
					"id":       77,
					"user_id":  123,
					"group_id": 5,
					"status":   "active",
					"notes":    "auto assigned by default user subscriptions setting",
				},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/subscriptions/assign", func(w http.ResponseWriter, r *http.Request) {
		assignCalls++
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusConflict)
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code":    http.StatusConflict,
			"message": "subscription exists but request conflicts with existing assignment semantics",
			"reason":  "SUBSCRIPTION_ASSIGN_CONFLICT",
			"metadata": map[string]string{
				"conflict_reason": "notes_mismatch",
			},
		})
	})

	p := newTestProvider(t, mux)
	u, err := p.CreateUser(context.Background(), relay.CreateUserRequest{
		Username:    "newuser",
		Email:       "newuser@example.com",
		Password:    "pw",
		Notes:       "test",
		Concurrency: 5,
	})
	if err != nil {
		t.Fatalf("CreateUser() unexpected error: %v", err)
	}
	if u == nil || u.ID != 123 || u.Username != "newuser" {
		t.Fatalf("CreateUser() unexpected user: %+v", u)
	}
	if assignCalls != 0 {
		t.Fatalf("assign calls = %d, want 0", assignCalls)
	}
}

func TestCreateUserTreatsExistingDefaultSubscriptionConflictAsAssigned(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       123,
				"email":    "newuser@example.com",
				"username": "newuser",
				"role":     "user",
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/settings", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"default_subscriptions": []any{
					map[string]any{"group_id": 5, "validity_days": 30},
				},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/subscriptions/assign", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusConflict)
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code":    http.StatusConflict,
			"message": "subscription already exists",
			"reason":  "SUBSCRIPTION_ALREADY_EXISTS",
		})
	})

	p := newTestProvider(t, mux)
	u, err := p.CreateUser(context.Background(), relay.CreateUserRequest{
		Username:    "newuser",
		Email:       "newuser@example.com",
		Password:    "pw",
		Notes:       "test",
		Concurrency: 5,
	})
	if err != nil {
		t.Fatalf("CreateUser() unexpected error: %v", err)
	}
	if u == nil || u.ID != 123 || u.Username != "newuser" {
		t.Fatalf("CreateUser() unexpected user: %+v", u)
	}
}

func TestCreateUserKeepsUnrelatedDefaultSubscriptionConflictFatal(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       123,
				"email":    "newuser@example.com",
				"username": "newuser",
				"role":     "user",
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/settings", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"default_subscriptions": []any{
					map[string]any{"group_id": 5, "validity_days": 30},
				},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/subscriptions/assign", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusConflict)
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code":    http.StatusConflict,
			"message": "subscription exists but group cannot accept assignment",
			"reason":  "GROUP_ASSIGNMENT_CONFLICT",
		})
	})

	p := newTestProvider(t, mux)
	_, err := p.CreateUser(context.Background(), relay.CreateUserRequest{
		Username:    "newuser",
		Email:       "newuser@example.com",
		Password:    "pw",
		Notes:       "test",
		Concurrency: 5,
	})
	if err == nil {
		t.Fatal("CreateUser() expected error for unrelated subscription conflict, got nil")
	}
}

func TestCreateUserSuccessFalse(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"success": false,
			"message": "validation error",
		})
	})

	p := newTestProvider(t, mux)
	_, err := p.CreateUser(context.Background(), relay.CreateUserRequest{
		Username: "newuser",
		Email:    "newuser@example.com",
		Password: "pw",
	})
	if err == nil {
		t.Fatal("CreateUser() expected error for success=false, got nil")
	}
}

func TestAssignSubscriptionForUserPostsSelectedGroup(t *testing.T) {
	var assignBody map[string]any

	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/subscriptions/assign", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		if err := json.NewDecoder(r.Body).Decode(&assignBody); err != nil {
			t.Fatalf("decode assign body: %v", err)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"id": 77, "status": "active"},
		})
	})

	p := newTestProvider(t, mux)
	assigner, ok := p.(interface {
		AssignSubscriptionForUser(context.Context, int64, int64, int) error
	})
	if !ok {
		t.Fatal("provider does not implement AssignSubscriptionForUser")
	}
	if err := assigner.AssignSubscriptionForUser(context.Background(), 42, 5, 60); err != nil {
		t.Fatalf("AssignSubscriptionForUser() unexpected error: %v", err)
	}
	if assignBody["user_id"] != float64(42) || assignBody["group_id"] != float64(5) || assignBody["validity_days"] != float64(60) {
		t.Fatalf("unexpected assign body: %+v", assignBody)
	}
	if assignBody["notes"] != "assigned by ai-efficiency admin" {
		t.Fatalf("notes = %v, want admin assignment note", assignBody["notes"])
	}
}

func TestAssignSubscriptionForUserKeepsSemanticConflictFatal(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/subscriptions/assign", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusConflict)
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code":    http.StatusConflict,
			"message": "subscription exists but request conflicts with existing assignment semantics",
			"reason":  "SUBSCRIPTION_ASSIGN_CONFLICT",
			"metadata": map[string]string{
				"conflict_reason": "validity_days_mismatch",
			},
		})
	})

	p := newTestProvider(t, mux)
	assigner, ok := p.(interface {
		AssignSubscriptionForUser(context.Context, int64, int64, int) error
	})
	if !ok {
		t.Fatal("provider does not implement AssignSubscriptionForUser")
	}
	err := assigner.AssignSubscriptionForUser(context.Background(), 42, 5, 60)
	if err == nil {
		t.Fatal("AssignSubscriptionForUser() expected semantic conflict error, got nil")
	}
	if !strings.Contains(err.Error(), "validity_days_mismatch") {
		t.Fatalf("AssignSubscriptionForUser() error = %v, want conflict reason", err)
	}
}

func TestExtendSubscriptionForUserFindsExistingSubscriptionAndPostsDays(t *testing.T) {
	var extendBody map[string]any

	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/42/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": []map[string]any{
				{"id": 77, "user_id": 42, "group_id": 5, "status": "active"},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/subscriptions/77/extend", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		if err := json.NewDecoder(r.Body).Decode(&extendBody); err != nil {
			t.Fatalf("decode extend body: %v", err)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"id": 77, "status": "active"},
		})
	})

	p := newTestProvider(t, mux)
	manager, ok := p.(interface {
		ExtendSubscriptionForUser(context.Context, int64, int64, int) error
	})
	if !ok {
		t.Fatal("provider does not implement ExtendSubscriptionForUser")
	}
	if err := manager.ExtendSubscriptionForUser(context.Background(), 42, 5, 7); err != nil {
		t.Fatalf("ExtendSubscriptionForUser() unexpected error: %v", err)
	}
	if extendBody["days"] != float64(7) {
		t.Fatalf("unexpected extend body: %+v", extendBody)
	}
}

func TestIdempotentUserSubscriptionWriterPropagatesOperationKeys(t *testing.T) {
	var assignKey string
	var extendKeys []string
	var discoveryReads int
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/subscriptions/assign", func(w http.ResponseWriter, r *http.Request) {
		assignKey = r.Header.Get("Idempotency-Key")
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"code":0,"data":{"id":77,"status":"active"}}`))
	})
	mux.HandleFunc("/api/v1/admin/users/42/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		discoveryReads++
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"code":0,"data":[{"id":77,"user_id":42,"group_id":5,"status":"active"}]}`))
	})
	mux.HandleFunc("/api/v1/admin/subscriptions/77/extend", func(w http.ResponseWriter, r *http.Request) {
		extendKeys = append(extendKeys, r.Header.Get("Idempotency-Key"))
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"code":0,"data":{"id":77,"status":"active"}}`))
	})

	provider := newTestProvider(t, mux)
	writer, ok := provider.(relay.IdempotentUserSubscriptionWriter)
	if !ok {
		t.Fatal("provider does not implement IdempotentUserSubscriptionWriter")
	}
	if err := writer.AssignSubscriptionForUserWithOperationKey(context.Background(), 42, 5, 365, "mapping-renewal-create"); err != nil {
		t.Fatalf("assign with operation key: %v", err)
	}
	if err := writer.ExtendSubscriptionForUserWithOperationKey(context.Background(), 42, 5, 365, "mapping-renewal-extend"); err != nil {
		t.Fatalf("extend with operation key: %v", err)
	}
	if err := writer.ExtendSubscriptionByIDWithOperationKey(context.Background(), 77, 30, "mapping-renewal-reviewed-extend"); err != nil {
		t.Fatalf("extend reviewed subscription with operation key: %v", err)
	}
	if assignKey != "mapping-renewal-create" || !cmp.Equal(extendKeys, []string{"mapping-renewal-extend", "mapping-renewal-reviewed-extend"}) {
		t.Fatalf("operation keys = assign:%q extend:%q, want propagated keys", assignKey, extendKeys)
	}
	if discoveryReads != 1 {
		t.Fatalf("subscription discovery reads = %d, want only the compatibility user/group extension read", discoveryReads)
	}
}

func TestRemoveSubscriptionForUserFindsExistingSubscriptionAndDeletes(t *testing.T) {
	deleted := false

	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/42/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": []map[string]any{
				{"id": 77, "user_id": 42, "group_id": 5, "status": "active"},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/subscriptions/77", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodDelete {
			t.Errorf("expected DELETE, got %s", r.Method)
		}
		deleted = true
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"message": "Subscription revoked successfully"},
		})
	})

	p := newTestProvider(t, mux)
	manager, ok := p.(interface {
		RemoveSubscriptionForUser(context.Context, int64, int64) error
	})
	if !ok {
		t.Fatal("provider does not implement RemoveSubscriptionForUser")
	}
	if err := manager.RemoveSubscriptionForUser(context.Background(), 42, 5); err != nil {
		t.Fatalf("RemoveSubscriptionForUser() unexpected error: %v", err)
	}
	if !deleted {
		t.Fatal("expected subscription delete request")
	}
}

func TestResetSubscriptionQuotaForUserFindsExistingSubscriptionAndPostsAllWindows(t *testing.T) {
	var resetBody map[string]any

	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/42/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": []map[string]any{
				{
					"id":                77,
					"user_id":           42,
					"group_id":          5,
					"status":            "active",
					"daily_usage_usd":   12.5,
					"weekly_usage_usd":  40.0,
					"monthly_usage_usd": 88.0,
				},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/subscriptions/77/reset-quota", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		if err := json.NewDecoder(r.Body).Decode(&resetBody); err != nil {
			t.Fatalf("decode reset body: %v", err)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"id": 77, "status": "active"},
		})
	})

	p := newTestProvider(t, mux)
	manager, ok := p.(interface {
		ResetSubscriptionQuotaForUser(context.Context, int64, int64) error
	})
	if !ok {
		t.Fatal("provider does not implement ResetSubscriptionQuotaForUser")
	}
	if err := manager.ResetSubscriptionQuotaForUser(context.Background(), 42, 5); err != nil {
		t.Fatalf("ResetSubscriptionQuotaForUser() unexpected error: %v", err)
	}
	if resetBody["daily"] != true || resetBody["weekly"] != true || resetBody["monthly"] != true {
		t.Fatalf("unexpected reset body: %+v", resetBody)
	}
}

func TestExtendSubscriptionForUserReturnsNotFoundForMissingGroupSubscription(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/42/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": []map[string]any{
				{"id": 77, "user_id": 42, "group_id": 6, "status": "active"},
			},
		})
	})

	p := newTestProvider(t, mux)
	manager, ok := p.(interface {
		ExtendSubscriptionForUser(context.Context, int64, int64, int) error
	})
	if !ok {
		t.Fatal("provider does not implement ExtendSubscriptionForUser")
	}
	err := manager.ExtendSubscriptionForUser(context.Background(), 42, 5, 7)
	if err == nil || !strings.Contains(err.Error(), "subscription not found") {
		t.Fatalf("ExtendSubscriptionForUser() error = %v, want subscription not found", err)
	}
}

func TestUpdateUser(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/7", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPut {
			t.Errorf("expected PUT, got %s", r.Method)
		}
		if r.Header.Get("X-API-Key") != "test-admin-key" {
			t.Errorf("expected admin API key in X-API-Key header")
		}
		var body relay.UpdateUserRequest
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("failed to decode update user body: %v", err)
		}
		if body.Password != "ldap-pass" {
			t.Fatalf("unexpected body: %+v", body)
		}

		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"id":       7,
				"email":    "alice@example.com",
				"username": "alice",
				"role":     "user",
			},
		})
	})

	p := newTestProvider(t, mux)
	updater, ok := p.(interface {
		UpdateUser(context.Context, int64, relay.UpdateUserRequest) (*relay.User, error)
	})
	if !ok {
		t.Fatal("provider does not support UpdateUser")
	}

	u, err := updater.UpdateUser(context.Background(), 7, relay.UpdateUserRequest{Password: "ldap-pass"})
	if err != nil {
		t.Fatalf("UpdateUser() unexpected error: %v", err)
	}
	if u == nil || u.ID != 7 || u.Username != "alice" {
		t.Fatalf("UpdateUser() unexpected user: %+v", u)
	}
}

func TestUpdateUserIncludesEnvelopeErrorMessage(t *testing.T) {
	tests := []struct {
		name      string
		envelope  map[string]any
		wantError string
	}{
		{
			name: "top-level message",
			envelope: map[string]any{
				"code":    500,
				"message": "cannot disable admin user",
			},
			wantError: "relay: update user: request failed: cannot disable admin user",
		},
		{
			name: "nested error message",
			envelope: map[string]any{
				"code": 500,
				"error": map[string]any{
					"message": "relay account is locked",
				},
			},
			wantError: "relay: update user: request failed: relay account is locked",
		},
		{
			name: "top-level and nested error messages",
			envelope: map[string]any{
				"code":    500,
				"message": "cannot update relay user",
				"error": map[string]any{
					"message": "relay account is locked",
				},
			},
			wantError: "relay: update user: request failed: cannot update relay user: relay account is locked",
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/users/7", func(w http.ResponseWriter, r *http.Request) {
				if r.Method != http.MethodPut {
					t.Errorf("expected PUT, got %s", r.Method)
				}
				w.Header().Set("Content-Type", "application/json")
				json.NewEncoder(w).Encode(tt.envelope)
			})

			p := newTestProvider(t, mux)
			updater, ok := p.(interface {
				UpdateUser(context.Context, int64, relay.UpdateUserRequest) (*relay.User, error)
			})
			if !ok {
				t.Fatal("provider does not support UpdateUser")
			}

			_, err := updater.UpdateUser(context.Background(), 7, relay.UpdateUserRequest{Status: "disabled"})
			if err == nil {
				t.Fatal("UpdateUser() error = nil, want envelope error")
			}
			if got := err.Error(); got != tt.wantError {
				t.Fatalf("UpdateUser() error = %q, want %q", got, tt.wantError)
			}
		})
	}
}

func TestDisableUser(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/7", func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet {
			w.Header().Set("Content-Type", "application/json")
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{"id": 7, "email": "alice@example.com", "username": "alice", "role": "user"},
			})
			return
		}
		if r.Method != http.MethodPut {
			t.Fatalf("method = %s, want PUT", r.Method)
		}
		if got := r.Header.Get("X-API-Key"); got != "test-admin-key" {
			t.Fatalf("x-api-key = %q", got)
		}
		var body relay.UpdateUserRequest
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("decode body: %v", err)
		}
		if body.Status != "disabled" {
			t.Fatalf("status = %q, want disabled", body.Status)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"id": 7, "email": "alice@example.com", "username": "alice", "role": "user"},
		})
	})
	p := newTestProvider(t, mux)
	disabler, ok := p.(relay.UserDisabler)
	if !ok {
		t.Fatal("provider does not support UserDisabler")
	}
	if err := disabler.DisableUser(context.Background(), 7); err != nil {
		t.Fatalf("DisableUser() unexpected error: %v", err)
	}
}

func TestDisableUserIncludesUpstreamErrorMessage(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/7", func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodGet {
			w.Header().Set("Content-Type", "application/json")
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code": 0,
				"data": map[string]any{"id": 7, "email": "alice@example.com", "username": "alice", "role": "user"},
			})
			return
		}
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusInternalServerError)
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code":    http.StatusInternalServerError,
			"message": "cannot disable admin user",
		})
	})
	p := newTestProvider(t, mux)
	disabler, ok := p.(relay.UserDisabler)
	if !ok {
		t.Fatal("provider does not support UserDisabler")
	}
	err := disabler.DisableUser(context.Background(), 7)
	if err == nil {
		t.Fatal("DisableUser() error = nil, want upstream error")
	}
	if got, want := err.Error(), "relay: disable user: relay: update user: unexpected status 500: cannot disable admin user"; got != want {
		t.Fatalf("DisableUser() error = %q, want %q", got, want)
	}
}

func TestDisableUserRejectsRelayAdminBeforeUpdate(t *testing.T) {
	updateCalled := false
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/7", func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodPut {
			updateCalled = true
			t.Fatal("DisableUser sent update request for admin relay user")
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"id": 7, "email": "admin@example.com", "username": "admin", "role": "admin"},
		})
	})
	p := newTestProvider(t, mux)
	disabler, ok := p.(relay.UserDisabler)
	if !ok {
		t.Fatal("provider does not support UserDisabler")
	}
	err := disabler.DisableUser(context.Background(), 7)
	if err == nil {
		t.Fatal("DisableUser() error = nil, want admin rejection")
	}
	if got, want := err.Error(), "relay: disable user: cannot disable admin relay user"; got != want {
		t.Fatalf("DisableUser() error = %q, want %q", got, want)
	}
	if updateCalled {
		t.Fatal("DisableUser sent update request for admin relay user")
	}
}

func TestChatCompletion(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/chat/completions", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		if r.Header.Get("Authorization") != "Bearer test-admin-key" {
			t.Errorf("expected relay key in Authorization header, got %q", r.Header.Get("Authorization"))
		}
		var body map[string]any
		json.NewDecoder(r.Body).Decode(&body)
		if body["model"] != "test-model" {
			t.Errorf("expected model 'test-model', got %v", body["model"])
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"choices": []any{
				map[string]any{
					"message": map[string]any{
						"content": "Hello from LLM!",
					},
				},
			},
			"usage": map[string]any{
				"total_tokens": 42,
			},
		})
	})

	p := newTestProvider(t, mux)
	if setter, ok := p.(interface{ SetAdminAPIKey(string) }); ok {
		setter.SetAdminAPIKey("test-admin-key")
	} else {
		t.Fatal("provider does not support SetAdminAPIKey")
	}
	resp, err := p.ChatCompletion(context.Background(), relay.ChatCompletionRequest{
		Messages: []relay.ChatMessage{{Role: "user", Content: "Hi"}},
	})
	if err != nil {
		t.Fatalf("ChatCompletion() unexpected error: %v", err)
	}
	if resp.Content != "Hello from LLM!" {
		t.Fatalf("expected content 'Hello from LLM!', got %q", resp.Content)
	}
	if resp.TokensUsed != 42 {
		t.Fatalf("expected 42 tokens, got %d", resp.TokensUsed)
	}
}

func TestChatCompletionIncludesErrorMessageForNonOKResponse(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/chat/completions", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusUnauthorized)
		_ = json.NewEncoder(w).Encode(map[string]any{
			"error": map[string]any{
				"message": "invalid API key",
				"type":    "authentication_error",
			},
		})
	})

	p := newTestProvider(t, mux)
	_, err := p.ChatCompletion(context.Background(), relay.ChatCompletionRequest{
		Messages: []relay.ChatMessage{{Role: "user", Content: "Hi"}},
	})
	if err == nil {
		t.Fatal("ChatCompletion() expected error")
	}
	if got, want := err.Error(), "relay: chat completion: unexpected status 401: invalid API key"; got != want {
		t.Fatalf("ChatCompletion() error = %q, want %q", got, want)
	}
}

func TestChatCompletionWithTools(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/chat/completions", func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer test-admin-key" {
			t.Fatalf("expected relay key in Authorization header, got %q", r.Header.Get("Authorization"))
		}
		var body map[string]any
		json.NewDecoder(r.Body).Decode(&body)
		tools, ok := body["tools"]
		if !ok {
			t.Error("expected tools in request body")
		}
		toolSlice, ok := tools.([]any)
		if !ok || len(toolSlice) == 0 {
			t.Error("expected non-empty tools array")
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"choices": []any{
				map[string]any{
					"message": map[string]any{
						"content": "",
						"tool_calls": []any{
							map[string]any{
								"id":   "call_1",
								"type": "function",
								"function": map[string]any{
									"name":      "get_weather",
									"arguments": `{"city":"London"}`,
								},
							},
						},
					},
				},
			},
			"usage": map[string]any{
				"total_tokens": 55,
			},
		})
	})

	p := newTestProvider(t, mux)
	if setter, ok := p.(interface{ SetAdminAPIKey(string) }); ok {
		setter.SetAdminAPIKey("test-admin-key")
	} else {
		t.Fatal("provider does not support SetAdminAPIKey")
	}
	resp, err := p.ChatCompletionWithTools(context.Background(),
		relay.ChatCompletionRequest{
			Messages: []relay.ChatMessage{{Role: "user", Content: "What's the weather?"}},
		},
		[]relay.ToolDef{{
			Type: "function",
			Function: relay.ToolFuncDef{
				Name:        "get_weather",
				Description: "Get weather",
				Parameters:  json.RawMessage(`{"type":"object"}`),
			},
		}},
	)
	if err != nil {
		t.Fatalf("ChatCompletionWithTools() unexpected error: %v", err)
	}
	if len(resp.ToolCalls) != 1 {
		t.Fatalf("expected 1 tool call, got %d", len(resp.ToolCalls))
	}
	if resp.ToolCalls[0].Function.Name != "get_weather" {
		t.Fatalf("expected tool call 'get_weather', got %q", resp.ToolCalls[0].Function.Name)
	}
	if resp.TokensUsed != 55 {
		t.Fatalf("expected 55 tokens, got %d", resp.TokensUsed)
	}
}

func TestGetUsageStats(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/5/usage", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		from := r.URL.Query().Get("from")
		to := r.URL.Query().Get("to")
		if from == "" || to == "" {
			t.Error("expected from and to query params")
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"total_tokens": 10000,
				"total_cost":   1.23,
			},
		})
	})

	p := newTestProvider(t, mux)
	from := time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC)
	to := time.Date(2026, 1, 31, 23, 59, 59, 0, time.UTC)
	stats, err := p.GetUsageStats(context.Background(), 5, from, to)
	if err != nil {
		t.Fatalf("GetUsageStats() unexpected error: %v", err)
	}
	if stats.TotalTokens != 10000 {
		t.Fatalf("expected 10000 tokens, got %d", stats.TotalTokens)
	}
	if stats.TotalCost != 1.23 {
		t.Fatalf("expected cost 1.23, got %f", stats.TotalCost)
	}
}

func TestListUserAPIKeys(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/7/api-keys", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": []any{
				map[string]any{"id": 1, "user_id": 7, "name": "key-1", "status": "active"},
				map[string]any{"id": 2, "user_id": 7, "name": "key-2", "status": "disabled"},
			},
		})
	})

	p := newTestProvider(t, mux)
	keys, err := p.ListUserAPIKeys(context.Background(), 7)
	if err != nil {
		t.Fatalf("ListUserAPIKeys() unexpected error: %v", err)
	}
	if len(keys) != 2 {
		t.Fatalf("expected 2 keys, got %d", len(keys))
	}
	if keys[0].Name != "key-1" || keys[1].Name != "key-2" {
		t.Fatalf("unexpected keys: %+v", keys)
	}
}

func TestListUserAPIKeysDecodesGroupPlatformAndLastUsed(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/7/api-keys", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": []any{
				map[string]any{
					"id":           1,
					"user_id":      7,
					"key":          "sk-existing-openai",
					"name":         "alice",
					"status":       "active",
					"quota":        100.0,
					"quota_used":   32.4,
					"created_at":   "2026-04-07T10:00:00Z",
					"last_used_at": "2026-04-07T11:00:00Z",
					"group": map[string]any{
						"id":                42,
						"name":              "Group Alpha",
						"platform":          "openai",
						"daily_limit_usd":   10.0,
						"weekly_limit_usd":  50.0,
						"monthly_limit_usd": 100.0,
					},
				},
			},
		})
	})

	p := newTestProvider(t, mux)
	keys, err := p.ListUserAPIKeys(context.Background(), 7)
	if err != nil {
		t.Fatalf("ListUserAPIKeys() unexpected error: %v", err)
	}
	if len(keys) != 1 {
		t.Fatalf("len(keys) = %d, want 1", len(keys))
	}
	if keys[0].Key != "sk-existing-openai" {
		t.Fatalf("key secret = %q, want %q", keys[0].Key, "sk-existing-openai")
	}
	if keys[0].Group == nil || keys[0].Group.Platform != "openai" {
		t.Fatalf("group platform = %+v, want openai", keys[0].Group)
	}
	if keys[0].Quota != 100 || keys[0].QuotaUsed != 32.4 {
		t.Fatalf("quota fields = quota:%v quota_used:%v, want 100 / 32.4", keys[0].Quota, keys[0].QuotaUsed)
	}
	if keys[0].Group.Name != "Group Alpha" {
		t.Fatalf("group name = %q, want Group Alpha", keys[0].Group.Name)
	}
	if keys[0].Group.MonthlyLimitUSD == nil || *keys[0].Group.MonthlyLimitUSD != 100 {
		t.Fatalf("monthly_limit_usd = %+v, want 100", keys[0].Group.MonthlyLimitUSD)
	}
	if keys[0].LastUsedAt == nil || keys[0].LastUsedAt.IsZero() {
		t.Fatalf("expected last_used_at to be decoded")
	}
}

func TestListUserAPIKeysDecodesPaginatedItemsEnvelope(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/7/api-keys", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code":    0,
			"message": "success",
			"data": map[string]any{
				"items": []any{
					map[string]any{
						"id":      1,
						"user_id": 7,
						"name":    "alice",
						"status":  "active",
						"group": map[string]any{
							"id":       42,
							"platform": "anthropic",
						},
					},
				},
				"total":     1,
				"page":      1,
				"page_size": 20,
				"pages":     1,
			},
		})
	})

	p := newTestProvider(t, mux)
	keys, err := p.ListUserAPIKeys(context.Background(), 7)
	if err != nil {
		t.Fatalf("ListUserAPIKeys() unexpected error: %v", err)
	}
	if len(keys) != 1 {
		t.Fatalf("len(keys) = %d, want 1", len(keys))
	}
	if keys[0].Name != "alice" {
		t.Fatalf("name = %q, want %q", keys[0].Name, "alice")
	}
	if keys[0].Group == nil || keys[0].Group.Platform != "anthropic" {
		t.Fatalf("group platform = %+v, want anthropic", keys[0].Group)
	}
}

func TestListUserAPIKeysFetchesAllPages(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/7/api-keys", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		page := r.URL.Query().Get("page")
		switch page {
		case "", "1":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code":    0,
				"message": "success",
				"data": map[string]any{
					"items": []any{
						map[string]any{
							"id":      101,
							"user_id": 7,
							"name":    "newer",
							"status":  "active",
							"group": map[string]any{
								"id":       6,
								"platform": "openai",
							},
						},
					},
					"total":     2,
					"page":      1,
					"page_size": 1,
					"pages":     2,
				},
			})
		case "2":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"code":    0,
				"message": "success",
				"data": map[string]any{
					"items": []any{
						map[string]any{
							"id":      2,
							"user_id": 7,
							"name":    "older",
							"status":  "inactive",
							"group": map[string]any{
								"id":       5,
								"platform": "anthropic",
							},
						},
					},
					"total":     2,
					"page":      2,
					"page_size": 1,
					"pages":     2,
				},
			})
		default:
			t.Fatalf("unexpected page query: %q", page)
		}
	})

	p := newTestProvider(t, mux)
	keys, err := p.ListUserAPIKeys(context.Background(), 7)
	if err != nil {
		t.Fatalf("ListUserAPIKeys() unexpected error: %v", err)
	}
	if len(keys) != 2 {
		t.Fatalf("len(keys) = %d, want 2", len(keys))
	}
	if keys[0].ID != 101 || keys[1].ID != 2 {
		t.Fatalf("keys = %+v, want ids [101 2]", keys)
	}
}

func TestListUserAPIKeysRejectsUnverifiedOwner(t *testing.T) {
	for _, tt := range []struct {
		name  string
		pages []string
	}{
		{
			name:  "foreign owner in legacy envelope",
			pages: []string{`{"success":true,"data":[{"id":9,"user_id":8,"key":"fixture-foreign-key"}]}`},
		},
		{
			name:  "missing owner in paginated envelope",
			pages: []string{`{"code":0,"data":{"items":[{"id":9,"key":"fixture-unverified-key"}],"page":1,"pages":1}}`},
		},
		{
			name:  "null owner in legacy envelope",
			pages: []string{`{"success":true,"data":[{"id":9,"user_id":null,"key":"fixture-unverified-key"}]}`},
		},
		{
			name: "foreign owner after a valid page",
			pages: []string{
				`{"code":0,"data":{"items":[{"id":8,"user_id":7,"key":"fixture-own-key"}],"page":1,"pages":2}}`,
				`{"code":0,"data":{"items":[{"id":9,"user_id":8,"key":"fixture-foreign-key"}],"page":2,"pages":2}}`,
			},
		},
	} {
		t.Run(tt.name, func(t *testing.T) {
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/users/7/api-keys", func(w http.ResponseWriter, r *http.Request) {
				page, err := strconv.Atoi(r.URL.Query().Get("page"))
				if r.Method != http.MethodGet || err != nil || page < 1 || page > len(tt.pages) {
					t.Error("unexpected Relay key list request")
					w.WriteHeader(http.StatusBadRequest)
					return
				}
				w.Header().Set("Content-Type", "application/json")
				_, _ = io.WriteString(w, tt.pages[page-1])
			})

			keys, err := newTestProvider(t, mux).ListUserAPIKeys(context.Background(), 7)
			if err == nil || err.Error() != "relay: list api keys: key owner does not match requested user" {
				t.Errorf("expected a sanitized owner validation error, got %v", err)
			}
			if keys != nil {
				t.Errorf("unexpected partial or unverified key result, length %d", len(keys))
			}
		})
	}
}

func TestListUserAPIKeysRejectsInvalidRequestedOwnerBeforeRelayRead(t *testing.T) {
	provider := newTestProvider(t, http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		t.Error("Relay contacted with an invalid requested owner")
		w.WriteHeader(http.StatusBadRequest)
	}))
	for _, userID := range []int64{0, -1} {
		keys, err := provider.ListUserAPIKeys(context.Background(), userID)
		if keys != nil || err == nil || err.Error() != "relay: list api keys: requested user ID must be positive" {
			t.Errorf("expected invalid owner rejection for user ID %d, got %d keys and error %v", userID, len(keys), err)
		}
	}
}

func TestFindUserByUsernameAcceptsCodeEnvelope(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code":    0,
			"message": "success",
			"data": []any{
				map[string]any{
					"id":       10,
					"email":    "alice@example.com",
					"username": "alice",
					"role":     "user",
				},
			},
		})
	})

	p := newTestProvider(t, mux)
	user, err := p.FindUserByUsername(context.Background(), "alice")
	if err != nil {
		t.Fatalf("FindUserByUsername() unexpected error: %v", err)
	}
	if user == nil || user.Username != "alice" {
		t.Fatalf("unexpected user: %+v", user)
	}
}

func TestFindUserByUsernameAcceptsPaginatedEnvelope(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code":    0,
			"message": "success",
			"data": map[string]any{
				"items": []any{
					map[string]any{
						"id":       12,
						"email":    "alice@example.com",
						"username": "alice",
						"role":     "user",
					},
				},
				"page":      1,
				"page_size": 1,
				"pages":     1,
				"total":     1,
			},
		})
	})

	p := newTestProvider(t, mux)
	user, err := p.FindUserByUsername(context.Background(), "alice")
	if err != nil {
		t.Fatalf("FindUserByUsername() unexpected error: %v", err)
	}
	if user == nil || user.Username != "alice" {
		t.Fatalf("unexpected user: %+v", user)
	}
}

func TestFindUserByEmailAcceptsPaginatedEnvelope(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"items": []any{
					map[string]any{
						"id":       13,
						"email":    "alice@example.com",
						"username": "alice",
						"role":     "user",
					},
				},
				"page":      1,
				"page_size": 1,
				"pages":     1,
				"total":     1,
			},
		})
	})

	p := newTestProvider(t, mux)
	user, err := p.FindUserByEmail(context.Background(), "alice@example.com")
	if err != nil {
		t.Fatalf("FindUserByEmail() unexpected error: %v", err)
	}
	if user == nil || user.Email != "alice@example.com" {
		t.Fatalf("unexpected user: %+v", user)
	}
}

func TestFindUserByUsernameRequiresExactMatchInPaginatedEnvelope(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code":    0,
			"message": "success",
			"data": map[string]any{
				"items": []any{
					map[string]any{
						"id":       15,
						"email":    "bob@example.com",
						"username": "",
						"role":     "user",
					},
					map[string]any{
						"id":       21,
						"email":    "carol@example.com",
						"username": "carol@example.com",
						"role":     "user",
					},
				},
				"page":      1,
				"page_size": 20,
				"pages":     1,
				"total":     2,
			},
		})
	})

	p := newTestProvider(t, mux)
	user, err := p.FindUserByUsername(context.Background(), "carol@example.com")
	if err != nil {
		t.Fatalf("FindUserByUsername() unexpected error: %v", err)
	}
	if user == nil || user.ID != 21 {
		t.Fatalf("unexpected user: %+v", user)
	}
}

func TestFindUserByUsernameReturnsNilWhenPaginatedEnvelopeHasNoExactMatch(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"items": []any{
					map[string]any{
						"id":       15,
						"email":    "bob@example.com",
						"username": "",
						"role":     "user",
					},
				},
				"page":      1,
				"page_size": 20,
				"pages":     1,
				"total":     1,
			},
		})
	})

	p := newTestProvider(t, mux)
	user, err := p.FindUserByUsername(context.Background(), "carol@example.com")
	if err != nil {
		t.Fatalf("FindUserByUsername() unexpected error: %v", err)
	}
	if user != nil {
		t.Fatalf("expected nil for no exact match, got %+v", user)
	}
}

func TestFindUserByEmailRequiresExactMatchInPaginatedEnvelope(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"items": []any{
					map[string]any{
						"id":       15,
						"email":    "bob@example.com",
						"username": "",
						"role":     "user",
					},
					map[string]any{
						"id":       21,
						"email":    "carol@example.com",
						"username": "",
						"role":     "user",
					},
				},
				"page":      1,
				"page_size": 20,
				"pages":     1,
				"total":     2,
			},
		})
	})

	p := newTestProvider(t, mux)
	user, err := p.FindUserByEmail(context.Background(), "carol@example.com")
	if err != nil {
		t.Fatalf("FindUserByEmail() unexpected error: %v", err)
	}
	if user == nil || user.ID != 21 {
		t.Fatalf("unexpected user: %+v", user)
	}
}

func TestFindUserByEmailFallsBackToFullAdminListWhenFilteredLookupMissesExactMatch(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		email := r.URL.Query().Get("search")
		page := r.URL.Query().Get("page")

		switch {
		case email == "carol@example.com":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"success": true,
				"data": map[string]any{
					"items": []any{
						map[string]any{
							"id":       15,
							"email":    "bob@example.com",
							"username": "bob",
							"role":     "user",
						},
					},
					"page":      1,
					"page_size": 1,
					"pages":     2,
					"total":     2,
				},
			})
		case page == "1":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"success": true,
				"data": map[string]any{
					"items": []any{
						map[string]any{
							"id":       15,
							"email":    "bob@example.com",
							"username": "bob",
							"role":     "user",
						},
					},
					"page":      1,
					"page_size": 200,
					"pages":     2,
					"total":     2,
				},
			})
		case page == "2":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"success": true,
				"data": map[string]any{
					"items": []any{
						map[string]any{
							"id":       21,
							"email":    "carol@example.com",
							"username": "carol",
							"role":     "admin",
						},
					},
					"page":      2,
					"page_size": 200,
					"pages":     2,
					"total":     2,
				},
			})
		default:
			t.Fatalf("unexpected query: %s", r.URL.RawQuery)
		}
	})

	p := newTestProvider(t, mux)
	user, err := p.FindUserByEmail(context.Background(), "carol@example.com")
	if err != nil {
		t.Fatalf("FindUserByEmail() unexpected error: %v", err)
	}
	if user == nil || user.ID != 21 || user.Role != "admin" {
		t.Fatalf("unexpected user: %+v", user)
	}
}

func TestFindUserByUsernameFallsBackToFullAdminListWhenFilteredLookupMissesExactMatch(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		username := r.URL.Query().Get("search")
		page := r.URL.Query().Get("page")

		switch {
		case username == "carol":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"success": true,
				"data": map[string]any{
					"items": []any{
						map[string]any{
							"id":       15,
							"email":    "bob@example.com",
							"username": "bob",
							"role":     "user",
						},
					},
					"page":      1,
					"page_size": 1,
					"pages":     2,
					"total":     2,
				},
			})
		case page == "1":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"success": true,
				"data": map[string]any{
					"items": []any{
						map[string]any{
							"id":       15,
							"email":    "bob@example.com",
							"username": "bob",
							"role":     "user",
						},
					},
					"page":      1,
					"page_size": 200,
					"pages":     2,
					"total":     2,
				},
			})
		case page == "2":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"success": true,
				"data": map[string]any{
					"items": []any{
						map[string]any{
							"id":       21,
							"email":    "carol@example.com",
							"username": "carol",
							"role":     "admin",
						},
					},
					"page":      2,
					"page_size": 200,
					"pages":     2,
					"total":     2,
				},
			})
		default:
			t.Fatalf("unexpected query: %s", r.URL.RawQuery)
		}
	})

	p := newTestProvider(t, mux)
	user, err := p.FindUserByUsername(context.Background(), "carol")
	if err != nil {
		t.Fatalf("FindUserByUsername() unexpected error: %v", err)
	}
	if user == nil || user.ID != 21 || user.Role != "admin" {
		t.Fatalf("unexpected user: %+v", user)
	}
}

func TestCreateUserAPIKeyRequiresUserCredentials(t *testing.T) {
	p := newTestProvider(t, http.NewServeMux())
	_, err := p.CreateUserAPIKey(context.Background(), 3, relay.APIKeyCreateRequest{Name: "my-key"})
	if err == nil {
		t.Fatal("CreateUserAPIKey() expected error without user credentials")
	}
	if got, want := err.Error(), "relay: create api key: user credentials are required"; got != want {
		t.Fatalf("CreateUserAPIKey() error = %q, want %q", got, want)
	}
}

func TestUpdateUserAPIKeyStatusWithJWT(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/auth/login", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"access_token": "session-token-123"},
		})
	})
	mux.HandleFunc("/api/v1/auth/me", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       1,
				"email":    "alice@example.com",
				"username": "",
				"role":     "admin",
			},
		})
	})
	mux.HandleFunc("/api/v1/keys/2", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPut {
			t.Errorf("expected PUT, got %s", r.Method)
		}
		if got := r.Header.Get("Authorization"); got != "Bearer session-token-123" {
			t.Fatalf("authorization = %q, want %q", got, "Bearer session-token-123")
		}
		var body struct {
			Status string `json:"status"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("decode body: %v", err)
		}
		if body.Status != "active" {
			t.Fatalf("status = %q, want %q", body.Status, "active")
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code":    0,
			"message": "success",
		})
	})

	p := newTestProvider(t, mux)
	ctx := relay.WithUserCredentials(context.Background(), "alice@example.com", "secret")
	if err := p.UpdateUserAPIKeyStatus(ctx, 2, "active"); err != nil {
		t.Fatalf("UpdateUserAPIKeyStatus() unexpected error: %v", err)
	}
}

func TestAdminRequestError(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/1", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
		json.NewEncoder(w).Encode(map[string]any{
			"success": false,
			"message": "internal error",
		})
	})

	p := newTestProvider(t, mux)
	_, err := p.GetUser(context.Background(), 1)
	if err == nil {
		t.Fatal("expected error for 500 response, got nil")
	}
}

// Ensure the provider uses the configured model, not the one from the request.
func TestChatCompletionUsesConfiguredModel(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/chat/completions", func(w http.ResponseWriter, r *http.Request) {
		var body map[string]any
		json.NewDecoder(r.Body).Decode(&body)
		if body["model"] != "test-model" {
			t.Errorf("expected model 'test-model', got %v", body["model"])
		}
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprint(w, `{"choices":[{"message":{"content":"ok"}}],"usage":{"total_tokens":1}}`)
	})

	p := newTestProvider(t, mux)
	_, err := p.ChatCompletion(context.Background(), relay.ChatCompletionRequest{
		Model:    "should-be-overridden",
		Messages: []relay.ChatMessage{{Role: "user", Content: "test"}},
	})
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
}

func TestListModelsForPlatformUsesGeminiNativeEndpoint(t *testing.T) {
	var gotAuth string
	var gotGoogleKey string

	mux := http.NewServeMux()
	mux.HandleFunc("/v1beta/models", func(w http.ResponseWriter, r *http.Request) {
		gotAuth = r.Header.Get("Authorization")
		gotGoogleKey = r.Header.Get("x-goog-api-key")
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"models": []any{
				map[string]any{
					"name":        "models/gemini-2.5-flash",
					"displayName": "Gemini 2.5 Flash",
				},
			},
		})
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()

	p := relay.NewSub2apiProvider(srv.Client(), srv.URL+"/v1", "sk-user-gemini", "", zap.NewNop())
	lister, ok := p.(relay.PlatformModelLister)
	if !ok {
		t.Fatal("provider does not implement PlatformModelLister")
	}

	models, err := lister.ListModelsForPlatform(context.Background(), "gemini")
	if err != nil {
		t.Fatalf("ListModelsForPlatform() unexpected error: %v", err)
	}
	if gotAuth != "Bearer sk-user-gemini" {
		t.Fatalf("Authorization = %q, want user key", gotAuth)
	}
	if gotGoogleKey != "sk-user-gemini" {
		t.Fatalf("x-goog-api-key = %q, want user key", gotGoogleKey)
	}
	if len(models) != 1 || models[0].ID != "gemini-2.5-flash" || models[0].DisplayName != "Gemini 2.5 Flash" {
		t.Fatalf("unexpected models: %+v", models)
	}
}

func TestListModelsForPlatformUsesV1ModelsForOpenAI(t *testing.T) {
	var gotAuth string

	mux := http.NewServeMux()
	mux.HandleFunc("/v1/models", func(w http.ResponseWriter, r *http.Request) {
		gotAuth = r.Header.Get("Authorization")
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"object": "list",
			"data": []any{
				map[string]any{
					"id":           "gpt-5.4",
					"display_name": "GPT-5.4",
				},
			},
		})
	})
	srv := httptest.NewServer(mux)
	defer srv.Close()

	p := relay.NewSub2apiProvider(srv.Client(), srv.URL, "sk-user-openai", "", zap.NewNop())
	lister, ok := p.(relay.PlatformModelLister)
	if !ok {
		t.Fatal("provider does not implement PlatformModelLister")
	}

	models, err := lister.ListModelsForPlatform(context.Background(), "openai")
	if err != nil {
		t.Fatalf("ListModelsForPlatform() unexpected error: %v", err)
	}
	if gotAuth != "Bearer sk-user-openai" {
		t.Fatalf("Authorization = %q, want user key", gotAuth)
	}
	if len(models) != 1 || models[0].ID != "gpt-5.4" || models[0].DisplayName != "GPT-5.4" {
		t.Fatalf("unexpected models: %+v", models)
	}
}

func TestCreateUserAPIKeyWithExpiryAndGroup(t *testing.T) {
	exp := time.Date(2026, 3, 31, 1, 2, 3, 0, time.UTC)

	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/auth/login", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"access_token": "user-jwt-token"},
		})
	})
	mux.HandleFunc("/api/v1/auth/me", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       3,
				"email":    "alice@example.com",
				"username": "alice@example.com",
				"role":     "user",
			},
		})
	})
	mux.HandleFunc("/api/v1/keys", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			t.Errorf("expected POST, got %s", r.Method)
		}
		if r.Header.Get("Authorization") != "Bearer user-jwt-token" {
			t.Fatalf("expected user jwt token, got %q", r.Header.Get("Authorization"))
		}

		var body struct {
			Name          string `json:"name"`
			ExpiresInDays int    `json:"expires_in_days"`
			GroupID       int64  `json:"group_id"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("failed to decode body: %v", err)
		}
		if body.Name != "my-key" || body.ExpiresInDays != 1 || body.GroupID != 6 {
			t.Errorf("unexpected body: %+v", body)
		}

		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"id":      99,
				"user_id": 3,
				"name":    "my-key",
				"status":  "active",
				"key":     "sk-abc123",
			},
		})
	})

	p := newTestProvider(t, mux)
	ctx := relay.WithUserCredentials(context.Background(), "alice@example.com", "test-password")
	key, err := p.CreateUserAPIKey(ctx, 3, relay.APIKeyCreateRequest{
		Name:      "my-key",
		ExpiresAt: &exp,
		GroupID:   "6",
	})
	if err != nil {
		t.Fatalf("CreateUserAPIKey() unexpected error: %v", err)
	}
	if key.ID != 99 || key.Secret != "sk-abc123" || key.Name != "my-key" {
		t.Fatalf("unexpected key: %+v", key)
	}
}

func TestCreateUserAPIKeyWithJWTUserFlow(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/auth/login", func(w http.ResponseWriter, r *http.Request) {
		var body map[string]any
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("decode login body: %v", err)
		}
		if body["email"] != "alice@example.com" || body["password"] != "test-password" {
			t.Fatalf("unexpected login body: %+v", body)
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"access_token": "user-jwt-token"},
		})
	})
	mux.HandleFunc("/api/v1/auth/me", func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer user-jwt-token" {
			t.Fatalf("expected user jwt token, got %q", r.Header.Get("Authorization"))
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       1,
				"email":    "alice@example.com",
				"username": "alice@example.com",
				"role":     "admin",
			},
		})
	})
	mux.HandleFunc("/api/v1/keys", func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer user-jwt-token" {
			t.Fatalf("expected user jwt token for api key create, got %q", r.Header.Get("Authorization"))
		}
		var body map[string]any
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("decode create body: %v", err)
		}
		if body["name"] != "jwt-key" || body["group_id"] != float64(6) {
			t.Fatalf("unexpected create body: %+v", body)
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":      99,
				"user_id": 1,
				"name":    "jwt-key",
				"status":  "active",
				"key":     "sk-user-jwt-key",
			},
		})
	})

	p := newTestProvider(t, mux)
	ctx := relay.WithUserCredentials(context.Background(), "alice@example.com", "test-password")
	key, err := p.CreateUserAPIKey(ctx, 1, relay.APIKeyCreateRequest{
		Name:    "jwt-key",
		GroupID: "6",
	})
	if err != nil {
		t.Fatalf("CreateUserAPIKey() unexpected error: %v", err)
	}
	if key.ID != 99 || key.UserID != 1 || key.Name != "jwt-key" || key.Secret != "sk-user-jwt-key" {
		t.Fatalf("unexpected key: %+v", key)
	}
}

func TestListUsageLogsByAPIKeyExact(t *testing.T) {
	from := time.Date(2026, 3, 1, 0, 0, 0, 0, time.UTC)
	to := time.Date(2026, 3, 2, 0, 0, 0, 0, time.UTC)

	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/usage", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		if got := r.URL.Query().Get("api_key_id"); got != "99" {
			t.Errorf("api_key_id=%q, want %q", got, "99")
		}
		if got := r.URL.Query().Get("start_date"); got != "2026-03-01" {
			t.Errorf("start_date=%q, want %q", got, "2026-03-01")
		}
		if got := r.URL.Query().Get("end_date"); got != "2026-03-02" {
			t.Errorf("end_date=%q, want %q", got, "2026-03-02")
		}

		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"total": 1,
				"items": []any{
					map[string]any{
						"id":                1,
						"request_id":        "req-1",
						"created_at":        "2026-03-01T00:00:01Z",
						"api_key_id":        99,
						"user_id":           3,
						"account_id":        152,
						"group_id":          7,
						"model":             "gpt-5.1",
						"input_tokens":      10,
						"output_tokens":     20,
						"cache_read_tokens": 3,
						"total_cost":        0.12,
						"actual_cost":       0.03,
					},
				},
			},
		})
	})

	p := newTestProvider(t, mux)
	logs, err := p.ListUsageLogsByAPIKeyExact(context.Background(), 99, from, to)
	if err != nil {
		t.Fatalf("ListUsageLogsByAPIKeyExact() unexpected error: %v", err)
	}
	if len(logs) != 1 {
		t.Fatalf("expected 1 log, got %d", len(logs))
	}
	if logs[0].RequestID != "req-1" {
		t.Fatalf("expected RequestID=req-1, got %q", logs[0].RequestID)
	}
	if logs[0].TotalCost != 0.12 || logs[0].ActualCost != 0.03 {
		t.Fatalf("total_cost = %v, actual_cost = %v; want 0.12 and 0.03", logs[0].TotalCost, logs[0].ActualCost)
	}

	if logs[0].APIKeyID != 99 || logs[0].UserID != 3 || logs[0].AccountID != "152" || logs[0].GroupID != "7" {
		t.Fatalf("unexpected ids: %+v", logs[0])
	}
	if logs[0].Model != "gpt-5.1" || logs[0].InputTokens != 10 || logs[0].OutputTokens != 20 || logs[0].CacheTokens != 3 {
		t.Fatalf("unexpected token/model fields: %+v", logs[0])
	}
	if logs[0].TotalTokens != 33 {
		t.Fatalf("expected TotalTokens=33, got %d", logs[0].TotalTokens)
	}
}

func TestListUsageLogsByAPIKeyExactPreservesZeroActualCost(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/usage", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = io.WriteString(w, `{"success":true,"data":{"total":3,"items":[
			{"request_id":"missing","total_cost":0.12},
			{"request_id":"null","total_cost":0.12,"actual_cost":null},
			{"request_id":"zero","total_cost":0.12,"actual_cost":0}
		]}}`)
	})
	from := time.Date(2026, 3, 1, 0, 0, 0, 0, time.UTC)
	logs, err := newTestProvider(t, mux).ListUsageLogsByAPIKeyExact(context.Background(), 99, from, from.AddDate(0, 0, 1))
	if err != nil {
		t.Fatalf("ListUsageLogsByAPIKeyExact() unexpected error: %v", err)
	}
	requestIDs := []string{"missing", "null", "zero"}
	if len(logs) != len(requestIDs) {
		t.Fatalf("expected %d logs, got %d", len(requestIDs), len(logs))
	}
	for i, entry := range logs {
		if entry.RequestID != requestIDs[i] || entry.TotalCost != 0.12 || entry.ActualCost != 0 {
			t.Errorf("expected request %q with total_cost=0.12 and actual_cost=0, got %q, %v, %v",
				requestIDs[i], entry.RequestID, entry.TotalCost, entry.ActualCost)
		}
	}
}

func TestResolveDefaultGroupIDUsesLargestActiveAccountCount(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Errorf("expected GET, got %s", r.Method)
		}
		if r.Header.Get("X-API-Key") != "test-admin-key" {
			t.Fatalf("expected X-API-Key header, got %q", r.Header.Get("X-API-Key"))
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"items": []any{
					map[string]any{"id": 5, "name": "Anthropic", "status": "active", "account_count": 1, "active_account_count": 1},
					map[string]any{"id": 6, "name": "OpenAI", "status": "active", "account_count": 14, "active_account_count": 13},
					map[string]any{"id": 9, "name": "Paused", "status": "inactive", "account_count": 99, "active_account_count": 0},
				},
				"page":      1,
				"page_size": 200,
				"pages":     1,
				"total":     3,
			},
		})
	})

	p := newTestProvider(t, mux)
	resolver, ok := p.(interface {
		ResolveDefaultGroupID(context.Context) (string, error)
	})
	if !ok {
		t.Fatal("provider does not implement ResolveDefaultGroupID")
	}
	groupID, err := resolver.ResolveDefaultGroupID(context.Background())
	if err != nil {
		t.Fatalf("ResolveDefaultGroupID() unexpected error: %v", err)
	}
	if groupID != "6" {
		t.Fatalf("groupID = %q, want %q", groupID, "6")
	}
}

func TestResolveDefaultGroupIDForPlatformFiltersByPlatform(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"items": []any{
					map[string]any{"id": 5, "platform": "anthropic", "status": "active", "account_count": 4, "active_account_count": 3},
					map[string]any{"id": 6, "platform": "openai", "status": "active", "account_count": 14, "active_account_count": 13},
					map[string]any{"id": 7, "platform": "anthropic", "status": "active", "account_count": 10, "active_account_count": 9},
				},
				"page":  1,
				"pages": 1,
			},
		})
	})

	p := newTestProvider(t, mux)
	resolver, ok := p.(interface {
		ResolveDefaultGroupIDForPlatform(context.Context, string) (string, error)
	})
	if !ok {
		t.Fatal("provider does not implement ResolveDefaultGroupIDForPlatform")
	}
	groupID, err := resolver.ResolveDefaultGroupIDForPlatform(context.Background(), "anthropic")
	if err != nil {
		t.Fatalf("ResolveDefaultGroupIDForPlatform() unexpected error: %v", err)
	}
	if groupID != "7" {
		t.Fatalf("groupID = %q, want %q", groupID, "7")
	}
}

func TestListPlatformGroupsReturnsActivePlatformSummaries(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"items": []any{
					map[string]any{"id": 5, "name": "Group Gamma", "platform": "anthropic", "status": "active", "account_count": 4, "active_account_count": 3},
					map[string]any{"id": 6, "name": "Group Alpha", "platform": "openai", "status": "active", "allow_messages_dispatch": true, "account_count": 14, "active_account_count": 13},
					map[string]any{"id": 7, "name": "Disabled", "platform": "gemini", "status": "disabled", "account_count": 1, "active_account_count": 1},
				},
				"page":  1,
				"pages": 1,
			},
		})
	})

	p := newTestProvider(t, mux)
	lister, ok := p.(interface {
		ListPlatformGroups(context.Context) ([]relay.Group, error)
	})
	if !ok {
		t.Fatal("provider does not implement ListPlatformGroups")
	}
	groups, err := lister.ListPlatformGroups(context.Background())
	if err != nil {
		t.Fatalf("ListPlatformGroups() unexpected error: %v", err)
	}
	if diff := cmp.Diff([]relay.Group{
		{ID: 5, Name: "Group Gamma", Platform: "anthropic", Status: "active", AccountCount: 4, ActiveAccountCount: 3},
		{ID: 6, Name: "Group Alpha", Platform: "openai", Status: "active", AllowMessagesDispatch: true, AccountCount: 14, ActiveAccountCount: 13},
	}, groups); diff != "" {
		t.Fatalf("groups mismatch (-want +got):\n%s", diff)
	}
}

func TestSub2APIGetGroupReturnsInactiveGroup(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups/42", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet {
			t.Fatalf("method = %q, want GET", r.Method)
		}
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"id": 42, "name": "Department Alpha-openai-01", "platform": "openai", "status": "inactive"},
		})
	})

	p := newTestProvider(t, mux).(relay.GroupReader)
	got, err := p.GetGroup(context.Background(), 42)
	if err != nil {
		t.Fatalf("GetGroup() error = %v", err)
	}
	if got.ID != 42 || got.Name != "Department Alpha-openai-01" || got.Platform != "openai" {
		t.Fatalf("GetGroup() = %+v", got)
	}
}

func TestGetUserUsageDashboard(t *testing.T) {
	var loginCount int
	var meCount int
	var seenPathsMu sync.Mutex
	var seenPaths []string
	recordPath := func(r *http.Request) {
		seenPathsMu.Lock()
		seenPaths = append(seenPaths, r.URL.RequestURI())
		seenPathsMu.Unlock()
	}

	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/auth/login", func(w http.ResponseWriter, r *http.Request) {
		loginCount++
		if r.Method != http.MethodPost {
			t.Errorf("login method = %s, want POST", r.Method)
		}
		var body struct {
			Email    string `json:"email"`
			Password string `json:"password"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("decode login body: %v", err)
		}
		if body.Email != "alice@example.com" || body.Password != "test-password" {
			t.Fatalf("login body = %+v, want alice credentials", body)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"access_token": "test-jwt-token"},
		})
	})
	mux.HandleFunc("/api/v1/auth/me", func(w http.ResponseWriter, r *http.Request) {
		meCount++
		if r.Header.Get("Authorization") != "Bearer test-jwt-token" {
			t.Fatalf("/me Authorization = %q, want user JWT", r.Header.Get("Authorization"))
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"id": 1, "username": "alice", "email": "alice@example.com"},
		})
	})
	mux.HandleFunc("/api/v1/usage/dashboard/stats", func(w http.ResponseWriter, r *http.Request) {
		recordPath(r)
		if r.Header.Get("Authorization") != "Bearer test-jwt-token" {
			t.Fatalf("stats Authorization = %q, want user JWT", r.Header.Get("Authorization"))
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"total_api_keys":              99,
				"active_api_keys":             88,
				"total_requests":              150,
				"total_input_tokens":          50000,
				"total_output_tokens":         30000,
				"total_cache_creation_tokens": 4000,
				"total_cache_read_tokens":     10000,
				"total_tokens":                94000,
				"total_cost":                  2.50,
				"total_actual_cost":           2.00,
				"today_requests":              20,
				"today_input_tokens":          8000,
				"today_output_tokens":         5000,
				"today_cache_creation_tokens": 600,
				"today_cache_read_tokens":     700,
				"today_tokens":                14300,
				"today_cost":                  0.35,
				"today_actual_cost":           0.28,
				"average_duration_ms":         1250.5,
				"rpm":                         3,
				"tpm":                         4200,
				"by_platform":                 []map[string]any{{"platform": "openai", "total_actual_cost": 2.00}},
			},
		})
	})
	mux.HandleFunc("/api/v1/usage/dashboard/trend", func(w http.ResponseWriter, r *http.Request) {
		recordPath(r)
		if r.Header.Get("Authorization") != "Bearer test-jwt-token" {
			t.Fatalf("trend Authorization = %q, want user JWT", r.Header.Get("Authorization"))
		}
		q := r.URL.Query()
		if q.Get("start_date") != "2026-06-01" || q.Get("end_date") != "2026-06-06" || q.Get("granularity") != "day" || q.Get("timezone") != "Asia/Shanghai" {
			t.Fatalf("trend query = %s", r.URL.RawQuery)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"start_date":  "2026-06-01",
				"end_date":    "2026-06-06",
				"granularity": "day",
				"trend": []map[string]any{
					{
						"date":                  "2026-06-06",
						"requests":              20,
						"input_tokens":          8000,
						"output_tokens":         5000,
						"cache_creation_tokens": 600,
						"cache_read_tokens":     700,
						"total_tokens":          14300,
						"cost":                  0.35,
						"actual_cost":           0.28,
					},
				},
			},
		})
	})
	mux.HandleFunc("/api/v1/usage/dashboard/models", func(w http.ResponseWriter, r *http.Request) {
		recordPath(r)
		if r.Header.Get("Authorization") != "Bearer test-jwt-token" {
			t.Fatalf("models Authorization = %q, want user JWT", r.Header.Get("Authorization"))
		}
		q := r.URL.Query()
		if q.Get("start_date") != "2026-06-01" || q.Get("end_date") != "2026-06-06" || q.Get("timezone") != "Asia/Shanghai" {
			t.Fatalf("models query = %s", r.URL.RawQuery)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"start_date": "2026-06-01",
				"end_date":   "2026-06-06",
				"models": []map[string]any{
					{
						"model":                 "example-model",
						"requests":              12,
						"input_tokens":          10000,
						"output_tokens":         5000,
						"cache_creation_tokens": 200,
						"cache_read_tokens":     300,
						"total_tokens":          15500,
						"cost":                  0.75,
						"actual_cost":           0.60,
					},
				},
			},
		})
	})

	p := newTestProvider(t, mux)
	got, err := p.GetUserUsageDashboard(context.Background(), "alice@example.com", "test-password", relay.UserUsageDashboardParams{
		StartDate:   "2026-06-01",
		EndDate:     "2026-06-06",
		Granularity: "day",
		Timezone:    "Asia/Shanghai",
	})
	if err != nil {
		t.Fatalf("GetUserUsageDashboard() unexpected error: %v", err)
	}
	if loginCount != 1 || meCount != 1 {
		t.Fatalf("loginCount=%d meCount=%d, want one login and one /me", loginCount, meCount)
	}
	wantPaths := []string{
		"/api/v1/usage/dashboard/stats",
		"/api/v1/usage/dashboard/trend?end_date=2026-06-06&granularity=day&start_date=2026-06-01&timezone=Asia%2FShanghai",
		"/api/v1/usage/dashboard/models?end_date=2026-06-06&start_date=2026-06-01&timezone=Asia%2FShanghai",
	}
	seenPathsMu.Lock()
	sort.Strings(seenPaths)
	seenPathsMu.Unlock()
	sort.Strings(wantPaths)
	if diff := cmp.Diff(wantPaths, seenPaths); diff != "" {
		t.Fatalf("paths mismatch (-want +got):\n%s", diff)
	}
	if !got.Configured {
		t.Fatal("Configured = false, want true")
	}
	if got.Stats.TotalRequests != 150 || got.Stats.TotalCacheCreationTokens != 4000 || got.Stats.Rpm != 3 || got.Stats.Tpm != 4200 {
		t.Fatalf("unexpected stats: %+v", got.Stats)
	}
	if got.Stats.AverageDurationMs != 1250.5 {
		t.Fatalf("AverageDurationMs = %v, want 1250.5", got.Stats.AverageDurationMs)
	}
	if len(got.Trend) != 1 || got.Trend[0].CacheReadTokens != 700 {
		t.Fatalf("unexpected trend: %+v", got.Trend)
	}
	if len(got.Models) != 1 || got.Models[0].ActualCost != 0.60 {
		t.Fatalf("unexpected models: %+v", got.Models)
	}
	if got.Range.StartDate != "2026-06-01" || got.Range.EndDate != "2026-06-06" || got.Range.Granularity != "day" || got.Range.Timezone != "Asia/Shanghai" {
		t.Fatalf("unexpected range: %+v", got.Range)
	}
}

func TestGetUserUsageDashboardKeepsUsableSectionsWhenStatsFails(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/auth/login", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"access_token": "test-jwt-token"},
		})
	})
	mux.HandleFunc("/api/v1/auth/me", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{"id": 1, "username": "alice", "email": "alice@example.com"},
		})
	})
	mux.HandleFunc("/api/v1/usage/dashboard/stats", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusBadGateway)
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 502, "message": "upstream failed"})
	})
	mux.HandleFunc("/api/v1/usage/dashboard/trend", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"trend": []any{}}})
	})
	mux.HandleFunc("/api/v1/usage/dashboard/models", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"models": []any{}}})
	})

	p := newTestProvider(t, mux)
	usage, err := p.GetUserUsageDashboard(context.Background(), "alice@example.com", "test-password", relay.UserUsageDashboardParams{})
	if err != nil {
		t.Fatalf("GetUserUsageDashboard() error = %v, want a usable partial snapshot", err)
	}
	if usage == nil || usage.Stats != nil {
		t.Fatalf("usage = %+v, want trend/models without stats", usage)
	}
}

func TestSub2APIRenameGroupUpdatesOnlyName(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups/42", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPut {
			t.Fatalf("method = %q, want PUT", r.Method)
		}
		if r.Header.Get("X-API-Key") != "test-admin-key" {
			t.Fatalf("X-API-Key = %q, want configured API key", r.Header.Get("X-API-Key"))
		}
		var body map[string]any
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("decode request: %v", err)
		}
		if diff := cmp.Diff(map[string]any{"name": "Department Alpha-openai-01"}, body); diff != "" {
			t.Fatalf("request mismatch (-want +got):\n%s", diff)
		}
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       42,
				"name":     "Department Alpha-openai-01",
				"platform": "openai",
			},
		})
	})

	p := newTestProvider(t, mux).(relay.GroupRenamer)
	got, err := p.RenameGroup(context.Background(), 42, "Department Alpha-openai-01")
	if err != nil {
		t.Fatalf("RenameGroup() error = %v", err)
	}
	if got.ID != 42 || got.Name != "Department Alpha-openai-01" || got.Platform != "openai" {
		t.Fatalf("RenameGroup() = %+v", got)
	}
}

func TestSub2APIListGroupRateMultipliersDecodesRateAndRPM(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups/42/rate-multipliers", func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": []map[string]any{{"user_id": 1001, "rate_multiplier": 2.0, "rpm_override": 120}},
		})
	})
	p := newTestProvider(t, mux)
	manager := p.(relay.GroupRateMultiplierManager)
	got, err := manager.ListGroupRateMultipliers(context.Background(), 42)
	if err != nil {
		t.Fatalf("ListGroupRateMultipliers() error = %v", err)
	}
	if got[0].RateMultiplier == nil || *got[0].RateMultiplier != 2.0 {
		t.Fatalf("rate multiplier = %#v, want 2.0", got[0].RateMultiplier)
	}
	if got[0].RPMOverride == nil || *got[0].RPMOverride != 120 {
		t.Fatalf("rpm override = %#v, want 120", got[0].RPMOverride)
	}
}

func TestSub2APIGroupRateMultipliersForGroupsDeduplicatesRequests(t *testing.T) {
	var mu sync.Mutex
	requestCountByGroup := make(map[int64]int)
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups/", func(w http.ResponseWriter, r *http.Request) {
		groupID := rateMultiplierGroupIDFromPath(t, r.URL.Path)
		mu.Lock()
		requestCountByGroup[groupID]++
		mu.Unlock()
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": []map[string]any{{"user_id": groupID * 100, "rate_multiplier": float64(groupID)}},
		})
	})

	p := newTestProvider(t, mux)
	reader := p.(relay.GroupRateMultiplierBatchReader)
	results := reader.GroupRateMultipliersForGroups(context.Background(), []int64{42, 7, 42, 9, 7})
	byGroup := rateMultiplierResultsByGroup(t, results)

	if diff := cmp.Diff([]int64{7, 9, 42}, sortedRateMultiplierResultGroupIDs(byGroup)); diff != "" {
		t.Fatalf("result group IDs mismatch (-want +got):\n%s", diff)
	}
	for _, groupID := range []int64{7, 9, 42} {
		result := byGroup[groupID]
		if result.Err != nil {
			t.Fatalf("group %d result error = %v", groupID, result.Err)
		}
		if len(result.Entries) != 1 || result.Entries[0].UserID != groupID*100 {
			t.Fatalf("group %d entries = %#v", groupID, result.Entries)
		}
	}
	mu.Lock()
	defer mu.Unlock()
	if diff := cmp.Diff(map[int64]int{7: 1, 9: 1, 42: 1}, requestCountByGroup); diff != "" {
		t.Fatalf("request counts mismatch (-want +got):\n%s", diff)
	}
}

func TestSub2APIGroupRateMultipliersForGroupsLimitsConcurrencyToFour(t *testing.T) {
	var mu sync.Mutex
	active := 0
	maxActive := 0
	requestCount := 0
	started := make(chan struct{}, 8)
	release := make(chan struct{})

	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups/", func(w http.ResponseWriter, r *http.Request) {
		groupID := rateMultiplierGroupIDFromPath(t, r.URL.Path)
		mu.Lock()
		active++
		requestCount++
		if active > maxActive {
			maxActive = active
		}
		mu.Unlock()
		defer func() {
			mu.Lock()
			active--
			mu.Unlock()
		}()

		started <- struct{}{}
		select {
		case <-release:
		case <-r.Context().Done():
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": []map[string]any{{"user_id": groupID * 100}},
		})
	})

	p := newTestProvider(t, mux)
	reader := p.(relay.GroupRateMultiplierBatchReader)
	done := make(chan []relay.GroupRateMultiplierReadResult, 1)
	go func() {
		done <- reader.GroupRateMultipliersForGroups(context.Background(), []int64{1, 2, 3, 4, 5, 6, 7, 8})
	}()

	for i := 0; i < 4; i++ {
		select {
		case <-started:
		case <-time.After(time.Second):
			close(release)
			t.Fatalf("only %d requests started before timeout, want four", i)
		}
	}
	time.Sleep(100 * time.Millisecond)
	mu.Lock()
	startedBeforeRelease := requestCount
	maxBeforeRelease := maxActive
	mu.Unlock()
	close(release)

	var results []relay.GroupRateMultiplierReadResult
	select {
	case results = <-done:
	case <-time.After(time.Second):
		t.Fatal("batch read did not finish after releasing requests")
	}
	if len(results) != 8 {
		t.Fatalf("result count = %d, want 8", len(results))
	}
	mu.Lock()
	defer mu.Unlock()
	if startedBeforeRelease != 4 {
		t.Fatalf("requests started before release = %d, want 4", startedBeforeRelease)
	}
	if maxBeforeRelease != 4 || maxActive != 4 {
		t.Fatalf("max active requests = %d before release and %d overall, want 4", maxBeforeRelease, maxActive)
	}
	if requestCount != 8 {
		t.Fatalf("request count = %d, want 8", requestCount)
	}
}

func TestSub2APIGroupRateMultipliersForGroupsFinishesNearSlowestBranch(t *testing.T) {
	delays := map[int64]time.Duration{
		1: 80 * time.Millisecond,
		2: 120 * time.Millisecond,
		3: 160 * time.Millisecond,
		4: 200 * time.Millisecond,
	}
	var mu sync.Mutex
	arrived := 0
	allArrived := make(chan struct{})
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups/", func(w http.ResponseWriter, r *http.Request) {
		groupID := rateMultiplierGroupIDFromPath(t, r.URL.Path)
		mu.Lock()
		arrived++
		if arrived == len(delays) {
			close(allArrived)
		}
		mu.Unlock()
		select {
		case <-allArrived:
		case <-r.Context().Done():
			return
		}
		select {
		case <-time.After(delays[groupID]):
		case <-r.Context().Done():
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": []any{}})
	})

	p := newTestProvider(t, mux)
	reader := p.(relay.GroupRateMultiplierBatchReader)
	startedAt := time.Now()
	results := reader.GroupRateMultipliersForGroups(context.Background(), []int64{1, 2, 3, 4})
	elapsed := time.Since(startedAt)

	if len(results) != 4 {
		t.Fatalf("result count = %d, want 4", len(results))
	}
	if elapsed < 180*time.Millisecond || elapsed > 500*time.Millisecond {
		t.Fatalf("elapsed = %v, want near the 200ms slowest branch", elapsed)
	}
}

func TestSub2APIGroupRateMultipliersForGroupsRecordsPartialFailure(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups/", func(w http.ResponseWriter, r *http.Request) {
		groupID := rateMultiplierGroupIDFromPath(t, r.URL.Path)
		if groupID == 11 {
			w.WriteHeader(http.StatusServiceUnavailable)
			_ = json.NewEncoder(w).Encode(map[string]any{"message": "group metadata unavailable"})
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": []map[string]any{{"user_id": groupID * 100}},
		})
	})

	p := newTestProvider(t, mux)
	reader := p.(relay.GroupRateMultiplierBatchReader)
	byGroup := rateMultiplierResultsByGroup(t, reader.GroupRateMultipliersForGroups(context.Background(), []int64{10, 11, 12}))

	if byGroup[10].Err != nil || len(byGroup[10].Entries) != 1 {
		t.Fatalf("group 10 result = %#v, want success", byGroup[10])
	}
	if byGroup[12].Err != nil || len(byGroup[12].Entries) != 1 {
		t.Fatalf("group 12 result = %#v, want success", byGroup[12])
	}
	if byGroup[11].Err == nil || !strings.Contains(byGroup[11].Err.Error(), "unexpected status 503") {
		t.Fatalf("group 11 error = %v, want status 503 failure", byGroup[11].Err)
	}
}

func TestSub2APIGroupRateMultipliersForGroupsCancelsRequestAtDeadline(t *testing.T) {
	requestCanceled := make(chan struct{}, 1)
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups/42/rate-multipliers", func(w http.ResponseWriter, r *http.Request) {
		<-r.Context().Done()
		requestCanceled <- struct{}{}
	})

	p := newTestProvider(t, mux)
	reader := p.(relay.GroupRateMultiplierBatchReader)
	startedAt := time.Now()
	results := reader.GroupRateMultipliersForGroups(context.Background(), []int64{42})
	elapsed := time.Since(startedAt)

	if len(results) != 1 || results[0].GroupID != 42 {
		t.Fatalf("results = %#v, want one result for group 42", results)
	}
	if !errors.Is(results[0].Err, context.DeadlineExceeded) {
		t.Fatalf("result error = %v, want context deadline exceeded", results[0].Err)
	}
	if elapsed < 1800*time.Millisecond || elapsed > 3500*time.Millisecond {
		t.Fatalf("elapsed = %v, want the two-second per-request deadline", elapsed)
	}
	select {
	case <-requestCanceled:
	case <-time.After(time.Second):
		t.Fatal("server request context was not canceled")
	}
}

func TestSub2APIGroupRateMultipliersForGroupsShorterCallerDeadlineWins(t *testing.T) {
	started := make(chan int64, 6)
	canceled := make(chan int64, 6)
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups/", func(w http.ResponseWriter, r *http.Request) {
		groupID := rateMultiplierGroupIDFromPath(t, r.URL.Path)
		started <- groupID
		<-r.Context().Done()
		canceled <- groupID
	})

	p := newTestProvider(t, mux)
	reader := p.(relay.GroupRateMultiplierBatchReader)
	ctx, cancel := context.WithTimeout(context.Background(), 750*time.Millisecond)
	defer cancel()
	startedAt := time.Now()
	results := reader.GroupRateMultipliersForGroups(ctx, []int64{1, 2, 3, 4, 5, 6})
	elapsed := time.Since(startedAt)

	if elapsed < 500*time.Millisecond || elapsed > 1500*time.Millisecond {
		t.Fatalf("elapsed = %v, want the 750ms caller deadline to win", elapsed)
	}
	byGroup := rateMultiplierResultsByGroup(t, results)
	if len(byGroup) != 6 {
		t.Fatalf("result count = %d, want 6", len(byGroup))
	}
	for groupID := int64(1); groupID <= 6; groupID++ {
		result := byGroup[groupID]
		if !errors.Is(result.Err, context.DeadlineExceeded) {
			t.Fatalf("group %d error = %v, want caller deadline exceeded", groupID, result.Err)
		}
		if len(result.Entries) != 0 {
			t.Fatalf("group %d entries = %#v, want none after deadline", groupID, result.Entries)
		}
	}

	startedGroupIDs := drainInt64Channel(started)
	sort.Slice(startedGroupIDs, func(i, j int) bool { return startedGroupIDs[i] < startedGroupIDs[j] })
	if diff := cmp.Diff([]int64{1, 2, 3, 4}, startedGroupIDs); diff != "" {
		t.Fatalf("started HTTP groups mismatch (-want +got):\n%s", diff)
	}
	canceledGroupIDs := receiveInt64Values(t, canceled, 4)
	sort.Slice(canceledGroupIDs, func(i, j int) bool { return canceledGroupIDs[i] < canceledGroupIDs[j] })
	if diff := cmp.Diff([]int64{1, 2, 3, 4}, canceledGroupIDs); diff != "" {
		t.Fatalf("canceled HTTP groups mismatch (-want +got):\n%s", diff)
	}
}

func TestSub2APIGroupRateMultipliersForGroupsHonorsOverallBatchBudget(t *testing.T) {
	var mu sync.Mutex
	requested := make(map[int64]struct{})
	lifecycles := make(chan rateMultiplierRequestLifecycle, 16)
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups/", func(w http.ResponseWriter, r *http.Request) {
		groupID := rateMultiplierGroupIDFromPath(t, r.URL.Path)
		requestStartedAt := time.Now()
		mu.Lock()
		requested[groupID] = struct{}{}
		mu.Unlock()
		<-r.Context().Done()
		lifecycles <- rateMultiplierRequestLifecycle{GroupID: groupID, Duration: time.Since(requestStartedAt)}
	})

	groupIDs := make([]int64, 16)
	for i := range groupIDs {
		groupIDs[i] = int64(i + 1)
	}
	p := newTestProvider(t, mux)
	reader := p.(relay.GroupRateMultiplierBatchReader)
	startedAt := time.Now()
	results := reader.GroupRateMultipliersForGroups(context.Background(), groupIDs)
	elapsed := time.Since(startedAt)

	if elapsed < 4500*time.Millisecond || elapsed > 6500*time.Millisecond {
		t.Fatalf("elapsed = %v, want the five-second overall batch budget", elapsed)
	}
	byGroup := rateMultiplierResultsByGroup(t, results)
	if len(byGroup) != len(groupIDs) {
		t.Fatalf("result count = %d, want %d", len(byGroup), len(groupIDs))
	}
	for _, groupID := range groupIDs {
		result := byGroup[groupID]
		if !errors.Is(result.Err, context.DeadlineExceeded) {
			t.Fatalf("group %d error = %v, want deadline exceeded", groupID, result.Err)
		}
		if len(result.Entries) != 0 {
			t.Fatalf("group %d entries = %#v, want none after deadline", groupID, result.Entries)
		}
	}

	mu.Lock()
	requestedGroupIDs := make([]int64, 0, len(requested))
	for groupID := range requested {
		requestedGroupIDs = append(requestedGroupIDs, groupID)
	}
	mu.Unlock()
	sort.Slice(requestedGroupIDs, func(i, j int) bool { return requestedGroupIDs[i] < requestedGroupIDs[j] })
	if diff := cmp.Diff([]int64{1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12}, requestedGroupIDs); diff != "" {
		t.Fatalf("requested HTTP groups mismatch (-want +got):\n%s", diff)
	}

	for _, lifecycle := range receiveRequestLifecycles(t, lifecycles, 12) {
		switch {
		case lifecycle.GroupID <= 8:
			if lifecycle.Duration < 1700*time.Millisecond || lifecycle.Duration > 3*time.Second {
				t.Fatalf("group %d request duration = %v, want the two-second request deadline", lifecycle.GroupID, lifecycle.Duration)
			}
		case lifecycle.GroupID <= 12:
			if lifecycle.Duration < 500*time.Millisecond || lifecycle.Duration > 1800*time.Millisecond {
				t.Fatalf("group %d request duration = %v, want cancellation by the batch deadline", lifecycle.GroupID, lifecycle.Duration)
			}
		default:
			t.Fatalf("unexpected HTTP request for group %d", lifecycle.GroupID)
		}
	}
}

func drainInt64Channel(values <-chan int64) []int64 {
	drained := make([]int64, 0, len(values))
	for len(values) > 0 {
		drained = append(drained, <-values)
	}
	return drained
}

func receiveInt64Values(t *testing.T, values <-chan int64, count int) []int64 {
	t.Helper()
	received := make([]int64, 0, count)
	for len(received) < count {
		select {
		case value := <-values:
			received = append(received, value)
		case <-time.After(time.Second):
			t.Fatalf("received %d values, want %d", len(received), count)
		}
	}
	return received
}

type rateMultiplierRequestLifecycle struct {
	GroupID  int64
	Duration time.Duration
}

func receiveRequestLifecycles(t *testing.T, values <-chan rateMultiplierRequestLifecycle, count int) []rateMultiplierRequestLifecycle {
	t.Helper()
	received := make([]rateMultiplierRequestLifecycle, 0, count)
	for len(received) < count {
		select {
		case value := <-values:
			received = append(received, value)
		case <-time.After(time.Second):
			t.Fatalf("received %d request lifecycles, want %d", len(received), count)
		}
	}
	return received
}

func rateMultiplierGroupIDFromPath(t *testing.T, path string) int64 {
	t.Helper()
	const prefix = "/api/v1/admin/groups/"
	const suffix = "/rate-multipliers"
	groupID, err := strconv.ParseInt(strings.TrimSuffix(strings.TrimPrefix(path, prefix), suffix), 10, 64)
	if err != nil {
		t.Errorf("parse group ID from path %q: %v", path, err)
		return 0
	}
	return groupID
}

func rateMultiplierResultsByGroup(t *testing.T, results []relay.GroupRateMultiplierReadResult) map[int64]relay.GroupRateMultiplierReadResult {
	t.Helper()
	byGroup := make(map[int64]relay.GroupRateMultiplierReadResult, len(results))
	for _, result := range results {
		if _, exists := byGroup[result.GroupID]; exists {
			t.Fatalf("duplicate result for group %d", result.GroupID)
		}
		byGroup[result.GroupID] = result
	}
	return byGroup
}

func sortedRateMultiplierResultGroupIDs(results map[int64]relay.GroupRateMultiplierReadResult) []int64 {
	groupIDs := make([]int64, 0, len(results))
	for groupID := range results {
		groupIDs = append(groupIDs, groupID)
	}
	sort.Slice(groupIDs, func(i, j int) bool { return groupIDs[i] < groupIDs[j] })
	return groupIDs
}

func TestSub2APIReplaceGroupRateMultipliersPreservesRPMPayloadShape(t *testing.T) {
	var body struct {
		Entries []relay.GroupRateMultiplierInput `json:"entries"`
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/groups/42/rate-multipliers", func(w http.ResponseWriter, r *http.Request) {
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("decode request body: %v", err)
		}
		if len(body.Entries) == 0 {
			w.WriteHeader(http.StatusBadRequest)
			_ = json.NewEncoder(w).Encode(map[string]any{"message": "entries are required"})
			return
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"success": true})
	})
	p := newTestProvider(t, mux)
	manager := p.(relay.GroupRateMultiplierManager)
	rpm := 120
	multiplier := 2.0
	if err := manager.ReplaceGroupRateMultipliers(context.Background(), 42, []relay.GroupRateMultiplierInput{{
		UserID:         1001,
		RateMultiplier: &multiplier,
		RPMOverride:    &rpm,
	}}); err != nil {
		t.Fatalf("ReplaceGroupRateMultipliers() error = %v", err)
	}
	if body.Entries[0].RPMOverride == nil || *body.Entries[0].RPMOverride != 120 {
		t.Fatalf("request body = %#v, want rpm_override preserved", body)
	}
}

func TestSub2APIGetUsageDashboardForUserUsesAdminFilteredEndpoints(t *testing.T) {
	seen := map[string]map[string]string{}
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/usage/stats", func(w http.ResponseWriter, r *http.Request) {
		seen["stats"] = map[string]string{
			"user_id":     r.URL.Query().Get("user_id"),
			"start_date":  r.URL.Query().Get("start_date"),
			"end_date":    r.URL.Query().Get("end_date"),
			"granularity": r.URL.Query().Get("granularity"),
			"timezone":    r.URL.Query().Get("timezone"),
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "data": map[string]any{"total_tokens": 12}})
	})
	mux.HandleFunc("/api/v1/admin/dashboard/trend", func(w http.ResponseWriter, r *http.Request) {
		seen["trend"] = map[string]string{
			"user_id":     r.URL.Query().Get("user_id"),
			"start_date":  r.URL.Query().Get("start_date"),
			"end_date":    r.URL.Query().Get("end_date"),
			"granularity": r.URL.Query().Get("granularity"),
			"timezone":    r.URL.Query().Get("timezone"),
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "data": []any{}})
	})
	mux.HandleFunc("/api/v1/admin/dashboard/models", func(w http.ResponseWriter, r *http.Request) {
		seen["models"] = map[string]string{
			"user_id":     r.URL.Query().Get("user_id"),
			"start_date":  r.URL.Query().Get("start_date"),
			"end_date":    r.URL.Query().Get("end_date"),
			"granularity": r.URL.Query().Get("granularity"),
			"timezone":    r.URL.Query().Get("timezone"),
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "data": []any{}})
	})
	p := newTestProvider(t, mux)
	dashboard := p.(relay.SubjectUsageDashboardProvider)
	if _, err := dashboard.GetUsageDashboardForUser(context.Background(), 1001, relay.UserUsageDashboardParams{
		StartDate:   "2026-06-01",
		EndDate:     "2026-06-26",
		Granularity: "day",
		Timezone:    "Asia/Shanghai",
	}); err != nil {
		t.Fatalf("GetUsageDashboardForUser() error = %v", err)
	}
	if diff := cmp.Diff(map[string]map[string]string{
		"stats": {
			"user_id":     "1001",
			"start_date":  "",
			"end_date":    "",
			"granularity": "",
			"timezone":    "",
		},
		"trend": {
			"user_id":     "1001",
			"start_date":  "2026-06-01",
			"end_date":    "2026-06-26",
			"granularity": "day",
			"timezone":    "Asia/Shanghai",
		},
		"models": {
			"user_id":     "1001",
			"start_date":  "2026-06-01",
			"end_date":    "2026-06-26",
			"granularity": "",
			"timezone":    "Asia/Shanghai",
		},
	}, seen); diff != "" {
		t.Fatalf("admin filtered endpoints mismatch (-want +got):\n%s", diff)
	}
}

func TestUserStatsIgnoresContradictoryUserID(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/users-usage", func(w http.ResponseWriter, r *http.Request) {
		writeOriginEnvelope(w, map[string]any{"stats": map[string]any{
			"101": map[string]any{"user_id": 102, "range_actual_cost": 9},
			"103": map[string]any{"range_actual_cost": 0},
		}})
	})
	reader := newTestProvider(t, mux).(relay.TeamUsageSummaryProvider)
	got, err := reader.GetBatchUserUsageStats(context.Background(), []int64{101, 102, 103}, relay.TeamUsageSummaryParams{})
	if err != nil || len(got) != 1 || got[103].UserID != 103 {
		t.Fatalf("conflicting user facts: %v %v", got, err)
	}
}

func TestSub2APIGetBatchUserUsageStatsPostsUserIDs(t *testing.T) {
	var body map[string]any
	var trendRequests atomic.Int32
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/users-usage", func(w http.ResponseWriter, r *http.Request) {
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("decode request body: %v", err)
		}
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"stats": map[string]any{
					"1001": map[string]any{
						"user_id":            1001,
						"today_actual_cost":  1.0,
						"total_actual_cost":  10.0,
						"total_tokens":       1234,
						"range_actual_cost":  7.5,
						"range_total_tokens": 987,
					},
				},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/dashboard/trend", func(w http.ResponseWriter, r *http.Request) {
		trendRequests.Add(1)
		_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "data": []any{}})
	})
	p := newTestProvider(t, mux)
	summary := p.(relay.TeamUsageSummaryProvider)
	got, err := summary.GetBatchUserUsageStats(context.Background(), []int64{1001}, relay.TeamUsageSummaryParams{
		StartDate: "2026-07-01", EndDate: "2026-07-07",
		Granularity: "day", Timezone: "Asia/Shanghai",
	})
	if err != nil {
		t.Fatalf("GetBatchUserUsageStats() error = %v", err)
	}
	if diff := cmp.Diff([]any{float64(1001)}, body["user_ids"]); diff != "" {
		t.Fatalf("user_ids mismatch (-want +got):\n%s", diff)
	}
	if diff := cmp.Diff(map[string]any{
		"start_date":  "2026-07-01",
		"end_date":    "2026-07-07",
		"granularity": "day",
		"timezone":    "Asia/Shanghai",
	}, map[string]any{
		"start_date":  body["start_date"],
		"end_date":    body["end_date"],
		"granularity": body["granularity"],
		"timezone":    body["timezone"],
	}); diff != "" {
		t.Fatalf("normalized range mismatch (-want +got):\n%s", diff)
	}
	if got[1001].TotalActualCost != 10.0 || got[1001].TotalTokens == nil || *got[1001].TotalTokens != 1234 {
		t.Fatalf("batch stats = %#v, want user 1001 total_actual_cost 10.0 total_tokens 1234", got)
	}
	if got[1001].RangeActualCost == nil || *got[1001].RangeActualCost != 7.5 ||
		got[1001].RangeTotalTokens == nil || *got[1001].RangeTotalTokens != 987 {
		t.Fatalf("batch stats = %#v, want independent range_actual_cost 7.5 range_total_tokens 987", got)
	}
	if trendRequests.Load() != 0 {
		t.Fatalf("trend requests = %d, want 0 for complete batch fields", trendRequests.Load())
	}
}

func TestSub2APIGetBatchUserUsageStatsLeavesRangeCompletionToTeamUsage(t *testing.T) {
	var trendCalls atomic.Int32
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/users-usage", func(w http.ResponseWriter, _ *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{"stats": map[string]any{
				"1001": map[string]any{"user_id": 1001, "today_actual_cost": 1.5, "total_actual_cost": 12.5},
			}},
		})
	})
	mux.HandleFunc("/api/v1/admin/dashboard/trend", func(w http.ResponseWriter, _ *http.Request) {
		trendCalls.Add(1)
		_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "data": []any{}})
	})
	p := newTestProvider(t, mux)
	summary := p.(relay.TeamUsageSummaryProvider)

	got, err := summary.GetBatchUserUsageStats(context.Background(), []int64{1001}, relay.TeamUsageSummaryParams{
		StartDate: "2026-07-01", EndDate: "2026-07-07", Granularity: "day", Timezone: "UTC",
		RequireCompleteRange: true,
	})
	if err != nil {
		t.Fatalf("GetBatchUserUsageStats() error = %v", err)
	}
	if trendCalls.Load() != 0 {
		t.Fatalf("trend fallback calls = %d, want 0", trendCalls.Load())
	}
	if got[1001].RangeActualCost != nil || got[1001].RangeTotalTokens != nil {
		t.Fatalf("range fields = %#v/%#v, want incomplete stats without fallback", got[1001].RangeActualCost, got[1001].RangeTotalTokens)
	}
}

func TestSub2APIGetBatchUserUsageStatsDoesNotBackfillMissingRange(t *testing.T) {
	var requestedTrend []map[string]string
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/users-usage", func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"stats": map[string]any{
					"1001": map[string]any{
						"user_id": 1001, "today_actual_cost": 1.0, "total_actual_cost": 10.0,
						"range_actual_cost": 7.5, "range_total_tokens": 987,
					},
					"1002": map[string]any{
						"user_id": 1002, "today_actual_cost": 2.0, "total_actual_cost": 20.0,
					},
				},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/dashboard/trend", func(w http.ResponseWriter, r *http.Request) {
		requestedTrend = append(requestedTrend, map[string]string{
			"user_id":     r.URL.Query().Get("user_id"),
			"start_date":  r.URL.Query().Get("start_date"),
			"end_date":    r.URL.Query().Get("end_date"),
			"granularity": r.URL.Query().Get("granularity"),
			"timezone":    r.URL.Query().Get("timezone"),
		})
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": []map[string]any{
				{"date": "2026-07-01", "actual_cost": 1.25, "total_tokens": 100},
				{"date": "2026-07-02", "actual_cost": 2.50, "total_tokens": 200},
			},
		})
	})

	p := newTestProvider(t, mux)
	summary := p.(relay.TeamUsageSummaryProvider)
	got, err := summary.GetBatchUserUsageStats(context.Background(), []int64{1001, 1002}, relay.TeamUsageSummaryParams{
		StartDate: "2026-07-01", EndDate: "2026-07-07",
		Granularity: "day", Timezone: "Asia/Shanghai", RequireCompleteRange: true,
	})
	if err != nil {
		t.Fatalf("GetBatchUserUsageStats() error = %v", err)
	}
	if got[1001].RangeActualCost == nil || *got[1001].RangeActualCost != 7.5 ||
		got[1001].RangeTotalTokens == nil || *got[1001].RangeTotalTokens != 987 {
		t.Fatalf("batch stats[1001] = %#v, want direct range totals 7.5/987", got[1001])
	}
	if got[1002].RangeActualCost != nil || got[1002].RangeTotalTokens != nil {
		t.Fatalf("batch stats[1002] = %#v, want range completion deferred to Team Usage", got[1002])
	}
	if diff := cmp.Diff([]map[string]string(nil), requestedTrend); diff != "" {
		t.Fatalf("trend requests mismatch (-want +got):\n%s", diff)
	}
}

func TestSub2APIGetBatchUserUsageStatsNeverStartsRangeTrend(t *testing.T) {
	var trendRequests atomic.Int32
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/users-usage", func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{
			"success": true,
			"data": map[string]any{
				"stats": map[string]any{
					"1001": map[string]any{
						"user_id": 1001, "today_actual_cost": 1.0, "total_actual_cost": 10.0,
					},
				},
			},
		})
	})
	mux.HandleFunc("/api/v1/admin/dashboard/trend", func(w http.ResponseWriter, r *http.Request) {
		trendRequests.Add(1)
		w.WriteHeader(http.StatusBadGateway)
		_ = json.NewEncoder(w).Encode(map[string]any{"success": false, "message": "upstream failed"})
	})

	p := newTestProvider(t, mux)
	summary := p.(relay.TeamUsageSummaryProvider)
	got, err := summary.GetBatchUserUsageStats(context.Background(), []int64{1001}, relay.TeamUsageSummaryParams{
		StartDate: "2026-07-01", EndDate: "2026-07-07",
		Granularity: "day", Timezone: "Asia/Shanghai", RequireCompleteRange: true,
	})
	if err != nil {
		t.Fatalf("GetBatchUserUsageStats() fallback error = %v, want nil", err)
	}
	if trendRequests.Load() != 0 {
		t.Fatalf("trend requests = %d, want 0", trendRequests.Load())
	}
	if got[1001].RangeActualCost != nil || got[1001].RangeTotalTokens != nil {
		t.Fatalf("range fields = %#v/%#v, want incomplete", got[1001].RangeActualCost, got[1001].RangeTotalTokens)
	}
	if got[1001].TodayActualCost != 1 || got[1001].TotalActualCost != 10 {
		t.Fatalf("comparison totals changed: %#v", got[1001])
	}
}

func TestSub2APIGetBatchUserUsageStatsIgnoresCompleteRangePolicy(t *testing.T) {
	tests := []struct {
		name  string
		trend []map[string]any
	}{
		{
			name: "missing token point",
			trend: []map[string]any{
				{"date": "2026-07-01", "actual_cost": 1.25, "total_tokens": 100},
				{"date": "2026-07-02", "actual_cost": 2.50},
			},
		},
		{
			name:  "empty trend",
			trend: []map[string]any{},
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/dashboard/users-usage", func(w http.ResponseWriter, r *http.Request) {
				_ = json.NewEncoder(w).Encode(map[string]any{
					"success": true,
					"data": map[string]any{
						"stats": map[string]any{
							"1001": map[string]any{"user_id": 1001},
						},
					},
				})
			})
			mux.HandleFunc("/api/v1/admin/dashboard/trend", func(w http.ResponseWriter, r *http.Request) {
				_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "data": tt.trend})
			})

			p := newTestProvider(t, mux)
			summary := p.(relay.TeamUsageSummaryProvider)
			got, err := summary.GetBatchUserUsageStats(context.Background(), []int64{1001}, relay.TeamUsageSummaryParams{RequireCompleteRange: true})
			if err != nil {
				t.Fatalf("GetBatchUserUsageStats() error = %v", err)
			}
			if got[1001].RangeActualCost != nil || got[1001].RangeTotalTokens != nil {
				t.Fatalf("range totals = %#v/%#v, want deferred completion", got[1001].RangeActualCost, got[1001].RangeTotalTokens)
			}
		})
	}
}

func TestSub2APIReadRequestUsageUsesExactBoundedContract(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/usage", func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-API-Key") != "test-admin-key" {
			t.Fatalf("admin key = %q", r.Header.Get("X-API-Key"))
		}
		query := r.URL.Query()
		if query.Get("request_id") != "req /+?" || query.Get("page") != "1" || query.Get("page_size") != "2" || query.Get("exact_total") != "true" {
			t.Fatalf("query = %v", query)
		}
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "message": "success", "data": map[string]any{
			"items": []map[string]any{{
				"request_id": "req /+?", "user_id": 42, "model": "gpt-test", "created_at": "2026-08-11T12:00:00Z",
				"input_tokens": 10, "output_tokens": 2, "cache_creation_tokens": 3, "cache_read_tokens": 4, "total_tokens": 19,
			}},
			"total": 1, "page": 1, "page_size": 2, "pages": 1,
		}})
	})
	reader := newTestProvider(t, mux).(relay.RequestUsageReader)
	rows, err := reader.ReadRequestUsage(context.Background(), " req /+? ", 2)
	if err != nil {
		t.Fatal(err)
	}
	if len(rows) != 1 || rows[0].RequestID != "req /+?" || rows[0].UserID != 42 || rows[0].RequestedModel != "gpt-test" || rows[0].InputTokens != 10 || rows[0].OutputTokens != 2 || rows[0].CacheCreationTokens != 3 || rows[0].CacheReadTokens != 4 || rows[0].TotalTokens == nil || *rows[0].TotalTokens != 19 {
		t.Fatalf("rows = %+v", rows)
	}
}

func TestSub2APIReadRequestUsageRejectsInconsistentPagination(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/usage", func(w http.ResponseWriter, _ *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "message": "success", "data": map[string]any{"items": []any{}, "total": 2}})
	})
	reader := newTestProvider(t, mux).(relay.RequestUsageReader)
	if _, err := reader.ReadRequestUsage(context.Background(), "req-1", 2); err == nil || !strings.Contains(err.Error(), "inconsistent exact pagination") {
		t.Fatalf("error = %v", err)
	}
}

func TestSub2APIReadRequestUsageReturnsTwoRowsWhenExactTotalIsHigher(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/usage", func(w http.ResponseWriter, _ *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "message": "success", "data": map[string]any{
			"items": []map[string]any{
				{"request_id": "req-1", "user_id": 42, "model": "gpt-test", "created_at": "2026-08-11T12:00:00Z"},
				{"request_id": "req-1", "user_id": 42, "model": "gpt-test", "created_at": "2026-08-11T12:00:01Z"},
			},
			"total": 3,
		}})
	})
	reader := newTestProvider(t, mux).(relay.RequestUsageReader)
	rows, err := reader.ReadRequestUsage(context.Background(), "req-1", 2)
	if err != nil {
		t.Fatal(err)
	}
	if len(rows) != 2 {
		t.Fatalf("rows = %d, want ambiguity sentinel of two rows", len(rows))
	}
}
func TestScopedCostDistinguishesMissingActualCost(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/groups", func(w http.ResponseWriter, r *http.Request) {
		writeOriginEnvelope(w, map[string]any{"groups": []any{
			map[string]any{"group_id": 101, "cost": 3},
			map[string]any{"group_id": 101, "cost": 3, "actual_cost": 0},
		}})
	})
	reader := newTestProvider(t, mux).(relay.TeamUserGroupUsageProvider)
	rows, err := reader.GetUserGroupUsage(context.Background(), 10, relay.TeamUsageSummaryParams{})
	if err != nil || len(rows) != 2 || rows[0] == rows[1] {
		t.Fatalf("expected unknown and zero costs to differ: %v %v", rows, err)
	}
}

func TestSub2APIGetUserGroupUsageUsesDashboardGroupsContract(t *testing.T) {
	var seenQuery url.Values
	var seenMethod, seenAdminKey string
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/groups", func(w http.ResponseWriter, r *http.Request) {
		seenQuery = r.URL.Query()
		seenMethod = r.Method
		seenAdminKey = r.Header.Get("X-API-Key")
		// Upstream sub2api v0.2.18 dashboard handlers answer with the code/message
		// envelope and data.groups[].
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code":    0,
			"message": "success",
			"data": map[string]any{
				"groups": []map[string]any{
					{"group_id": 7, "group_name": "Group Alpha", "requests": 12, "total_tokens": 3456, "cost": 1.25, "actual_cost": 0.5},
					{"group_id": 9, "group_name": "Group Beta", "requests": 2, "total_tokens": 10, "cost": 0.1, "actual_cost": 0.05},
				},
				"start_date": "2026-07-15",
				"end_date":   "2026-07-21",
			},
		})
	})
	provider := newTestProvider(t, mux)
	groupUsage, ok := provider.(relay.TeamUserGroupUsageProvider)
	if !ok {
		t.Fatal("sub2apiRelay does not implement relay.TeamUserGroupUsageProvider")
	}

	got, err := groupUsage.GetUserGroupUsage(context.Background(), 1001, relay.TeamUsageSummaryParams{
		StartDate: "2026-07-15", EndDate: "2026-07-21",
		Granularity: "day", Timezone: "Asia/Shanghai",
	})
	if err != nil {
		t.Fatalf("GetUserGroupUsage() error = %v", err)
	}
	if seenMethod != http.MethodGet {
		t.Fatalf("method = %q, want GET", seenMethod)
	}
	if seenAdminKey != "test-admin-key" {
		t.Fatalf("admin key = %q, want admin request contract", seenAdminKey)
	}
	wantQuery := url.Values{
		"user_id":    {"1001"},
		"start_date": {"2026-07-15"},
		"end_date":   {"2026-07-21"},
		"timezone":   {"Asia/Shanghai"},
	}
	if diff := cmp.Diff(wantQuery, seenQuery); diff != "" {
		t.Fatalf("dashboard groups query mismatch (-want +got):\n%s", diff)
	}
	want := []relay.GroupUsageStat{
		{GroupID: 7, GroupName: "Group Alpha", Requests: 12, TotalTokens: 3456, Cost: 1.25, ActualCost: 0.5},
		{GroupID: 9, GroupName: "Group Beta", Requests: 2, TotalTokens: 10, Cost: 0.1, ActualCost: 0.05},
	}
	if diff := cmp.Diff(want, got); diff != "" {
		t.Fatalf("group usage mismatch (-want +got):\n%s", diff)
	}
}

func TestSub2APIGetUserGroupUsageOmitsEmptyWindowParams(t *testing.T) {
	var seenQuery url.Values
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/groups", func(w http.ResponseWriter, r *http.Request) {
		seenQuery = r.URL.Query()
		_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "data": map[string]any{"groups": []any{}}})
	})
	provider := newTestProvider(t, mux).(relay.TeamUserGroupUsageProvider)

	if _, err := provider.GetUserGroupUsage(context.Background(), 42, relay.TeamUsageSummaryParams{
		StartDate: " ", EndDate: "", Timezone: "  ",
	}); err != nil {
		t.Fatalf("GetUserGroupUsage() error = %v", err)
	}
	if diff := cmp.Diff(url.Values{"user_id": {"42"}}, seenQuery); diff != "" {
		t.Fatalf("empty window query mismatch (-want +got):\n%s", diff)
	}
}

func TestSub2APIGetUserGroupUsageReturnsEmptySliceForEmptyGroups(t *testing.T) {
	tests := []struct {
		name string
		data map[string]any
	}{
		{name: "empty groups array", data: map[string]any{"groups": []any{}}},
		{name: "missing groups key", data: map[string]any{}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/dashboard/groups", func(w http.ResponseWriter, _ *http.Request) {
				_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "data": tt.data})
			})
			provider := newTestProvider(t, mux).(relay.TeamUserGroupUsageProvider)

			got, err := provider.GetUserGroupUsage(context.Background(), 1001, relay.TeamUsageSummaryParams{StartDate: "2026-07-21", EndDate: "2026-07-21"})
			if err != nil {
				t.Fatalf("GetUserGroupUsage() error = %v", err)
			}
			if got == nil || len(got) != 0 {
				t.Fatalf("group usage = %#v, want non-nil empty slice", got)
			}
		})
	}
}

func TestSub2APIGetUserGroupUsagePropagatesFailures(t *testing.T) {
	tests := []struct {
		name       string
		statusCode int
		body       any
		wantErr    string
	}{
		{
			name:       "non-200 status",
			statusCode: http.StatusInternalServerError,
			body:       map[string]any{"success": false, "message": "upstream exploded"},
			wantErr:    "unexpected status 500",
		},
		{
			name:       "unenveloped response",
			statusCode: http.StatusOK,
			body:       map[string]any{"data": map[string]any{"groups": []any{}}},
			wantErr:    "request failed",
		},
		{
			name:       "failure envelope",
			statusCode: http.StatusOK,
			body:       map[string]any{"success": false, "message": "forbidden"},
			wantErr:    "request failed: forbidden",
		},
		{
			name:       "missing data",
			statusCode: http.StatusOK,
			body:       map[string]any{"success": true},
			wantErr:    "decode data",
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/dashboard/groups", func(w http.ResponseWriter, _ *http.Request) {
				w.WriteHeader(tt.statusCode)
				_ = json.NewEncoder(w).Encode(tt.body)
			})
			provider := newTestProvider(t, mux).(relay.TeamUserGroupUsageProvider)

			got, err := provider.GetUserGroupUsage(context.Background(), 1001, relay.TeamUsageSummaryParams{StartDate: "2026-07-21", EndDate: "2026-07-21"})
			if err == nil || !strings.Contains(err.Error(), "relay: user group usage: "+tt.wantErr) {
				t.Fatalf("GetUserGroupUsage() error = %v, want %q", err, tt.wantErr)
			}
			if got != nil {
				t.Fatalf("GetUserGroupUsage() groups = %#v, want nil on error", got)
			}
		})
	}
}

func TestSub2APIGetUserGroupUsageRejectsNonPositiveUserID(t *testing.T) {
	var requests atomic.Int32
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/groups", func(w http.ResponseWriter, _ *http.Request) {
		requests.Add(1)
		_ = json.NewEncoder(w).Encode(map[string]any{"success": true, "data": map[string]any{"groups": []any{}}})
	})
	provider := newTestProvider(t, mux).(relay.TeamUserGroupUsageProvider)

	for _, userID := range []int64{0, -1} {
		if _, err := provider.GetUserGroupUsage(context.Background(), userID, relay.TeamUsageSummaryParams{}); err == nil || !strings.Contains(err.Error(), "invalid Relay user ID") {
			t.Fatalf("GetUserGroupUsage(%d) error = %v, want invalid ID error", userID, err)
		}
	}
	if requests.Load() != 0 {
		t.Fatalf("upstream requests = %d, want 0 for invalid user IDs", requests.Load())
	}
}

func TestSub2APIGetUserUsageTrendUsesDashboardTrendContract(t *testing.T) {
	var seenQuery url.Values
	var seenMethod, seenAdminKey string
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/trend", func(w http.ResponseWriter, r *http.Request) {
		seenQuery = r.URL.Query()
		seenMethod = r.Method
		seenAdminKey = r.Header.Get("X-API-Key")
		// Upstream sub2api v0.2.18 answers with {code,message,data:{trend,start_date,end_date,granularity}};
		// hour buckets are labelled "YYYY-MM-DD HH:MM".
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code":    0,
			"message": "success",
			"data": map[string]any{
				"trend": []map[string]any{
					{
						"date": "2026-10-28 04:00", "requests": 3, "input_tokens": 100, "output_tokens": 50,
						"cache_creation_tokens": 7, "cache_read_tokens": 9, "total_tokens": 166, "cost": 0.3, "actual_cost": 0.2,
					},
					{
						"date": "2026-10-28 05:00", "requests": 5, "input_tokens": 200, "output_tokens": 80,
						"cache_creation_tokens": 1, "cache_read_tokens": 2, "total_tokens": 283, "cost": 0.6, "actual_cost": 0.4,
					},
				},
				"start_date":  "2026-10-22",
				"end_date":    "2026-10-28",
				"granularity": "hour",
			},
		})
	})
	provider := newTestProvider(t, mux)
	trend, ok := provider.(relay.TeamUserTrendProvider)
	if !ok {
		t.Fatal("sub2apiRelay does not implement relay.TeamUserTrendProvider")
	}

	got, err := trend.GetUserUsageTrend(context.Background(), 1001, relay.TeamMemberTrendParams{
		StartDate: "2026-10-22", EndDate: "2026-10-28",
		Granularity: "hour", Timezone: "Asia/Shanghai",
	})
	if err != nil {
		t.Fatalf("GetUserUsageTrend() error = %v", err)
	}
	if seenMethod != http.MethodGet {
		t.Fatalf("method = %q, want GET", seenMethod)
	}
	if seenAdminKey != "test-admin-key" {
		t.Fatalf("admin key = %q, want admin request contract", seenAdminKey)
	}
	wantQuery := url.Values{
		"user_id":     {"1001"},
		"start_date":  {"2026-10-22"},
		"end_date":    {"2026-10-28"},
		"granularity": {"hour"},
		"timezone":    {"Asia/Shanghai"},
	}
	if diff := cmp.Diff(wantQuery, seenQuery); diff != "" {
		t.Fatalf("dashboard trend query mismatch (-want +got):\n%s", diff)
	}
	firstTokens, secondTokens := int64(166), int64(283)
	want := []relay.UsageTrendPoint{
		{Date: "2026-10-28 04:00", Requests: 3, ActualCost: 0.2, TotalTokens: &firstTokens},
		{Date: "2026-10-28 05:00", Requests: 5, ActualCost: 0.4, TotalTokens: &secondTokens},
	}
	if diff := cmp.Diff(want, got); diff != "" {
		t.Fatalf("user usage trend mismatch (-want +got):\n%s", diff)
	}
}

func TestSub2APIGetUserUsageTrendOmitsEmptyWindowParams(t *testing.T) {
	var seenQuery url.Values
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/trend", func(w http.ResponseWriter, r *http.Request) {
		seenQuery = r.URL.Query()
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"trend": []any{}}})
	})
	provider := newTestProvider(t, mux).(relay.TeamUserTrendProvider)

	if _, err := provider.GetUserUsageTrend(context.Background(), 42, relay.TeamMemberTrendParams{
		StartDate: " ", EndDate: "", Granularity: "\t", Timezone: "  ",
	}); err != nil {
		t.Fatalf("GetUserUsageTrend() error = %v", err)
	}
	if diff := cmp.Diff(url.Values{"user_id": {"42"}}, seenQuery); diff != "" {
		t.Fatalf("empty window query mismatch (-want +got):\n%s", diff)
	}
}

func TestSub2APIGetUserUsageTrendReturnsEmptySliceForEmptyTrend(t *testing.T) {
	tests := []struct {
		name string
		data map[string]any
	}{
		{name: "empty trend array", data: map[string]any{"trend": []any{}}},
		{name: "missing trend key", data: map[string]any{}},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/dashboard/trend", func(w http.ResponseWriter, _ *http.Request) {
				_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": tt.data})
			})
			provider := newTestProvider(t, mux).(relay.TeamUserTrendProvider)

			got, err := provider.GetUserUsageTrend(context.Background(), 1001, relay.TeamMemberTrendParams{
				StartDate: "2026-10-28", EndDate: "2026-10-28", Granularity: "hour",
			})
			if err != nil {
				t.Fatalf("GetUserUsageTrend() error = %v", err)
			}
			if got == nil || len(got) != 0 {
				t.Fatalf("user usage trend = %#v, want non-nil empty slice", got)
			}
		})
	}
}

func TestSub2APIGetUserUsageTrendPropagatesFailures(t *testing.T) {
	tests := []struct {
		name       string
		statusCode int
		body       any
		wantErr    string
	}{
		{
			name:       "non-200 status",
			statusCode: http.StatusInternalServerError,
			body:       map[string]any{"success": false, "message": "upstream exploded"},
			wantErr:    "unexpected status 500",
		},
		{
			name:       "unenveloped response",
			statusCode: http.StatusOK,
			body:       map[string]any{"data": map[string]any{"trend": []any{}}},
			wantErr:    "request failed",
		},
		{
			name:       "failure envelope",
			statusCode: http.StatusOK,
			body:       map[string]any{"success": false, "message": "forbidden"},
			wantErr:    "request failed: forbidden",
		},
		{
			name:       "missing data",
			statusCode: http.StatusOK,
			body:       map[string]any{"success": true},
			wantErr:    "decode data",
		},
	}
	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			mux := http.NewServeMux()
			mux.HandleFunc("/api/v1/admin/dashboard/trend", func(w http.ResponseWriter, _ *http.Request) {
				w.WriteHeader(tt.statusCode)
				_ = json.NewEncoder(w).Encode(tt.body)
			})
			provider := newTestProvider(t, mux).(relay.TeamUserTrendProvider)

			got, err := provider.GetUserUsageTrend(context.Background(), 1001, relay.TeamMemberTrendParams{
				StartDate: "2026-10-28", EndDate: "2026-10-28", Granularity: "hour",
			})
			if err == nil || !strings.Contains(err.Error(), "relay: user usage trend: "+tt.wantErr) {
				t.Fatalf("GetUserUsageTrend() error = %v, want %q", err, tt.wantErr)
			}
			if got != nil {
				t.Fatalf("GetUserUsageTrend() trend = %#v, want nil on error", got)
			}
		})
	}
}

func TestSub2APIGetUserUsageTrendRejectsNonPositiveUserID(t *testing.T) {
	var requests atomic.Int32
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/dashboard/trend", func(w http.ResponseWriter, _ *http.Request) {
		requests.Add(1)
		_ = json.NewEncoder(w).Encode(map[string]any{"code": 0, "data": map[string]any{"trend": []any{}}})
	})
	provider := newTestProvider(t, mux).(relay.TeamUserTrendProvider)

	for _, userID := range []int64{0, -1} {
		if _, err := provider.GetUserUsageTrend(context.Background(), userID, relay.TeamMemberTrendParams{}); err == nil || !strings.Contains(err.Error(), "invalid Relay user ID") {
			t.Fatalf("GetUserUsageTrend(%d) error = %v, want invalid ID error", userID, err)
		}
	}
	if requests.Load() != 0 {
		t.Fatalf("upstream requests = %d, want 0 for invalid user IDs", requests.Load())
	}
}

func TestGroupAccountConcurrencyDistinguishesOmittedNullAndZero(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/accounts", func(w http.ResponseWriter, r *http.Request) {
		writeOriginEnvelope(w, map[string]any{"items": []any{
			map[string]any{"id": 11, "current_concurrency": nil},
			map[string]any{"id": 12, "concurrency": 4, "current_concurrency": 0},
		}, "page": 1, "pages": 1})
	})
	accounts, err := newTestProvider(t, mux).(relay.GroupOpsHealthReader).ListGroupAccounts(context.Background(), 7)
	if err != nil || len(accounts) != 2 {
		t.Fatalf("accounts: %v %v", accounts, err)
	}
	data, err := json.Marshal(accounts)
	if err != nil {
		t.Fatal(err)
	}
	var rows []map[string]any
	if err := json.Unmarshal(data, &rows); err != nil {
		t.Fatal(err)
	}
	if rows[0]["current_concurrency"] != nil || rows[0]["concurrency"] != nil || rows[1]["current_concurrency"] != float64(0) || rows[1]["concurrency"] != float64(4) {
		t.Fatal(string(data))
	}
}

func TestListGroupAccountsProjectsConfiguredAndCurrentConcurrency(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/accounts", func(w http.ResponseWriter, r *http.Request) {
		if got := r.URL.Query().Get("group"); got != "7" {
			t.Fatalf("group filter = %q, want 7", got)
		}
		if got := r.Header.Get("X-API-Key"); got != "test-admin-key" {
			t.Fatalf("X-API-Key = %q, want configured admin key", got)
		}
		writeOriginEnvelope(w, map[string]any{
			"items": []any{map[string]any{
				"id": 11, "name": "alice@example.com", "platform": "openai", "type": "oauth",
				"status": "active", "schedulable": true,
				"concurrency": 20, "current_concurrency": 7,
				"credentials": map[string]any{"access_token": "must-not-escape"},
			}},
			"page": 1, "pages": 1,
		})
	})

	reader := newTestProvider(t, mux).(relay.GroupOpsHealthReader)
	accounts, err := reader.ListGroupAccounts(context.Background(), 7)
	if err != nil {
		t.Fatalf("ListGroupAccounts() error = %v", err)
	}
	if len(accounts) != 1 {
		t.Fatalf("accounts = %d, want 1", len(accounts))
	}
	if accounts[0].Concurrency == nil || *accounts[0].Concurrency != 20 || accounts[0].CurrentConcurrency == nil || *accounts[0].CurrentConcurrency != 7 {
		t.Fatalf("concurrency projection = %v/%v, want 20/7", accounts[0].Concurrency, accounts[0].CurrentConcurrency)
	}
}

func TestListAccountConcurrencyMembershipsScansWholeDirectoryAndNormalizesGroups(t *testing.T) {
	pages := map[string][]any{
		"1": {
			map[string]any{
				"id": 30, "concurrency": 5,
				"group_ids": []int64{99},
				"account_groups": []any{
					map[string]any{"group_id": 7, "priority": 1},
					map[string]any{"group_id": 9, "priority": 2},
					map[string]any{"group_id": 7, "priority": 3},
				},
				"credentials": map[string]any{"access_token": "must-not-escape"},
			},
			map[string]any{
				"id": 11, "concurrency": 20,
				"group_ids": []int64{4, -1, 4, 5},
			},
		},
		"2": {
			map[string]any{
				"id": 22, "concurrency": 3,
				"group_ids":      []int64{8},
				"account_groups": []any{map[string]any{"group_id": 2, "priority": 1}},
			},
			map[string]any{"id": 5, "concurrency": 0},
		},
	}
	var requestedPages []string
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/accounts", func(w http.ResponseWriter, r *http.Request) {
		if got := r.Header.Get("X-API-Key"); got != "test-admin-key" {
			t.Fatalf("X-API-Key = %q, want configured admin key", got)
		}
		query := r.URL.Query()
		for _, filter := range []string{"platform", "group", "lite"} {
			if got := query.Get(filter); got != "" {
				t.Fatalf("%s filter = %q, want an unfiltered full-account scan", filter, got)
			}
		}
		if got := query.Get("page_size"); got != "1000" {
			t.Fatalf("page_size = %q, want 1000", got)
		}
		page := query.Get("page")
		requestedPages = append(requestedPages, page)
		items, ok := pages[page]
		if !ok {
			t.Fatalf("unexpected page %q", page)
		}
		writeOriginEnvelope(w, map[string]any{"items": items, "page": 1, "pages": 2})
	})

	reader := newTestProvider(t, mux).(relay.AccountConcurrencyReader)
	memberships, err := reader.ListAccountConcurrencyMemberships(context.Background())
	if err != nil {
		t.Fatalf("ListAccountConcurrencyMemberships() error = %v", err)
	}
	want := []relay.AccountConcurrencyMembership{
		{AccountID: 5, Concurrency: 0, GroupIDs: []int64{}},
		{AccountID: 11, Concurrency: 20, GroupIDs: []int64{4, 5}},
		{AccountID: 22, Concurrency: 3, GroupIDs: []int64{2}},
		{AccountID: 30, Concurrency: 5, GroupIDs: []int64{7, 9}},
	}
	if diff := cmp.Diff(want, memberships); diff != "" {
		t.Fatalf("memberships mismatch (-want +got):\n%s", diff)
	}
	if diff := cmp.Diff([]string{"1", "2"}, requestedPages); diff != "" {
		t.Fatalf("requested pages mismatch (-want +got):\n%s", diff)
	}
}

func TestListAccountConcurrencyMembershipsDeduplicatesAccountsAcrossPages(t *testing.T) {
	pages := map[string][]any{
		"1": {
			map[string]any{
				"id": 40, "concurrency": 2,
				"group_ids": []int64{3},
			},
			map[string]any{
				"id": 11, "concurrency": 20,
				"group_ids": []int64{4},
			},
		},
		"2": {
			map[string]any{
				"id": 11, "concurrency": 25,
				"group_ids":      []int64{9},
				"account_groups": []any{map[string]any{"group_id": 7, "priority": 1}},
			},
			map[string]any{
				"id": 22, "concurrency": 3,
				"group_ids": []int64{8},
			},
		},
	}
	var requestedPages []string
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/accounts", func(w http.ResponseWriter, r *http.Request) {
		query := r.URL.Query()
		for _, filter := range []string{"platform", "group", "lite"} {
			if got := query.Get(filter); got != "" {
				t.Fatalf("%s filter = %q, want an unfiltered full-account scan", filter, got)
			}
		}
		if got := query.Get("page_size"); got != "1000" {
			t.Fatalf("page_size = %q, want 1000", got)
		}
		page := query.Get("page")
		requestedPages = append(requestedPages, page)
		items, ok := pages[page]
		if !ok {
			t.Fatalf("unexpected page %q", page)
		}
		writeOriginEnvelope(w, map[string]any{"items": items, "page": 1, "pages": 2})
	})

	reader := newTestProvider(t, mux).(relay.AccountConcurrencyReader)
	memberships, err := reader.ListAccountConcurrencyMemberships(context.Background())
	if err != nil {
		t.Fatalf("ListAccountConcurrencyMemberships() error = %v", err)
	}
	want := []relay.AccountConcurrencyMembership{
		// Account 11 repeats on page 2: exactly one entry, with the later page's
		// concurrency and its account_groups membership winning over the page-1
		// group_ids fallback.
		{AccountID: 11, Concurrency: 25, GroupIDs: []int64{7}},
		{AccountID: 22, Concurrency: 3, GroupIDs: []int64{8}},
		{AccountID: 40, Concurrency: 2, GroupIDs: []int64{3}},
	}
	if diff := cmp.Diff(want, memberships); diff != "" {
		t.Fatalf("memberships mismatch (-want +got):\n%s", diff)
	}
	repeated := 0
	for _, membership := range memberships {
		if membership.AccountID == 11 {
			repeated++
		}
		if membership.GroupIDs == nil {
			t.Fatalf("account %d GroupIDs = nil, want non-nil JSON array", membership.AccountID)
		}
	}
	if repeated != 1 {
		t.Fatalf("account 11 entries = %d, want exactly 1 after cross-page dedupe", repeated)
	}
	if diff := cmp.Diff([]string{"1", "2"}, requestedPages); diff != "" {
		t.Fatalf("requested pages mismatch (-want +got):\n%s", diff)
	}
}

func TestListAccountConcurrencyMembershipsReportsUpstreamFailure(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/accounts", func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusInternalServerError)
		_ = json.NewEncoder(w).Encode(map[string]any{"message": "upstream account directory is unavailable"})
	})

	reader := newTestProvider(t, mux).(relay.AccountConcurrencyReader)
	memberships, err := reader.ListAccountConcurrencyMemberships(context.Background())
	if err == nil || !strings.Contains(err.Error(), "relay: list account concurrency memberships: unexpected status 500: upstream account directory is unavailable") {
		t.Fatalf("ListAccountConcurrencyMemberships() error = %v, want complete upstream error", err)
	}
	if memberships != nil {
		t.Fatalf("memberships = %#v, want nil on error", memberships)
	}
}

func TestUpdateAccountConcurrencySendsPartialPutAndReturnsVerifiedCapacity(t *testing.T) {
	var putBody []byte
	putCalls, getCalls := 0, 0
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/accounts/11", func(w http.ResponseWriter, r *http.Request) {
		if got := r.Header.Get("X-API-Key"); got != "test-admin-key" {
			t.Fatalf("X-API-Key = %q, want configured admin key", got)
		}
		if r.URL.Path != "/api/v1/admin/accounts/11" {
			t.Fatalf("path = %q, want account 11", r.URL.Path)
		}
		switch r.Method {
		case http.MethodPut:
			putCalls++
			body, err := io.ReadAll(r.Body)
			if err != nil {
				t.Fatalf("read PUT body: %v", err)
			}
			putBody = body
			writeOriginEnvelope(w, map[string]any{"id": 11})
		case http.MethodGet:
			getCalls++
			writeOriginEnvelope(w, map[string]any{
				"id": 11, "concurrency": 20, "current_concurrency": 3,
				"credentials": map[string]any{"access_token": "must-not-escape"},
			})
		default:
			t.Fatalf("unexpected method %s", r.Method)
		}
	})

	updater := newTestProvider(t, mux).(relay.AccountConcurrencyUpdater)
	capacity, err := updater.UpdateAccountConcurrency(context.Background(), 11, 20)
	if err != nil {
		t.Fatalf("UpdateAccountConcurrency() error = %v", err)
	}
	if diff := cmp.Diff(`{"concurrency":20}`, string(putBody)); diff != "" {
		t.Fatalf("PUT body mismatch (-want +got):\n%s", diff)
	}
	if putCalls != 1 || getCalls != 1 {
		t.Fatalf("upstream calls = %d PUT / %d GET, want 1/1", putCalls, getCalls)
	}
	want := &relay.AccountCapacity{AccountID: 11, Concurrency: 20, CurrentConcurrency: intPtr(3)}
	if diff := cmp.Diff(want, capacity); diff != "" {
		t.Fatalf("capacity mismatch (-want +got):\n%s", diff)
	}
}

func TestUpdateAccountConcurrencyRejectsReadBackMismatch(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/accounts/11", func(w http.ResponseWriter, r *http.Request) {
		switch r.Method {
		case http.MethodPut:
			writeOriginEnvelope(w, map[string]any{"id": 11})
		case http.MethodGet:
			writeOriginEnvelope(w, map[string]any{"id": 11, "concurrency": 19, "current_concurrency": 3})
		default:
			t.Fatalf("unexpected method %s", r.Method)
		}
	})

	updater := newTestProvider(t, mux).(relay.AccountConcurrencyUpdater)
	capacity, err := updater.UpdateAccountConcurrency(context.Background(), 11, 20)
	if err == nil || !strings.Contains(err.Error(), "verification") {
		t.Fatalf("UpdateAccountConcurrency() error = %v, want verification error", err)
	}
	if capacity != nil {
		t.Fatalf("UpdateAccountConcurrency() capacity = %#v, want nil on mismatch", capacity)
	}
}

func TestUpdateAccountConcurrencyReportsUpstreamWriteFailure(t *testing.T) {
	getCalls := 0
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/accounts/11", func(w http.ResponseWriter, r *http.Request) {
		switch r.Method {
		case http.MethodPut:
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusUnprocessableEntity)
			_, _ = w.Write([]byte(`{"error":{"message":"load factor is clamped"}}`))
		case http.MethodGet:
			getCalls++
			t.Fatal("read-back must not run after a failed write")
		default:
			t.Fatalf("unexpected method %s", r.Method)
		}
	})

	updater := newTestProvider(t, mux).(relay.AccountConcurrencyUpdater)
	capacity, err := updater.UpdateAccountConcurrency(context.Background(), 11, 20)
	if err == nil || !strings.Contains(err.Error(), "load factor is clamped") {
		t.Fatalf("UpdateAccountConcurrency() error = %v, want upstream message", err)
	}
	if capacity != nil || getCalls != 0 {
		t.Fatalf("capacity = %#v, read-back calls = %d; want nil and 0", capacity, getCalls)
	}
}

func TestUpdateAccountConcurrencyRejectsInvalidInputBeforeCallingUpstream(t *testing.T) {
	var requests atomic.Int32
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/accounts/", func(w http.ResponseWriter, _ *http.Request) {
		requests.Add(1)
		writeOriginEnvelope(w, map[string]any{"concurrency": 20, "current_concurrency": 3})
	})

	updater := newTestProvider(t, mux).(relay.AccountConcurrencyUpdater)
	for _, testCase := range []struct {
		name        string
		accountID   int64
		concurrency int
	}{
		{"zero account id", 0, 20},
		{"negative account id", -1, 20},
		{"below minimum concurrency", 11, relay.MinAccountConcurrency - 1},
		{"above maximum concurrency", 11, relay.MaxAccountConcurrency + 1},
	} {
		t.Run(testCase.name, func(t *testing.T) {
			if _, err := updater.UpdateAccountConcurrency(context.Background(), testCase.accountID, testCase.concurrency); err == nil {
				t.Fatalf("UpdateAccountConcurrency(%d, %d) error = nil, want validation error", testCase.accountID, testCase.concurrency)
			}
		})
	}
	if requests.Load() != 0 {
		t.Fatalf("upstream requests = %d, want 0 for invalid input", requests.Load())
	}
}

// An operator can switch a Group to "inactive" while user subscriptions to it
// stay active. The Group must survive the projection (so the user can see why
// access is paused) but must carry the upstream status, because the Relay
// rejects key writes for it and it serves no traffic.
func TestGetUserKeepsInactiveSubscribedGroupWithStatus(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/1", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"code": 0,
			"data": map[string]any{
				"id":       1,
				"email":    "alice@example.com",
				"username": "alice@example.com",
				"role":     "admin",
				"subscriptions": []any{
					map[string]any{
						"id":       301,
						"user_id":  1,
						"group_id": 6,
						"status":   "active",
						"group":    map[string]any{"id": 6, "name": "Group Alpha", "platform": "openai", "status": "active"},
					},
					map[string]any{
						"id":       302,
						"user_id":  1,
						"group_id": 8,
						"status":   "active",
						"group":    map[string]any{"id": 8, "name": "Group Paused", "platform": "composite", "status": "inactive", "subscription_type": "subscription"},
					},
				},
			},
		})
	})

	p := newTestProvider(t, mux)
	user, err := p.GetUser(context.Background(), 1)
	if err != nil {
		t.Fatalf("GetUser() unexpected error: %v", err)
	}
	if diff := cmp.Diff([]relay.Group{
		{ID: 6, Name: "Group Alpha", Platform: "openai", Status: "active"},
		{ID: 8, Name: "Group Paused", Platform: "composite", Status: "inactive", SubscriptionType: "subscription"},
	}, user.AllowedGroups); diff != "" {
		t.Fatalf("subscribed groups mismatch (-want +got):\n%s", diff)
	}
}

func TestRemoveReviewedSubscriptionPinsExactID(t *testing.T) {
	var deletes atomic.Int32
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/42/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprint(w, `{"code":0,"data":[{"id":77,"user_id":42,"group_id":5,"status":"active"},{"id":78,"user_id":42,"group_id":6,"status":"active"}]}`)
	})
	mux.HandleFunc("/api/v1/admin/subscriptions/77", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodDelete {
			t.Errorf("method %s", r.Method)
		}
		deletes.Add(1)
		fmt.Fprint(w, `{"code":0,"data":{}}`)
	})
	writer := newTestProvider(t, mux).(interface {
		RemoveReviewedSubscription(context.Context, int64, relay.ReviewedSubscription, relay.ReviewedSubscription) error
	})
	src := relay.ReviewedSubscription{ID: 77, GroupID: 5, Expiry: time.Time{}.Format(time.RFC3339Nano)}
	dst := relay.ReviewedSubscription{ID: 78, GroupID: 6, Expiry: src.Expiry}
	for i := 0; i < 4; i++ {
		source, target := src, dst
		switch i {
		case 0:
			source.ID = 76
		case 1:
			source.Expiry = "changed"
		case 2:
			target.GroupID = 7
		case 3:
			target.ID = 79
		}
		if err := writer.RemoveReviewedSubscription(context.Background(), 42, source, target); err == nil || deletes.Load() != 0 {
			t.Fatalf("replacement deleted: %v", err)
		}
	}
	if err := writer.RemoveReviewedSubscription(context.Background(), 42, src, dst); err != nil || deletes.Load() != 1 {
		t.Fatalf("reviewed removal: %v", err)
	}
}

func TestRepairCreationDoesNotAcceptConcurrentSubscription(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/subscriptions/assign", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusConflict)
		fmt.Fprint(w, `{"reason":"SUBSCRIPTION_ALREADY_EXISTS"}`)
	})
	p := newTestProvider(t, mux)
	if err := p.(interface {
		AssignSubscriptionForUser(context.Context, int64, int64, int) error
	}).AssignSubscriptionForUser(context.Background(), 42, 5, 365); err != nil {
		t.Errorf("ordinary assign: %v", err)
	}
	if err := p.(interface {
		CreateRepairSubscription(context.Context, int64, int64, int, string) error
	}).CreateRepairSubscription(context.Background(), 42, 5, 365, "ae-repair-1-42-5"); err == nil {
		t.Fatal("concurrent creation incorrectly accepted")
	}
}

func TestMergeRemovalDeletesOnlyReviewedSubscriptionID(t *testing.T) {
	var deletes atomic.Int32
	mux := http.NewServeMux()
	mux.HandleFunc("/api/v1/admin/users/44/subscriptions", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		fmt.Fprint(w, `{"code":0,"data":[{"id":809,"user_id":44,"group_id":102,"status":"active"}]}`)
	})
	mux.HandleFunc("/api/v1/admin/subscriptions/809", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "DELETE" {
			t.Errorf("unexpected method %s", r.Method)
		}
		deletes.Add(1)
		fmt.Fprint(w, `{"code":0,"data":{}}`)
	})
	writer, ok := newTestProvider(t, mux).(interface {
		RemoveSubscriptionByID(context.Context, int64, int64, int64) error
	})
	if !ok {
		t.Fatal("no exact subscription removal")
	}
	for _, id := range []int64{0, 802} {
		if err := writer.RemoveSubscriptionByID(context.Background(), 44, 102, id); err == nil || deletes.Load() != 0 {
			t.Fatal("deleted replacement subscription")
		}
	}
	if err := writer.RemoveSubscriptionByID(context.Background(), 44, 102, 809); err != nil || deletes.Load() != 1 {
		t.Fatalf("exact remove failed: %v", err)
	}
}
