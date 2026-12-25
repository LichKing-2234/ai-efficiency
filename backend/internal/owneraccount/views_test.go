package owneraccount

import (
	"encoding/json"
	"reflect"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

func TestQuotaViewsMarkUnknownResetCreditsWithoutChangingMutationFacts(t *testing.T) {
	expiry := time.Date(2099, 1, 1, 0, 0, 0, 0, time.UTC)
	for _, tc := range []struct {
		name     string
		reset    *relay.OwnerAccountResetCredits
		unknown  bool
		count    int
		expiries []string
	}{
		{"absent", nil, true, 0, []string{}},
		{"unverified", &relay.OwnerAccountResetCredits{IncompleteExpiry: true}, true, 0, []string{}},
		{"confirmed empty", &relay.OwnerAccountResetCredits{}, false, 0, []string{}},
		{"one verified plus missing details", &relay.OwnerAccountResetCredits{Available: 1, ExpiresAt: []time.Time{expiry}, IncompleteExpiry: true}, true, 1, []string{"2099-01-01T00:00:00Z"}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			credits := &relay.OwnerAccountCredits{Unlimited: true}
			account := relay.OwnerAccount{Credits: credits, ResetCredits: tc.reset}
			quota := &relay.OpenAIQuota{Credits: credits, ResetCredits: tc.reset}
			for _, view := range []QuotaView{*quotaViewFromAccount(account), quotaViewFromObservation(quota, false)} {
				raw, err := json.Marshal(view)
				if err != nil {
					t.Fatal(err)
				}
				var fields map[string]any
				if err := json.Unmarshal(raw, &fields); err != nil {
					t.Fatal(err)
				}
				if fields["reset_credits_unknown"] != tc.unknown || !view.CodexCreditsUnlimited || view.ResetCreditsRemaining != tc.count {
					t.Errorf("quota = %s, unknown = %v", raw, tc.unknown)
				}
			}
			want := map[string]any{"reset_credits_remaining": tc.count, "reset_credit_expiries": tc.expiries}
			if got := quotaObservationResult(quota); !reflect.DeepEqual(got, want) {
				t.Errorf("mutation observation changed: %+v", got)
			}
		})
	}
}
