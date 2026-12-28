package tiboidentity

import (
	"context"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

type probeTestTransport func(*http.Request) (*http.Response, error)

func (f probeTestTransport) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestProbeReader(t *testing.T) {
	token := strings.Repeat("r", 48)
	filename := filepath.Join(t.TempDir(), "probe-reader")
	if err := os.WriteFile(filename, []byte(token+"\n"), 0600); err != nil {
		t.Fatal(err)
	}
	reader, err := NewProbeReader("https://probe.test/gpt-iq-probe", filename)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := NewProbeReader("http://probe.test", filename); err == nil {
		t.Fatal("accepted plaintext Probe origin")
	}
	for _, test := range []struct {
		name, body string
		wantErr    bool
	}{
		{"normal", `{"accounts":[{"account_id":13,"rows":[]},{"account_id":17,"rows":[{"account_id":17}]}]}`, false},
		{"unowned", `{"accounts":[{"account_id":13,"rows":[]},{"account_id":19,"rows":[]}]}`, true},
		{"mixed_row", `{"accounts":[{"account_id":13,"rows":[{"account_id":19}]},{"account_id":17,"rows":[]}]}`, true},
		{"missing", `{"accounts":[{"account_id":13,"rows":[]}]}`, true},
		{"duplicate", `{"accounts":[{"account_id":13,"rows":[]},{"account_id":13,"rows":[]}]}`, true},
	} {
		t.Run(test.name, func(t *testing.T) {
			reader.client.Transport = probeTestTransport(func(r *http.Request) (*http.Response, error) {
				body, err := io.ReadAll(r.Body)
				if err != nil || string(body) != `{"account_ids":[13,17]}` {
					t.Fatalf("unexpected request body: %q", body)
				}
				if r.URL.Path != "/gpt-iq-probe/api/internal/tibo/owner-history" ||
					r.Method != http.MethodPost || r.Header.Get("Authorization") != "Bearer "+token {
					t.Fatal("unexpected Probe request")
				}
				return &http.Response{StatusCode: 200, Body: io.NopCloser(strings.NewReader(test.body))}, nil
			})
			if _, err := reader.Read(context.Background(), []int64{13, 17}); (err != nil) != test.wantErr {
				t.Fatalf("unexpected failure: %v", err)
			}
		})
	}
	reader.client.Transport = probeTestTransport(func(*http.Request) (*http.Response, error) {
		t.Fatal("made a Probe request without a usable account scope")
		return nil, nil
	})
	if _, err := reader.Read(context.Background(), nil); err != nil {
		t.Fatal(err)
	}
	if _, err := reader.Read(context.Background(), []int64{13, 13}); err == nil {
		t.Fatal("accepted duplicate account ids")
	}
}
