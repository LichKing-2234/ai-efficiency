package tiboidentity

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/golang-jwt/jwt/v5"
)

func TestProbeUsesOnlyVerifiedOwner(t *testing.T) {
	f := newFixture(t)
	cfg := f.cfg
	filename := filepath.Join(t.TempDir(), "reader")
	if err := os.WriteFile(filename, []byte(strings.Repeat("r", 48)), 0600); err != nil {
		t.Fatal(err)
	}
	reader, err := NewProbeReader("https://probe.test", filename)
	if err != nil {
		t.Fatal(err)
	}
	requests := 0
	reader.client.Transport = probeTestTransport(func(r *http.Request) (*http.Response, error) {
		requests++
		body, _ := io.ReadAll(r.Body)
		if string(body) != `{"account_ids":[13]}` {
			t.Fatal("Probe request did not use the server's owner scope")
		}
		return &http.Response{
			StatusCode: 200,
			Body:       io.NopCloser(strings.NewReader(`{"accounts":[{"account_id":13,"rows":[]}]}`)),
		}, nil
	})
	cfg.Probe = reader
	cfg.ProbeAccountIDs = func(_ context.Context, userID int, email string) ([]int64, error) {
		if userID != f.user.ID || email != fixtureEmail {
			t.Fatal("owner lookup received the wrong actor")
		}
		return []int64{13}, nil
	}
	mux := f.mux(t, cfg, f.store)
	body := func(ref string, probe, extra bool) []byte {
		token := sign(t, f.claims(ref), assertionType, "old", jwt.SigningMethodRS256, f.key)
		fields := map[string]any{"tenant": cfg.Tenant, "userid": fixtureUser, "identity_assertion": token}
		if probe {
			fields["include_probe"] = true
		}
		if extra {
			fields["account_ids"] = []int64{19}
		}
		data, _ := json.Marshal(fields)
		return data
	}
	if got := issue(t, mux, fixtureBearer, body(strings.Repeat("a", 64), false, false), 200, "verified"); got["probe"] != nil {
		t.Fatal("added account information to a standard identity response")
	}
	issue(t, mux, fixtureBearer, body(strings.Repeat("b", 64), true, true), 400, "invalid_request")
	single := body(strings.Repeat("c", 64), true, false)
	if got := issue(t, mux, fixtureBearer, single, 200, "verified"); got["probe"] == nil {
		t.Fatal("Probe results missing from verified response")
	}
	issue(t, mux, fixtureBearer, single, 409, "conflict")
	if requests != 1 {
		t.Fatalf("expected a single Probe request, got %d", requests)
	}
}
