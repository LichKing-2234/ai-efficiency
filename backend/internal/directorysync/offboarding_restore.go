package directorysync

import (
	"context"
	"fmt"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/directoryoffboardingaction"
	entuser "github.com/ai-efficiency/backend/ent/user"
)

// RestoreCandidateRequest re-enables one previously disabled offboarding
// candidate: upstream Relay access is restored and the local token floor and
// relay-disabled marker are cleared so the account can log in again.
type RestoreCandidateRequest struct {
	SourceID         int
	UserID           int
	RestoredByUserID int
}

// RestoreRelayUserForCandidate undoes a completed directory offboarding disable.
//
// The upstream enable and the local finalization are deliberately separated:
// upstream_restored_at is persisted as soon as the Relay user is re-enabled so a
// retried restore never enables the upstream user twice, even if the local
// transaction below failed and the action was left partial_failed.
func (s *Service) RestoreRelayUserForCandidate(ctx context.Context, req RestoreCandidateRequest) (*ent.DirectoryOffboardingAction, error) {
	if s == nil || s.client == nil {
		return nil, fmt.Errorf("directory sync service is not configured")
	}
	u, err := s.client.User.Get(ctx, req.UserID)
	if err != nil {
		return nil, err
	}
	if u.RelayUserID == nil {
		return nil, &ValidationError{Message: "user does not have relay_user_id"}
	}

	actionQuery := s.client.DirectoryOffboardingAction.Query().
		Where(
			directoryoffboardingaction.UserIDEQ(u.ID),
			directoryoffboardingaction.ActionEQ(directoryoffboardingaction.ActionDisableRelayUser),
		)
	if req.SourceID > 0 {
		actionQuery = actionQuery.Where(directoryoffboardingaction.SourceIDEQ(req.SourceID))
	}
	action, err := actionQuery.
		Order(ent.Desc(directoryoffboardingaction.FieldUpdatedAt), ent.Desc(directoryoffboardingaction.FieldID)).
		First(ctx)
	if ent.IsNotFound(err) {
		return nil, &ConflictError{Message: "no directory offboarding disable action exists for this user"}
	}
	if err != nil {
		return nil, fmt.Errorf("load offboarding action for restore: %w", err)
	}
	if action.Status == directoryoffboardingaction.StatusSuperseded {
		// Already restored: idempotent no-op so a duplicate click never touches
		// the upstream a second time.
		return action, nil
	}
	if action.Status != directoryoffboardingaction.StatusSucceeded && action.Status != directoryoffboardingaction.StatusPartialFailed {
		return nil, &ConflictError{Message: "only a completed or partially failed disable can be restored"}
	}

	relayUserID := action.RelayUserID
	if relayUserID <= 0 {
		relayUserID = *u.RelayUserID
	}

	// Re-enable the upstream user exactly once. A prior restore that persisted
	// upstream_restored_at already did this, so skip the upstream call.
	if action.UpstreamRestoredAt == nil {
		if s.relayEnablers == nil {
			return nil, &ValidationError{Message: "relay enable capability is not configured"}
		}
		providerID, err := s.primaryRelayProviderID(ctx)
		if err != nil {
			return nil, err
		}
		enabler, err := s.relayEnablers.ResolveRelayEnabler(ctx, providerID)
		if err != nil {
			return nil, err
		}
		if enabler == nil {
			return nil, &ValidationError{Message: "relay provider does not support user enable"}
		}
		if err := enabler.EnableUser(ctx, int64(relayUserID)); err != nil {
			recorded, saveErr := s.recordRestoreUpstreamFailure(ctx, action.ID, err)
			if saveErr != nil {
				return nil, saveErr
			}
			return recorded, &UpstreamError{Message: "enable relay user", Err: err}
		}
		restoredUpstreamAt := s.now()
		if _, err := s.client.DirectoryOffboardingAction.UpdateOneID(action.ID).
			SetUpstreamRestoredAt(restoredUpstreamAt).
			Save(ctx); err != nil {
			return nil, fmt.Errorf("record upstream restore: %w", err)
		}
		action.UpstreamRestoredAt = &restoredUpstreamAt
	}

	return s.finalizeRestore(ctx, action, u.ID, req.RestoredByUserID)
}

// finalizeRestore clears the local disable markers and marks the disable action
// superseded in one transaction. A local failure is recorded as partial_failed
// while keeping upstream_restored_at, so a retry only redoes the local step.
func (s *Service) finalizeRestore(ctx context.Context, action *ent.DirectoryOffboardingAction, userID, restoredByUserID int) (*ent.DirectoryOffboardingAction, error) {
	finalizeCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()

	tx, err := s.client.Tx(finalizeCtx)
	if err != nil {
		return s.recordRestoreLocalFailure(ctx, action.ID, fmt.Errorf("begin restore finalization tx: %w", err))
	}
	now := s.now()
	if _, err := tx.User.UpdateOneID(userID).
		ClearTokenValidAfter().
		ClearRelayDisabledAt().
		ClearDirectoryAbsentSince().
		Save(finalizeCtx); err != nil {
		_ = tx.Rollback()
		return s.recordRestoreLocalFailure(ctx, action.ID, err)
	}
	update := tx.DirectoryOffboardingAction.UpdateOneID(action.ID).
		SetStatus(directoryoffboardingaction.StatusSuperseded).
		SetRestoredAt(now).
		ClearRestoreErrorMessage()
	if restoredByUserID > 0 {
		update.SetRestoredByUserID(restoredByUserID)
	}
	saved, err := update.Save(finalizeCtx)
	if err != nil {
		_ = tx.Rollback()
		return s.recordRestoreLocalFailure(ctx, action.ID, err)
	}
	if err := s.invalidateWorkItemCountsTx(finalizeCtx, tx); err != nil {
		_ = tx.Rollback()
		return s.recordRestoreLocalFailure(ctx, action.ID, err)
	}
	if err := tx.Commit(); err != nil {
		return s.recordRestoreLocalFailure(ctx, action.ID, fmt.Errorf("commit restore finalization: %w", err))
	}
	saved.Unwrap()
	return saved, nil
}

func (s *Service) recordRestoreUpstreamFailure(ctx context.Context, actionID int, cause error) (*ent.DirectoryOffboardingAction, error) {
	failureCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	updated, err := s.client.DirectoryOffboardingAction.UpdateOneID(actionID).
		SetRestoreErrorMessage(cause.Error()).
		Save(failureCtx)
	if err != nil {
		return nil, fmt.Errorf("record restore upstream failure after %v: %w", cause, err)
	}
	return updated, nil
}

func (s *Service) recordRestoreLocalFailure(ctx context.Context, actionID int, cause error) (*ent.DirectoryOffboardingAction, error) {
	failureCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	updated, err := s.client.DirectoryOffboardingAction.UpdateOneID(actionID).
		SetStatus(directoryoffboardingaction.StatusPartialFailed).
		SetRestoreErrorMessage(cause.Error()).
		Save(failureCtx)
	if err != nil {
		return nil, fmt.Errorf("record restore partial failure after %v: %w", cause, err)
	}
	return updated, cause
}

// DisabledOffboardingEntry is one fully disabled user in the "已禁用" list.
type DisabledOffboardingEntry struct {
	ActionID          int        `json:"action_id"`
	UserID            int        `json:"user_id"`
	Username          string     `json:"username"`
	Email             string     `json:"email"`
	AuthSource        string     `json:"auth_source"`
	RelayUserID       int        `json:"relay_user_id"`
	SourceID          int        `json:"source_id"`
	Trigger           string     `json:"trigger"`
	PerformedByUserID int        `json:"performed_by_user_id"`
	DisabledAt        *time.Time `json:"disabled_at,omitempty"`
	RestoredAt        *time.Time `json:"restored_at,omitempty"`
}

type DisabledOffboardingListParams struct {
	Query    string
	Page     int
	PageSize int
}

type DisabledOffboardingPage struct {
	Items    []DisabledOffboardingEntry `json:"items"`
	Page     int                        `json:"page"`
	PageSize int                        `json:"page_size"`
	Total    int                        `json:"total"`
}

// ListDisabledOffboarding returns users whose directory offboarding disable
// succeeded and has not been superseded by a restore. It exposes the disable
// time, the trigger (manual/automatic) and the operating administrator so the
// offboarding page can show a recoverable list.
func (s *Service) ListDisabledOffboarding(ctx context.Context, params DisabledOffboardingListParams) (*DisabledOffboardingPage, error) {
	if s == nil || s.client == nil {
		return nil, fmt.Errorf("directory sync service is not configured")
	}
	params.Query = strings.TrimSpace(params.Query)
	if params.Page <= 0 {
		params.Page = 1
	}
	if params.PageSize <= 0 {
		params.PageSize = defaultOffboardingPageSize
	}
	if params.PageSize > maxOffboardingPageSize {
		params.PageSize = maxOffboardingPageSize
	}
	page := &DisabledOffboardingPage{
		Items:    []DisabledOffboardingEntry{},
		Page:     params.Page,
		PageSize: params.PageSize,
	}

	query := s.client.DirectoryOffboardingAction.Query().Where(
		directoryoffboardingaction.ActionEQ(directoryoffboardingaction.ActionDisableRelayUser),
		directoryoffboardingaction.StatusEQ(directoryoffboardingaction.StatusSucceeded),
	)
	if params.Query != "" {
		userIDs, err := s.whitelistUserIDsMatching(ctx, params.Query)
		if err != nil {
			return nil, err
		}
		if len(userIDs) == 0 {
			return page, nil
		}
		query = query.Where(directoryoffboardingaction.UserIDIn(userIDs...))
	}

	total, err := query.Clone().Count(ctx)
	if err != nil {
		return nil, fmt.Errorf("count disabled offboarding users: %w", err)
	}
	page.Total = total
	if total == 0 {
		return page, nil
	}
	if params.Page > (total-1)/params.PageSize+1 {
		return page, nil
	}

	actions, err := query.
		Order(ent.Desc(directoryoffboardingaction.FieldUpdatedAt), ent.Desc(directoryoffboardingaction.FieldID)).
		Offset((params.Page - 1) * params.PageSize).
		Limit(params.PageSize).
		All(ctx)
	if err != nil {
		return nil, fmt.Errorf("list disabled offboarding users: %w", err)
	}
	if len(actions) == 0 {
		return page, nil
	}

	userIDs := make([]int, 0, len(actions))
	for _, action := range actions {
		userIDs = append(userIDs, action.UserID)
	}
	users, err := s.client.User.Query().Where(entuser.IDIn(userIDs...)).All(ctx)
	if err != nil {
		return nil, fmt.Errorf("load disabled offboarding users: %w", err)
	}
	userByID := make(map[int]*ent.User, len(users))
	for _, u := range users {
		userByID[u.ID] = u
	}

	page.Items = make([]DisabledOffboardingEntry, 0, len(actions))
	for _, action := range actions {
		u := userByID[action.UserID]
		if u == nil {
			continue
		}
		disabledAt := action.UpdatedAt
		if u.RelayDisabledAt != nil {
			disabledAt = *u.RelayDisabledAt
		}
		disabledAtPtr := disabledAt
		page.Items = append(page.Items, DisabledOffboardingEntry{
			ActionID:          action.ID,
			UserID:            u.ID,
			Username:          u.Username,
			Email:             u.Email,
			AuthSource:        string(u.AuthSource),
			RelayUserID:       action.RelayUserID,
			SourceID:          action.SourceID,
			Trigger:           string(action.Trigger),
			PerformedByUserID: action.PerformedByUserID,
			DisabledAt:        &disabledAtPtr,
			RestoredAt:        action.RestoredAt,
		})
	}
	return page, nil
}
