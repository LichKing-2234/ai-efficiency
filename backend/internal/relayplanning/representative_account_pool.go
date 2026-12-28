package relayplanning

import (
	"cmp"
	"context"
	"crypto/hmac"
	"encoding/json"
	"errors"
	"math"
	"slices"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/google/uuid"
)

const representativePoolReviewLifetime = 5 * time.Minute

var (
	ErrRepresentativePoolImpact     = errors.New("the effect of this Relay account pool change cannot be verified")
	ErrRepresentativePoolMembers    = errors.New("a group would lose its last account while it has members")
	ErrRepresentativePoolStale      = errors.New("the Relay account pool review expired or changed")
	ErrRepresentativePoolDelegation = errors.New("Relay account pool changes require administrator review")
	ErrRepresentativePoolPending    = errors.New("this Relay account pool review was already admitted; check its result")
	ErrRepresentativePoolSession    = errors.New("the authenticated session is no longer valid for this request")
)

type RepresentativePoolScopeError struct {
	GroupIDs []int64
}

func (e *RepresentativePoolScopeError) Error() string {
	return "representative access is required for every affected Relay group"
}

type RepresentativePoolChange struct {
	AccountID int64 `json:"account_id"`
	GroupID   int64 `json:"group_id,string"`
	Priority  *int  `json:"priority"`
	Remove    bool  `json:"remove,omitempty"`
}

type RepresentativePoolReview struct {
	OperationKey string    `json:"operation_key"`
	ExpiresAt    time.Time `json:"expires_at"`
	Binding      string    `json:"binding"`
}

type RepresentativePoolPreview struct {
	RepresentativePoolReview
	Changes    []RepresentativePoolChangeSummary `json:"changes"`
	CanConfirm bool                              `json:"can_confirm"`
}

type RepresentativePoolChangeSummary struct {
	AccountID   int64  `json:"account_id"`
	AccountName string `json:"account_name"`
	GroupID     int64  `json:"group_id,string"`
	GroupName   string `json:"group_name"`
	Before      *int   `json:"before"`
	After       *int   `json:"after"`
}

type representativePoolChangePlan struct {
	writer          *relay.ScopedAccountWriter
	batch           relay.ScopedAccountPoolBatch
	summary         []RepresentativePoolChangeSummary
	revisions       map[int64]representativePoolRevision
	providerVersion int64
}

type representativePoolRevision struct {
	MappingID int
	UpdatedAt time.Time
}

func (s *Service) representativePoolWriter(req RepresentativeAccountPoolRequest, facts *representativePoolFacts, groupIDs []int64) *relay.ScopedAccountWriter {
	return s.representativeAccountWriters.ForPool(req.ProviderID, facts.mappings.providerOrigins[req.ProviderID], facts.row.Platform, groupIDs)
}

func representativePoolPriority(account relay.Account, groupID int64) *int {
	if account.RelationshipPrioritiesKnown {
		for _, relationship := range account.GroupRelationships {
			if relationship.GroupID == groupID {
				return &relationship.Priority
			}
		}
	}
	return nil
}

func (s *Service) PreviewRepresentativePoolChange(ctx context.Context, req RepresentativeAccountPoolRequest, changes []RepresentativePoolChange) (*RepresentativePoolPreview, error) {
	review := RepresentativePoolReview{OperationKey: uuid.NewString(), ExpiresAt: s.currentTime().Add(representativePoolReviewLifetime).UTC()}
	plan, err := s.planRepresentativePoolChange(ctx, req, changes, review.OperationKey)
	if err != nil {
		return nil, err
	}
	review.Binding = plan.bind(req, review)
	return &RepresentativePoolPreview{
		RepresentativePoolReview: review, Changes: plan.summary,
		CanConfirm: plan.batch.AuthorityID != "" && plan.writer.AccountPoolSubmitConfigured(),
	}, nil
}

func (s *Service) ConfirmRepresentativePoolChange(ctx context.Context, req RepresentativeAccountPoolRequest, changes []RepresentativePoolChange, review RepresentativePoolReview) error {
	if _, err := uuid.Parse(review.OperationKey); err != nil || review.Binding == "" || !s.currentTime().Before(review.ExpiresAt) {
		return ErrRepresentativePoolStale
	}
	plan, err := s.planRepresentativePoolChange(ctx, req, changes, review.OperationKey)
	if err != nil {
		return err
	}
	if !hmac.Equal([]byte(review.Binding), []byte(plan.bind(req, review))) {
		return ErrRepresentativePoolStale
	}
	if plan.batch.AuthorityID == "" || !plan.writer.AccountPoolSubmitConfigured() {
		return ErrRepresentativePoolDelegation
	}
	return s.submitRepresentativePool(ctx, req, plan, review)
}

func (p *representativePoolChangePlan) bind(req RepresentativeAccountPoolRequest, review RepresentativePoolReview) string {
	review.Binding = ""
	payload, _ := json.Marshal(struct {
		Request         RepresentativeAccountPoolRequest
		Review          RepresentativePoolReview
		Batch           relay.ScopedAccountPoolBatch
		Summary         []RepresentativePoolChangeSummary
		Mappings        map[int64]representativePoolRevision
		ProviderVersion int64
	}{req, review, p.batch, p.summary, p.revisions, p.providerVersion})
	return p.writer.AccountPoolReviewBinding(payload)
}

func (s *Service) planRepresentativePoolChange(ctx context.Context, req RepresentativeAccountPoolRequest, changes []RepresentativePoolChange, key string) (*representativePoolChangePlan, error) {
	if len(changes) == 0 || len(changes) > 500 {
		return nil, ErrRepresentativeAccountSelection
	}
	changes = slices.Clone(changes)
	slices.SortFunc(changes, func(a, b RepresentativePoolChange) int {
		if order := cmp.Compare(a.AccountID, b.AccountID); order != 0 {
			return order
		}
		return cmp.Compare(a.GroupID, b.GroupID)
	})
	editGroupSet := make(map[int64]bool)
	for index, change := range changes {
		if change.AccountID <= 0 || change.GroupID <= 0 || change.Remove != (change.Priority == nil) ||
			change.Priority != nil && (*change.Priority <= 0 || *change.Priority > math.MaxInt32) ||
			index > 0 && changes[index-1].AccountID == change.AccountID && changes[index-1].GroupID == change.GroupID {
			return nil, ErrRepresentativeAccountSelection
		}
		editGroupSet[change.GroupID] = true
	}
	editGroups := make([]int64, 0, len(editGroupSet))
	for groupID := range editGroupSet {
		editGroups = append(editGroups, groupID)
	}
	slices.Sort(editGroups)

	scope, err := resolveRepresentativeGroups(ctx, s.client, req.ActorID, req.ProviderID)
	if err != nil {
		return nil, err
	}
	source := scope.mappings[representativeGroupKey{req.ProviderID, req.GroupID}]
	if source == nil {
		return nil, &RepresentativePoolScopeError{GroupIDs: []int64{req.GroupID}}
	}
	var missing []int64
	for _, id := range editGroups {
		if scope.mappings[representativeGroupKey{req.ProviderID, id}] == nil {
			missing = append(missing, id)
		}
	}
	if len(missing) > 0 {
		return nil, &RepresentativePoolScopeError{GroupIDs: missing}
	}
	writer := s.representativeAccountWriters.ForPool(req.ProviderID, scope.providerOrigins[req.ProviderID], source.Platform, editGroups)
	authorityID := ""
	if writer.AccountPoolSubmitConfigured() {
		authorityID, err = writer.AccountPoolSubmitAuthority(ctx)
		if err != nil {
			return nil, err
		}
		ctx = relay.WithAccountPoolAuthority(ctx, authorityID)
	} else if !writer.AccountPoolPreviewAvailable(ctx) {
		return nil, relay.ErrScopedAccountPoolUnavailable
	}

	facts, err := s.readRepresentativePool(ctx, req)
	if errors.Is(err, ErrRepresentativeAccountScope) {
		return nil, &RepresentativePoolScopeError{GroupIDs: []int64{req.GroupID}}
	}
	if err != nil {
		return nil, err
	}
	if facts.row.ID != source.ID || facts.mappings.providerVersions[req.ProviderID] != scope.providerVersions[req.ProviderID] {
		return nil, ErrRepresentativePoolStale
	}
	plan := &representativePoolChangePlan{
		writer:          writer,
		batch:           relay.ScopedAccountPoolBatch{OperationKey: key, Platform: facts.row.Platform, AuthorityID: authorityID, DurableReceipt: authorityID != ""},
		revisions:       make(map[int64]representativePoolRevision),
		providerVersion: facts.mappings.providerVersions[req.ProviderID],
	}
	groups := make(map[int64]relay.Group, len(facts.groupList))
	for _, group := range facts.groupList {
		groups[group.ID] = group
	}
	missing = missing[:0]
	for _, id := range editGroups {
		row := facts.mappings.mappings[representativeGroupKey{req.ProviderID, id}]
		if row == nil {
			missing = append(missing, id)
		}
	}
	if len(missing) != 0 {
		return nil, &RepresentativePoolScopeError{GroupIDs: missing}
	}
	checkedMapping := make(map[int]bool)
	for _, id := range editGroups {
		row := facts.mappings.mappings[representativeGroupKey{req.ProviderID, id}]
		group := groups[id]
		if !sameAccountPlatform(row.Platform, facts.row.Platform) || !sameAccountPlatform(group.Platform, facts.row.Platform) ||
			!strings.EqualFold(group.Status, "active") {
			return nil, ErrRepresentativePoolImpact
		}
		if !checkedMapping[row.ID] {
			editable, err := representativeDraftEditable(ctx, s.client, row)
			if err != nil {
				return nil, err
			}
			if !editable {
				return nil, ErrRepresentativeAccountDraft
			}
			checkedMapping[row.ID] = true
		}
		plan.revisions[id] = representativePoolRevision{row.ID, row.UpdatedAt}
	}
	keyGroups := plan.writer.GroupIDs()
	lastAccountID := int64(0)
	remainingBindings := make(map[int64]int)
	var pending relay.ScopedAccountPoolChange
	for _, change := range changes {
		account := facts.visible[change.AccountID]
		if account.ID == 0 {
			return nil, ErrRepresentativeAccountScope
		}
		if !account.RelationshipPrioritiesKnown {
			return nil, ErrRepresentativePoolImpact
		}
		if lastAccountID != account.ID {
			if lastAccountID != 0 {
				plan.batch.Accounts = append(plan.batch.Accounts, pending)
			}
			anchor := int64(0)
			for _, relationship := range account.GroupRelationships {
				id := relationship.GroupID
				row := facts.mappings.mappings[representativeGroupKey{req.ProviderID, id}]
				group := groups[id]
				if row == nil || !slices.Contains(keyGroups, id) || !sameAccountPlatform(row.Platform, facts.row.Platform) ||
					!sameAccountPlatform(group.Platform, facts.row.Platform) || !strings.EqualFold(group.Status, "active") {
					continue
				}
				if anchor == 0 || editGroupSet[id] && !editGroupSet[anchor] || editGroupSet[id] == editGroupSet[anchor] && id < anchor {
					anchor = id
				}
			}
			if anchor == 0 {
				return nil, ErrRepresentativePoolImpact
			}
			row := facts.mappings.mappings[representativeGroupKey{req.ProviderID, anchor}]
			plan.revisions[anchor] = representativePoolRevision{row.ID, row.UpdatedAt}
			pending = relay.ScopedAccountPoolChange{AccountID: account.ID, RequiredGroupID: anchor, Expected: []relay.AccountGroupRelationship{}}
			remainingBindings[account.ID] = len(account.GroupRelationships)
			lastAccountID = account.ID
		}
		before := representativePoolPriority(account, change.GroupID)
		if before == nil && change.Remove || before != nil && change.Priority != nil && *before == *change.Priority {
			return nil, ErrRepresentativePoolStale
		}
		if before != nil {
			pending.Expected = append(pending.Expected, relay.AccountGroupRelationship{GroupID: change.GroupID, Priority: *before})
		} else {
			remainingBindings[account.ID]++
		}
		if change.Remove {
			remainingBindings[account.ID]--
		}
		pending.Edits = append(pending.Edits, relay.ScopedAccountPoolEdit{GroupID: change.GroupID, Priority: change.Priority})
		plan.summary = append(plan.summary, RepresentativePoolChangeSummary{
			AccountID: account.ID, AccountName: account.Name, GroupID: change.GroupID, GroupName: groups[change.GroupID].Name,
			Before: before, After: change.Priority,
		})
	}
	plan.batch.Accounts = append(plan.batch.Accounts, pending)
	if len(plan.batch.Accounts) > 100 {
		return nil, ErrRepresentativeAccountSelection
	}
	for _, count := range remainingBindings {
		if count == 0 {
			// Ungrouped scheduling is outside the representative Group scope.
			return nil, ErrRepresentativePoolImpact
		}
	}
	plan.batch.ExpectedPoolCounts = representativePoolRemovalCounts(facts, plan.summary)
	if err := guardRepresentativePoolRemoval(ctx, req, facts, plan); err != nil {
		return nil, err
	}
	if err := recheckRepresentativePoolScope(ctx, s.client, req, plan); err != nil {
		return nil, err
	}
	return plan, nil
}

func representativePoolRemovalCounts(facts *representativePoolFacts, changes []RepresentativePoolChangeSummary) []relay.ScopedAccountPoolCount {
	removals := make(map[int64]bool)
	for _, edit := range changes {
		if edit.After == nil {
			removals[edit.GroupID] = true
		}
	}
	counts := make([]relay.ScopedAccountPoolCount, 0, len(removals))
	for groupID := range removals {
		count := relay.ScopedAccountPoolCount{GroupID: groupID}
		for _, account := range facts.visible {
			if belongsToAccountGroup(account, groupID) {
				count.AccountCount++
			}
		}
		counts = append(counts, count)
	}
	slices.SortFunc(counts, func(a, b relay.ScopedAccountPoolCount) int {
		return cmp.Compare(a.GroupID, b.GroupID)
	})
	return counts
}

func guardRepresentativePoolRemoval(ctx context.Context, req RepresentativeAccountPoolRequest, facts *representativePoolFacts, plan *representativePoolChangePlan) error {
	delta := make(map[int64]int)
	for _, edit := range plan.summary {
		if edit.Before == nil {
			delta[edit.GroupID]++
		}
		if edit.After == nil {
			delta[edit.GroupID]--
		}
	}
	var mayEmpty []int64
	for _, count := range plan.batch.ExpectedPoolCounts {
		if count.AccountCount+delta[count.GroupID] > 0 {
			continue
		}
		row := facts.mappings.mappings[representativeGroupKey{req.ProviderID, count.GroupID}]
		for _, assigned := range row.MemberAssignments {
			if assigned == count.GroupID {
				return ErrRepresentativePoolMembers
			}
		}
		mayEmpty = append(mayEmpty, count.GroupID)
	}
	if len(mayEmpty) == 0 {
		return nil
	}
	reader, ok := facts.provider.(relay.UserRelationshipSnapshotReader)
	if !ok {
		return ErrRepresentativePoolImpact
	}
	relationships, err := reader.ListUserRelationships(ctx)
	if err != nil || relationships == nil {
		return ErrRepresentativePoolImpact
	}
	for _, row := range relationships {
		if row.SubscriptionsUnavailable {
			return ErrRepresentativePoolImpact
		}
		for _, groupID := range mayEmpty {
			if subscriptionActive(row.Subscriptions, groupID) {
				return ErrRepresentativePoolMembers
			}
		}
	}
	return nil
}

func recheckRepresentativePoolScope(ctx context.Context, client *ent.Client, req RepresentativeAccountPoolRequest, plan *representativePoolChangePlan) error {
	scope, err := resolveRepresentativeGroups(ctx, client, req.ActorID, req.ProviderID)
	if err != nil {
		return err
	}
	if scope.providerVersions[req.ProviderID] != plan.providerVersion {
		return ErrRepresentativePoolStale
	}
	if scope.mappings[representativeGroupKey{req.ProviderID, req.GroupID}] == nil {
		return &RepresentativePoolScopeError{GroupIDs: []int64{req.GroupID}}
	}
	var missingEdits []int64
	anchorUnavailable := false
	for id, reviewed := range plan.revisions {
		row := scope.mappings[representativeGroupKey{req.ProviderID, id}]
		if row == nil {
			if slices.ContainsFunc(plan.summary, func(edit RepresentativePoolChangeSummary) bool { return edit.GroupID == id }) {
				missingEdits = append(missingEdits, id)
			} else {
				anchorUnavailable = true
			}
			continue
		}
		if row.ID != reviewed.MappingID || !row.UpdatedAt.Equal(reviewed.UpdatedAt) {
			return ErrRepresentativePoolStale
		}
	}
	if len(missingEdits) != 0 {
		slices.Sort(missingEdits)
		return &RepresentativePoolScopeError{GroupIDs: missingEdits}
	}
	if anchorUnavailable {
		return ErrRepresentativeAccountScope
	}
	return nil
}
