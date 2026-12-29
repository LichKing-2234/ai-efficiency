package workitems

import (
	"testing"

	"github.com/ai-efficiency/backend/internal/usersetup"
)

func TestAccessSetupCountsOnlyActionableGapsAlongsidePausedCredentials(t *testing.T) {
	group := func(status, state string) usersetup.GroupCredentialSummary {
		return usersetup.GroupCredentialSummary{Availability: status, Credential: usersetup.GroupCredentialState{State: state}}
	}
	provider := func(groups ...usersetup.GroupCredentialSummary) usersetup.ProviderSummary {
		return usersetup.ProviderSummary{Groups: groups}
	}
	paused := group("inactive", "existing_hidden")
	active := group("active", "existing_hidden")
	gap := group("active", "missing")
	for _, tc := range []struct {
		name      string
		providers []usersetup.ProviderSummary
		want      int
	}{
		{"paused key and available gap", []usersetup.ProviderSummary{provider(paused, gap)}, 1},
		{"gap on another provider", []usersetup.ProviderSummary{provider(gap), provider(paused)}, 1},
		{"other provider ready", []usersetup.ProviderSummary{provider(gap, paused), provider(active)}, 0},
		{"ready first", []usersetup.ProviderSummary{provider(active, gap, paused)}, 0},
		{"legacy ready", []usersetup.ProviderSummary{provider(group("", "existing_hidden"), gap)}, 0},
		{"legacy gap", []usersetup.ProviderSummary{provider(paused, group("", "missing"))}, 1},
		{"only paused key", []usersetup.ProviderSummary{provider(paused)}, 0},
		{"only paused missing", []usersetup.ProviderSummary{provider(group("inactive", "missing"))}, 1},
		{"only paused groups", []usersetup.ProviderSummary{provider(paused, group("inactive", "missing"))}, 0},
		{"unknown availability", []usersetup.ProviderSummary{provider(paused, group("unknown", "missing"))}, 0},
		{"no groups", nil, 1},
	} {
		t.Run(tc.name, func(t *testing.T) {
			resp := &usersetup.ListProvidersResponse{Providers: tc.providers}
			svc := NewService(nil, nil, fakeProviderLister{resp: resp})
			got, err := svc.countAIAccessSetup(t.Context(), 1)
			if err != nil || got != tc.want {
				t.Fatalf("count = %d, error = %v, want %d", got, err, tc.want)
			}
		})
	}
}
