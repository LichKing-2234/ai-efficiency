package relayplanning

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

type agedPlanningStore struct {
	*planningFactsStore
	age time.Duration
}

func (s *agedPlanningStore) LeaseTTL(_ context.Context, key string) (time.Duration, error) {
	ttl, ok := s.ttl(key)
	if !ok {
		return 0, errors.New("no timestamp")
	}
	return ttl - s.age, nil
}

type watchedRenewalProvider struct {
	*repairProvider
	groupsSeen, profilesSeen int
	started, release         chan struct{}
}

func (p *watchedRenewalProvider) ListPlatformGroups(ctx context.Context) ([]relay.Group, error) {
	p.groupsSeen++
	return p.repairProvider.ListPlatformGroups(ctx)
}

func (p *watchedRenewalProvider) ListUserRelationships(ctx context.Context) ([]relay.UserRelationship, error) {
	p.profilesSeen++
	return p.repairProvider.ListUserRelationships(ctx)
}

func (p *watchedRenewalProvider) AssignSubscriptionForUserWithOperationKey(context.Context, int64, int64, int, string) error {
	panic("renewal cannot create")
}
func (p *watchedRenewalProvider) ExtendSubscriptionForUserWithOperationKey(context.Context, int64, int64, int, string) error {
	panic("renewal needs reviewed ID")
}
func (p *watchedRenewalProvider) ExtendSubscriptionByIDWithOperationKey(context.Context, int64, int, string) error {
	if p.started != nil {
		select {
		case p.started <- struct{}{}:
			<-p.release
		default:
			return errors.New("duplicate dispatch")
		}
	}
	return nil
}

func TestRenewalUsesOnlyRecentFactsAndNeverAuthorizesFromCache(t *testing.T) {
	ctx := context.Background()
	f, base := newRepairFixture(t)
	for i := range base.subscriptions {
		base.subscriptions[i].ExpiresAt = time.Now().Add(time.Hour)
	}
	p := &watchedRenewalProvider{repairProvider: base}
	store := &agedPlanningStore{planningFactsStore: newPlanningFactsStore(), age: time.Second * 10}
	cache, err := NewCache(store, CacheOptions{Namespace: "short-renewal"})
	if err != nil {
		t.Fatal(err)
	}
	s := NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil).WithCache(cache)
	if _, err := s.ListMappings(ctx, f.mapping.ProviderID); err != nil {
		t.Fatal(err)
	}
	count := func(want int) {
		t.Helper()
		if p.groupsSeen != want || p.profilesSeen != want {
			t.Fatalf("group/profile reads %d/%d, want %d", p.groupsSeen, p.profilesSeen, want)
		}
	}
	count(1)
	read := func(refresh bool) *MappingRenewalPreview {
		t.Helper()
		preview, err := s.PreviewMappingRenewal(ctx, f.mapping.ID, MappingRenewalPreviewRequest{Refresh: refresh})
		if err != nil {
			t.Fatal(err)
		}
		return preview
	}
	first := read(false)
	if first.ObservedAt.IsZero() || first.GeneratedAt.Sub(first.ObservedAt) < store.age {
		t.Fatal("preview must display time of reused facts")
	}
	count(1)
	store.age = 16 * time.Second
	second := read(false)
	count(2)
	if second.RelationshipFingerprint != first.RelationshipFingerprint {
		t.Fatal("cached facts changed relationship fingerprint")
	}
	store.age = 10 * time.Second
	if fresh := read(true); fresh.ObservedAt.Before(first.GeneratedAt) {
		t.Fatal("force-refresh returned old observation")
	}
	count(3)
	selected := MappingRenewalReviewedMember{UserID: f.dave.ID, TargetGroupID: 101, PlannedAction: "extend"}
	_, err = s.ExecuteMappingRenewal(ctx, f.mapping.ID, MappingRenewalExecuteRequest{
		RenewalDays: 365, OperationKey: "recent-facts", Members: []MappingRenewalReviewedMember{selected}, ExpectedRelationshipFingerprint: first.RelationshipFingerprint})
	if err != nil {
		t.Fatal(err)
	}
	count(5)
}

func TestRenewalRejectsSecondConfirmWhileFirstIsWriting(t *testing.T) {
	ctx := context.Background()
	f, base := newRepairFixture(t)
	for i := range base.subscriptions {
		base.subscriptions[i].ExpiresAt = time.Now().Add(time.Hour)
	}
	p := &watchedRenewalProvider{repairProvider: base, started: make(chan struct{}, 1), release: make(chan struct{})}
	s := NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
	preview, err := s.PreviewMappingRenewal(ctx, f.mapping.ID, MappingRenewalPreviewRequest{})
	if err != nil {
		t.Fatal(err)
	}
	req := MappingRenewalExecuteRequest{RenewalDays: 365, OperationKey: "single-click", Members: []MappingRenewalReviewedMember{{UserID: f.dave.ID, TargetGroupID: 101, PlannedAction: "extend"}}, ExpectedRelationshipFingerprint: preview.RelationshipFingerprint}
	done := make(chan error, 1)
	go func() { _, err := s.ExecuteMappingRenewal(ctx, f.mapping.ID, req); done <- err }()
	select {
	case <-p.started:
	case err := <-done:
		t.Fatalf("first request unexpectedly finished %v", err)
	case <-time.After(3 * time.Second):
		close(p.release)
		<-done
		t.Fatal("extension did not start")
	}
	duplicate := make(chan error, 1)
	go func() { _, err := s.ExecuteMappingRenewal(ctx, f.mapping.ID, req); duplicate <- err }()
	select {
	case second := <-duplicate:
		close(p.release)
		if err := <-done; err != nil || second == nil || len(p.started) != 0 {
			t.Fatalf("first %v second %v", err, second)
		}
	case <-time.After(time.Second):
		close(p.release)
		<-done
		<-duplicate
		t.Fatal("duplicate did not fail fast")
	}
}

func TestRenewalBlockedByInterruptedRepair(t *testing.T) {
	f, p := newRepairFixture(t)
	req := repairRequest(t, f, "remove")
	p.failRemoval = true
	ctx := context.Background()
	if _, err := f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); err == nil {
		t.Fatal("expected interrupted repair")
	}
	_, err := f.service.PreviewMappingRenewal(ctx, f.mapping.ID, MappingRenewalPreviewRequest{})
	var active *ActiveRelationshipOperationError
	if !errors.As(err, &active) {
		t.Fatalf("expected ongoing operation, got %v", err)
	}
}
