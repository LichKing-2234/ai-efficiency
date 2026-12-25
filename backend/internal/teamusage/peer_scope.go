package teamusage

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"sort"
	"strings"

	"github.com/ai-efficiency/backend/ent/relayprovider"
	"github.com/ai-efficiency/backend/internal/adminuseraccess"
	"github.com/ai-efficiency/backend/internal/directoryfacts"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/representativescope"
)

var (
	ErrPeerScopeDenied   = errors.New("peer_scope_denied")
	ErrPeerScopeTooLarge = errors.New("peer_scope_too_large")
)

// Private inputs to the two peer projections, never API response objects.
type PeerMember struct {
	UserID      int    `json:"-"`
	RelayUserID int64  `json:"-"`
	DisplayName string `json:"-"`
	Email       string `json:"-"`
}

type PeerScope struct {
	Members         []PeerMember `json:"-"`
	ProviderID      int          `json:"-"`
	ProviderVersion int64        `json:"-"`
	actorID         int
	version         string
	departments     []string
}

func (s *Service) peerDirectoryView(scope *representativescope.Scope) directoryfacts.View {
	return directoryfacts.New(s.client).At(directoryfacts.Snapshot{SourceID: scope.DirectorySourceID, RunID: scope.DirectoryRunID})
}

// Reuse the representative resolver's guarded current snapshot without
// granting a representative any additional visibility through this path.
func (s *Service) peerDepartments(ctx context.Context, actorID int, scope *representativescope.Scope) ([]string, error) {
	if actorID <= 0 || scope.ActorUserID != actorID || scope.IsRepresentative || scope.DirectorySourceID <= 0 || scope.DirectoryRunID <= 0 {
		return nil, ErrPeerScopeDenied
	}
	view := s.peerDirectoryView(scope)
	users, err := view.Load(ctx, directoryfacts.Query{UserIDs: []int{actorID}, PersonalUsersOnly: true})
	if err != nil {
		return nil, err
	}
	actor := users.User(actorID)
	if !boundPeer(actor) {
		return nil, ErrPeerScopeDenied
	}
	offboarding, err := adminuseraccess.OffboardingFactsForUsers(ctx, s.client, []int{actorID})
	if err != nil {
		return nil, err
	}
	if offboarding[actorID].Succeeded {
		return nil, ErrPeerScopeDenied
	}
	facts, err := view.Load(ctx, directoryfacts.Query{
		MemberUserIDs: []int{actorID}, MemberEmails: []string{actor.Email}, KnownUsers: []directoryfacts.User{*actor},
		ActiveMembersOnly: true, IncludeMemberships: true,
	})
	if err != nil {
		return nil, err
	}
	member := facts.MemberForUser(actorID)
	if member == nil || !matchesPeer(member, actor) || scope.ActorMemberExternalID != strings.TrimSpace(member.ExternalID) {
		return nil, ErrPeerScopeDenied
	}
	// Match only departments present in the guarded run. Never expand the
	// member's direct assignments through the hierarchy.
	departments, err := view.Load(ctx, directoryfacts.Query{DepartmentIDs: facts.DepartmentIDsForMember(*member)})
	if err != nil {
		return nil, err
	}
	var ids []string
	for _, department := range departments.Departments() {
		ids = append(ids, department.ExternalID)
	}
	if len(ids) == 0 {
		return nil, ErrPeerScopeDenied
	}
	return ids, nil
}

func boundPeer(user *directoryfacts.User) bool {
	return user != nil && user.RelayDisabledAt == nil && user.RelayUserID != nil && *user.RelayUserID > 0 &&
		!strings.HasSuffix(directoryfacts.NormalizeEmail(user.Email), "@invalid.account")
}

func matchesPeer(member *directoryfacts.Member, user *directoryfacts.User) bool {
	// A stale local match must not confer access to another person's data.
	return (member.MatchedUserID == nil || *member.MatchedUserID == user.ID) &&
		directoryfacts.NormalizeEmail(member.EmailNormalized) == directoryfacts.NormalizeEmail(user.Email)
}

func peerName(member directoryfacts.Member, user *directoryfacts.User) string {
	for _, candidate := range []string{member.DisplayName, user.Username} {
		if name := strings.TrimSpace(candidate); name != "" && !strings.Contains(name, "@") {
			return name
		}
	}
	return fmt.Sprintf("Member #%d", user.ID)
}

func (s *Service) PeerScope(ctx context.Context, actorID int) (*PeerScope, error) {
	scope, err := s.resolveScope(ctx, actorID)
	if err != nil {
		return nil, err
	}
	departments, err := s.peerDepartments(ctx, actorID, scope)
	if err != nil {
		return nil, err
	}
	facts, err := s.peerDirectoryView(scope).Load(ctx, directoryfacts.Query{
		MemberDepartmentIDs: departments, ActiveMembersOnly: true, MatchUsersForMembers: true, PersonalUsersOnly: true,
	})
	if err != nil {
		return nil, err
	}
	byID := make(map[int]PeerMember)
	var ids []int
	for _, member := range facts.Members() {
		user := facts.UserForMember(member)
		if !boundPeer(user) || !matchesPeer(&member, user) {
			continue
		}
		if _, ok := byID[user.ID]; ok {
			continue
		}
		ids = append(ids, user.ID)
		byID[user.ID] = PeerMember{
			UserID: user.ID, RelayUserID: int64(*user.RelayUserID),
			Email: directoryfacts.NormalizeEmail(user.Email), DisplayName: peerName(member, user),
		}
	}
	if _, ok := byID[actorID]; !ok {
		return nil, ErrPeerScopeDenied
	}
	offboarding, err := adminuseraccess.OffboardingFactsForUsers(ctx, s.client, ids)
	if err != nil {
		return nil, err
	}
	if offboarding[actorID].Succeeded {
		return nil, ErrPeerScopeDenied
	}
	ids = slices.DeleteFunc(ids, func(id int) bool { return offboarding[id].Succeeded })
	if len(ids) > s.fullScopeCap {
		return nil, ErrPeerScopeTooLarge
	}
	// An old local Relay ID can point at a different identity. Require the
	// provider's directory to agree without repairing bindings on a read.
	config, err := s.client.RelayProvider.Query().Where(relayprovider.IsPrimary(true), relayprovider.Enabled(true)).
		Select(relayprovider.FieldID, relayprovider.FieldConfigurationVersion).Only(ctx)
	if err != nil {
		return nil, fmt.Errorf("resolve peer relay provider: %w", err)
	}
	provider, err := s.providerResolver.Resolve(ctx, config.ID)
	if err != nil {
		return nil, err
	}
	directory, ok := provider.(relay.UserDirectoryProvider)
	if !ok {
		return nil, ErrProviderUnsupported
	}
	users, err := s.peerDirectory.load(ctx, fmt.Sprintf("%d:%d", config.ID, config.ConfigurationVersion), directory)
	if err != nil {
		return nil, err
	}
	relayEmails := make(map[int64]string, len(users))
	for _, user := range users {
		if _, duplicate := relayEmails[user.ID]; duplicate || !strings.EqualFold(strings.TrimSpace(user.Status), "active") {
			relayEmails[user.ID] = ""
			continue
		}
		relayEmails[user.ID] = directoryfacts.NormalizeEmail(user.Email)
	}
	result := &PeerScope{
		ProviderID: config.ID, ProviderVersion: config.ConfigurationVersion,
		actorID: actorID, version: scope.Version, departments: departments,
	}
	sort.Ints(ids)
	for _, id := range ids {
		m := byID[id]
		if m.Email != "" && m.Email == relayEmails[m.RelayUserID] {
			result.Members = append(result.Members, m)
		} else if id == actorID {
			return nil, ErrPeerScopeDenied
		}
	}
	return result, nil
}

func (s *Service) VerifyPeerScope(ctx context.Context, actorID int, original *PeerScope) error {
	if original == nil || original.actorID != actorID {
		return ErrPeerScopeDenied
	}
	current, err := s.PeerScope(ctx, actorID)
	if err != nil {
		return err
	}
	if current.version != original.version || current.ProviderID != original.ProviderID || current.ProviderVersion != original.ProviderVersion ||
		!slices.Equal(current.departments, original.departments) || !slices.Equal(current.Members, original.Members) {
		return ErrMemberSnapshotExpired
	}
	return nil
}
