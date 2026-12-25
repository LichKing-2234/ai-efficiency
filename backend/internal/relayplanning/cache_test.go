package relayplanning

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"reflect"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/internal/readcache"
	"github.com/ai-efficiency/backend/internal/relay"
)

// planningFactsStore is a minimal readcache.Store with optional deletions and
// injectable failures for exercising cache fallbacks.
type planningFactsStore struct {
	mu        sync.Mutex
	values    map[string][]byte
	ttls      map[string]time.Duration
	getErr    error
	setErr    error
	deleteErr error
	deleted   []string
}

func newPlanningFactsStore() *planningFactsStore {
	return &planningFactsStore{values: map[string][]byte{}, ttls: map[string]time.Duration{}}
}

func (s *planningFactsStore) Get(ctx context.Context, key string) ([]byte, error) {
	if err := ctx.Err(); err != nil {
		return nil, err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.getErr != nil {
		return nil, s.getErr
	}
	value, ok := s.values[key]
	if !ok {
		return nil, readcache.ErrMiss
	}
	return append([]byte(nil), value...), nil
}

func (s *planningFactsStore) Set(ctx context.Context, key string, value []byte, ttl time.Duration) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.setErr != nil {
		return s.setErr
	}
	s.values[key] = append([]byte(nil), value...)
	s.ttls[key] = ttl
	return nil
}

func (s *planningFactsStore) TryAcquireLease(context.Context, string, string, time.Duration) (bool, error) {
	return false, nil
}

func (s *planningFactsStore) LeaseTTL(context.Context, string) (time.Duration, error) {
	return 0, readcache.ErrMiss
}

func (s *planningFactsStore) ReleaseLease(context.Context, string, string) (bool, error) {
	return false, nil
}

func (s *planningFactsStore) Delete(ctx context.Context, key string) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.deleteErr != nil {
		return s.deleteErr
	}
	delete(s.values, key)
	delete(s.ttls, key)
	s.deleted = append(s.deleted, key)
	return nil
}

func (s *planningFactsStore) put(key string, value []byte) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.values[key] = append([]byte(nil), value...)
}

func (s *planningFactsStore) value(key string) ([]byte, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	value, ok := s.values[key]
	return append([]byte(nil), value...), ok
}

func (s *planningFactsStore) ttl(key string) (time.Duration, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	ttl, ok := s.ttls[key]
	return ttl, ok
}

func (s *planningFactsStore) deletedKeys() []string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]string(nil), s.deleted...)
}

func (s *planningFactsStore) setGetError(err error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.getErr = err
}

func (s *planningFactsStore) setSetError(err error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.setErr = err
}

type planningFactsTestResolver func(context.Context, int) (relay.Provider, error)

func (f planningFactsTestResolver) Resolve(ctx context.Context, providerID int) (relay.Provider, error) {
	return f(ctx, providerID)
}

// planningFactsTestProvider implements only the provider facts read surfaces the
// planning cache touches; the embedded nil Provider satisfies the remaining
// relay.Provider methods.
type planningFactsTestProvider struct {
	relay.Provider
	mu                sync.Mutex
	groups            []relay.Group
	groupErr          error
	groupReads        int
	groupStarted      chan struct{}
	groupRelease      <-chan struct{}
	relationships     []relay.UserRelationship
	relationshipErr   error
	relationshipReads int
	accounts          map[string][]relay.Account
	accountErrors     map[string]error
	accountReads      map[string]int
}

type planningFactsReadCounts struct {
	groups        int
	relationships int
	accounts      map[string]int
}

func (p *planningFactsTestProvider) ListPlatformGroups(ctx context.Context) ([]relay.Group, error) {
	p.mu.Lock()
	p.groupReads++
	groups := append([]relay.Group(nil), p.groups...)
	err := p.groupErr
	started := p.groupStarted
	release := p.groupRelease
	p.mu.Unlock()
	if started != nil {
		select {
		case started <- struct{}{}:
		default:
		}
	}
	if release != nil {
		select {
		case <-release:
		case <-ctx.Done():
			return nil, ctx.Err()
		}
	}
	return groups, err
}

func (p *planningFactsTestProvider) ListUserRelationships(context.Context) ([]relay.UserRelationship, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.relationshipReads++
	if p.relationshipErr != nil {
		return nil, p.relationshipErr
	}
	relationships := make([]relay.UserRelationship, len(p.relationships))
	for index, relationship := range p.relationships {
		relationships[index] = relay.UserRelationship{
			User:          relationship.User,
			Subscriptions: append([]relay.UserSubscription(nil), relationship.Subscriptions...),
		}
	}
	return relationships, nil
}

func (p *planningFactsTestProvider) ListAccountsForPlatform(_ context.Context, platform string) ([]relay.Account, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.accountReads == nil {
		p.accountReads = map[string]int{}
	}
	p.accountReads[platform]++
	if err := p.accountErrors[platform]; err != nil {
		return nil, err
	}
	return append([]relay.Account(nil), p.accounts[platform]...), nil
}

func (p *planningFactsTestProvider) setGroups(groups []relay.Group, err error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.groups = append([]relay.Group(nil), groups...)
	p.groupErr = err
}

func (p *planningFactsTestProvider) setGroupsGate(started chan struct{}, release <-chan struct{}) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.groupStarted = started
	p.groupRelease = release
}

func (p *planningFactsTestProvider) setRelationships(relationships []relay.UserRelationship, err error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.relationships = relationships
	p.relationshipErr = err
}

func (p *planningFactsTestProvider) setAccounts(platform string, accounts []relay.Account, err error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.accounts == nil {
		p.accounts = map[string][]relay.Account{}
	}
	if p.accountErrors == nil {
		p.accountErrors = map[string]error{}
	}
	p.accounts[platform] = append([]relay.Account(nil), accounts...)
	p.accountErrors[platform] = err
}

func (p *planningFactsTestProvider) readCounts() planningFactsReadCounts {
	p.mu.Lock()
	defer p.mu.Unlock()
	accounts := make(map[string]int, len(p.accountReads))
	for platform, reads := range p.accountReads {
		accounts[platform] = reads
	}
	return planningFactsReadCounts{groups: p.groupReads, relationships: p.relationshipReads, accounts: accounts}
}

func newCachedFactsService(t *testing.T) (*planningFactsStore, *Cache, *planningFactsTestProvider, *Service) {
	t.Helper()
	store := newPlanningFactsStore()
	cache, err := NewCache(store, CacheOptions{Namespace: "relay-planning"})
	if err != nil {
		t.Fatalf("NewCache() error = %v", err)
	}
	provider := &planningFactsTestProvider{}
	service := NewService(nil, planningFactsTestResolver(func(context.Context, int) (relay.Provider, error) {
		return provider, nil
	}), nil).WithCache(cache)
	return store, cache, provider, service
}

func waitForPlanningFactsWarmIdle(t *testing.T, service *Service) {
	t.Helper()
	deadline := time.Now().Add(2 * time.Second)
	for {
		service.factsWarmMu.Lock()
		running := service.factsWarmRunning
		service.factsWarmMu.Unlock()
		if !running {
			return
		}
		if time.Now().After(deadline) {
			t.Fatal("background provider facts warm did not finish")
		}
		time.Sleep(time.Millisecond)
	}
}

func planningFactsKeyDigest(payload string) string {
	digest := sha256.Sum256([]byte(payload))
	return hex.EncodeToString(digest[:])
}

func TestRelayPlanningCacheRejectsInvalidConstruction(t *testing.T) {
	store := newPlanningFactsStore()
	if _, err := NewCache(nil, CacheOptions{Namespace: "relay-planning"}); err == nil {
		t.Fatal("NewCache(nil store) error = nil, want required store error")
	}
	for _, namespace := range []string{"", "relay planning", "bad:namespace", strings.Repeat("a", 64)} {
		if _, err := NewCache(store, CacheOptions{Namespace: namespace}); err == nil {
			t.Fatalf("NewCache(namespace %q) error = nil, want validation error", namespace)
		}
	}
	cache, err := NewCache(store, CacheOptions{Namespace: " relay-planning "})
	if err != nil {
		t.Fatalf("NewCache() error = %v", err)
	}
	if cache.namespace != "relay-planning" {
		t.Fatalf("cache namespace = %q, want trimmed relay-planning", cache.namespace)
	}
}

func TestRelayPlanningCacheRoundTripsFactsWithVersionedKeysAndTTLs(t *testing.T) {
	ctx := context.Background()
	store := newPlanningFactsStore()
	cache, err := NewCache(store, CacheOptions{Namespace: "relay-planning"})
	if err != nil {
		t.Fatalf("NewCache() error = %v", err)
	}

	groups := []relay.Group{
		{ID: 10, Name: "Group Alpha", Platform: "openai", Status: "active"},
		{ID: 11, Name: "Group Beta", Platform: "openai", Status: "inactive"},
	}
	expiresAt := time.Date(2027, time.January, 2, 3, 4, 5, 0, time.UTC)
	relationships := []relay.UserRelationship{{
		User: relay.User{ID: 41, Username: "alice", Email: "alice@example.com"},
		Subscriptions: []relay.UserSubscription{{
			ID: 5, UserID: 41, GroupID: 0, Status: "active", ExpiresAt: expiresAt,
			Group: &relay.Group{ID: 55, Name: "Group Gamma", Platform: "openai"},
		}},
	}}
	accounts := []relay.Account{{
		ID: 62, Name: "Account Alpha", Platform: "openai", Type: "oauth", Status: "active", Schedulable: true, PlanType: "plus",
		GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 10, Priority: 1}},
	}}

	cache.writeGroups(ctx, 7, groups)
	cache.writeRelationships(ctx, 7, relationships)
	cache.writeAccounts(ctx, 7, " OpenAI ", accounts)

	wantGroupsKey := "relay-planning:relayplanning:groups:v1:" + planningFactsKeyDigest(`{"schema_version":1,"kind":"groups","provider_id":7}`)
	wantRelationshipsKey := "relay-planning:relayplanning:relationships:v1:" + planningFactsKeyDigest(`{"schema_version":1,"kind":"relationships","provider_id":7}`)
	wantAccountsKey := "relay-planning:relayplanning:accounts:v1:" + planningFactsKeyDigest(`{"schema_version":1,"kind":"accounts","provider_id":7,"platform":"openai"}`)
	if got := cache.groupsKey(7); got != wantGroupsKey {
		t.Fatalf("groups key = %q, want %q", got, wantGroupsKey)
	}
	if got := cache.relationshipsKey(7); got != wantRelationshipsKey {
		t.Fatalf("relationships key = %q, want %q", got, wantRelationshipsKey)
	}
	if got := cache.accountsKey(7, "OpenAI"); got != wantAccountsKey {
		t.Fatalf("accounts key = %q, want %q", got, wantAccountsKey)
	}

	for key, wantTTL := range map[string]time.Duration{
		wantGroupsKey:        providerGroupsCacheTTL,
		wantRelationshipsKey: providerRelationshipsCacheTTL,
		wantAccountsKey:      providerAccountsCacheTTL,
	} {
		ttl, ok := store.ttl(key)
		if !ok || ttl != wantTTL {
			t.Fatalf("TTL for %q = %v (present=%v), want %v", key, ttl, ok, wantTTL)
		}
	}

	gotGroups, ok := cache.readGroups(ctx, 7)
	if !ok || !reflect.DeepEqual(gotGroups, groups) {
		t.Fatalf("readGroups() = %#v (ok=%v), want %#v", gotGroups, ok, groups)
	}
	gotRelationships, ok := cache.readRelationships(ctx, 7)
	if !ok || len(gotRelationships) != 1 {
		t.Fatalf("readRelationships() = %#v (ok=%v), want one relationship", gotRelationships, ok)
	}
	gotRelationship := gotRelationships[0]
	if gotRelationship.User.ID != 41 || gotRelationship.User.Email != "alice@example.com" || len(gotRelationship.Subscriptions) != 1 {
		t.Fatalf("cached relationship = %#v, want alice and one subscription", gotRelationship)
	}
	subscription := gotRelationship.Subscriptions[0]
	if subscription.Group == nil || subscription.Group.ID != 55 || !subscription.ExpiresAt.Equal(expiresAt) {
		t.Fatalf("cached subscription = %#v, want Group 55 and preserved expiry", subscription)
	}
	gotAccounts, ok := cache.readAccounts(ctx, 7, "openai")
	if !ok || !reflect.DeepEqual(gotAccounts, accounts) {
		t.Fatalf("readAccounts() = %#v (ok=%v), want %#v", gotAccounts, ok, accounts)
	}
	if got, ok := cache.readAccounts(ctx, 7, "OPENAI "); !ok || !reflect.DeepEqual(got, accounts) {
		t.Fatalf("normalized platform readAccounts() = %#v (ok=%v), want cached accounts", got, ok)
	}
	if _, ok := cache.readAccounts(ctx, 7, "anthropic"); ok {
		t.Fatal("readAccounts(provider 7, anthropic) hit an unrelated platform key")
	}
	if _, ok := cache.readAccounts(ctx, 8, "openai"); ok {
		t.Fatal("readAccounts(provider 8, openai) hit an unrelated provider key")
	}

	store.put(wantGroupsKey, []byte("{broken"))
	if _, ok := cache.readGroups(ctx, 7); ok {
		t.Fatal("readGroups() accepted malformed cached payload")
	}
}

func TestRelayPlanningCacheLoadsProviderFactsOnceThenServesCache(t *testing.T) {
	ctx := context.Background()
	_, cache, provider, service := newCachedFactsService(t)
	provider.setGroups([]relay.Group{
		{ID: 10, Name: "Group Alpha", Platform: "openai"},
		{ID: 11, Name: "Group Beta", Platform: "openai"},
	}, nil)
	provider.setRelationships([]relay.UserRelationship{{
		User: relay.User{ID: 41, Username: "alice", Email: "alice@example.com"},
		Subscriptions: []relay.UserSubscription{{
			ID: 5, UserID: 41, Status: "active",
			Group: &relay.Group{ID: 55, Name: "Group Gamma", Platform: "openai"},
		}},
	}}, nil)
	provider.setAccounts("openai", []relay.Account{{
		ID: 62, Name: "Account Alpha", Platform: "openai",
		GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 10, Priority: 1}},
	}}, nil)
	provider.setAccounts("anthropic", []relay.Account{{ID: 63, Name: "Account Beta", Platform: "anthropic"}}, nil)

	groups, err := service.loadProviderGroups(ctx, 7, provider, false)
	if err != nil || len(groups) != 2 {
		t.Fatalf("first loadProviderGroups() = %#v, %v; want two groups", groups, err)
	}
	groupsAgain, err := service.loadProviderGroups(ctx, 7, provider, false)
	if err != nil || !reflect.DeepEqual(groupsAgain, groups) {
		t.Fatalf("second loadProviderGroups() = %#v, %v; want cached %#v", groupsAgain, err, groups)
	}

	snapshot, err := service.loadProviderRelationshipSnapshot(ctx, 7, provider, false)
	if err != nil || snapshot.byUserID[41].Subscriptions[0].GroupID != 55 {
		t.Fatalf("first loadProviderRelationshipSnapshot() = %#v, %v; want normalized GroupID 55", snapshot, err)
	}
	snapshotAgain, err := service.loadProviderRelationshipSnapshot(ctx, 7, provider, false)
	if err != nil || snapshotAgain.byUserID[41].Subscriptions[0].GroupID != 55 {
		t.Fatalf("second loadProviderRelationshipSnapshot() = %#v, %v; want rebuilt snapshot with GroupID 55", snapshotAgain, err)
	}

	accounts, err := service.loadProviderAccounts(ctx, 7, provider, "openai", false)
	if err != nil || len(accounts) != 1 || accounts[0].ID != 62 {
		t.Fatalf("first loadProviderAccounts() = %#v, %v; want Account 62", accounts, err)
	}
	accountsAgain, err := service.loadProviderAccounts(ctx, 7, provider, " OpenAI ", false)
	if err != nil || !reflect.DeepEqual(accountsAgain, accounts) {
		t.Fatalf("normalized second loadProviderAccounts() = %#v, %v; want cached %#v", accountsAgain, err, accounts)
	}
	accountsAnthropic, err := service.loadProviderAccounts(ctx, 7, provider, "anthropic", false)
	if err != nil || len(accountsAnthropic) != 1 || accountsAnthropic[0].ID != 63 {
		t.Fatalf("separate platform loadProviderAccounts() = %#v, %v; want Account 63", accountsAnthropic, err)
	}

	counts := provider.readCounts()
	if counts.groups != 1 || counts.relationships != 1 {
		t.Fatalf("provider reads = groups:%d relationships:%d, want 1/1", counts.groups, counts.relationships)
	}
	if want := map[string]int{"openai": 1, "anthropic": 1}; !reflect.DeepEqual(counts.accounts, want) {
		t.Fatalf("account reads = %#v, want %#v", counts.accounts, want)
	}
	if _, ok := cache.readGroups(ctx, 7); !ok {
		t.Fatal("groups cache entry was not populated")
	}
}

func TestRelayPlanningCacheBypassReadsFreshAndRefreshesCache(t *testing.T) {
	ctx := context.Background()
	_, _, provider, service := newCachedFactsService(t)
	provider.setGroups([]relay.Group{{ID: 10, Name: "Group Cached", Platform: "openai"}}, nil)
	provider.setRelationships([]relay.UserRelationship{{
		User:          relay.User{ID: 41, Username: "alice", Email: "alice@example.com"},
		Subscriptions: []relay.UserSubscription{{ID: 5, UserID: 41, GroupID: 10, Status: "active"}},
	}}, nil)
	provider.setAccounts("openai", []relay.Account{{ID: 62, Name: "Account Cached", Platform: "openai"}}, nil)

	if _, err := service.loadProviderGroups(ctx, 7, provider, false); err != nil {
		t.Fatalf("warm groups error = %v", err)
	}
	if _, err := service.loadProviderRelationshipSnapshot(ctx, 7, provider, false); err != nil {
		t.Fatalf("warm relationships error = %v", err)
	}
	if _, err := service.loadProviderAccounts(ctx, 7, provider, "openai", false); err != nil {
		t.Fatalf("warm accounts error = %v", err)
	}

	provider.setGroups([]relay.Group{{ID: 11, Name: "Group Fresh", Platform: "openai"}}, nil)
	provider.setRelationships([]relay.UserRelationship{{
		User:          relay.User{ID: 41, Username: "alice", Email: "alice@example.com"},
		Subscriptions: []relay.UserSubscription{{ID: 5, UserID: 41, GroupID: 77, Status: "active"}},
	}}, nil)
	provider.setAccounts("openai", []relay.Account{{ID: 99, Name: "Account Fresh", Platform: "openai"}}, nil)

	cachedGroups, err := service.loadProviderGroups(ctx, 7, provider, false)
	if err != nil || cachedGroups[0].ID != 10 {
		t.Fatalf("non-bypass groups = %#v, %v; want cached Group 10", cachedGroups, err)
	}

	freshGroups, err := service.loadProviderGroups(ctx, 7, provider, true)
	if err != nil || freshGroups[0].ID != 11 {
		t.Fatalf("bypass groups = %#v, %v; want fresh Group 11", freshGroups, err)
	}
	freshSnapshot, err := service.loadProviderRelationshipSnapshot(ctx, 7, provider, true)
	if err != nil || freshSnapshot.byUserID[41].Subscriptions[0].GroupID != 77 {
		t.Fatalf("bypass relationships = %#v, %v; want fresh GroupID 77", freshSnapshot, err)
	}
	freshAccounts, err := service.loadProviderAccounts(ctx, 7, provider, "openai", true)
	if err != nil || freshAccounts[0].ID != 99 {
		t.Fatalf("bypass accounts = %#v, %v; want fresh Account 99", freshAccounts, err)
	}

	before := provider.readCounts()
	refreshedGroups, err := service.loadProviderGroups(ctx, 7, provider, false)
	if err != nil || refreshedGroups[0].ID != 11 {
		t.Fatalf("post-bypass cached groups = %#v, %v; want refreshed Group 11", refreshedGroups, err)
	}
	refreshedSnapshot, err := service.loadProviderRelationshipSnapshot(ctx, 7, provider, false)
	if err != nil || refreshedSnapshot.byUserID[41].Subscriptions[0].GroupID != 77 {
		t.Fatalf("post-bypass cached relationships = %#v, %v; want refreshed GroupID 77", refreshedSnapshot, err)
	}
	refreshedAccounts, err := service.loadProviderAccounts(ctx, 7, provider, "openai", false)
	if err != nil || refreshedAccounts[0].ID != 99 {
		t.Fatalf("post-bypass cached accounts = %#v, %v; want refreshed Account 99", refreshedAccounts, err)
	}
	if after := provider.readCounts(); !reflect.DeepEqual(after, before) {
		t.Fatalf("post-bypass cached reads hit provider: counts %+v -> %+v", before, after)
	}
}

func TestRelayPlanningCacheDoesNotCacheProviderErrors(t *testing.T) {
	ctx := context.Background()
	t.Run("groups", func(t *testing.T) {
		store, cache, provider, service := newCachedFactsService(t)
		provider.setGroups(nil, errors.New("synthetic groups failure"))
		if _, err := service.loadProviderGroups(ctx, 7, provider, false); err == nil {
			t.Fatal("loadProviderGroups() error = nil, want provider error")
		}
		if _, ok := store.value(cache.groupsKey(7)); ok {
			t.Fatal("failed groups read was cached")
		}
		provider.setGroups([]relay.Group{{ID: 10, Name: "Group Alpha", Platform: "openai"}}, nil)
		groups, err := service.loadProviderGroups(ctx, 7, provider, false)
		if err != nil || len(groups) != 1 {
			t.Fatalf("recovered loadProviderGroups() = %#v, %v; want one group", groups, err)
		}
		if counts := provider.readCounts(); counts.groups != 2 {
			t.Fatalf("group reads = %d, want 2", counts.groups)
		}
	})
	t.Run("relationships", func(t *testing.T) {
		store, cache, provider, service := newCachedFactsService(t)
		provider.setRelationships(nil, errors.New("synthetic relationships failure"))
		if _, err := service.loadProviderRelationshipSnapshot(ctx, 7, provider, false); err == nil {
			t.Fatal("loadProviderRelationshipSnapshot() error = nil, want provider error")
		}
		if _, ok := store.value(cache.relationshipsKey(7)); ok {
			t.Fatal("failed relationships read was cached")
		}
		provider.setRelationships([]relay.UserRelationship{{
			User:          relay.User{ID: 41, Username: "alice"},
			Subscriptions: []relay.UserSubscription{{ID: 5, UserID: 41, GroupID: 10, Status: "active"}},
		}}, nil)
		snapshot, err := service.loadProviderRelationshipSnapshot(ctx, 7, provider, false)
		if err != nil || snapshot.byUserID[41].User.ID != 41 {
			t.Fatalf("recovered loadProviderRelationshipSnapshot() = %#v, %v; want alice", snapshot, err)
		}
		if counts := provider.readCounts(); counts.relationships != 2 {
			t.Fatalf("relationship reads = %d, want 2", counts.relationships)
		}
	})
	t.Run("accounts", func(t *testing.T) {
		store, cache, provider, service := newCachedFactsService(t)
		provider.setAccounts("openai", nil, errors.New("synthetic accounts failure"))
		if _, err := service.loadProviderAccounts(ctx, 7, provider, "openai", false); err == nil {
			t.Fatal("loadProviderAccounts() error = nil, want provider error")
		}
		if _, ok := store.value(cache.accountsKey(7, "openai")); ok {
			t.Fatal("failed accounts read was cached")
		}
		provider.setAccounts("openai", []relay.Account{{ID: 62, Name: "Account Alpha", Platform: "openai"}}, nil)
		accounts, err := service.loadProviderAccounts(ctx, 7, provider, "openai", false)
		if err != nil || len(accounts) != 1 {
			t.Fatalf("recovered loadProviderAccounts() = %#v, %v; want one account", accounts, err)
		}
		if counts := provider.readCounts(); counts.accounts["openai"] != 2 {
			t.Fatalf("account reads = %#v, want 2 for openai", counts.accounts)
		}
	})
}

func TestRelayPlanningCacheFallsBackWhenStoreFails(t *testing.T) {
	ctx := context.Background()
	store, _, provider, service := newCachedFactsService(t)
	provider.setGroups([]relay.Group{{ID: 10, Name: "Group Alpha", Platform: "openai"}}, nil)
	provider.setRelationships([]relay.UserRelationship{{
		User:          relay.User{ID: 41, Username: "alice"},
		Subscriptions: []relay.UserSubscription{{ID: 5, UserID: 41, GroupID: 10, Status: "active"}},
	}}, nil)
	provider.setAccounts("openai", []relay.Account{{ID: 62, Name: "Account Alpha", Platform: "openai"}}, nil)

	store.setGetError(errors.New("redis get failed"))
	store.setSetError(errors.New("redis set failed"))

	groups, err := service.loadProviderGroups(ctx, 7, provider, false)
	if err != nil || len(groups) != 1 || groups[0].ID != 10 {
		t.Fatalf("loadProviderGroups() with failing store = %#v, %v; want live Group 10", groups, err)
	}
	snapshot, err := service.loadProviderRelationshipSnapshot(ctx, 7, provider, false)
	if err != nil || snapshot.byUserID[41].User.ID != 41 {
		t.Fatalf("loadProviderRelationshipSnapshot() with failing store = %#v, %v; want live alice", snapshot, err)
	}
	accounts, err := service.loadProviderAccounts(ctx, 7, provider, "openai", false)
	if err != nil || len(accounts) != 1 || accounts[0].ID != 62 {
		t.Fatalf("loadProviderAccounts() with failing store = %#v, %v; want live Account 62", accounts, err)
	}
}

func TestRelayPlanningCacheInvalidationRefreshesOnlyAffectedFacts(t *testing.T) {
	ctx := context.Background()
	store := newPlanningFactsStore()
	cache, err := NewCache(store, CacheOptions{Namespace: "relay-planning"})
	if err != nil {
		t.Fatalf("NewCache() error = %v", err)
	}
	provider7 := &planningFactsTestProvider{}
	provider8 := &planningFactsTestProvider{}
	providers := map[int]relay.Provider{7: provider7, 8: provider8}
	service := NewService(nil, planningFactsTestResolver(func(_ context.Context, providerID int) (relay.Provider, error) {
		provider := providers[providerID]
		if provider == nil {
			return nil, fmt.Errorf("provider %d not found", providerID)
		}
		return provider, nil
	}), nil).WithCache(cache)

	provider7.setGroups([]relay.Group{{ID: 10, Name: "Group Old", Platform: "openai"}}, nil)
	provider7.setRelationships([]relay.UserRelationship{{
		User:          relay.User{ID: 41, Username: "alice", Email: "alice@example.com"},
		Subscriptions: []relay.UserSubscription{{ID: 5, UserID: 41, GroupID: 10, Status: "active"}},
	}}, nil)
	provider7.setAccounts("openai", []relay.Account{{ID: 62, Name: "Account OpenAI Old", Platform: "openai"}}, nil)
	provider7.setAccounts("anthropic", []relay.Account{{ID: 63, Name: "Account Anthropic Old", Platform: "anthropic"}}, nil)
	provider8.setGroups([]relay.Group{{ID: 20, Name: "Group Eight Old", Platform: "openai"}}, nil)
	provider8.setAccounts("openai", []relay.Account{{ID: 65, Name: "Account Eight Old", Platform: "openai"}}, nil)

	if _, err := service.loadProviderGroups(ctx, 7, provider7, false); err != nil {
		t.Fatalf("warm provider 7 groups error = %v", err)
	}
	if _, err := service.loadProviderRelationshipSnapshot(ctx, 7, provider7, false); err != nil {
		t.Fatalf("warm provider 7 relationships error = %v", err)
	}
	if _, err := service.loadProviderAccounts(ctx, 7, provider7, "openai", false); err != nil {
		t.Fatalf("warm provider 7 openai accounts error = %v", err)
	}
	if _, err := service.loadProviderAccounts(ctx, 7, provider7, "anthropic", false); err != nil {
		t.Fatalf("warm provider 7 anthropic accounts error = %v", err)
	}
	if _, err := service.loadProviderGroups(ctx, 8, provider8, false); err != nil {
		t.Fatalf("warm provider 8 groups error = %v", err)
	}
	if _, err := service.loadProviderAccounts(ctx, 8, provider8, "openai", false); err != nil {
		t.Fatalf("warm provider 8 openai accounts error = %v", err)
	}

	provider7.setGroups([]relay.Group{{ID: 11, Name: "Group Fresh", Platform: "openai"}}, nil)
	provider7.setRelationships([]relay.UserRelationship{{
		User:          relay.User{ID: 41, Username: "alice", Email: "alice@example.com"},
		Subscriptions: []relay.UserSubscription{{ID: 5, UserID: 41, GroupID: 77, Status: "active"}},
	}}, nil)
	provider7.setAccounts("openai", []relay.Account{{ID: 64, Name: "Account OpenAI Fresh", Platform: "openai"}}, nil)
	provider7.setAccounts("anthropic", []relay.Account{{ID: 66, Name: "Account Anthropic Fresh", Platform: "anthropic"}}, nil)
	provider8.setGroups([]relay.Group{{ID: 21, Name: "Group Eight Fresh", Platform: "openai"}}, nil)
	provider8.setAccounts("openai", []relay.Account{{ID: 67, Name: "Account Eight Fresh", Platform: "openai"}}, nil)

	canceled, cancel := context.WithCancel(context.Background())
	cancel()
	service.invalidateProviderFacts(canceled, 7, "OpenAI")

	groups, err := service.loadProviderGroups(ctx, 7, provider7, false)
	if err != nil || groups[0].ID != 11 {
		t.Fatalf("provider 7 groups after invalidation = %#v, %v; want fresh Group 11", groups, err)
	}
	snapshot, err := service.loadProviderRelationshipSnapshot(ctx, 7, provider7, false)
	if err != nil || snapshot.byUserID[41].Subscriptions[0].GroupID != 77 {
		t.Fatalf("provider 7 relationships after invalidation = %#v, %v; want fresh GroupID 77", snapshot, err)
	}
	openaiAccounts, err := service.loadProviderAccounts(ctx, 7, provider7, "openai", false)
	if err != nil || openaiAccounts[0].ID != 64 {
		t.Fatalf("provider 7 openai accounts after invalidation = %#v, %v; want fresh Account 64", openaiAccounts, err)
	}
	anthropicAccounts, err := service.loadProviderAccounts(ctx, 7, provider7, "anthropic", false)
	if err != nil || anthropicAccounts[0].ID != 63 {
		t.Fatalf("provider 7 anthropic accounts after invalidation = %#v, %v; want cached Account 63", anthropicAccounts, err)
	}
	provider8Groups, err := service.loadProviderGroups(ctx, 8, provider8, false)
	if err != nil || provider8Groups[0].ID != 20 {
		t.Fatalf("provider 8 groups after invalidation = %#v, %v; want cached Group 20", provider8Groups, err)
	}
	provider8Accounts, err := service.loadProviderAccounts(ctx, 8, provider8, "openai", false)
	if err != nil || provider8Accounts[0].ID != 65 {
		t.Fatalf("provider 8 openai accounts after invalidation = %#v, %v; want cached Account 65", provider8Accounts, err)
	}

	counts7 := provider7.readCounts()
	if counts7.groups != 2 || counts7.relationships != 2 || counts7.accounts["openai"] != 2 || counts7.accounts["anthropic"] != 1 {
		t.Fatalf("provider 7 reads = %+v, want groups 2, relationships 2, openai accounts 2, anthropic accounts 1", counts7)
	}
	counts8 := provider8.readCounts()
	if counts8.groups != 1 || counts8.accounts["openai"] != 1 {
		t.Fatalf("provider 8 reads = %+v, want groups 1, openai accounts 1", counts8)
	}
	deleted := map[string]bool{}
	for _, key := range store.deletedKeys() {
		deleted[key] = true
	}
	for _, want := range []string{cache.groupsKey(7), cache.relationshipsKey(7), cache.accountsKey(7, "openai")} {
		if !deleted[want] {
			t.Fatalf("deleted keys = %v, want %q deleted", deleted, want)
		}
	}
	for _, untouched := range []string{cache.accountsKey(7, "anthropic"), cache.groupsKey(8), cache.accountsKey(8, "openai")} {
		if deleted[untouched] {
			t.Fatalf("deleted keys = %v, must not delete %q", deleted, untouched)
		}
	}
}

func TestRelayPlanningCacheInvalidationToleratesStoreWithoutDelete(t *testing.T) {
	store := newPlanningFactsStore()
	cache, err := NewCache(struct{ readcache.Store }{Store: store}, CacheOptions{Namespace: "relay-planning"})
	if err != nil {
		t.Fatalf("NewCache() error = %v", err)
	}
	service := NewService(nil, nil, nil).WithCache(cache)
	service.invalidateProviderFacts(context.Background(), 7, "openai")
}

func TestRelayPlanningWarmPopulatesCacheWithinCooldown(t *testing.T) {
	ctx := context.Background()
	_, cache, provider, service := newCachedFactsService(t)
	now := time.Date(2026, time.December, 17, 8, 0, 0, 0, time.UTC)
	service.now = func() time.Time { return now }
	provider.setGroups([]relay.Group{{ID: 10, Name: "Group Alpha", Platform: "openai"}}, nil)
	provider.setRelationships([]relay.UserRelationship{{
		User:          relay.User{ID: 41, Username: "alice", Email: "alice@example.com"},
		Subscriptions: []relay.UserSubscription{{ID: 5, UserID: 41, GroupID: 10, Status: "active"}},
	}}, nil)
	provider.setAccounts("openai", []relay.Account{{ID: 62, Name: "Account Alpha", Platform: "openai"}}, nil)
	provider.setAccounts("anthropic", []relay.Account{{ID: 63, Name: "Account Beta", Platform: "anthropic"}}, nil)

	mappings := []Mapping{
		{ID: 1, ProviderID: 7, Platform: "openai"},
		{ID: 2, ProviderID: 7, Platform: " OpenAI "},
		{ID: 3, ProviderID: 7, Platform: "anthropic"},
		{ID: 4, ProviderID: 0, Platform: "openai"},
	}
	service.WarmProviderFacts(context.Background(), mappings)
	waitForPlanningFactsWarmIdle(t, service)

	firstCounts := provider.readCounts()
	wantFirst := planningFactsReadCounts{groups: 1, relationships: 1, accounts: map[string]int{"openai": 1, "anthropic": 1}}
	if !reflect.DeepEqual(firstCounts, wantFirst) {
		t.Fatalf("first warm reads = %+v, want %+v", firstCounts, wantFirst)
	}
	if _, ok := cache.readGroups(ctx, 7); !ok {
		t.Fatal("warm did not populate the groups cache entry")
	}
	if _, ok := cache.readRelationships(ctx, 7); !ok {
		t.Fatal("warm did not populate the relationships cache entry")
	}
	if _, ok := cache.readAccounts(ctx, 7, "openai"); !ok {
		t.Fatal("warm did not populate the openai accounts cache entry")
	}
	if _, ok := cache.readAccounts(ctx, 7, "anthropic"); !ok {
		t.Fatal("warm did not populate the anthropic accounts cache entry")
	}

	cache.invalidateProviderFacts(ctx, 7, "openai", "anthropic")
	service.WarmProviderFacts(context.Background(), mappings)
	waitForPlanningFactsWarmIdle(t, service)
	if counts := provider.readCounts(); !reflect.DeepEqual(counts, firstCounts) {
		t.Fatalf("warm within cooldown re-read provider: counts %+v -> %+v", firstCounts, counts)
	}

	now = now.Add(providerFactsWarmCooldown + time.Second)
	service.WarmProviderFacts(context.Background(), mappings)
	waitForPlanningFactsWarmIdle(t, service)
	wantAfterCooldown := planningFactsReadCounts{groups: 2, relationships: 2, accounts: map[string]int{"openai": 2, "anthropic": 2}}
	if counts := provider.readCounts(); !reflect.DeepEqual(counts, wantAfterCooldown) {
		t.Fatalf("warm after cooldown reads = %+v, want %+v", counts, wantAfterCooldown)
	}
}

func TestRelayPlanningWarmSkipsWhileAnotherWarmRuns(t *testing.T) {
	_, _, provider, service := newCachedFactsService(t)
	now := time.Date(2026, time.December, 17, 8, 0, 0, 0, time.UTC)
	service.now = func() time.Time { return now }
	started := make(chan struct{}, 1)
	release := make(chan struct{})
	provider.setGroupsGate(started, release)
	provider.setGroups([]relay.Group{{ID: 10, Name: "Group Alpha", Platform: "openai"}}, nil)
	provider.setRelationships([]relay.UserRelationship{{
		User:          relay.User{ID: 41, Username: "alice"},
		Subscriptions: []relay.UserSubscription{{ID: 5, UserID: 41, GroupID: 10, Status: "active"}},
	}}, nil)
	provider.setAccounts("openai", []relay.Account{{ID: 62, Name: "Account Alpha", Platform: "openai"}}, nil)

	mappings := []Mapping{{ProviderID: 7, Platform: "openai"}}
	service.WarmProviderFacts(context.Background(), mappings)
	select {
	case <-started:
	case <-time.After(2 * time.Second):
		close(release)
		t.Fatal("first warm did not start reading provider groups")
	}
	// The cooldown no longer blocks this request, so only the single-flight
	// guard can keep it from launching a second warm.
	now = now.Add(providerFactsWarmCooldown + time.Second)
	service.WarmProviderFacts(context.Background(), mappings)
	close(release)
	waitForPlanningFactsWarmIdle(t, service)

	counts := provider.readCounts()
	if counts.groups != 1 || counts.relationships != 1 || counts.accounts["openai"] != 1 {
		t.Fatalf("reads while another warm was running = %+v, want single warm reads", counts)
	}
}

func TestRelayPlanningWarmNoopWithoutCacheOrProvider(t *testing.T) {
	provider := &planningFactsTestProvider{}
	provider.setGroups([]relay.Group{{ID: 10, Name: "Group Alpha", Platform: "openai"}}, nil)
	serviceWithoutCache := NewService(nil, planningFactsTestResolver(func(context.Context, int) (relay.Provider, error) {
		return provider, nil
	}), nil)
	serviceWithoutCache.WarmProviderFacts(context.Background(), []Mapping{{ProviderID: 7, Platform: "openai"}})
	if counts := provider.readCounts(); counts.groups != 0 {
		t.Fatalf("warm without cache read provider: %+v", counts)
	}

	store := newPlanningFactsStore()
	cache, err := NewCache(store, CacheOptions{Namespace: "relay-planning"})
	if err != nil {
		t.Fatalf("NewCache() error = %v", err)
	}
	serviceWithFailingResolver := NewService(nil, planningFactsTestResolver(func(context.Context, int) (relay.Provider, error) {
		return nil, errors.New("synthetic resolve failure")
	}), nil).WithCache(cache)
	serviceWithFailingResolver.WarmProviderFacts(context.Background(), []Mapping{{ProviderID: 7, Platform: "openai"}})
	waitForPlanningFactsWarmIdle(t, serviceWithFailingResolver)
	if _, ok := store.value(cache.groupsKey(7)); ok {
		t.Fatal("warm with failing resolver cached groups")
	}
}

type planningFactsAccountConfigProvider struct {
	planningFactsTestProvider
	configMu sync.Mutex
	records  map[int64]relay.AccountConfigurationRecord
	applied  int
}

func (p *planningFactsAccountConfigProvider) ReadAccountConfigurations(context.Context, string) (map[int64]relay.AccountConfigurationRecord, error) {
	p.configMu.Lock()
	defer p.configMu.Unlock()
	records := make(map[int64]relay.AccountConfigurationRecord, len(p.records))
	for accountID, record := range p.records {
		records[accountID] = record
	}
	return records, nil
}

func (p *planningFactsAccountConfigProvider) ApplyAccountConfiguration(_ context.Context, accountIDs []int64, configuration relay.AccountConfiguration, _ []int64) error {
	p.configMu.Lock()
	defer p.configMu.Unlock()
	p.applied++
	for _, accountID := range accountIDs {
		record := p.records[accountID]
		record.Configuration = configuration
		p.records[accountID] = record
	}
	return nil
}

func TestRelayPlanningCacheInvalidatesAfterAccountConfigurationWrite(t *testing.T) {
	ctx := context.Background()
	store := newPlanningFactsStore()
	cache, err := NewCache(store, CacheOptions{Namespace: "relay-planning"})
	if err != nil {
		t.Fatalf("NewCache() error = %v", err)
	}
	provider := &planningFactsAccountConfigProvider{records: map[int64]relay.AccountConfigurationRecord{
		1: {Account: relay.Account{ID: 1, Platform: "openai"}, Configuration: relay.AccountConfiguration{ModelMapping: map[string]string{"gpt-5": "gpt-5"}}},
		2: {Account: relay.Account{ID: 2, Platform: "openai"}, Configuration: relay.AccountConfiguration{}},
	}}
	provider.setGroups([]relay.Group{{ID: 10, Name: "Group Cached", Platform: "openai"}}, nil)
	provider.setRelationships([]relay.UserRelationship{{
		User:          relay.User{ID: 41, Username: "alice", Email: "alice@example.com"},
		Subscriptions: []relay.UserSubscription{{ID: 5, UserID: 41, GroupID: 10, Status: "active"}},
	}}, nil)
	provider.setAccounts("openai", []relay.Account{{ID: 62, Name: "Account Cached", Platform: "openai"}}, nil)
	service := NewService(nil, planningFactsTestResolver(func(context.Context, int) (relay.Provider, error) {
		return provider, nil
	}), nil).WithCache(cache)

	if _, err := service.loadProviderGroups(ctx, 7, provider, false); err != nil {
		t.Fatalf("warm groups error = %v", err)
	}
	if _, err := service.loadProviderRelationshipSnapshot(ctx, 7, provider, false); err != nil {
		t.Fatalf("warm relationships error = %v", err)
	}
	if _, err := service.loadProviderAccounts(ctx, 7, provider, "openai", false); err != nil {
		t.Fatalf("warm accounts error = %v", err)
	}

	provider.setGroups([]relay.Group{{ID: 11, Name: "Group Fresh", Platform: "openai"}}, nil)
	provider.setRelationships([]relay.UserRelationship{{
		User:          relay.User{ID: 41, Username: "alice", Email: "alice@example.com"},
		Subscriptions: []relay.UserSubscription{{ID: 5, UserID: 41, GroupID: 77, Status: "active"}},
	}}, nil)
	provider.setAccounts("openai", []relay.Account{{ID: 99, Name: "Account Fresh", Platform: "openai"}}, nil)

	response, err := service.ApplyAccountConfiguration(ctx, ApplyAccountConfigurationRequest{
		ProviderID:        7,
		Platform:          "openai",
		BaselineAccountID: 1,
		TargetAccountIDs:  []int64{2},
	})
	if err != nil {
		t.Fatalf("ApplyAccountConfiguration() error = %v", err)
	}
	if len(response.Results) != 1 || !response.Results[0].Applied {
		t.Fatalf("ApplyAccountConfiguration() results = %+v, want one applied target", response.Results)
	}

	groups, err := service.loadProviderGroups(ctx, 7, provider, false)
	if err != nil || groups[0].ID != 11 {
		t.Fatalf("groups after account configuration write = %#v, %v; want fresh Group 11", groups, err)
	}
	snapshot, err := service.loadProviderRelationshipSnapshot(ctx, 7, provider, false)
	if err != nil || snapshot.byUserID[41].Subscriptions[0].GroupID != 77 {
		t.Fatalf("relationships after account configuration write = %#v, %v; want fresh GroupID 77", snapshot, err)
	}
	accounts, err := service.loadProviderAccounts(ctx, 7, provider, "openai", false)
	if err != nil || accounts[0].ID != 99 {
		t.Fatalf("accounts after account configuration write = %#v, %v; want fresh Account 99", accounts, err)
	}
	if got := provider.readCounts(); got.groups != 2 || got.relationships != 2 || got.accounts["openai"] != 2 {
		t.Fatalf("provider reads after account configuration write = %+v, want fresh reads for invalidated facts", got)
	}
}

func TestRelayPlanningMappingMemberLabelsAreScopedPerMapping(t *testing.T) {
	labels := map[string]MemberProfile{
		"7":  {Username: "alice", Email: "alice@example.com"},
		"8":  {Username: "bob", Email: "bob@example.org"},
		"9":  {Username: "carol", Email: "carol@example.org"},
		"10": {Username: "dave", Email: "dave@example.org"},
	}
	mappings := []Mapping{
		{ID: 1, MemberAssignments: map[string]int64{"7": 101, "8": 101, "99": 101}},
		{ID: 2, MemberAssignments: map[string]int64{"8": 102, "9": 102}},
		{ID: 3},
	}

	assignMappingMemberLabels(mappings, labels)

	wantFirst := map[string]MemberProfile{"7": labels["7"], "8": labels["8"]}
	if !reflect.DeepEqual(mappings[0].MemberLabels, wantFirst) {
		t.Fatalf("mapping 1 member_labels = %#v, want only its own members %#v", mappings[0].MemberLabels, wantFirst)
	}
	wantSecond := map[string]MemberProfile{"8": labels["8"], "9": labels["9"]}
	if !reflect.DeepEqual(mappings[1].MemberLabels, wantSecond) {
		t.Fatalf("mapping 2 member_labels = %#v, want only its own members %#v", mappings[1].MemberLabels, wantSecond)
	}
	if mappings[2].MemberLabels != nil {
		t.Fatalf("mapping without members member_labels = %#v, want nil", mappings[2].MemberLabels)
	}

	firstJSON, err := json.Marshal(mappings[0])
	if err != nil {
		t.Fatalf("marshal mapping 1: %v", err)
	}
	if strings.Contains(string(firstJSON), "carol") || strings.Contains(string(firstJSON), "dave") {
		t.Fatalf("mapping 1 payload leaked another mapping's member labels: %s", firstJSON)
	}
	emptyJSON, err := json.Marshal(mappings[2])
	if err != nil {
		t.Fatalf("marshal mapping 3: %v", err)
	}
	if strings.Contains(string(emptyJSON), "member_labels") {
		t.Fatalf("mapping without members payload includes member_labels: %s", emptyJSON)
	}
}
