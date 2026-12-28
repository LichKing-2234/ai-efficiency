package relay

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
)

func TestScopedAccountWriterRejectsRedirectsAndGeneralAdminReceipts(t *testing.T) {
	var leakedRequests atomic.Int32
	other := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		leakedRequests.Add(1)
		w.WriteHeader(http.StatusOK)
	}))
	defer other.Close()
	var mode atomic.Int32
	peer := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if key := r.Header.Get("X-API-Key"); key != "adm_sc_0123456789abcdef01234567_0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef" {
			t.Errorf("request arrived without the configured restricted key")
		}
		switch mode.Load() {
		case 0:
			http.Redirect(w, r, other.URL, http.StatusTemporaryRedirect)
		case 1:
			fmt.Fprint(w, `{"code":0,"data":{"id":8,"status":"active","credentials":{"api_key":"fixture-secret"}}}`)
		default:
			fmt.Fprint(w, `{"code":0,"data":{"id":8,"status":"active"}}`)
		}
	}))
	defer peer.Close()
	path := filepath.Join(t.TempDir(), "writers.json")
	err := os.WriteFile(path, []byte(fmt.Sprintf(`[{"provider_id":1,"origin":%q,"platform":"openai","group_ids":[2],"create_key":"adm_sc_0123456789abcdef01234567_0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"}]`, peer.URL)), 0600)
	if err != nil {
		t.Fatal(err)
	}
	writers, err := LoadScopedAccountWriters(path, peer.Client())
	if err != nil {
		t.Fatal(err)
	}
	if writers.ForGroup(1, other.URL, "openai", 2) != nil || writers.ForGroup(2, peer.URL, "openai", 2) != nil {
		t.Fatal("a credential resolved for an unrelated provider or origin")
	}
	writer := writers.ForGroup(1, peer.URL+"/v1", "openai", 2)
	for _, scenario := range []int32{0, 1, 2} {
		mode.Store(scenario)
		_, err := writer.CreateAPIKeyAccount(context.Background(), 2, "Fixture", "fixture-account-key")
		if scenario < 2 && !errors.Is(err, ErrUpstreamOutcomeUnknown) || scenario == 2 && err != nil {
			t.Fatalf("scenario %d: unexpected outcome %v", scenario, err)
		}
	}
	if leakedRequests.Load() != 0 {
		t.Fatal("restricted credentials followed a redirect")
	}
}
