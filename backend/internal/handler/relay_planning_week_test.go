package handler

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"reflect"
	"testing"

	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayplanning"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/gin-gonic/gin"
)

func TestRelayPlanningWeekUsageSeparatesMemberAndRelayIDs(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	// Both IDs exist in both systems, but point at opposite people.
	a := client.User.Create().SetUsername("first").SetEmail("first@example.com").SetAuthSource("ldap").SaveX(ctx)
	b := client.User.Create().SetUsername("second").SetEmail("second@example.com").SetAuthSource("ldap").SaveX(ctx)
	a.Update().SetRelayUserID(b.ID).SaveX(ctx)
	b.Update().SetRelayUserID(a.ID).SaveX(ctx)
	client.User.Create().SetUsername("third").SetEmail("third@example.com").SetAuthSource("ldap").SetRelayUserID(999).SaveX(ctx)
	cost, zero := 12.50, 0.0
	provider := &relayPlanningSearchProvider{usage: map[int64]relay.TeamUserUsageStats{
		int64(b.ID): {UserID: int64(b.ID), RangeActualCost: &cost},
		int64(a.ID): {UserID: int64(a.ID), RangeActualCost: &zero, TotalActualCost: 88},
		999:         {UserID: 999, TotalActualCost: 99},
	}}
	service := relayplanning.NewService(client, relayPlanningResolverFunc(func(context.Context, int) (relay.Provider, error) { return provider, nil }), nil)
	router := gin.New()
	router.GET("/week-usage", NewRelayPlanningHandler(service).WeekUsage)
	for _, tc := range []struct {
		query, keyBy string
		items        map[int]float64
	}{
		{"&key_by=user_id", "user_id", map[int]float64{a.ID: cost, b.ID: 0}},
		{"", "", map[int]float64{b.ID: cost, a.ID: 0, 999: 99}},
	} {
		rec := httptest.NewRecorder()
		router.ServeHTTP(rec, httptest.NewRequest(http.MethodGet, "/week-usage?provider_id=7"+tc.query, nil))
		var payload struct {
			Data struct {
				KeyBy string          `json:"key_by"`
				Items map[int]float64 `json:"items"`
			}
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &payload); err != nil {
			t.Fatal(err)
		}
		if rec.Code != 200 || !reflect.DeepEqual(payload.Data.Items, tc.items) || payload.Data.KeyBy != tc.keyBy {
			t.Errorf("query %q got HTTP %d %v, want %q %v", tc.query, rec.Code, payload.Data, tc.keyBy, tc.items)
		}
	}
}
