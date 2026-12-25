package teamusage

import (
	"context"
	"encoding/json"
	"errors"
	"reflect"
	"testing"

	"github.com/ai-efficiency/backend/internal/kirocredits"
	"github.com/ai-efficiency/backend/internal/relay"
)

type peerOverviewStub struct {
	scope                         *PeerScope
	scopeErr, verifyErr, tokenErr error
	probes, checks, reads         int
	batch                         func([]kirocredits.UserRef, kirocredits.Params) kirocredits.TeamCredits
}

func (s *peerOverviewStub) PeerScope(_ context.Context, id int) (*PeerScope, error) {
	s.probes++
	if id != 1 {
		return nil, ErrPeerScopeDenied
	}
	return s.scope, s.scopeErr
}

func (s *peerOverviewStub) VerifyPeerScope(_ context.Context, id int, scope *PeerScope) error {
	s.checks++
	if id != 1 || scope != s.scope {
		return ErrPeerScopeDenied
	}
	return s.verifyErr
}

func (s *peerOverviewStub) PeerTokens(_ context.Context, scope *PeerScope, _ OverviewParams) (map[int64]int64, error) {
	s.reads++
	if scope != s.scope {
		return nil, ErrPeerScopeDenied
	}
	return map[int64]int64{101: 0, 102: 51, 999: 88}, s.tokenErr
}

func (s *peerOverviewStub) Batch(_ context.Context, refs []kirocredits.UserRef, window kirocredits.Params) kirocredits.TeamCredits {
	s.reads++
	if s.batch != nil {
		return s.batch(refs, window)
	}
	return kirocredits.TeamCredits{}
}

func TestPeerOverviewProjectsOnlyAuthorizedNumericTotals(t *testing.T) {
	source := &peerOverviewStub{scope: &PeerScope{Members: []PeerMember{
		{UserID: 1, RelayUserID: 101, DisplayName: "One"},
		{UserID: 2, RelayUserID: 102, DisplayName: "Two"},
		{UserID: 3, RelayUserID: 103, DisplayName: "Three"},
		{UserID: 4, RelayUserID: 104, DisplayName: "Four"},
		{UserID: 5, RelayUserID: 105, DisplayName: "Five"},
	}}}
	service := NewPeerOverview(source, source)
	window := OverviewParams{StartDate: "2026-03-01", EndDate: "2026-03-30", Timezone: "America/New_York", Granularity: "day"}
	source.batch = func(refs []kirocredits.UserRef, p kirocredits.Params) kirocredits.TeamCredits {
		if len(refs) != 5 || p.StartDate != window.StartDate || p.EndDate != window.EndDate || p.Timezone != window.Timezone || p.Granularity != "day" {
			t.Fatalf("batch mismatch: %+v, %+v", refs, p)
		}
		for i, ref := range refs {
			if ref.UserID != i+1 || ref.RelayUserID != 101+int64(i) {
				t.Fatalf("ref[%d] = %+v", i, ref)
			}
		}
		return kirocredits.TeamCredits{Available: true, Partial: true, Users: []kirocredits.UserCredits{
			{UserID: 99, RelayUserID: 999, KeyFound: true, Credits: 99},
			{UserID: 2, RelayUserID: 102, KeyFound: true, Credits: 3.25, Requests: 27},
			{UserID: 1, RelayUserID: 101, KeyFound: true, Credits: 0},
			{UserID: 3, RelayUserID: 103, KeyFound: true, Credits: 1, Partial: true},
			{UserID: 4, RelayUserID: 104, KeyFound: false},
			{UserID: 5, RelayUserID: 105, KeyFound: true, Error: "timeout"},
			{UserID: 6, RelayUserID: 105, KeyFound: true, Credits: 42},
		}}
	}
	members, err := service.Members(context.Background(), 1, window)
	if err != nil {
		t.Fatal(err)
	}
	credits, err := service.Credits(context.Background(), 1, window)
	if err != nil {
		t.Fatal(err)
	}
	if source.probes != 2 || source.checks != 2 || source.reads != 2 {
		t.Fatal("both projections must be separately authorized and rechecked")
	}
	wantMembers := `[{"user_id":1,"display_name":"One","is_self":true,"total_tokens":0},{"user_id":2,"display_name":"Two","is_self":false,"total_tokens":51},{"user_id":3,"display_name":"Three","is_self":false,"total_tokens":null},{"user_id":4,"display_name":"Four","is_self":false,"total_tokens":null},{"user_id":5,"display_name":"Five","is_self":false,"total_tokens":null}]`
	wantCredits := `[{"user_id":1,"credits":0},{"user_id":2,"credits":3.25},{"user_id":3,"credits":null},{"user_id":4,"credits":null},{"user_id":5,"credits":null}]`
	for want, v := range map[string]any{wantMembers: members, wantCredits: credits} {
		if data, err := json.Marshal(v); err != nil || string(data) != want {
			t.Fatalf("unexpected peer response %s (%v)", data, err)
		}
	}
}

func TestPeerOverviewRechecksAndFailsClosed(t *testing.T) {
	ctx := context.Background()
	window := OverviewParams{StartDate: "2026-05-01", EndDate: "2026-05-01", Granularity: "hour"}
	source := &peerOverviewStub{scope: &PeerScope{Members: []PeerMember{{UserID: 1, RelayUserID: 101}}}, scopeErr: ErrPeerScopeDenied}
	service := NewPeerOverview(source, source)
	check := func(want error) {
		t.Helper()
		if rows, err := service.Members(ctx, 1, window); rows != nil || !errors.Is(err, want) {
			t.Fatalf("members %+v err=%v", rows, err)
		}
		if rows, err := service.Credits(ctx, 1, window); rows != nil || !errors.Is(err, want) {
			t.Fatalf("credits %+v err=%v", rows, err)
		}
	}
	check(ErrPeerScopeDenied)
	if source.reads != 0 || source.checks != 0 {
		t.Fatal("read before authorization")
	}
	source.scopeErr = nil
	source.verifyErr = ErrMemberSnapshotExpired
	check(ErrMemberSnapshotExpired)
	if source.reads != 2 || source.checks != 2 {
		t.Fatal("scope verification skipped")
	}
	source.verifyErr = nil
	source.tokenErr = errors.New("upstream unavailable")
	rows, err := service.Members(ctx, 1, window)
	if err != nil || len(rows) != 1 || !rows[0].IsSelf || rows[0].TotalTokens != nil {
		t.Fatalf("members %+v err=%v", rows, err)
	}
	credits, err := service.Credits(ctx, 1, window)
	if err != nil || !reflect.DeepEqual(credits, []PeerCreditRow{{UserID: 1}}) {
		t.Fatalf("credits %+v err=%v", credits, err)
	}
}

func TestPeerOverviewValidatesBothReadsBeforeResolvingDirectory(t *testing.T) {
	source := &peerOverviewStub{}
	service := NewPeerOverview(source, source)
	for _, window := range []OverviewParams{
		{StartDate: "2026-03-01", EndDate: "2026-03-31", Granularity: "day", Timezone: "America/New_York"},
		{StartDate: "2026-03-01", EndDate: "2026-03-02", Granularity: "hour"},
		{StartDate: "2026-02-30", EndDate: "2026-03-01", Granularity: "day"},
		{StartDate: "2026-02-23", EndDate: "2026-03-01", Granularity: "day", Timezone: "unknown-zone"},
	} {
		if _, err := service.Members(context.Background(), 1, window); !errors.Is(err, ErrInvalidOverviewParams) {
			t.Fatalf("members: %v", err)
		}
		if _, err := service.Credits(context.Background(), 1, window); !errors.Is(err, ErrInvalidOverviewParams) {
			t.Fatalf("credits: %v", err)
		}
	}
	if source.probes != 0 {
		t.Fatal("invalid range reached directory")
	}
}

func TestPeerOverviewDayCreditsForHourlyTokenView(t *testing.T) {
	source := &peerOverviewStub{scope: &PeerScope{Members: []PeerMember{{UserID: 1, RelayUserID: 101}}}}
	source.batch = func(_ []kirocredits.UserRef, params kirocredits.Params) kirocredits.TeamCredits {
		if params.Granularity != "day" || params.StartDate != "2026-05-01" || params.EndDate != "2026-05-01" || params.Timezone != "Asia/Shanghai" {
			t.Errorf("expected daily credit total, got %+v", params)
		}
		return kirocredits.TeamCredits{}
	}
	_, err := NewPeerOverview(source, source).Credits(t.Context(), 1, OverviewParams{StartDate: "2026-05-01", EndDate: "2026-05-01", Timezone: "Asia/Shanghai", Granularity: "hour"})
	if err != nil || source.reads != 1 {
		t.Fatalf("unexpected credits read: count=%d err=%v", source.reads, err)
	}
}

func TestPeerOverviewCurrentRosterFiltersBothSourcesAndRejectsMidReadTransfer(t *testing.T) {
	f := newPeerFixture(t)
	actor, _ := f.person(t, "actor", "alpha")
	other, member := f.person(t, "other", "alpha")
	outside, _ := f.person(t, "outside", "child")
	selfID, otherID := int64(*actor.RelayUserID), int64(*other.RelayUserID)
	f.provider.trendPoints = map[int64][]relay.UsageTrendPoint{
		selfID:                      {},
		otherID:                     {{TotalTokens: int64Ptr(50)}},
		int64(*outside.RelayUserID): {{TotalTokens: int64Ptr(500)}},
	}
	credits := &peerOverviewStub{batch: func(refs []kirocredits.UserRef, _ kirocredits.Params) kirocredits.TeamCredits {
		if len(refs) != 2 || refs[0].UserID != actor.ID || refs[1].UserID != other.ID {
			t.Fatalf("invalid credits roster: %v", refs)
		}
		member.Update().SetDepartmentExternalID("child").SaveX(t.Context())
		return kirocredits.TeamCredits{Available: true, Users: []kirocredits.UserCredits{{UserID: other.ID, RelayUserID: otherID, Credits: 42, KeyFound: true}}}
	}}
	svc := NewPeerOverview(f.Service, credits)
	params := OverviewParams{StartDate: "2026-06-01", EndDate: "2026-06-07", Granularity: "day", Timezone: "Asia/Shanghai"}
	rows, err := svc.Members(t.Context(), actor.ID, params)
	if err != nil || len(rows) != 2 || !rows[0].IsSelf || rows[1].UserID != other.ID || rows[1].TotalTokens == nil || *rows[1].TotalTokens != 50 ||
		!reflect.DeepEqual(f.provider.trendRequestUserIDs, []int64{selfID, otherID}) {
		t.Fatalf("unexpected roster: %+v, err=%v, requested=%v", rows, err, f.provider.trendRequestUserIDs)
	}
	if result, err := svc.Credits(t.Context(), actor.ID, params); !errors.Is(err, ErrMemberSnapshotExpired) || result != nil {
		t.Fatalf("released data across transfer: %+v, %v", result, err)
	}
	rows, err = svc.Members(t.Context(), actor.ID, params)
	if err != nil || len(rows) != 1 || !rows[0].IsSelf || f.provider.listUsersCalls != 1 {
		t.Fatalf("expected only self after transfer and one directory fetch, got %+v, %v, reads=%d", rows, err, f.provider.listUsersCalls)
	}
}
