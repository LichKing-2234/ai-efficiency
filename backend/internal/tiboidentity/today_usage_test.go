package tiboidentity

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestParseUsageOptIn(t *testing.T) {
	for _, test := range []struct {
		extra   string
		valid   bool
		include bool
	}{
		{"", true, false},
		{`,"include_usage":false`, true, false},
		{`,"include_usage":true`, true, true},
		{`,"include_usage":null`, false, false},
		{`,"include_usage":"true"`, false, false},
		{`,"user_id":123`, false, false},
		{`,"timezone":"UTC"`, false, false},
	} {
		body := strings.NewReader(`{"tenant":"fixture","userid":"sender","identity_assertion":"proof"` + test.extra + "}")
		r := httptest.NewRequest(http.MethodPost, Path, body)
		r.Header.Set("Content-Type", "application/json")
		parsed, ok := parseRequest(httptest.NewRecorder(), r)
		if ok != test.valid || parsed.includeUsage != test.include {
			t.Fatalf("extra fields %q: valid=%t usage=%t", test.extra, ok, parsed.includeUsage)
		}
	}
}

func TestTodayUsageUnavailableAcrossConfiguredDayBoundary(t *testing.T) {
	zone, err := time.LoadLocation("Asia/Shanghai")
	if err != nil {
		t.Fatal(err)
	}
	cfg := Config{UsageLocation: zone}
	for _, test := range []struct{ at, date string }{
		{"2026-07-15T15:59:59Z", "2026-07-15"},
		{"2026-07-15T16:00:00Z", "2026-07-16"},
	} {
		at, err := time.Parse(time.RFC3339, test.at)
		if err != nil {
			t.Fatal(err)
		}
		got, err := json.Marshal(cfg.unavailableUsage(at))
		if err != nil {
			t.Fatal(err)
		}
		want := `{"status":"unavailable","date":"` + test.date + `","timezone":"Asia/Shanghai"}`
		if string(got) != want {
			t.Fatalf("unavailable usage at %s = %s, want %s", test.at, got, want)
		}
	}
	if result := (Config{}).unavailableUsage(time.Now()); result != (todaySummary{Status: "unavailable"}) {
		t.Fatalf("unexpected usage without a configured timezone: %+v", result)
	}
}
