package handler

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"

	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

func TestAccountConfigurationGroupReview(t *testing.T) {
	origin := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == "GET" && r.URL.Path == "/api/v1/admin/groups" {
			fmt.Fprint(w, `{"code":0,"data":{"items":[{"id":41,"platform":"composite","status":"active"}],"pages":1}}`)
			return
		}
		if r.Method != "GET" || r.URL.Path != "/api/v1/admin/accounts" {
			t.Errorf("unexpected request during review or rejected copy: %s %s", r.Method, r.URL.Path)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		fmt.Fprint(w, `{"code":0,"data":{"items":[
			{"id":11,"platform":"openai","group_ids":[41,42],"extra":{"privacy_mode":"training_off"}},
			{"id":12,"platform":"openai","group_ids":[42,41],"extra":{"privacy_mode":"training_off"}},
			{"id":13,"platform":"openai","group_ids":[41,42]}
		],"pages":1}}`)
	}))
	defer origin.Close()
	provider := relay.NewSub2apiProvider(origin.Client(), origin.URL+"/v1", "", "", zap.NewNop())
	provider.(interface{ SetAdminAPIKey(string) }).SetAdminAPIKey("test-admin-key")
	h := NewRelayPlanningHandler(relayplanning.NewService(nil, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) {
		return provider, nil
	}), nil))
	router := gin.New()
	router.GET("/account-configurations", h.ListAccountConfigurations)
	router.POST("/account-configurations/apply", h.ApplyAccountConfiguration)

	for _, req := range []*http.Request{
		httptest.NewRequest("GET", "/account-configurations?provider_id=7&platform=composite&baseline_account_id=99", nil),
		httptest.NewRequest("POST", "/account-configurations/apply", strings.NewReader(`{"provider_id":7,"platform":"composite","baseline_account_id":99,"target_account_ids":[12]}`)),
	} {
		w := httptest.NewRecorder()
		router.ServeHTTP(w, req)
		if w.Code != http.StatusConflict {
			t.Errorf("%s without group copy: missing Composite baseline returned %d, want conflict", req.Method, w.Code)
		}
	}

	for query, status := range map[string]int{
		"&baseline_account_id=99&copy_groups=true": http.StatusConflict,
		"&baseline_account_id=99":                  http.StatusUnprocessableEntity,
		"&copy_groups=invalid":                     http.StatusBadRequest,
		"&groups_only=true":                        http.StatusUnprocessableEntity,
	} {
		w := httptest.NewRecorder()
		router.ServeHTTP(w, httptest.NewRequest("GET", "/account-configurations?provider_id=7&platform=openai"+query, nil))
		if w.Code != status {
			t.Errorf("review %s: got %d, want %d", query, w.Code, status)
		}
	}

	for _, tc := range []struct {
		query                    string
		wantGroups, wantSettings bool
	}{
		{"", false, true},
		{"&copy_groups=true", true, true},
		{"&copy_groups=true&groups_only=true", true, false},
		{"&copy_groups=true&ignore_keys=extra.privacy_mode", true, false},
	} {
		t.Run("compare"+tc.query, func(t *testing.T) {
			w := httptest.NewRecorder()
			router.ServeHTTP(w, httptest.NewRequest("GET", "/account-configurations?provider_id=7&platform=openai&baseline_account_id=11"+tc.query, nil))
			var body struct {
				Data relayplanning.AccountConfigurationPage `json:"data"`
			}
			if err := json.Unmarshal(w.Body.Bytes(), &body); err != nil || w.Code != 200 || len(body.Data.Items) != 3 {
				t.Fatalf("invalid comparison: %d %s", w.Code, w.Body)
			}
			items := body.Data.Items
			if !items[0].Diff.Matches || items[1].Diff.Matches == tc.wantGroups ||
				slices.Contains(items[1].Diff.DifferingKeys, "group_ids") != tc.wantGroups ||
				items[2].Diff.Matches == tc.wantSettings {
				t.Fatalf("unexpected comparison: %s", w.Body)
			}
		})
	}

	for name, snapshot := range map[string]string{
		"changed baseline": `{"11":[42,41],"12":[42,41]}`,
		"changed target":   `{"11":[41,42],"12":[43]}`,
		"missing target":   `{"11":[41,42]}`,
		"missing review":   `null`,
	} {
		t.Run(name, func(t *testing.T) {
			body := `{"provider_id":7,"platform":"openai","baseline_account_id":11,"target_account_ids":[12],"copy_groups":true,"expected_group_ids":` + snapshot + `}`
			w := httptest.NewRecorder()
			router.ServeHTTP(w, httptest.NewRequest("POST", "/account-configurations/apply", strings.NewReader(body)))
			if w.Code != http.StatusConflict {
				t.Fatalf("stale review = %d %s, want conflict", w.Code, w.Body)
			}
		})
	}
}
