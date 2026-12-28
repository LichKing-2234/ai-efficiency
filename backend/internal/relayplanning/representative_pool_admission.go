package relayplanning

import (
	"context"
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationattempt"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/ent/relationshipoperationstep"
	"github.com/ai-efficiency/backend/internal/directoryfacts"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/google/uuid"
	"github.com/lib/pq"
)

const representativePoolStepKey = "representative:account_pool"
const representativePoolOperationPrefix = "representative-account-pool:"

type representativePoolIntent struct {
	Batch             relay.ScopedAccountPoolBatch     `json:"batch"`
	ReceiptIdentity   relay.AccountPoolReceiptIdentity `json:"receipt_identity"`
	ProviderVersion   int64                            `json:"provider_version"`
	DirectorySnapshot directoryfacts.Snapshot          `json:"directory_snapshot"`
	CredentialBinding string                           `json:"credential_binding"`
}

func (intent representativePoolIntent) hasDurableReceipt() bool {
	return intent.Batch.DurableReceipt && intent.ReceiptIdentity.Complete() &&
		intent.ReceiptIdentity.AuthorityID == intent.Batch.AuthorityID &&
		intent.ReceiptIdentity.OperationKey == intent.Batch.OperationKey
}

func representativePoolOperationKey(key string) string {
	return representativePoolOperationPrefix + key
}

func poolCredentialBinding(writer *relay.ScopedAccountWriter, batch relay.ScopedAccountPoolBatch) string {
	groups := writer.GroupIDs()
	slices.Sort(groups)
	return writer.AccountPoolReviewBinding([]byte(jsonFingerprint(struct {
		Batch  relay.ScopedAccountPoolBatch
		Groups []int64
	}{batch, groups})))
}

// Acquire only the publication and mapping tables whose new rows can change
// the selected grant (including new sources or duplicate group claims). Their
// existing writers need no new protocol. User and Provider changes conflict
// on the individual rows. The shared locks never span a Relay call.
func lockRepresentativePoolAuthority(ctx context.Context, tx *ent.Tx, req RepresentativeAccountPoolRequest) error {
	queries := []struct {
		sql  string
		args []any
	}{
		{"SET LOCAL lock_timeout = '250ms'", nil},
		{"LOCK TABLE directory_sources, directory_sync_runs, relay_group_mappings IN SHARE MODE", nil},
		{"SELECT id FROM users WHERE id = $1 FOR SHARE", []any{req.ActorID}},
		{"SELECT id FROM relay_providers WHERE id = $1 FOR SHARE", []any{req.ProviderID}},
	}
	for _, query := range queries {
		if _, err := tx.ExecContext(ctx, query.sql, query.args...); err != nil {
			var pgErr *pq.Error
			if errors.As(err, &pgErr) && pgErr.Code == "55P03" {
				return ErrRepresentativePoolStale
			}
			return err
		}
	}
	return nil
}

func (s *Service) admitRepresentativePool(ctx context.Context, req RepresentativeAccountPoolRequest, reviewed *representativePoolChangePlan, review RepresentativePoolReview, receiptIdentity relay.AccountPoolReceiptIdentity) (*durableExecution, representativePoolIntent, error) {
	ctx, cancel := context.WithTimeout(ctx, 3*time.Second)
	defer cancel()
	tx, err := s.client.Tx(ctx)
	if err != nil {
		return nil, representativePoolIntent{}, err
	}
	defer tx.Rollback()
	if err := lockRepresentativePoolAuthority(ctx, tx, req); err != nil {
		return nil, representativePoolIntent{}, err
	}
	client := tx.Client()
	actor, err := client.User.Get(ctx, req.ActorID)
	if err != nil {
		return nil, representativePoolIntent{}, err
	}
	now := s.currentTime()
	if req.AccessTokenIssuedAt.IsZero() || !now.Before(req.AccessTokenExpiresAt) ||
		actor.TokenValidAfter != nil && req.AccessTokenIssuedAt.Before(*actor.TokenValidAfter) {
		return nil, representativePoolIntent{}, ErrRepresentativePoolSession
	}
	if err := recheckRepresentativePoolScope(ctx, client, req, reviewed); err != nil {
		return nil, representativePoolIntent{}, err
	}
	if !s.currentTime().Before(review.ExpiresAt) {
		return nil, representativePoolIntent{}, ErrRepresentativePoolStale
	}
	view, ok, err := directoryfacts.New(client).Current(ctx)
	if err != nil {
		return nil, representativePoolIntent{}, err
	}
	if !ok {
		return nil, representativePoolIntent{}, ErrRepresentativeAccountScope
	}
	key := representativePoolOperationKey(review.OperationKey)
	exists, err := client.RelationshipOperation.Query().Where(relationshipoperation.OperationKeyEQ(key)).Exist(ctx)
	if err != nil {
		return nil, representativePoolIntent{}, err
	}
	if exists {
		return nil, representativePoolIntent{}, ErrRepresentativePoolPending
	}
	intent := representativePoolIntent{
		Batch: reviewed.batch, ReceiptIdentity: receiptIdentity, ProviderVersion: reviewed.providerVersion,
		DirectorySnapshot: view.Snapshot(), CredentialBinding: poolCredentialBinding(reviewed.writer, reviewed.batch),
	}
	mappingIDs := make([]int, 0, len(reviewed.revisions))
	for _, change := range reviewed.summary {
		mappingIDs = append(mappingIDs, reviewed.revisions[change.GroupID].MappingID)
	}
	slices.Sort(mappingIDs)
	mappingIDs = slices.Compact(mappingIDs)
	mappings := make([]Mapping, 0, len(mappingIDs))
	for _, id := range mappingIDs {
		row, err := client.RelayGroupMapping.Get(ctx, id)
		if err != nil {
			return nil, representativePoolIntent{}, err
		}
		editable, err := representativeDraftEditable(ctx, client, row)
		if err != nil {
			return nil, representativePoolIntent{}, err
		}
		if !editable {
			return nil, representativePoolIntent{}, ErrRepresentativePoolPending
		}
		mappings = append(mappings, mappingFromEnt(row))
	}
	plan := &Plan{RepresentativePool: &intent, MappingID: mappingIDs[0], ProviderID: req.ProviderID,
		Platform: intent.Batch.Platform, RelationshipFingerprint: review.Binding}
	step := durableStepPlan{
		Key: representativePoolStepKey, Action: "submit", RelationshipType: "account_pool_batch",
		Direction:      relationshipoperationstep.DirectionTarget,
		ExpectedResult: map[string]any{"authority_id": intent.Batch.AuthorityID, "operation_key": intent.Batch.OperationKey},
	}
	execution, err := persistDurableExecution(ctx, client, mappings, plan,
		ExecuteRequest{OperationKey: key, InitiatedByUserID: req.ActorID}, []durableStepPlan{step})
	if err != nil {
		var busy *ActiveRelationshipOperationError
		if ent.IsConstraintError(err) || errors.As(err, &busy) {
			return nil, representativePoolIntent{}, ErrRepresentativePoolPending
		}
		return nil, representativePoolIntent{}, err
	}
	execution.client = client
	// This commit is the last authorization check and the only dispatch
	// admission point. An existing operation cannot dispatch another request.
	if !s.currentTime().Before(req.AccessTokenExpiresAt) {
		return nil, representativePoolIntent{}, ErrRepresentativePoolSession
	}
	if !s.currentTime().Before(review.ExpiresAt) {
		return nil, representativePoolIntent{}, ErrRepresentativePoolStale
	}
	if err := execution.dispatch(ctx); err != nil {
		return nil, representativePoolIntent{}, err
	}
	if err := tx.Commit(); err != nil {
		return nil, representativePoolIntent{}, err
	}
	execution.client = s.client
	return execution, intent, nil
}

func (s *Service) submitRepresentativePool(ctx context.Context, req RepresentativeAccountPoolRequest, plan *representativePoolChangePlan, review RepresentativePoolReview) error {
	submission, err := plan.writer.PrepareAccountPoolSubmission(plan.batch)
	if err != nil {
		return err
	}
	execution, intent, err := s.admitRepresentativePool(ctx, req, plan, review, submission.Identity)
	if err != nil {
		return err
	}
	dispatchCtx, cancel := OperationContext(ctx)
	defer cancel()
	defer s.interruptRepresentativePool(ctx, execution)
	defer s.invalidateProviderFacts(ctx, req.ProviderID, intent.Batch.Platform)
	err = plan.writer.SubmitAccountPool(dispatchCtx, submission)
	if err == nil {
		if err := s.finishRepresentativePoolReceipt(ctx, execution, intent, intent.ReceiptIdentity, 0); err != nil {
			return relay.ErrUpstreamOutcomeUnknown
		}
		return nil
	}
	if errors.Is(err, relay.ErrScopedPoolStale) || errors.Is(err, relay.ErrScopedPoolSubscriptions) ||
		errors.Is(err, relay.ErrAccountPoolAuthority) || errors.Is(err, relay.ErrScopedPoolRejected) ||
		errors.Is(err, relay.ErrScopedPoolNotCommitted) {
		if closeErr := s.finishRepresentativePoolRejection(ctx, execution, intent.ReceiptIdentity, 0); closeErr != nil {
			return relay.ErrUpstreamOutcomeUnknown
		}
		return err
	}
	return relay.ErrUpstreamOutcomeUnknown
}

func (s *Service) interruptRepresentativePool(ctx context.Context, execution *durableExecution) {
	if execution.finished {
		return
	}
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
	defer cancel()
	tx, err := s.client.Tx(ctx)
	if err != nil {
		return
	}
	defer tx.Rollback()
	count, err := tx.RelationshipOperation.Update().Where(
		relationshipoperation.IDEQ(execution.operationID),
		relationshipoperation.LifecycleEQ(relationshipoperation.LifecycleApplying),
	).SetLifecycle(relationshipoperation.LifecycleInterrupted).Save(ctx)
	if err != nil || count != 1 {
		return
	}
	if err := tx.RelationshipOperationAttempt.UpdateOneID(execution.attemptID).
		SetStatus(relationshipoperationattempt.StatusInterrupted).SetCompletedAt(s.currentTime()).Exec(ctx); err != nil {
		return
	}
	_ = tx.Commit()
}

func (s *Service) finishRepresentativePoolRejection(ctx context.Context, execution *durableExecution, proof relay.AccountPoolReceiptIdentity, adminID int) error {
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
	defer cancel()
	tx, err := s.client.Tx(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	now := s.currentTime()
	result := map[string]any{"status": "rejected"}
	if proof.Complete() {
		result["receipt"] = proof
	}
	if adminID > 0 {
		result["reconciled_by"] = adminID
	}
	count, err := tx.RelationshipOperation.Update().Where(
		relationshipoperation.IDEQ(execution.operationID),
		relationshipoperation.LifecycleIn(relationshipoperation.LifecycleApplying, relationshipoperation.LifecycleInterrupted),
	).SetLifecycle(relationshipoperation.LifecycleRestored).SetTerminalResult(result).SetCompletedAt(now).Save(ctx)
	if err != nil {
		return err
	}
	if count != 1 {
		row, err := tx.RelationshipOperation.Get(ctx, execution.operationID)
		if err == nil && row.Lifecycle == relationshipoperation.LifecycleRestored {
			execution.finished = true
			return nil
		}
		return relay.ErrUpstreamOutcomeUnknown
	}
	if _, err := tx.RelationshipOperationStep.Update().Where(
		relationshipoperationstep.OperationIDEQ(execution.operationID),
	).SetLifecycle(relationshipoperationstep.LifecycleFailed).Save(ctx); err != nil {
		return err
	}
	if _, err := tx.RelationshipOperationMapping.Update().Where(
		relationshipoperationmapping.OperationIDEQ(execution.operationID),
	).SetActive(false).SetReleasedAt(now).Save(ctx); err != nil {
		return err
	}
	if err := tx.RelationshipOperationAttempt.UpdateOneID(execution.attemptID).
		SetStatus(relationshipoperationattempt.StatusFailed).SetResult(result).SetCompletedAt(now).Exec(ctx); err != nil {
		return err
	}
	if err := tx.Commit(); err != nil {
		return err
	}
	execution.finished = true
	return nil
}

func (s *Service) finishRepresentativePoolReceipt(ctx context.Context, execution *durableExecution, intent representativePoolIntent, proof relay.AccountPoolReceiptIdentity, adminID int) error {
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
	defer cancel()
	tx, err := s.client.Tx(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	// Serialize receipt reconciliation with another status reader or the
	// original caller. It can only settle the exact accepted batch.
	if _, err := tx.ExecContext(ctx, "SELECT id FROM relationship_operations WHERE id = $1 FOR UPDATE", execution.operationID); err != nil {
		return err
	}
	client := tx.Client()
	row, err := client.RelationshipOperation.Get(ctx, execution.operationID)
	if err != nil {
		return err
	}
	if row.Lifecycle != relationshipoperation.LifecycleApplied {
		if row.Lifecycle != relationshipoperation.LifecycleApplying && row.Lifecycle != relationshipoperation.LifecycleInterrupted {
			return relay.ErrUpstreamOutcomeUnknown
		}
		execution.client = client
		receipt := map[string]any{"operation_key": intent.Batch.OperationKey, "authority_id": intent.Batch.AuthorityID}
		if proof.Complete() {
			receipt["receipt"] = proof
		}
		if adminID > 0 {
			receipt["reconciled_by"] = adminID
		}
		if err := execution.verifyStep(ctx, representativePoolStepKey, receipt); err != nil {
			execution.client = s.client
			return err
		}
		execution.client = s.client
		if err := execution.finishApplied(ctx, client, receipt, s.currentTime()); err != nil {
			return err
		}
	}
	if err := tx.Commit(); err != nil {
		return err
	}
	execution.finished = true
	return nil
}

type PendingPoolOperation struct {
	OperationKey string `json:"operation_key"`
}

func (s *Service) pendingRepresentativePoolQuery(actorID int) *ent.RelationshipOperationQuery {
	return s.client.RelationshipOperation.Query().Where(
		relationshipoperation.InitiatedByUserIDEQ(actorID),
		relationshipoperation.OperationKeyHasPrefix(representativePoolOperationPrefix),
		relationshipoperation.LifecycleIn(relationshipoperation.LifecycleApplying, relationshipoperation.LifecycleInterrupted),
	)
}

func (s *Service) HasPendingRepresentativePoolOperations(ctx context.Context, actorID int) (bool, error) {
	return s.pendingRepresentativePoolQuery(actorID).Exist(ctx)
}

func (s *Service) ListPendingRepresentativePoolOperations(ctx context.Context, actorID int) ([]PendingPoolOperation, error) {
	keys, err := s.pendingRepresentativePoolQuery(actorID).
		Order(ent.Desc(relationshipoperation.FieldID)).Select(relationshipoperation.FieldOperationKey).Strings(ctx)
	if err != nil {
		return nil, err
	}
	out := make([]PendingPoolOperation, 0, len(keys))
	for _, key := range keys {
		out = append(out, PendingPoolOperation{OperationKey: strings.TrimPrefix(key, representativePoolOperationPrefix)})
	}
	return out, nil
}

func (s *Service) RepresentativePoolOperationStatus(ctx context.Context, actorID int, key string) (string, error) {
	if _, err := uuid.Parse(key); err != nil {
		return "", ErrRepresentativeAccountSelection
	}
	row, err := s.client.RelationshipOperation.Query().Where(
		relationshipoperation.OperationKeyEQ(representativePoolOperationKey(key)),
		relationshipoperation.InitiatedByUserIDEQ(actorID),
	).Only(ctx)
	if ent.IsNotFound(err) {
		return "", ErrRepresentativeAccountScope
	}
	if err != nil {
		return "", err
	}
	if status := representativePoolTerminalStatus(row); status != "" {
		return status, nil
	}
	var plan Plan
	if err := decodeJSONMap(row.TargetSnapshot, &plan); err != nil || plan.RepresentativePool == nil {
		return "unknown", nil
	}
	intent := *plan.RepresentativePool
	provider, err := s.client.RelayProvider.Get(ctx, row.ProviderID)
	if err != nil || provider.ConfigurationVersion != intent.ProviderVersion || !provider.Enabled || provider.ServiceType != "sub2api" {
		return "unknown", nil
	}
	var groups []int64
	for _, account := range intent.Batch.Accounts {
		for _, edit := range account.Edits {
			groups = append(groups, edit.GroupID)
		}
	}
	writer := s.representativeAccountWriters.ForPool(row.ProviderID, provider.BaseURL, intent.Batch.Platform, groups)
	if !writer.AccountPoolSubmitConfigured() || poolCredentialBinding(writer, intent.Batch) != intent.CredentialBinding {
		return "unknown", nil
	}
	if !writer.AccountPoolCommitted(ctx, intent.Batch.AuthorityID, intent.Batch.OperationKey) {
		return "unknown", nil
	}
	return s.reconcileRepresentativePool(ctx, row, intent, relay.AccountPoolReceipt{Status: "committed"}, 0)
}

func (s *Service) RecoverRepresentativePoolReceipt(ctx context.Context, operationID, adminID int) (string, error) {
	row, err := s.client.RelationshipOperation.Get(ctx, operationID)
	if err != nil {
		return "", err
	}
	var plan Plan
	if err := decodeJSONMap(row.TargetSnapshot, &plan); err != nil || plan.RepresentativePool == nil {
		return "", ErrRepresentativeAccountSelection
	}
	if status := representativePoolTerminalStatus(row); status != "" {
		return status, nil
	}
	intent := *plan.RepresentativePool
	if !intent.hasDurableReceipt() {
		return "unknown", nil
	}
	provider, err := s.resolver.Resolve(ctx, row.ProviderID)
	if err != nil {
		return "unknown", nil
	}
	reader, ok := provider.(relay.AccountPoolRecoveryReader)
	if !ok {
		return "unknown", nil
	}
	receipt, ok := reader.RecoverAccountPoolReceipt(ctx, intent.ReceiptIdentity)
	if !ok || receipt.AccountPoolReceiptIdentity != intent.ReceiptIdentity {
		return "unknown", nil
	}
	return s.reconcileRepresentativePool(ctx, row, intent, receipt, adminID)
}

func representativePoolTerminalStatus(row *ent.RelationshipOperation) string {
	switch row.Lifecycle {
	case relationshipoperation.LifecycleApplied:
		return "committed"
	case relationshipoperation.LifecycleRestored:
		return "rejected"
	default:
		return ""
	}
}

func (s *Service) reconcileRepresentativePool(ctx context.Context, row *ent.RelationshipOperation, intent representativePoolIntent, receipt relay.AccountPoolReceipt, adminID int) (string, error) {
	attempt, err := row.QueryAttempts().Only(ctx)
	if err != nil {
		return "unknown", nil
	}
	execution := &durableExecution{client: s.client, operationID: row.ID, attemptID: attempt.ID}
	switch receipt.Status {
	case "committed":
		if err := s.finishRepresentativePoolReceipt(ctx, execution, intent, receipt.AccountPoolReceiptIdentity, adminID); err == nil {
			return "committed", nil
		}
	case "not_committed":
		if err := s.finishRepresentativePoolRejection(ctx, execution, receipt.AccountPoolReceiptIdentity, adminID); err == nil {
			return "rejected", nil
		}
	}
	return "unknown", nil
}

func (s *Service) pendingRepresentativePool(ctx context.Context, req RepresentativeAccountPoolRequest, mappingID int) string {
	row, err := s.client.RelationshipOperationMapping.Query().Where(
		relationshipoperationmapping.MappingIDEQ(mappingID),
		relationshipoperationmapping.ActiveEQ(true),
	).QueryOperation().Where(relationshipoperation.InitiatedByUserIDEQ(req.ActorID)).Only(ctx)
	if err != nil {
		return ""
	}
	var plan Plan
	if err := decodeJSONMap(row.TargetSnapshot, &plan); err != nil || plan.RepresentativePool == nil {
		return ""
	}
	batch := plan.RepresentativePool.Batch
	for _, account := range batch.Accounts {
		if slices.ContainsFunc(account.Edits, func(edit relay.ScopedAccountPoolEdit) bool { return edit.GroupID == req.GroupID }) {
			return batch.OperationKey
		}
	}
	return ""
}
