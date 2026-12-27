package accountquota

import (
	"encoding/json"
	"math"
	"testing"

	"github.com/ai-efficiency/backend/ent"
)

func TestStoredQuotaReadingsDistinguishUnknownFromZero(t *testing.T) {
	for _, tc := range []struct {
		name  string
		raw   map[string]any
		known bool
	}{
		{"missing", map[string]any{}, false},
		{"null", map[string]any{"used_percent": nil, "available": nil}, false},
		{"wrong type", map[string]any{"used_percent": "0", "available": "0"}, false},
		{"invalid json number", map[string]any{"used_percent": json.Number("bad"), "available": json.Number("bad")}, false},
		{"negative", map[string]any{"used_percent": -1, "available": -1}, false},
		{"nonfinite", map[string]any{"used_percent": math.NaN(), "available": math.Inf(1)}, false},
		{"explicit zero", map[string]any{"used_percent": 0.0, "available": json.Number("0")}, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			tc.raw["window_seconds"] = 18000
			windows := []map[string]any{{"window_seconds": 604800, "used_percent": 12.5}, tc.raw}
			row := observationFromRow(&ent.AccountQuotaObservation{Windows: windows, ResetCreditSnapshot: tc.raw})
			result := observationFromMap(map[string]any{"observed_at": "2026-01-01T00:00:00Z", "windows": windows, "reset_credits": tc.raw})
			for source, got := range map[string]*Observation{"row": &row, "result": result} {
				if got == nil || len(got.Windows) == 0 || got.Windows[0].UsedPercent != 12.5 {
					t.Fatalf("%s lost valid window: %+v", source, got)
				}
				if (len(got.Windows) == 2) != tc.known || (got.ResetCredits != nil) != tc.known {
					t.Errorf("%s windows = %+v, credits = %+v, expected known = %v", source, got.Windows, got.ResetCredits, tc.known)
				}
			}
		})
	}
	if got := resetCreditsFromMap(map[string]any{"available": 0.5}); got != nil {
		t.Fatalf("fractional credits reported as %+v", got)
	}
}
