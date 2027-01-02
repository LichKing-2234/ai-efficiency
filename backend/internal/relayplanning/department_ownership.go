package relayplanning

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"slices"
	"sort"
	"strconv"
	"strings"

	entsql "entgo.io/ent/dialect/sql"
	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/directorysource"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/ent/relaygroupmapping"
	"github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/directoryfacts"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/lib/pq"
)

var ErrDepartmentOwnershipForbidden = errors.New("当前账号没有更换方案所属部门的权限")

type OwnershipDepartment struct {
	ID     string `json:"id"`
	Name   string `json:"name"`
	Path   string `json:"path,omitempty"`
	Status string `json:"status"`
}

type ownershipMember struct {
	ID                   int                   `json:"id"`
	Name                 string                `json:"name,omitempty"`
	GroupID              int64                 `json:"group_id,string,omitempty"`
	RelayID              string                `json:"relay_user_id,omitempty"`
	IdentityUnverified   bool                  `json:"identity_unverified,omitempty"`
	SubscriptionsUnknown bool                  `json:"subscriptions_unknown,omitempty"`
	Departments          []OwnershipDepartment `json:"departments,omitempty"`
	Review               string                `json:"review,omitempty"`
}

type ownershipGroup struct {
	ID            int64                   `json:"id,string"`
	Name          string                  `json:"name,omitempty"`
	Status        string                  `json:"status,omitempty"`
	Accounts      []ownershipAccount      `json:"accounts"`
	SavedAccounts []ownershipAccount      `json:"saved_accounts"`
	Subscriptions []ownershipSubscription `json:"subscriptions"`
}

type ownershipAccount struct {
	ID       int64  `json:"id,string"`
	Name     string `json:"name,omitempty"`
	Priority int    `json:"priority"`
}

type ownershipSubscription struct {
	ID      int64  `json:"id,string"`
	RelayID int64  `json:"relay_user_id,string"`
	Status  string `json:"status"`
	Expiry  string `json:"expires_at,omitempty"`
}

type ownershipPlan struct {
	ID                  int               `json:"id"`
	Platform            string            `json:"platform"`
	AccountsInitialized bool              `json:"accounts_initialized"`
	Members             []ownershipMember `json:"members"`
	Groups              []ownershipGroup  `json:"groups"`
}

type DepartmentOwnershipReview struct {
	Source           OwnershipDepartment  `json:"source"`
	Target           *OwnershipDepartment `json:"target,omitempty"`
	Plan             ownershipPlan        `json:"plan"`
	Conflicts        []ownershipPlan      `json:"conflicts,omitempty"`
	Candidates       []ownershipMember    `json:"candidates,omitempty"`
	CandidateCount   int                  `json:"candidate_count"`
	Blocker          string               `json:"blocker,omitempty"`
	RelayUnavailable bool                 `json:"relay_unavailable,omitempty"`
	Fingerprint      string               `json:"fingerprint,omitempty"`
}

type ownershipFacts struct {
	review             *DepartmentOwnershipReview
	source             *ent.RelayGroupMapping
	conflicts          []*ent.RelayGroupMapping
	members            map[int]*directoryfacts.User
	observedIdentities map[int64][2]string
	snapshot           directoryfacts.Snapshot
	fingerprint        string
}

func ownershipDepartment(hierarchy *directoryfacts.Hierarchy, id, savedName string) OwnershipDepartment {
	if row := hierarchy.Department(id); row != nil {
		return OwnershipDepartment{ID: id, Name: row.Name, Path: hierarchy.DisplayPath(id), Status: "available"}
	}
	return OwnershipDepartment{ID: id, Name: savedName, Status: "missing"}
}

func ownershipRoster(row *ent.RelayGroupMapping, facts *directoryfacts.Facts, inside map[int]bool) ownershipPlan {
	plan := ownershipPlan{
		ID: row.ID, Platform: row.Platform, AccountsInitialized: row.AccountManagementInitialized,
		Members: []ownershipMember{}, Groups: []ownershipGroup{},
	}
	for _, groupID := range row.GroupIds {
		group := ownershipGroup{ID: groupID, Accounts: []ownershipAccount{}, SavedAccounts: []ownershipAccount{}, Subscriptions: []ownershipSubscription{}}
		for _, saved := range row.DesiredAccounts[strconv.FormatInt(groupID, 10)] {
			group.SavedAccounts = append(group.SavedAccounts, ownershipAccount{ID: saved["account_id"], Priority: int(saved["priority"])})
		}
		plan.Groups = append(plan.Groups, group)
	}
	directDepartments := make(map[string]bool)
	for key, groupID := range row.MemberAssignments {
		id, _ := strconv.Atoi(key)
		item := ownershipMember{ID: id, GroupID: groupID}
		if local := facts.User(id); local != nil {
			item.Name = local.Username
			if local.RelayUserID != nil && *local.RelayUserID > 0 {
				item.RelayID = strconv.Itoa(*local.RelayUserID)
			}
		}
		if member := facts.MemberForUser(id); member != nil {
			for _, department := range facts.DepartmentIDsForMember(*member) {
				entry := ownershipDepartment(facts.Hierarchy(), department, "")
				item.Departments = append(item.Departments, entry)
				if entry.Status == "available" {
					directDepartments[entry.ID] = true
				}
			}
		}
		switch {
		case len(item.Departments) == 0:
			item.Review = "unknown"
		case len(item.Departments) > 1:
			item.Review = "multiple"
		case !inside[id]:
			item.Review = "outside"
		}
		plan.Members = append(plan.Members, item)
	}
	if len(directDepartments) > 1 {
		for index := range plan.Members {
			if plan.Members[index].Review == "" {
				plan.Members[index].Review = "split"
			}
		}
	}
	sort.Slice(plan.Members, func(i, j int) bool { return plan.Members[i].ID < plan.Members[j].ID })
	return plan
}

func (s *Service) readOwnershipFacts(ctx context.Context, client *ent.Client, mappingID, actorID int, targetID string, reviewedProviderID int) (*ownershipFacts, error) {
	locking := reviewedProviderID > 0
	actorQuery := client.User.Query().Where(user.IDEQ(actorID))
	if locking {
		actorQuery.Where(func(q *entsql.Selector) { q.ForUpdate() })
	}
	actor, err := actorQuery.Only(ctx)
	if ent.IsNotFound(err) || err == nil && actor.Role != user.RoleAdmin {
		return nil, ErrDepartmentOwnershipForbidden
	}
	if err != nil {
		return nil, err
	}
	if locking {
		if err := lockPlanningProvider(ctx, client, reviewedProviderID); err != nil {
			return nil, err
		}
	}
	rowQuery := client.RelayGroupMapping.Query().Where(relaygroupmapping.IDEQ(mappingID))
	if locking {
		rowQuery.Where(relaygroupmapping.ProviderIDEQ(reviewedProviderID), func(q *entsql.Selector) { q.ForUpdate() })
	}
	row, err := rowQuery.Only(ctx)
	if err != nil {
		return nil, err
	}
	review := &DepartmentOwnershipReview{Source: OwnershipDepartment{ID: row.DepartmentExternalID, Name: row.DepartmentName, Status: "unknown"}}
	result := &ownershipFacts{source: row, review: review}
	directory := directoryfacts.New(client)
	view, found, err := directory.Current(ctx)
	if err != nil || !found {
		review.Blocker = "directory_unknown"
		return result, nil
	}
	snapshot := view.Snapshot()
	result.snapshot = snapshot
	if locking {
		_, err := client.DirectorySource.Query().Where(
			directorysource.IDEQ(snapshot.SourceID), directorysource.DeletedEQ(false),
			directorysource.LastSuccessfulRunIDEQ(snapshot.RunID),
			func(q *entsql.Selector) { q.ForUpdate() },
		).Only(ctx)
		if ent.IsNotFound(err) || ownershipSerializationError(err) {
			review.Blocker = "directory_unknown"
			return result, nil
		}
		if err != nil {
			return nil, err
		}
	}
	if targetID == "" {
		facts, err := view.Load(ctx, directoryfacts.Query{DepartmentIDs: []string{row.DepartmentExternalID}, IncludeDepartmentAncestors: true})
		if err != nil {
			review.Blocker = "directory_unknown"
			return result, nil
		}
		review.Source = ownershipDepartment(facts.Hierarchy(), row.DepartmentExternalID, row.DepartmentName)
		return result, nil
	}
	conflicts, err := client.RelayGroupMapping.Query().Where(
		relaygroupmapping.ProviderIDEQ(row.ProviderID), relaygroupmapping.IDNEQ(mappingID),
		relaygroupmapping.DepartmentExternalIDEQ(targetID),
	).Order(ent.Asc(relaygroupmapping.FieldID)).All(ctx)
	if err != nil {
		return nil, err
	}
	result.conflicts = conflicts
	ids := []int{}
	for _, mapping := range append([]*ent.RelayGroupMapping{row}, conflicts...) {
		for key := range mapping.MemberAssignments {
			if id, err := strconv.Atoi(key); err == nil && id > 0 {
				ids = append(ids, id)
			}
		}
	}
	slices.Sort(ids)
	ids = slices.Compact(ids)
	locals, err := client.User.Query().Where(user.IDIn(ids...)).Select(user.FieldID, user.FieldEmail).All(ctx)
	if err != nil {
		return nil, err
	}
	emails := make([]string, 0, len(locals))
	for _, local := range locals {
		emails = append(emails, local.Email)
	}
	facts, err := view.Load(ctx, directoryfacts.Query{AllDepartments: true, IncludeMemberships: true, MemberUserIDs: ids, MemberEmails: emails, UserIDs: ids})
	if err != nil {
		review.Blocker = "directory_unknown"
		return result, nil
	}
	review.Source = ownershipDepartment(facts.Hierarchy(), row.DepartmentExternalID, row.DepartmentName)
	target := ownershipDepartment(facts.Hierarchy(), targetID, "")
	review.Target = &target
	switch {
	case review.Source.Status == "available":
		review.Blocker = "source_available"
		return result, nil
	case target.Status != "available":
		review.Blocker = "target_missing"
		return result, nil
	}
	inside := map[int]bool{}
	if len(ids) != 0 {
		page, err := directory.LocalUsers(ctx, &snapshot, directoryfacts.LocalUserQuery{UserIDs: ids, DepartmentID: targetID, Limit: len(ids)})
		if err != nil {
			return nil, err
		}
		for _, id := range page.IDs {
			inside[id] = true
		}
	}
	review.Plan = ownershipRoster(row, facts, inside)
	result.members = make(map[int]*directoryfacts.User, len(ids))
	for _, id := range ids {
		result.members[id] = facts.User(id)
	}
	for _, conflict := range conflicts {
		review.Conflicts = append(review.Conflicts, ownershipRoster(conflict, facts, inside))
	}
	const candidateLimit = 100
	page, err := directory.LocalUsers(ctx, &snapshot, directoryfacts.LocalUserQuery{DepartmentID: targetID, IncludeTotal: true, Limit: candidateLimit + len(ids)})
	if err != nil {
		return nil, err
	}
	review.CandidateCount = page.Total - len(inside)
	candidates, err := client.User.Query().Where(user.IDIn(page.IDs...)).Select(user.FieldID, user.FieldUsername).Order(ent.Asc(user.FieldID)).All(ctx)
	if err != nil {
		return nil, err
	}
	for _, candidate := range candidates {
		if !inside[candidate.ID] && len(review.Candidates) < candidateLimit {
			review.Candidates = append(review.Candidates, ownershipMember{ID: candidate.ID, Name: candidate.Username})
		}
	}
	busy, err := client.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.MappingIDEQ(row.ID), relationshipoperationmapping.ActiveEQ(true)).Exist(ctx)
	if err != nil {
		return nil, err
	}
	shared, err := (&Service{client: client}).hasSharedAssignments(ctx, row)
	if err != nil {
		return nil, err
	}
	switch {
	case len(conflicts) != 0:
		review.Blocker = "target_conflict"
	case busy || row.Status != "active" || blockUnrelatedLegacyMutation(row) != nil:
		review.Blocker = "source_busy"
	case shared:
		review.Blocker = "shared_members"
	}
	provider, err := client.RelayProvider.Get(ctx, row.ProviderID)
	if err != nil {
		return nil, err
	}
	frozen := []*DepartmentChange{reviewedDepartmentChange(row, nil, targetID)}
	for _, conflict := range conflicts {
		frozen = append(frozen, reviewedDepartmentChange(row, conflict, targetID))
	}
	result.fingerprint = jsonFingerprint([]any{actor.ID, actor.UpdatedAt, snapshot, frozen, review, result.members, provider.ConfigurationVersion})
	return result, nil
}

func (s *Service) previewDepartmentOwnership(ctx context.Context, mappingID, actorID int, targetID string) (*ownershipFacts, error) {
	// Directory Sync replaces its rows and current pointer in one transaction.
	// Read them together so a concurrent replacement cannot look like absence.
	tx, err := s.client.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelRepeatableRead, ReadOnly: true})
	if err != nil {
		return nil, err
	}
	defer tx.Rollback()
	facts, err := s.readOwnershipFacts(ctx, tx.Client(), mappingID, actorID, targetID, 0)
	if err != nil {
		return nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}
	if facts.fingerprint == "" {
		return facts, nil
	}
	if err := s.readOwnershipRelay(ctx, facts); err != nil {
		if facts.review.Blocker == "" {
			return nil, err
		}
		// An existing plan remains a blocker even when Relay is unavailable.
		facts.review.RelayUnavailable = true
		return facts, nil
	}
	if facts.review.Blocker == "" {
		facts.review.Fingerprint = jsonFingerprint([]any{facts.fingerprint, facts.review, facts.observedIdentities})
	}
	return facts, nil
}

func (s *Service) readOwnershipRelay(ctx context.Context, facts *ownershipFacts) error {
	if s.resolver == nil {
		return errors.New("Relay provider unavailable")
	}
	p, err := s.resolver.Resolve(ctx, facts.source.ProviderID)
	if err != nil {
		return &InspectionReadError{collection: "服务商", cause: err}
	}
	lister, canList := p.(relay.PlatformGroupLister)
	reader, canRead := p.(relay.AccountRelationshipReader)
	if !canList || !canRead {
		return &InspectionReadError{collection: "分组和账号绑定"}
	}
	live, err := s.readSubscriptionFacts(ctx, facts.source.ProviderID, p, lister, true)
	if err != nil {
		return err
	}
	if live.snapshot == nil {
		return &InspectionReadError{collection: "成员订阅"}
	}
	counts, err := relayBindingCounts(ctx, s.client)
	if err != nil {
		return &InspectionReadError{collection: "成员绑定", cause: err}
	}
	organizationIDs, err := loadOrganizationAccountRelayUserIDs(ctx, s.client)
	if err != nil {
		return &InspectionReadError{collection: "成员绑定", cause: err}
	}
	facts.observedIdentities = make(map[int64][2]string)
	unverifiedIDs := make(map[int64]bool)
	plans := []*ownershipPlan{&facts.review.Plan}
	for index := range facts.review.Conflicts {
		plans = append(plans, &facts.review.Conflicts[index])
	}
	groups := make(map[int64]*ownershipGroup)
	accounts := map[string][]relay.Account{}
	for index, row := range append([]*ent.RelayGroupMapping{facts.source}, facts.conflicts...) {
		if _, loaded := accounts[row.Platform]; !loaded {
			accounts[row.Platform], err = s.loadProviderAccounts(ctx, row.ProviderID, reader, row.Platform, true)
			if err != nil {
				return &InspectionReadError{collection: "账号绑定", cause: err}
			}
		}
		plan := plans[index]
		for index := range plan.Members {
			member := &plan.Members[index]
			relayID, _ := strconv.ParseInt(member.RelayID, 10, 64)
			remote, ok := live.snapshot.byUserID[relayID]
			if ok {
				facts.observedIdentities[relayID] = [2]string{remote.User.Username, remote.User.Email}
			}
			local := facts.members[member.ID]
			_, organization := organizationIDs[relayID]
			member.IdentityUnverified = local == nil || !ok || organization || counts[relayID] != 1 ||
				!sameRelayIdentity(local.Username, local.Email, relayID, &remote.User)
			member.SubscriptionsUnknown = member.IdentityUnverified || remote.SubscriptionsUnavailable
			if member.IdentityUnverified {
				unverifiedIDs[relayID] = true
				member.RelayID = ""
			}
		}
		for index, pool := range accountPools(mappingFromEnt(row), accounts[row.Platform]) {
			group := &plan.Groups[index]
			group.Status = "unavailable"
			if upstream, err := findGroupForPlatform(live.groups, pool.TargetGroupID, row.Platform, "target"); err == nil {
				group.Name, group.Status = upstream.Name, upstream.Status
			}
			for _, account := range pool.Current {
				group.Accounts = append(group.Accounts, ownershipAccount{ID: account.ID, Name: account.Name, Priority: account.Priority})
			}
		}
		// A group shared by two saved plans has the same observed subscribers.
		for index := range plan.Groups {
			group := &plan.Groups[index]
			groups[group.ID] = group
		}
	}
	for _, remote := range live.snapshot.relationships {
		if unverifiedIDs[remote.User.ID] || remote.SubscriptionsUnavailable {
			continue
		}
		for _, subscription := range remote.Subscriptions {
			if group := groups[renewalGroupID(subscription)]; group != nil {
				group.Subscriptions = append(group.Subscriptions, ownershipSubscription{
					ID: subscription.ID, RelayID: remote.User.ID, Status: subscription.Status, Expiry: canonicalRelationshipTime(&subscription.ExpiresAt),
				})
			}
		}
	}
	for _, group := range groups {
		sort.Slice(group.Subscriptions, func(i, j int) bool {
			a, b := group.Subscriptions[i], group.Subscriptions[j]
			return a.RelayID < b.RelayID || a.RelayID == b.RelayID && a.ID < b.ID
		})
	}
	for _, plan := range plans {
		for index, group := range plan.Groups {
			plan.Groups[index].Subscriptions = groups[group.ID].Subscriptions
		}
	}
	return nil
}

func (s *Service) executeDepartmentOwnership(ctx context.Context, mappingID int, req ExecuteRequest) (*ExecutionResult, error) {
	targetID := strings.TrimSpace(req.DepartmentID)
	stale := &StalePlanError{Differences: []string{"department ownership review changed"}}
	if targetID == "" || strings.TrimSpace(req.ExpectedRelationshipFingerprint) == "" {
		return nil, stale
	}
	facts, err := s.previewDepartmentOwnership(ctx, mappingID, req.InitiatedByUserID, targetID)
	if err != nil {
		return nil, err
	}
	if facts.review.Blocker != "" || facts.review.Fingerprint != req.ExpectedRelationshipFingerprint {
		return nil, stale
	}
	// Read the target after waiting for authorization and for preceding
	// planning writers. A transaction-wide snapshot could hide their commits.
	tx, err := s.client.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return nil, err
	}
	defer tx.Rollback()
	current, err := s.readOwnershipFacts(ctx, tx.Client(), mappingID, req.InitiatedByUserID, targetID, facts.source.ProviderID)
	if err != nil {
		if ent.IsNotFound(err) || ownershipSerializationError(err) {
			return nil, stale
		}
		return nil, err
	}
	if current.review.Blocker != "" || current.fingerprint != facts.fingerprint {
		return nil, stale
	}
	directory, ok, err := directoryfacts.New(tx.Client()).Current(ctx)
	if err != nil {
		return nil, err
	}
	if !ok || directory.Snapshot() != current.snapshot {
		return nil, stale
	}
	row := current.source
	saved, err := row.Update().Where(
		relaygroupmapping.UpdatedAtEQ(row.UpdatedAt),
		relaygroupmapping.Not(relaygroupmapping.HasRelationshipOperationMappingsWith(relationshipoperationmapping.ActiveEQ(true))),
	).SetDepartmentExternalID(targetID).SetDepartmentName(current.review.Target.Name).
		SetSourceDepartmentIds(mergeDepartmentIDs(mergeDepartmentIDs(row.SourceDepartmentIds, row.DepartmentExternalID), targetID)).
		AddBaselineRevision(1).Save(ctx)
	if err != nil {
		if ent.IsNotFound(err) || ent.IsConstraintError(err) || ownershipSerializationError(err) {
			return nil, stale
		}
		return nil, fmt.Errorf("save department ownership: %w", err)
	}
	if err := tx.Commit(); err != nil {
		if ownershipSerializationError(err) {
			return nil, stale
		}
		return nil, fmt.Errorf("commit department ownership: %w", err)
	}
	mapping := mappingFromEnt(saved)
	return &ExecutionResult{Mapping: &mapping}, nil
}

func ownershipSerializationError(err error) bool {
	var pg *pq.Error
	return errors.As(err, &pg) && (pg.Code == "40001" || pg.Code == "40P01")
}
