package relayplanning

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/ai-efficiency/backend/internal/readcache"
	"github.com/ai-efficiency/backend/internal/relay"
)

const (
	relayPlanningCacheSchemaVersion = 1

	// Provider facts are reconstructible upstream snapshots. They are cached
	// across page loads until the user explicitly refreshes; execution paths
	// still bypass the cache and validate the live relationship fingerprint.
	providerGroupsCacheTTL        = 5 * time.Minute
	providerRelationshipsCacheTTL = 2 * time.Minute
	providerAccountsCacheTTL      = 2 * time.Minute

	// Invalidation outlives the request that triggered the write so a client
	// disconnect or request timeout cannot leave stale facts behind.
	providerFactsInvalidationTimeout = 2 * time.Second
	// Provider facts reads share one in-process flight; the timeout bounds the
	// upstream read while still allowing the cross-cluster Relay latency.
	providerFactsReadTimeout = 45 * time.Second
	// Background warm after the mapping summary is bounded and best-effort.
	providerFactsWarmTimeout  = 60 * time.Second
	providerFactsWarmCooldown = 15 * time.Second
)

var relayPlanningCacheNamespaceRE = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$`)

type CacheOptions struct {
	Namespace string
}

// Cache stores reconstructible Relay provider facts (platform Groups, user
// relationship snapshots, and platform Accounts). Every entry is a cache of
// upstream facts, never authority: execution paths read Relay live.
type Cache struct {
	store     readcache.Store
	namespace string
}

func NewCache(store readcache.Store, options CacheOptions) (*Cache, error) {
	if store == nil {
		return nil, fmt.Errorf("relay planning cache store is required")
	}
	options.Namespace = strings.TrimSpace(options.Namespace)
	if !relayPlanningCacheNamespaceRE.MatchString(options.Namespace) {
		return nil, fmt.Errorf("invalid Relay Planning cache namespace %q", options.Namespace)
	}
	return &Cache{store: store, namespace: options.Namespace}, nil
}

type providerFactsCacheDimensions struct {
	SchemaVersion int    `json:"schema_version"`
	Kind          string `json:"kind"`
	ProviderID    int    `json:"provider_id"`
	Platform      string `json:"platform,omitempty"`
}

func (c *Cache) key(kind string, dimensions providerFactsCacheDimensions) string {
	payload, _ := json.Marshal(dimensions)
	digest := sha256.Sum256(payload)
	return c.namespace + ":relayplanning:" + kind + ":v1:" + hex.EncodeToString(digest[:])
}

func normalizeFactsPlatform(platform string) string {
	return strings.ToLower(strings.TrimSpace(platform))
}

func (c *Cache) groupsKey(providerID int) string {
	return c.key("groups", providerFactsCacheDimensions{
		SchemaVersion: relayPlanningCacheSchemaVersion,
		Kind:          "groups",
		ProviderID:    providerID,
	})
}

func (c *Cache) relationshipsKey(providerID int) string {
	return c.key("relationships", providerFactsCacheDimensions{
		SchemaVersion: 2, // v1 collapsed omitted and null collections into empty arrays.
		Kind:          "relationships",
		ProviderID:    providerID,
	})
}

func (c *Cache) accountsKey(providerID int, platform string) string {
	return c.key("accounts", providerFactsCacheDimensions{
		SchemaVersion: relayPlanningCacheSchemaVersion,
		Kind:          "accounts",
		ProviderID:    providerID,
		Platform:      normalizeFactsPlatform(platform),
	})
}

func (c *Cache) readJSON(ctx context.Context, key string, target any) bool {
	if c == nil || c.store == nil || key == "" {
		return false
	}
	payload, err := c.store.Get(ctx, key)
	if err != nil || len(payload) == 0 {
		return false
	}
	return json.Unmarshal(payload, target) == nil
}

func (c *Cache) writeJSON(ctx context.Context, key string, value any, ttl time.Duration) {
	if c == nil || c.store == nil || key == "" || ttl <= 0 {
		return
	}
	payload, err := json.Marshal(value)
	if err != nil {
		return
	}
	_ = c.store.Set(ctx, key, payload, ttl)
}

func (c *Cache) readGroups(ctx context.Context, providerID int) ([]relay.Group, bool) {
	if c == nil || c.store == nil {
		return nil, false
	}
	var groups []relay.Group
	if !c.readJSON(ctx, c.groupsKey(providerID), &groups) {
		return nil, false
	}
	return groups, true
}

func (c *Cache) writeGroups(ctx context.Context, providerID int, groups []relay.Group) {
	if c == nil || c.store == nil {
		return
	}
	c.writeJSON(ctx, c.groupsKey(providerID), groups, providerGroupsCacheTTL)
}

func (c *Cache) readRelationships(ctx context.Context, providerID int) ([]relay.UserRelationship, bool) {
	if c == nil || c.store == nil {
		return nil, false
	}
	var relationships []relay.UserRelationship
	if !c.readJSON(ctx, c.relationshipsKey(providerID), &relationships) {
		return nil, false
	}
	return relationships, true
}

func (c *Cache) writeRelationships(ctx context.Context, providerID int, relationships []relay.UserRelationship) {
	if c == nil || c.store == nil {
		return
	}
	c.writeJSON(ctx, c.relationshipsKey(providerID), relationships, providerRelationshipsCacheTTL)
}

func (c *Cache) readAccounts(ctx context.Context, providerID int, platform string) ([]relay.Account, bool) {
	if c == nil || c.store == nil {
		return nil, false
	}
	var accounts []relay.Account
	if !c.readJSON(ctx, c.accountsKey(providerID, platform), &accounts) {
		return nil, false
	}
	return accounts, true
}

func (c *Cache) writeAccounts(ctx context.Context, providerID int, platform string, accounts []relay.Account) {
	if c == nil || c.store == nil {
		return
	}
	c.writeJSON(ctx, c.accountsKey(providerID, platform), accounts, providerAccountsCacheTTL)
}

// delete removes one key when the configured store supports explicit deletion.
// Stores without deletion still converge within the short fact TTLs.
func (c *Cache) delete(ctx context.Context, key string) {
	if c == nil || c.store == nil || key == "" {
		return
	}
	deleter, ok := c.store.(interface {
		Delete(context.Context, string) error
	})
	if !ok {
		return
	}
	_ = deleter.Delete(ctx, key)
}

// invalidateProviderFacts drops the provider-level facts for providerID and the
// platform Accounts listed in platforms. The caller owns the invalidation
// context so request cancellation cannot skip it.
func (c *Cache) invalidateProviderFacts(ctx context.Context, providerID int, platforms ...string) {
	if c == nil || c.store == nil || providerID <= 0 {
		return
	}
	c.delete(ctx, c.groupsKey(providerID))
	c.delete(ctx, c.relationshipsKey(providerID))
	seen := make(map[string]struct{}, len(platforms))
	for _, platform := range platforms {
		normalized := normalizeFactsPlatform(platform)
		if normalized == "" {
			continue
		}
		if _, duplicate := seen[normalized]; duplicate {
			continue
		}
		seen[normalized] = struct{}{}
		c.delete(ctx, c.accountsKey(providerID, normalized))
	}
}

// invalidateProviderFacts drops cached provider facts after a Relay write. It
// deliberately avoids the request cancellation path and bounds the cleanup.
func (s *Service) invalidateProviderFacts(ctx context.Context, providerID int, platforms ...string) {
	if s == nil || s.cache == nil || providerID <= 0 {
		return
	}
	invalidateCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), providerFactsInvalidationTimeout)
	defer cancel()
	s.cache.invalidateProviderFacts(invalidateCtx, providerID, platforms...)
}

// loadProviderGroups returns platform Groups from the cache when available.
// Cache failures degrade to the live provider read; provider errors are never
// cached.
func (s *Service) loadProviderGroups(ctx context.Context, providerID int, lister relay.PlatformGroupLister, bypassCache bool) ([]relay.Group, error) {
	if s != nil && s.cache != nil && providerID > 0 && !bypassCache {
		if groups, ok := s.cache.readGroups(ctx, providerID); ok {
			return groups, nil
		}
	}
	if s != nil && providerID > 0 && !bypassCache {
		return s.groupsFlights.Do(ctx, strconv.Itoa(providerID), providerFactsReadTimeout, func(loadCtx context.Context) ([]relay.Group, error) {
			if s.cache != nil {
				if groups, ok := s.cache.readGroups(loadCtx, providerID); ok {
					return groups, nil
				}
			}
			groups, err := lister.ListPlatformGroups(loadCtx)
			if err != nil {
				return nil, err
			}
			if s.cache != nil {
				s.cache.writeGroups(loadCtx, providerID, groups)
			}
			return groups, nil
		})
	}
	groups, err := lister.ListPlatformGroups(ctx)
	if err != nil {
		return nil, err
	}
	if s != nil && s.cache != nil && providerID > 0 {
		s.cache.writeGroups(ctx, providerID, groups)
	}
	return groups, nil
}

func readProviderRelationships(ctx context.Context, provider relay.Provider) ([]relay.UserRelationship, error) {
	reader, ok := provider.(relay.UserRelationshipSnapshotReader)
	if !ok {
		return nil, fmt.Errorf("relay provider does not support relationship snapshot reading")
	}
	relationships, err := reader.ListUserRelationships(ctx)
	if err != nil {
		return nil, fmt.Errorf("read provider relationship snapshot: %w", redactProviderReadError(err))
	}
	return relationships, nil
}

// loadProviderRelationships caches the raw user relationship snapshot. Callers
// rebuild the indexed snapshot locally so cached entries stay raw upstream
// facts.
func (s *Service) loadProviderRelationships(ctx context.Context, providerID int, provider relay.Provider, bypassCache bool) ([]relay.UserRelationship, error) {
	if s != nil && s.cache != nil && providerID > 0 && !bypassCache {
		if relationships, ok := s.cache.readRelationships(ctx, providerID); ok {
			return relationships, nil
		}
	}
	if s != nil && providerID > 0 && !bypassCache {
		return s.relationshipFlights.Do(ctx, strconv.Itoa(providerID), providerFactsReadTimeout, func(loadCtx context.Context) ([]relay.UserRelationship, error) {
			if s.cache != nil {
				if relationships, ok := s.cache.readRelationships(loadCtx, providerID); ok {
					return relationships, nil
				}
			}
			relationships, err := readProviderRelationships(loadCtx, provider)
			if err != nil {
				return nil, err
			}
			if s.cache != nil {
				s.cache.writeRelationships(loadCtx, providerID, relationships)
			}
			return relationships, nil
		})
	}
	relationships, err := readProviderRelationships(ctx, provider)
	if err != nil {
		return nil, err
	}
	if s != nil && s.cache != nil && providerID > 0 {
		s.cache.writeRelationships(ctx, providerID, relationships)
	}
	return relationships, nil
}

func (s *Service) loadProviderRelationshipSnapshot(ctx context.Context, providerID int, provider relay.Provider, bypassCache bool) (*providerRelationshipSnapshot, error) {
	relationships, err := s.loadProviderRelationships(ctx, providerID, provider, bypassCache)
	if err != nil {
		return nil, err
	}
	return newProviderRelationshipSnapshot(relationships), nil
}

func (s *Service) loadProviderAccounts(ctx context.Context, providerID int, reader relay.AccountRelationshipReader, platform string, bypassCache bool) ([]relay.Account, error) {
	if s != nil && s.cache != nil && providerID > 0 && !bypassCache {
		if accounts, ok := s.cache.readAccounts(ctx, providerID, platform); ok {
			return accounts, nil
		}
	}
	if s != nil && providerID > 0 && !bypassCache {
		key := strconv.Itoa(providerID) + ":" + normalizeFactsPlatform(platform)
		return s.accountFlights.Do(ctx, key, providerFactsReadTimeout, func(loadCtx context.Context) ([]relay.Account, error) {
			if s.cache != nil {
				if accounts, ok := s.cache.readAccounts(loadCtx, providerID, platform); ok {
					return accounts, nil
				}
			}
			accounts, err := reader.ListAccountsForPlatform(loadCtx, platform)
			if err != nil {
				return nil, err
			}
			if s.cache != nil {
				s.cache.writeAccounts(loadCtx, providerID, platform, accounts)
			}
			return accounts, nil
		})
	}
	accounts, err := reader.ListAccountsForPlatform(ctx, platform)
	if err != nil {
		return nil, err
	}
	if s != nil && s.cache != nil && providerID > 0 {
		s.cache.writeAccounts(ctx, providerID, platform, accounts)
	}
	return accounts, nil
}

type providerFactsWarmTarget struct {
	providerID int
	platforms  []string
}

func providerFactsWarmTargets(mappings []Mapping) []providerFactsWarmTarget {
	// Deduplicate by the normalized cache key while keeping the Mapping's
	// original platform text for the provider read, matching ListMappings.
	platformsByProvider := make(map[int]map[string]string)
	for _, mapping := range mappings {
		if mapping.ProviderID <= 0 {
			continue
		}
		if platformsByProvider[mapping.ProviderID] == nil {
			platformsByProvider[mapping.ProviderID] = make(map[string]string)
		}
		if platform := normalizeFactsPlatform(mapping.Platform); platform != "" {
			if _, seen := platformsByProvider[mapping.ProviderID][platform]; !seen {
				platformsByProvider[mapping.ProviderID][platform] = mapping.Platform
			}
		}
	}
	providerIDs := make([]int, 0, len(platformsByProvider))
	for providerID := range platformsByProvider {
		providerIDs = append(providerIDs, providerID)
	}
	sort.Ints(providerIDs)
	targets := make([]providerFactsWarmTarget, 0, len(providerIDs))
	for _, providerID := range providerIDs {
		normalizedPlatforms := make([]string, 0, len(platformsByProvider[providerID]))
		for platform := range platformsByProvider[providerID] {
			normalizedPlatforms = append(normalizedPlatforms, platform)
		}
		sort.Strings(normalizedPlatforms)
		platforms := make([]string, 0, len(normalizedPlatforms))
		for _, normalized := range normalizedPlatforms {
			platforms = append(platforms, platformsByProvider[providerID][normalized])
		}
		targets = append(targets, providerFactsWarmTarget{providerID: providerID, platforms: platforms})
	}
	return targets
}

// WarmProviderFacts fills the provider-facts cache in the background for the
// providers and platforms represented in mappings. It is best-effort: callers
// never wait for it, errors are ignored, and a single-flight cooldown keeps
// repeated page loads from fanning out to Relay.
func (s *Service) WarmProviderFacts(ctx context.Context, mappings []Mapping) {
	if s == nil || s.cache == nil || s.resolver == nil {
		return
	}
	targets := providerFactsWarmTargets(mappings)
	if len(targets) == 0 || !s.beginProviderFactsWarm() {
		return
	}
	warmCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), providerFactsWarmTimeout)
	go func() {
		defer cancel()
		defer s.endProviderFactsWarm()
		s.warmProviderFacts(warmCtx, targets)
	}()
}

func (s *Service) beginProviderFactsWarm() bool {
	s.factsWarmMu.Lock()
	defer s.factsWarmMu.Unlock()
	if s.factsWarmRunning {
		return false
	}
	now := s.currentTime()
	if !s.factsWarmAt.IsZero() && now.Sub(s.factsWarmAt) < providerFactsWarmCooldown {
		return false
	}
	s.factsWarmRunning = true
	s.factsWarmAt = now
	return true
}

func (s *Service) endProviderFactsWarm() {
	s.factsWarmMu.Lock()
	s.factsWarmRunning = false
	s.factsWarmMu.Unlock()
}

func (s *Service) warmProviderFacts(ctx context.Context, targets []providerFactsWarmTarget) {
	for _, target := range targets {
		provider, err := s.resolver.Resolve(ctx, target.providerID)
		if err != nil || provider == nil {
			continue
		}
		var reads sync.WaitGroup
		if lister, ok := provider.(relay.PlatformGroupLister); ok {
			reads.Add(1)
			go func() {
				defer reads.Done()
				_, _ = s.loadProviderGroups(ctx, target.providerID, lister, false)
			}()
		}
		if _, ok := provider.(relay.UserRelationshipSnapshotReader); ok {
			reads.Add(1)
			go func() {
				defer reads.Done()
				_, _ = s.loadProviderRelationships(ctx, target.providerID, provider, false)
			}()
		}
		if reader, ok := provider.(relay.AccountRelationshipReader); ok {
			for _, platform := range target.platforms {
				reads.Add(1)
				go func(platform string) {
					defer reads.Done()
					_, _ = s.loadProviderAccounts(ctx, target.providerID, reader, platform, false)
				}(platform)
			}
		}
		reads.Wait()
	}
}
