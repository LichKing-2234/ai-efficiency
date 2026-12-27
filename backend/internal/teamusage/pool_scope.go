package teamusage

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"sort"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent/relaygroupmapping"
	"github.com/ai-efficiency/backend/ent/relayprovider"
	"github.com/ai-efficiency/backend/internal/adminuseraccess"
	"github.com/ai-efficiency/backend/internal/directoryfacts"
	"github.com/ai-efficiency/backend/internal/readcache"
	"github.com/ai-efficiency/backend/internal/relay"
)

var (
	ErrPoolScopeDenied   = errors.New("pool_scope_denied")
	ErrPoolScopeTooLarge = errors.New("pool_scope_too_large")
)

type PoolOption struct {
	GroupID  int64  `json:"group_id"`
	Name     string `json:"name"`
	Platform string `json:"platform"`
}

// PoolMember and PoolScope are internal authorization inputs, never response objects.
type PoolMember struct {
	UserID      int    `json:"-"`
	RelayUserID int64  `json:"-"`
	DisplayName string `json:"-"`
	Email       string `json:"-"`
}

type PoolScope struct {
	Pool            PoolOption     `json:"-"`
	Members         []PoolMember   `json:"-"`
	Provider        relay.Provider `json:"-"`
	ProviderID      int            `json:"-"`
	ProviderVersion int64          `json:"-"`
	actorID         int
	actorRole       string
	snapshot        directoryfacts.Snapshot
}

// Collapse concurrent reads only. No completed subscription list survives as a grant.
type poolDirectoryCache struct {
	directory     overviewDirectoryCache
	flights       readcache.FlightGroup[[]relay.PoolSubscriber]
	identities    readcache.FlightGroup[*relay.User]
	subscriptions readcache.FlightGroup[[]relay.UserSubscription]
	groups        readcache.FlightGroup[[]relay.Group]
}

func boundPoolUser(user *directoryfacts.User) bool {
	if user == nil || user.RelayDisabledAt != nil || user.RelayUserID == nil || *user.RelayUserID <= 0 {
		return false
	}
	email := directoryfacts.NormalizeEmail(user.Email)
	return email != "" && !strings.HasSuffix(email, "@invalid.account")
}

func matchesPoolUser(member *directoryfacts.Member, user *directoryfacts.User) bool {
	// A stale local match must not confer access to another person's data.
	return (member.MatchedUserID == nil || *member.MatchedUserID == user.ID) &&
		directoryfacts.NormalizeEmail(member.EmailNormalized) == directoryfacts.NormalizeEmail(user.Email)
}

func poolDisplayName(member directoryfacts.Member, user *directoryfacts.User) string {
	for _, candidate := range []string{member.DisplayName, user.Username} {
		if name := strings.TrimSpace(candidate); name != "" && !strings.Contains(name, "@") {
			return name
		}
	}
	return fmt.Sprintf("Member #%d", user.ID)
}

type poolAuthorization struct {
	view  directoryfacts.View
	actor directoryfacts.User
	primaryProviderBinding
	options []PoolOption
}

func (s *Service) PoolOptions(ctx context.Context, actorID int) ([]PoolOption, error) {
	access, err := s.poolAuthorization(ctx, actorID)
	if err != nil {
		return nil, err
	}
	return access.options, nil
}

// The mapping defines which groups are managed pools. Access comes from a
// current subscription on that group, never from a department or system role.
func (s *Service) poolAuthorization(ctx context.Context, actorID int) (*poolAuthorization, error) {
	if actorID <= 0 {
		return nil, ErrPoolScopeDenied
	}
	view, ok, err := directoryfacts.New(s.client).Current(ctx)
	if err != nil {
		return nil, err
	}
	if !ok {
		return nil, ErrPoolScopeDenied
	}
	users, err := view.Load(ctx, directoryfacts.Query{UserIDs: []int{actorID}, PersonalUsersOnly: true})
	if err != nil {
		return nil, err
	}
	actor := users.User(actorID)
	if !boundPoolUser(actor) {
		return nil, ErrPoolScopeDenied
	}
	facts, err := view.Load(ctx, directoryfacts.Query{
		MemberUserIDs: []int{actorID}, MemberEmails: []string{actor.Email},
		KnownUsers: []directoryfacts.User{*actor}, ActiveMembersOnly: true,
	})
	if err != nil {
		return nil, err
	}
	member := facts.MemberForUser(actorID)
	if member == nil || !matchesPoolUser(member, actor) {
		return nil, ErrPoolScopeDenied
	}
	offboard, err := adminuseraccess.OffboardingFactsForUsers(ctx, s.client, []int{actorID})
	if err != nil {
		return nil, err
	}
	if offboard[actorID].Succeeded {
		return nil, ErrPoolScopeDenied
	}

	// This is an authorization decision. Never guess provider #1 or reuse
	// a disabled or ambiguous configuration when a primary can't be identified.
	config, err := s.client.RelayProvider.Query().Where(relayprovider.IsPrimary(true), relayprovider.Enabled(true)).
		Select(relayprovider.FieldID, relayprovider.FieldConfigurationVersion).Only(ctx)
	if err != nil {
		return nil, fmt.Errorf("resolve pool provider: %w", err)
	}
	mappings, err := s.client.RelayGroupMapping.Query().
		Where(relaygroupmapping.ProviderIDEQ(config.ID), relaygroupmapping.StatusEQ("active")).
		Select(relaygroupmapping.FieldPlatform, relaygroupmapping.FieldGroupIds).All(ctx)
	if err != nil {
		return nil, err
	}
	managed := map[int64]string{}
	for _, m := range mappings {
		for _, id := range m.GroupIds {
			if id > 0 {
				managed[id] = strings.TrimSpace(m.Platform)
			}
		}
	}
	access := &poolAuthorization{view: view, actor: *actor, options: []PoolOption{}}
	if len(managed) == 0 {
		return access, nil
	}
	provider, err := s.providerResolver.Resolve(ctx, config.ID)
	if err != nil {
		return nil, err
	}
	access.primaryProviderBinding = primaryProviderBinding{
		ID: config.ID, ConfigurationVersion: config.ConfigurationVersion, Provider: provider,
	}
	relayID := int64(*actor.RelayUserID)
	key := fmt.Sprintf("%d:%d:%d", config.ID, config.ConfigurationVersion, relayID)
	user, err := s.poolDirectory.identities.Do(ctx, key, 10*time.Second, func(loadCtx context.Context) (*relay.User, error) {
		if reader, ok := provider.(relay.PoolIdentityReader); ok {
			return reader.GetPoolIdentity(loadCtx, relayID)
		}
		return provider.GetUser(loadCtx, relayID)
	})
	if err != nil {
		return nil, err
	}
	if user == nil || user.ID != relayID || !isActivePoolStatus(user.Status) ||
		directoryfacts.NormalizeEmail(user.Email) != directoryfacts.NormalizeEmail(actor.Email) {
		return nil, ErrPoolScopeDenied
	}
	access.options, err = s.poolDirectory.actorPoolOptions(ctx, access, managed)
	if err != nil {
		return nil, err
	}
	return access, nil
}

func isActivePoolStatus(status string) bool {
	return strings.EqualFold(strings.TrimSpace(status), "active")
}

func (c *poolDirectoryCache) actorPoolOptions(ctx context.Context, access *poolAuthorization, managed map[int64]string) ([]PoolOption, error) {
	userID := int64(*access.actor.RelayUserID)
	key := fmt.Sprintf("%d:%d:%d", access.ID, access.ConfigurationVersion, userID)
	provider := access.Provider
	lister, ok := provider.(relay.UserSubscriptionLister)
	if !ok {
		return nil, ErrProviderUnsupported
	}
	subs, err := c.subscriptions.Do(ctx, key, 10*time.Second, func(loadCtx context.Context) ([]relay.UserSubscription, error) {
		return lister.ListUserSubscriptions(loadCtx, userID)
	})
	if err != nil {
		return nil, err
	}
	now := time.Now()
	eligible := make(map[int64]relay.Group)
	missing := false
	for _, sub := range subs {
		if sub.UserID != userID || !isActivePoolStatus(sub.Status) || sub.StartsAt.After(now) ||
			!sub.ExpiresAt.After(now) || managed[sub.GroupID] == "" {
			continue
		}
		if sub.Group != nil && sub.Group.ID != sub.GroupID {
			return nil, ErrPoolScopeDenied
		}
		if sub.Group == nil || sub.Group.Status == "" || sub.Group.Platform == "" || sub.Group.Name == "" {
			missing = true
			eligible[sub.GroupID] = relay.Group{}
		} else {
			eligible[sub.GroupID] = *sub.Group
		}
	}
	if missing {
		// Restricted subscription responses omit nested group metadata.
		groups, ok := provider.(relay.PlatformGroupLister)
		if !ok {
			return nil, ErrProviderUnsupported
		}
		groupKey := fmt.Sprintf("%d:%d", access.ID, access.ConfigurationVersion)
		all, err := c.groups.Do(ctx, groupKey, 10*time.Second, groups.ListPlatformGroups)
		if err != nil {
			return nil, err
		}
		for _, group := range all {
			if _, found := eligible[group.ID]; found {
				eligible[group.ID] = group
			}
		}
	}
	options := make([]PoolOption, 0, len(eligible))
	for id, group := range eligible {
		if group.ID != id || strings.TrimSpace(group.Name) == "" || !isActivePoolStatus(group.Status) ||
			!strings.EqualFold(strings.TrimSpace(group.Platform), managed[id]) {
			continue
		}
		options = append(options, PoolOption{GroupID: id, Name: strings.TrimSpace(group.Name), Platform: managed[id]})
	}
	sort.Slice(options, func(i, j int) bool { return options[i].GroupID < options[j].GroupID })
	return options, nil
}

func (s *Service) PoolScope(ctx context.Context, actorID int, groupID int64) (*PoolScope, error) {
	if groupID <= 0 {
		return nil, ErrPoolScopeDenied
	}
	access, err := s.poolAuthorization(ctx, actorID)
	if err != nil {
		return nil, err
	}
	index := slices.IndexFunc(access.options, func(option PoolOption) bool { return option.GroupID == groupID })
	if index < 0 {
		return nil, ErrPoolScopeDenied
	}
	emails, err := s.poolDirectory.subscribers(ctx, access, groupID)
	if err != nil {
		return nil, err
	}
	if emails[int64(*access.actor.RelayUserID)] != directoryfacts.NormalizeEmail(access.actor.Email) {
		return nil, ErrPoolScopeDenied
	}
	addresses := make([]string, 0, len(emails))
	for _, email := range emails {
		if email != "" {
			addresses = append(addresses, email)
		}
	}
	facts, err := access.view.Load(ctx, directoryfacts.Query{
		MemberEmails: addresses, ActiveMembersOnly: true, MatchUsersForMembers: true, PersonalUsersOnly: true,
	})
	if err != nil {
		return nil, err
	}
	members := map[int]PoolMember{}
	ids := make([]int, 0, len(addresses))
	for _, m := range facts.Members() {
		user := facts.UserForMember(m)
		if !boundPoolUser(user) || !matchesPoolUser(&m, user) {
			continue
		}
		id := int64(*user.RelayUserID)
		email := directoryfacts.NormalizeEmail(user.Email)
		if email == "" || emails[id] != email {
			continue
		}
		if _, duplicate := members[user.ID]; duplicate {
			continue
		}
		members[user.ID] = PoolMember{UserID: user.ID, RelayUserID: id, DisplayName: poolDisplayName(m, user), Email: email}
		ids = append(ids, user.ID)
	}
	if _, ok := members[actorID]; !ok {
		return nil, ErrPoolScopeDenied
	}
	offboard, err := adminuseraccess.OffboardingFactsForUsers(ctx, s.client, ids)
	if err != nil {
		return nil, err
	}
	if offboard[actorID].Succeeded {
		return nil, ErrPoolScopeDenied
	}
	scope := &PoolScope{
		actorID: actorID, actorRole: access.actor.Role, snapshot: access.view.Snapshot(),
		Pool: access.options[index], Provider: access.Provider,
		ProviderID: access.ID, ProviderVersion: access.ConfigurationVersion,
	}
	sort.Ints(ids)
	for _, id := range ids {
		if !offboard[id].Succeeded {
			scope.Members = append(scope.Members, members[id])
		}
	}
	if len(scope.Members) > s.fullScopeCap {
		return nil, ErrPoolScopeTooLarge
	}
	return scope, nil
}

func (c *poolDirectoryCache) subscribers(ctx context.Context, access *poolAuthorization, groupID int64) (map[int64]string, error) {
	reader, ok := access.Provider.(relay.PoolSubscriberReader)
	if !ok {
		return nil, ErrProviderUnsupported
	}
	key := fmt.Sprintf("%d:%d", access.ID, access.ConfigurationVersion)
	poolKey := fmt.Sprintf("%s:%d", key, groupID)
	rows, err := c.flights.Do(ctx, poolKey, 10*time.Second, func(loadCtx context.Context) ([]relay.PoolSubscriber, error) {
		return reader.ListPoolSubscribers(loadCtx, groupID)
	})
	if err != nil {
		return nil, err
	}
	var fallback map[int64]string
	if slices.ContainsFunc(rows, func(row relay.PoolSubscriber) bool { return row.Email == "" }) {
		// Restricted Relay responses omit nested users. Only identity lookup may
		// be cached. The actor and the selected group subscriptions are live reads.
		directory, ok := access.Provider.(relay.UserDirectoryProvider)
		if !ok {
			return nil, ErrProviderUnsupported
		}
		users, err := c.directory.load(ctx, key, directory)
		if err != nil {
			return nil, err
		}
		fallback = make(map[int64]string, len(users))
		for _, user := range users {
			if _, dup := fallback[user.ID]; dup || !isActivePoolStatus(user.Status) {
				fallback[user.ID] = ""
				continue
			}
			fallback[user.ID] = directoryfacts.NormalizeEmail(user.Email)
		}
	}
	emails := make(map[int64]string, len(rows))
	for _, row := range rows {
		email := directoryfacts.NormalizeEmail(row.Email)
		if email == "" {
			email = fallback[row.UserID]
		}
		if old, exists := emails[row.UserID]; exists && old != email {
			return nil, ErrPoolScopeDenied
		}
		emails[row.UserID] = email
	}
	return emails, nil
}

func (s *Service) VerifyPoolScope(ctx context.Context, actorID int, original *PoolScope) error {
	if original == nil || original.actorID != actorID {
		return ErrPoolScopeDenied
	}
	current, err := s.PoolScope(ctx, actorID, original.Pool.GroupID)
	if err != nil {
		return err
	}
	if current.snapshot != original.snapshot || current.actorRole != original.actorRole || current.ProviderID != original.ProviderID ||
		current.ProviderVersion != original.ProviderVersion || current.Pool != original.Pool || !slices.Equal(current.Members, original.Members) {
		return ErrMemberSnapshotExpired
	}
	return nil
}
