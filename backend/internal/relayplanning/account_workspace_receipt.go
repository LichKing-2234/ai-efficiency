package relayplanning

import (
	"context"
	"errors"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationattempt"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/ent/relationshipoperationstep"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/google/uuid"
)

// A representative can locate their own unresolved operations after a grant
// changes. This list exposes operation keys only, independently of account data.
func (s *Service) PendingAccountBindings(ctx context.Context, actorID int) ([]string, error) {
	keys, err := s.client.RelationshipOperation.Query().Where(
		relationshipoperation.InitiatedByUserIDEQ(actorID),
		relationshipoperation.OperationKeyHasPrefix(accountBindingOperationPrefix),
		relationshipoperation.LifecycleIn(relationshipoperation.LifecycleApplying, relationshipoperation.LifecycleInterrupted),
	).Select(relationshipoperation.FieldOperationKey).Strings(ctx)
	if err != nil {
		return nil, err
	}
	result := make([]string, 0, len(keys))
	for _, key := range keys {
		result = append(result, strings.TrimPrefix(key, accountBindingOperationPrefix))
	}
	return result, nil
}

func (s *Service) AccountBindingStatus(ctx context.Context, actorID int, isAdmin bool, key string) (*AccountBindingApplyResult, error) {
	if _, err := uuid.Parse(key); err != nil {
		return nil, ErrAccountBindingSelection
	}
	if err := verifyAccountWorkspaceActor(ctx, s.client, actorID, isAdmin); err != nil {
		return nil, err
	}
	var row *ent.RelationshipOperation
	var err error
	if isAdmin {
		row, err = s.client.RelationshipOperation.Query().Where(
			relationshipoperation.OperationKeyEQ(accountBindingOperationPrefix + key),
		).Only(ctx)
	} else {
		row, err = s.findWorkspaceOperation(ctx, actorID, key)
	}
	if ent.IsNotFound(err) {
		return nil, ErrAccountBindingScope
	}
	if err != nil {
		return nil, err
	}
	plan, err := workspaceReceiptPlan(row, key)
	if err != nil {
		return nil, err
	}
	if status := workspaceOperationStatus(row); status != "unknown" {
		return workspaceBindingResult(key, status), nil
	}
	// Relay's restricted legacy receipt lacks the submitting key and original
	// request hash. Only an AE administrator can obtain durable recovery evidence.
	if !isAdmin {
		return workspaceBindingResult(key, "unknown"), nil
	}
	provider, err := s.client.RelayProvider.Get(ctx, row.ProviderID)
	if err != nil || !provider.Enabled || provider.ServiceType != "sub2api" || provider.ConfigurationVersion != plan.ProviderVersion {
		return workspaceBindingResult(key, "unknown"), nil
	}
	origin, err := s.resolver.Resolve(ctx, row.ProviderID)
	if err != nil {
		return workspaceBindingResult(key, "unknown"), nil
	}
	reader, ok := origin.(relay.AccountPoolRecoveryReader)
	if !ok {
		return workspaceBindingResult(key, "unknown"), nil
	}
	receipt, known := reader.RecoverAccountPoolReceipt(ctx, plan.ReceiptIdentity)
	if !known || receipt.AccountPoolReceiptIdentity != plan.ReceiptIdentity ||
		s.settleWorkspaceBinding(ctx, row.ID, receipt.AccountPoolReceiptIdentity, receipt.Status) != nil {
		return workspaceBindingResult(key, "unknown"), nil
	}
	if receipt.Status == "committed" {
		return workspaceBindingResult(key, "committed"), nil
	}
	return workspaceBindingResult(key, "rejected"), nil
}

func workspaceReceiptPlan(row *ent.RelationshipOperation, key string) (*accountWorkspaceIntent, error) {
	var plan Plan
	if err := decodeJSONMap(row.TargetSnapshot, &plan); err != nil || plan.AccountWorkspace == nil ||
		!plan.AccountWorkspace.ReceiptIdentity.Complete() || plan.AccountWorkspace.ReceiptIdentity.OperationKey != key {
		return nil, ErrAccountBindingScope
	}
	return plan.AccountWorkspace, nil
}

func (s *Service) interruptWorkspaceBinding(ctx context.Context, execution *durableExecution) {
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

func (s *Service) settleWorkspaceBinding(ctx context.Context, operationID int, proof relay.AccountPoolReceiptIdentity, terminal string) error {
	if terminal != "committed" && terminal != "not_committed" {
		return relay.ErrUpstreamOutcomeUnknown
	}
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 3*time.Second)
	defer cancel()
	tx, err := s.client.Tx(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	if _, err := tx.ExecContext(ctx, "SELECT id FROM relationship_operations WHERE id = $1 FOR UPDATE", operationID); err != nil {
		return err
	}
	client := tx.Client()
	row, err := client.RelationshipOperation.Get(ctx, operationID)
	if err != nil {
		return err
	}
	intent, err := workspaceReceiptPlan(row, proof.OperationKey)
	if err != nil || row.OperationKey != accountBindingOperationPrefix+proof.OperationKey || intent.ReceiptIdentity != proof {
		return relay.ErrUpstreamOutcomeUnknown
	}
	targetStatus := "committed"
	if terminal == "not_committed" {
		targetStatus = "rejected"
	}
	if found := workspaceOperationStatus(row); found != "unknown" {
		if found != targetStatus {
			return errors.New("Relay receipt disagrees with the recorded account binding outcome")
		}
		return nil
	}
	if row.Lifecycle != relationshipoperation.LifecycleApplying && row.Lifecycle != relationshipoperation.LifecycleInterrupted {
		return relay.ErrUpstreamOutcomeUnknown
	}
	attempt, err := row.QueryAttempts().Only(ctx)
	if err != nil {
		return err
	}
	result := map[string]any{
		"authority_id": proof.AuthorityID, "operation_key": proof.OperationKey,
		"status": terminal, "receipt": proof,
	}
	now := s.currentTime()
	if terminal == "committed" {
		execution := &durableExecution{client: client, operationID: row.ID, attemptID: attempt.ID}
		if err := execution.verifyStep(ctx, accountBindingStep, result); err != nil {
			return err
		}
		if err := execution.finishApplied(ctx, client, result, now); err != nil {
			return err
		}
	} else {
		if _, err := client.RelationshipOperationStep.Update().Where(relationshipoperationstep.OperationIDEQ(row.ID)).
			SetLifecycle(relationshipoperationstep.LifecycleFailed).Save(ctx); err != nil {
			return err
		}
		if _, err := client.RelationshipOperationMapping.Update().Where(relationshipoperationmapping.OperationIDEQ(row.ID)).
			SetActive(false).SetReleasedAt(now).Save(ctx); err != nil {
			return err
		}
		if err := client.RelationshipOperationAttempt.UpdateOneID(attempt.ID).SetStatus(relationshipoperationattempt.StatusFailed).
			SetCompletedAt(now).SetResult(result).Exec(ctx); err != nil {
			return err
		}
		if err := client.RelationshipOperation.UpdateOneID(row.ID).SetLifecycle(relationshipoperation.LifecycleRestored).
			SetCompletedAt(now).SetTerminalResult(result).Exec(ctx); err != nil {
			return err
		}
	}
	return tx.Commit()
}
