package relayplanning

import (
	"context"
	"crypto/hmac"
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationstep"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/google/uuid"
	"github.com/lib/pq"
)

const accountBindingLifetime = 5 * time.Minute
const accountBindingOperationPrefix = "account-workspace:"
const accountBindingStep = "account-workspace:submit"

type accountWorkspaceIntent struct {
	ProviderVersion int64                            `json:"provider_version"`
	AccountID       int64                            `json:"account_id"`
	ReceiptIdentity relay.AccountPoolReceiptIdentity `json:"receipt_identity"`
}

type workspaceBindingPlan struct {
	preview AccountBindingPreview
	scope   *accountWorkspaceProviderFacts
	writer  *relay.ScopedAccountWriter
	batch   relay.ScopedAccountPoolBatch
	groups  []int64
}

func (s *Service) PreviewAccountBinding(ctx context.Context, actorID int, isAdmin bool, req AccountBindingPreviewRequest) (*AccountBindingPreview, error) {
	key := uuid.NewString()
	expires := s.currentTime().Add(accountBindingLifetime).UTC()
	plan, err := s.reviewWorkspaceBinding(ctx, actorID, isAdmin, req, key, expires)
	if err != nil {
		return nil, err
	}
	return &plan.preview, nil
}

func (s *Service) reviewWorkspaceBinding(ctx context.Context, actorID int, isAdmin bool, req AccountBindingPreviewRequest, key string, expires time.Time) (*workspaceBindingPlan, error) {
	if req.ProviderID <= 0 || req.AccountID <= 0 || actorID <= 0 {
		return nil, ErrAccountBindingSelection
	}
	scope, account, digest, err := s.readWorkspaceAccount(ctx, actorID, isAdmin, req.ProviderID, req.AccountID)
	if err != nil {
		return nil, err
	}
	preview, err := previewWorkspaceAccount(scope, account, digest, req)
	if err != nil {
		return nil, err
	}
	plan := &workspaceBindingPlan{scope: scope, preview: *preview}
	plan.preview.ExpiresAt = expires
	if len(preview.AddedGroups)+len(preview.RemovedGroups) == 0 {
		plan.preview.CanConfirm = true
		plan.preview.OperationKey = key
		return plan, nil
	}
	change, scopeGroups, writer, reason := s.workspaceScopedChange(scope, account, preview)
	if reason != "" {
		plan.preview.UnavailableReason = reason
		return plan, nil
	}
	authority, err := writer.AccountPoolSubmitAuthority(ctx)
	if err != nil {
		plan.preview.UnavailableReason = "scoped_writer_unavailable"
		return plan, nil
	}

	verifiedCtx := relay.WithAccountPoolAuthority(ctx, authority)
	scoped, observed, observedDigest, err := s.readWorkspaceAccount(verifiedCtx, actorID, isAdmin, req.ProviderID, req.AccountID)
	if errors.Is(err, relay.ErrAccountPoolAuthority) {
		plan.preview.UnavailableReason = "authority_unverified"
		return plan, nil
	}
	if err != nil {
		return nil, err
	}
	bound, err := previewWorkspaceAccount(scoped, observed, observedDigest, req)
	if err != nil {
		return nil, err
	}
	if bound.Fingerprint != preview.Fingerprint || !observed.RelationshipPrioritiesKnown {
		return nil, ErrAccountBindingReview
	}
	batch := relay.ScopedAccountPoolBatch{
		AuthorityID: authority, OperationKey: key, Platform: observed.Platform, DurableReceipt: true,
		Accounts: []relay.ScopedAccountPoolChange{change},
	}
	if len(bound.RemovedGroups) > 0 {
		reader := scoped.provider.(relay.AccountRelationshipReader)
		all, err := reader.ListAccountsForPlatform(verifiedCtx, observed.Platform)
		if err != nil {
			return nil, ErrAccountBindingUnavailable
		}
		for _, group := range bound.RemovedGroups {
			count, err := workspacePoolCount(all, observed, group.GroupID)
			if err != nil {
				return nil, err
			}
			batch.ExpectedPoolCounts = append(batch.ExpectedPoolCounts, relay.ScopedAccountPoolCount{GroupID: group.GroupID, AccountCount: count})
		}
		slices.SortFunc(batch.ExpectedPoolCounts, func(a, b relay.ScopedAccountPoolCount) int {
			if a.GroupID < b.GroupID {
				return -1
			}
			if a.GroupID > b.GroupID {
				return 1
			}
			return 0
		})
	}
	plan.scope, plan.writer, plan.batch, plan.groups = scoped, writer, batch, scopeGroups
	plan.preview = *bound
	plan.preview.CanConfirm, plan.preview.OperationKey, plan.preview.ExpiresAt = true, key, expires
	plan.preview.Fingerprint = writer.AccountPoolReviewBinding([]byte(jsonFingerprint(struct {
		Snapshot  string
		ExpiresAt time.Time
		Batch     relay.ScopedAccountPoolBatch
	}{bound.Fingerprint, expires, batch})))
	return plan, nil
}

func (s *Service) workspaceScopedChange(scope *accountWorkspaceProviderFacts, account relay.Account, preview *AccountBindingPreview) (relay.ScopedAccountPoolChange, []int64, *relay.ScopedAccountWriter, string) {
	change := relay.ScopedAccountPoolChange{AccountID: account.ID, Expected: []relay.AccountGroupRelationship{}}
	if !account.RelationshipPrioritiesKnown {
		return change, nil, nil, "relationships_unverified"
	}
	if len(account.GroupRelationships)+len(preview.AddedGroups)-len(preview.RemovedGroups) == 0 {
		return change, nil, nil, "requires_bound_group"
	}
	affected := make([]int64, 0, len(preview.AddedGroups)+len(preview.RemovedGroups))
	appendEdit := func(id int64, priority *int) {
		change.Edits = append(change.Edits, relay.ScopedAccountPoolEdit{GroupID: id, Priority: priority})
		affected = append(affected, id)
	}
	for _, group := range preview.AddedGroups {
		appendEdit(group.GroupID, intPointer(accountPriority))
	}
	for _, group := range preview.RemovedGroups {
		for _, existing := range account.GroupRelationships {
			if existing.GroupID == group.GroupID {
				change.Expected = append(change.Expected, existing)
				break
			}
		}
		appendEdit(group.GroupID, nil)
	}

	anchors := make([]int64, 0, len(account.GroupRelationships))
	for _, binding := range account.GroupRelationships {
		if local, ok := scope.manageable[binding.GroupID]; ok &&
			sameAccountPlatform(local.group.Platform, account.Platform) &&
			strings.EqualFold(scope.groups[binding.GroupID].Status, "active") {
			anchors = append(anchors, binding.GroupID)
		}
	}
	if len(anchors) == 0 {
		return change, nil, nil, "requires_authorized_anchor"
	}
	slices.Sort(anchors)
	for _, anchor := range anchors {
		groups := append(slices.Clone(affected), anchor)
		slices.Sort(groups)
		groups = slices.Compact(groups)
		if slices.ContainsFunc(groups, func(id int64) bool { return !strings.EqualFold(scope.groups[id].Status, "active") }) {
			continue
		}
		writer := s.representativeAccountWriters.ForPool(scope.providerID, scope.origin, account.Platform, groups)
		if writer.AccountPoolSubmitConfigured() {
			change.RequiredGroupID = anchor
			return change, groups, writer, ""
		}
	}
	return change, nil, nil, "scoped_writer_unavailable"
}

func workspacePoolCount(accounts []relay.Account, reviewed relay.Account, groupID int64) (int, error) {
	seen := make(map[int64]bool, len(accounts))
	count := 0
	currentMatches := false
	for _, account := range accounts {
		if !sameAccountPlatform(account.Platform, reviewed.Platform) {
			continue
		}
		if account.ID <= 0 || seen[account.ID] || !account.RelationshipPrioritiesKnown {
			return 0, ErrAccountBindingUnavailable
		}
		seen[account.ID] = true
		if account.ID == reviewed.ID {
			currentMatches = slices.Equal(account.GroupRelationships, reviewed.GroupRelationships)
		}
		if belongsToAccountGroup(account, groupID) {
			count++
		}
	}
	if !currentMatches || count == 0 {
		return 0, ErrAccountBindingReview
	}
	return count, nil
}

func (s *Service) ApplyAccountBinding(ctx context.Context, actorID int, isAdmin bool, req AccountBindingApplyRequest) (*AccountBindingApplyResult, error) {
	if _, err := uuid.Parse(req.OperationKey); err != nil || req.ExpectedFingerprint == "" || req.ExpectedRevision == "" {
		return nil, ErrAccountBindingSelection
	}
	row, err := s.findWorkspaceOperation(ctx, actorID, req.OperationKey)
	if err == nil {
		var plan Plan
		if decodeJSONMap(row.TargetSnapshot, &plan) != nil || plan.AccountWorkspace == nil ||
			row.ProviderID != req.ProviderID || plan.AccountWorkspace.AccountID != req.AccountID ||
			plan.RelationshipFingerprint != req.ExpectedFingerprint {
			return nil, ErrAccountBindingScope
		}
		return workspaceBindingResult(req.OperationKey, workspaceOperationStatus(row)), nil
	}
	if !ent.IsNotFound(err) {
		return nil, err
	}
	if !s.currentTime().Before(req.ExpiresAt) || req.ExpiresAt.After(s.currentTime().Add(accountBindingLifetime)) {
		return nil, ErrAccountBindingReview
	}
	plan, err := s.reviewWorkspaceBinding(ctx, actorID, isAdmin, AccountBindingPreviewRequest{
		ProviderID: req.ProviderID, AccountID: req.AccountID, GroupIDs: req.GroupIDs,
	}, req.OperationKey, req.ExpiresAt)
	if err != nil {
		return nil, err
	}
	if !plan.preview.CanConfirm {
		return nil, ErrAccountBindingUnavailable
	}
	if plan.preview.Revision != req.ExpectedRevision || !hmac.Equal([]byte(plan.preview.Fingerprint), []byte(req.ExpectedFingerprint)) {
		return nil, ErrAccountBindingReview
	}
	if plan.writer == nil {
		return workspaceBindingResult("", "unchanged"), nil
	}
	submission, err := plan.writer.PrepareAccountPoolSubmission(plan.batch)
	if err != nil {
		return nil, ErrAccountBindingUnavailable
	}
	execution, err := s.admitWorkspaceBinding(ctx, actorID, isAdmin, req, plan, submission.Identity)
	if err != nil {
		return nil, err
	}
	opCtx, cancel := OperationContext(ctx)
	defer cancel()
	defer s.invalidateProviderFacts(ctx, req.ProviderID, plan.batch.Platform)
	err = plan.writer.SubmitAccountPool(opCtx, submission)
	switch {
	case err == nil:
		if s.settleWorkspaceBinding(opCtx, execution.operationID, submission.Identity, "committed") == nil {
			return workspaceBindingResult(req.OperationKey, "committed"), nil
		}
	case errors.Is(err, relay.ErrScopedPoolRejected), errors.Is(err, relay.ErrScopedPoolStale),
		errors.Is(err, relay.ErrScopedPoolSubscriptions), errors.Is(err, relay.ErrScopedPoolNotCommitted),
		errors.Is(err, relay.ErrAccountPoolAuthority):
		if s.settleWorkspaceBinding(opCtx, execution.operationID, submission.Identity, "not_committed") == nil {
			return workspaceBindingResult(req.OperationKey, "rejected"), nil
		}
	}
	s.interruptWorkspaceBinding(opCtx, execution)
	return workspaceBindingResult(req.OperationKey, "unknown"), nil
}

func lockWorkspaceAuthority(ctx context.Context, tx *ent.Tx, actorID, providerID int) error {
	for _, statement := range []struct {
		sql  string
		args []any
	}{
		{"SET LOCAL lock_timeout = '250ms'", nil},
		{"LOCK TABLE directory_sources, directory_sync_runs, relay_group_mappings IN SHARE MODE", nil},
		{"SELECT id FROM users WHERE id = $1 FOR SHARE", []any{actorID}},
		{"SELECT id FROM relay_providers WHERE id = $1 FOR SHARE", []any{providerID}},
	} {
		if _, err := tx.ExecContext(ctx, statement.sql, statement.args...); err != nil {
			var pgErr *pq.Error
			if errors.As(err, &pgErr) && pgErr.Code == "55P03" {
				return ErrAccountBindingReview
			}
			return err
		}
	}
	return nil
}

func (s *Service) admitWorkspaceBinding(ctx context.Context, actorID int, isAdmin bool, req AccountBindingApplyRequest, plan *workspaceBindingPlan, receipt relay.AccountPoolReceiptIdentity) (*durableExecution, error) {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	tx, err := s.client.Tx(ctx)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback()
	if err := lockWorkspaceAuthority(ctx, tx, actorID, req.ProviderID); err != nil {
		return nil, err
	}
	client := tx.Client()
	actor, err := client.User.Get(ctx, actorID)
	if err != nil {
		return nil, err
	}
	if !workspaceSessionCurrent(s.currentTime(), actor, isAdmin, req) {
		return nil, ErrAccountBindingSession
	}
	providers, local, err := loadAccountWorkspaceScope(ctx, client, actorID, isAdmin, req.ProviderID)
	if err != nil {
		return nil, err
	}
	if len(providers) != 1 || providers[0].ConfigurationVersion != plan.scope.version || providers[0].BaseURL != plan.scope.origin {
		return nil, ErrAccountBindingReview
	}
	mappings := make([]Mapping, 0, len(plan.groups))
	seen := make(map[int]bool)
	for _, id := range plan.groups {
		want := plan.scope.manageable[id]
		got, allowed := local[req.ProviderID][id]
		if !allowed {
			return nil, ErrAccountBindingScope
		}
		if got.group.MappingID != want.group.MappingID || !got.when.Equal(want.when) {
			return nil, ErrAccountBindingReview
		}
		if seen[got.group.MappingID] {
			continue
		}
		row, err := client.RelayGroupMapping.Get(ctx, got.group.MappingID)
		if err != nil {
			return nil, err
		}
		editable, err := representativeDraftEditable(ctx, client, row)
		if err != nil {
			return nil, err
		}
		if !editable {
			return nil, ErrAccountBindingReview
		}
		for _, count := range plan.batch.ExpectedPoolCounts {
			if count.AccountCount == 1 && slices.Contains(row.GroupIds, count.GroupID) {
				for _, memberGroup := range row.MemberAssignments {
					if memberGroup == count.GroupID {
						return nil, ErrAccountBindingReview
					}
				}
			}
		}
		mappings = append(mappings, mappingFromEnt(row))
		seen[row.ID] = true
	}
	slices.SortFunc(mappings, func(a, b Mapping) int { return a.ID - b.ID })
	execution, err := persistDurableExecution(ctx, client, mappings, &Plan{
		MappingID: mappings[0].ID, ProviderID: req.ProviderID, Platform: plan.batch.Platform,
		RelationshipFingerprint: req.ExpectedFingerprint,
		AccountWorkspace: &accountWorkspaceIntent{
			ProviderVersion: plan.scope.version, AccountID: req.AccountID, ReceiptIdentity: receipt,
		},
	}, ExecuteRequest{
		OperationKey:      accountBindingOperationPrefix + req.OperationKey,
		InitiatedByUserID: actorID,
	}, []durableStepPlan{{
		Key: accountBindingStep, Action: "submit", RelationshipType: "account_pool_batch",
		Direction:      relationshipoperationstep.DirectionTarget,
		ExpectedResult: map[string]any{"authority_id": receipt.AuthorityID, "operation_key": receipt.OperationKey},
	}})
	if err != nil {
		var busy *ActiveRelationshipOperationError
		if ent.IsConstraintError(err) || errors.As(err, &busy) {
			return nil, ErrAccountBindingReview
		}
		return nil, err
	}
	execution.client = client
	now := s.currentTime()
	if !workspaceSessionCurrent(now, actor, isAdmin, req) {
		return nil, ErrAccountBindingSession
	}
	if !now.Before(req.ExpiresAt) {
		return nil, ErrAccountBindingReview
	}
	if err := execution.dispatch(ctx); err != nil {
		return nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}
	execution.client = s.client
	return execution, nil
}

func workspaceSessionCurrent(now time.Time, actor *ent.User, admin bool, req AccountBindingApplyRequest) bool {
	return !req.SessionIssuedAt.IsZero() && now.Before(req.SessionExpiresAt) &&
		(actor.TokenValidAfter == nil || !req.SessionIssuedAt.Before(*actor.TokenValidAfter)) &&
		actor.RelayDisabledAt == nil && (string(actor.Role) == "admin") == admin
}

func (s *Service) findWorkspaceOperation(ctx context.Context, actorID int, key string) (*ent.RelationshipOperation, error) {
	return s.client.RelationshipOperation.Query().Where(
		relationshipoperation.InitiatedByUserIDEQ(actorID),
		relationshipoperation.OperationKeyEQ(accountBindingOperationPrefix+key),
	).Only(ctx)
}

func workspaceOperationStatus(row *ent.RelationshipOperation) string {
	switch row.Lifecycle {
	case relationshipoperation.LifecycleApplied:
		return "committed"
	case relationshipoperation.LifecycleRestored:
		return "rejected"
	default:
		return "unknown"
	}
}

func workspaceBindingResult(key, status string) *AccountBindingApplyResult {
	return &AccountBindingApplyResult{OperationKey: key, Status: status}
}
