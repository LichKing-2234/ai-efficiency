package relayplanning_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"reflect"
	"sync/atomic"
	"testing"

	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"go.uber.org/zap"
)

func accountConfigService(t *testing.T, handler http.Handler) *relayplanning.Service {
	t.Helper()
	server := httptest.NewServer(handler)
	t.Cleanup(server.Close)
	provider := relay.NewSub2apiProvider(server.Client(), server.URL+"/v1", "", "", zap.NewNop())
	provider.(interface{ SetAdminAPIKey(string) }).SetAdminAPIKey("test-admin-key")
	return relayplanning.NewService(nil, accountConfigCopyResolver{provider}, nil)
}

func TestCopyOnlyAccountGroups(t *testing.T) {
	var writes []map[string][]int64
	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/v1/admin/accounts", func(w http.ResponseWriter, r *http.Request) {
		groups := "[43]"
		if len(writes) > 0 {
			groups = "[42,41]"
		}
		fmt.Fprintf(w, `{"code":0,"data":{"items":[
			{"id":11,"platform":"openai","account_groups":[{"group_id":41,"priority":2},{"group_id":42,"priority":1}],"extra":{"privacy_mode":"training_off"}},
			{"id":12,"platform":"openai","group_ids":%s,"extra":{"codex_cli_only":true}}
		],"pages":1}}`, groups)
	})
	mux.HandleFunc("POST /api/v1/admin/accounts/bulk-update", func(w http.ResponseWriter, r *http.Request) {
		var body map[string][]int64
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Errorf("unexpected settings in group-only copy: %v", err)
		}
		writes = append(writes, body)
		fmt.Fprint(w, `{"code":0,"data":{"updated":1}}`)
	})
	svc := accountConfigService(t, mux)
	var req relayplanning.ApplyAccountConfigurationRequest
	if err := json.Unmarshal([]byte(`{"provider_id":7,"platform":"openai","baseline_account_id":11,
		"target_account_ids":[12],"copy_groups":true,"groups_only":true,
		"expected_group_ids":{"11":[42,41],"12":[43]}}`), &req); err != nil {
		t.Fatal(err)
	}
	response, err := svc.ApplyAccountConfiguration(context.Background(), req)
	if err != nil {
		t.Fatal(err)
	}
	want := []map[string][]int64{{"account_ids": {12}, "group_ids": {42, 41}}}
	if !reflect.DeepEqual(writes, want) || len(response.Results) != 1 || !response.Results[0].Applied {
		t.Fatalf("writes = %v, results = %+v, want only ordered groups copied and verified", writes, response.Results)
	}
}

func TestListAccountConfigurationsCompositeMembership(t *testing.T) {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/v1/admin/groups", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("page") == "1" {
			fmt.Fprint(w, `{"code":0,"data":{"items":[{"id":41,"status":"active","platform":"composite"},{"id":42,"status":"active","platform":"openai"}],"pages":2}}`)
			return
		}
		fmt.Fprint(w, `{"code":0,"data":{"items":[{"id":43,"status":"active","platform":"composite"},{"id":44,"status":"disabled","platform":"composite"}],"pages":2}}`)
	})
	mux.HandleFunc("GET /api/v1/admin/accounts", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Has("platform") {
			t.Errorf("native platform filter on Composite read: %s", r.URL.RawQuery)
		}
		if r.URL.Query().Get("page") == "1" {
			fmt.Fprint(w, `{"code":0,"data":{"items":[
				{"id":11,"name":"Alpha","platform":"openai","group_ids":[41,43],"extra":{"privacy_mode":"training_off"}},
				{"id":13,"name":"Gamma","platform":"openai","group_ids":[42,44]}
			],"pages":2}}`)
			return
		}
		fmt.Fprint(w, `{"code":0,"data":{"items":[
			{"id":12,"name":"Beta","platform":"anthropic","account_groups":[{"group_id":43,"priority":1}]}
		],"pages":2}}`)
	})
	mux.HandleFunc("POST /api/v1/admin/accounts/bulk-update", func(w http.ResponseWriter, r *http.Request) {
		t.Error("copy crossed platform or membership boundary")
		w.WriteHeader(http.StatusBadRequest)
	})
	svc := accountConfigService(t, mux)
	page, err := svc.ListAccountConfigurations(context.Background(), relayplanning.ListAccountConfigurationsRequest{
		ProviderID: 7, Platform: "composite", BaselineAccountID: 11, CopyGroups: true,
	})
	if err != nil {
		t.Fatal(err)
	}
	if page.Total != 2 || len(page.Items) != 2 {
		t.Fatalf("Composite returned %d accounts, want both bound accounts exactly once", page.Total)
	}
	if page.Items[0].Account.ID != 11 || page.Items[0].Account.Platform != "openai" ||
		page.Items[0].Configuration.Extra["privacy_mode"] != "training_off" ||
		page.Items[1].Account.ID != 12 || page.Items[1].Account.Platform != "anthropic" || page.Items[1].Diff != nil {
		t.Fatalf("unexpected Composite account projections: %+v", page.Items)
	}

	for _, tc := range []struct {
		name             string
		baseline, target int64
		stale            bool
	}{
		{"different native platform", 11, 12, false},
		{"target left Composite", 11, 13, true},
		{"baseline left Composite", 13, 11, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			_, err := svc.ApplyAccountConfiguration(context.Background(), relayplanning.ApplyAccountConfigurationRequest{
				ProviderID: 7, Platform: "composite", BaselineAccountID: tc.baseline, TargetAccountIDs: []int64{tc.target},
				CopyGroups: true, GroupsOnly: true, ExpectedGroupIDs: map[int64][]int64{tc.baseline: {41, 43}, tc.target: {43}},
			})
			if err == nil || errors.Is(err, relayplanning.ErrAccountGroupReviewChanged) != tc.stale {
				t.Fatalf("unexpected copy error: %v", err)
			}
		})
	}
}

func TestCopyGroupsAndSettingsVerifiesEachTarget(t *testing.T) {
	var written atomic.Bool
	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/v1/admin/accounts", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("platform") != "openai" {
			t.Error("lost native platform filter")
		}
		targets := `{"id":12,"platform":"openai","group_ids":[41]},{"id":13,"platform":"openai","group_ids":[42]}`
		if written.Load() {
			targets = `{"id":12,"platform":"openai","group_ids":[],"extra":{"privacy_mode":"training_off"}},
				{"id":13,"platform":"openai","group_ids":[42],"extra":{"privacy_mode":"training_off"}}`
		}
		fmt.Fprintf(w, `{"code":0,"data":{"items":[
			{"id":11,"platform":"openai","group_ids":[],"extra":{"privacy_mode":"training_off"},
			 "credentials":{"model_mapping":{"model-a":"model-b"}}},%s
		],"pages":1}}`, targets)
	})
	mux.HandleFunc("POST /api/v1/admin/accounts/bulk-update", func(w http.ResponseWriter, r *http.Request) {
		var body map[string]any
		want := map[string]any{
			"account_ids": []any{float64(12), float64(13)}, "group_ids": []any{},
			"extra": map[string]any{"privacy_mode": "training_off"},
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil || !reflect.DeepEqual(body, want) || written.Swap(true) {
			t.Errorf("want one ordered batch with explicit empty membership and no mapping, got %v, %v", body, err)
		}
		fmt.Fprint(w, `{"code":0,"data":{"updated":2}}`)
	})
	svc := accountConfigService(t, mux)
	got, err := svc.ApplyAccountConfiguration(context.Background(), relayplanning.ApplyAccountConfigurationRequest{
		ProviderID: 7, Platform: "openai", BaselineAccountID: 11, TargetAccountIDs: []int64{13, 12, 13},
		CopyGroups: true, IgnoreKeys: []string{"model_mapping"},
		ExpectedGroupIDs: map[int64][]int64{11: {}, 12: {41}, 13: {42}},
	})
	if err != nil {
		t.Fatal(err)
	}
	if len(got.Results) != 2 || !got.Results[0].Applied || got.Results[1].Applied ||
		!reflect.DeepEqual(got.Results[1].Diff.DifferingKeys, []string{"group_ids"}) {
		t.Fatalf("expected a partial copy after read-back, got %+v", got.Results)
	}
}
