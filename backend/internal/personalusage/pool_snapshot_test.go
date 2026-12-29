package personalusage

import (
	"context"
	"encoding/json"
	"errors"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

type snapshotPoolProvider struct {
	*poolContextProviderStub
	usage, live atomic.Int32
	denied      bool
	originErr   error
}

func (p *snapshotPoolProvider) ReadGroupOAuthPoolUsage(context.Context, []int64) (relay.UserUsageGroupPoolUsageState, error) {
	p.usage.Add(1)
	return p.pool, p.originErr
}
func (p *snapshotPoolProvider) ReadUserConcurrency(context.Context) (json.RawMessage, error) {
	p.live.Add(1)
	return json.RawMessage(`{"7":{"user_id":7,"current_in_use":2}}`), nil
}
func (p *snapshotPoolProvider) ListAllowedGroupsForUser(ctx context.Context, id int64) ([]relay.Group, error) {
	if p.denied {
		return nil, nil
	}
	return p.poolContextProviderStub.ListAllowedGroupsForUser(ctx, id)
}

func snapshotFixture(t *testing.T) (*Service, *snapshotPoolProvider, Request, *time.Time) {
	t.Helper()
	service, _, userID, clock := createPersonalUsageFixture(t, true)
	now := clock()
	service.poolCache.now = func() time.Time { return now }
	p := &snapshotPoolProvider{poolContextProviderStub: newPoolContextStub()}
	service.resolver.(*providerResolverStub).provider = p
	provider := service.client.RelayProvider.Query().OnlyX(t.Context())
	service.client.RelayGroupMapping.Create().SetProviderID(provider.ID).SetDepartmentExternalID("dept-alpha").SetPlatform("openai").SetGroupIds([]int64{42}).SaveX(t.Context())
	return service, p, poolContextRequest(userID), &now
}

func TestPoolSnapshotDefersDirectoryAndReusesAggregate(t *testing.T) {
	s, p, req, clock := snapshotFixture(t)
	req.PoolView = PoolSnapshot
	first, err := s.GroupPoolUsage(t.Context(), req)
	if err != nil || first.PoolUsageFreshness.LivePending || !first.PoolUsageFreshness.DetailsDeferred || len(first.PoolUsage.Groups) != 1 || first.PoolUsage.UserConcurrency == nil || p.loadCount() != 0 {
		t.Fatalf("cold snapshot: %+v, %v", first, err)
	}
	*clock = clock.Add(2 * time.Minute)
	p.pool.Groups[0].AverageWeeklyUtilization = 20
	previous, err := s.GroupPoolUsage(t.Context(), req)
	if err != nil || !previous.PoolUsageFreshness.LivePending || previous.PoolUsageFreshness.CacheStatus != "stale" || previous.PoolUsage.Groups[0].AverageWeeklyUtilization != 13.8 || p.usage.Load() != 1 || p.live.Load() != 1 || previous.PoolUsage.UserConcurrency != nil || len(previous.PoolUsage.Groups[0].Members) != 0 {
		t.Fatalf("snapshot waited for live data or mixed projections: %+v, %v", previous, err)
	}
	req.PoolView = PoolLive
	live, err := s.GroupPoolUsage(t.Context(), req)
	if err != nil || live.PoolUsage.Groups[0].AverageWeeklyUtilization != 20 || live.PoolUsage.UserConcurrency == nil || p.usage.Load() != 2 || p.live.Load() != 2 || p.loadCount() != 0 {
		t.Fatalf("live update: %+v, %v", live, err)
	}
	req.PoolView = PoolDetails
	details, err := s.GroupPoolUsage(t.Context(), req)
	if err != nil || len(details.PoolUsage.Groups[0].Members) != 2 || p.loadCount() != 1 || p.live.Load() != 2 || p.usage.Load() != 2 {
		t.Fatalf("details: %+v, %v", details, err)
	}
	p.denied = true
	withdrawn, err := s.GroupPoolUsage(t.Context(), req)
	if err != nil || len(withdrawn.PoolUsage.Groups) != 0 {
		t.Fatalf("withdrawn access showed previous details: %+v, %v", withdrawn, err)
	}
}

func TestPoolSnapshotRespectsExpiryAndOriginErrors(t *testing.T) {
	s, p, req, clock := snapshotFixture(t)
	req.PoolView = PoolSnapshot
	if _, err := s.GroupPoolUsage(t.Context(), req); err != nil {
		t.Fatal(err)
	}
	*clock = clock.Add(17 * time.Minute)
	p.originErr = errors.New("upstream unavailable")
	got, err := s.GroupPoolUsage(t.Context(), req)
	if err != nil || got.PoolUsage.Status != "unavailable" || len(got.PoolUsage.Groups) > 0 || got.PoolUsageFreshness.LivePending || p.usage.Load() != 2 {
		t.Fatalf("expired response: %+v, %v", got, err)
	}
}

func TestPoolSnapshotClearsOnNewBindingAndForbiddenRefresh(t *testing.T) {
	s, p, req, clock := snapshotFixture(t)
	req.PoolView = PoolSnapshot
	if _, err := s.GroupPoolUsage(t.Context(), req); err != nil {
		t.Fatal(err)
	}
	*clock = clock.Add(2 * time.Minute)
	req.PoolView = PoolLive
	p.originErr = relay.ErrUsageForbidden
	v, err := s.GroupPoolUsage(t.Context(), req)
	if err != nil || v.PoolUsage.Status != "unavailable" || len(v.PoolUsage.Groups) != 0 {
		t.Fatal("denied live read used stale pool data")
	}
	s.client.User.UpdateOneID(req.UserID).SetRelayUserID(8).ExecX(t.Context())
	req.PoolView = PoolSnapshot
	p.originErr = nil
	p.pool.Groups[0].AverageWeeklyUtilization = 7
	v, err = s.GroupPoolUsage(t.Context(), req)
	if err != nil || v.PoolUsageFreshness.LivePending || len(v.PoolUsage.Groups) != 1 || v.PoolUsage.Groups[0].AverageWeeklyUtilization != 7 {
		t.Fatal("previous binding's aggregate reused")
	}
}
