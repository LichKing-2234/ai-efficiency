package directorysync

import (
	"context"
	"fmt"
	"strings"
	"unicode/utf8"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/directorymember"
	"github.com/ai-efficiency/backend/ent/directoryoffboardingwhitelist"
	entuser "github.com/ai-efficiency/backend/ent/user"
)

const (
	defaultOffboardingWhitelistPageSize = 20
	maxOffboardingWhitelistPageSize     = 100
	// maxOffboardingWhitelistReasonLength bounds an audited free-text field so a
	// single entry cannot bloat list payloads.
	maxOffboardingWhitelistReasonLength = 500
)

// OffboardingWhitelistEntry is an explicit administrator exemption from
// offboarding candidate selection. It deliberately carries no access state:
// whitelisting never enables or disables Relay access.
type OffboardingWhitelistEntry struct {
	UserID        int    `json:"user_id"`
	Username      string `json:"username"`
	Email         string `json:"email"`
	AuthSource    string `json:"auth_source"`
	RelayUserID   int    `json:"relay_user_id"`
	Reason        string `json:"reason"`
	AddedByUserID int    `json:"added_by_user_id"`
	CreatedAt     string `json:"created_at"`
	// InDirectory marks entries whose email reappeared in the current
	// full-company snapshot, so an administrator can retire a stale entry.
	InDirectory bool `json:"in_directory"`
}

type OffboardingWhitelistListParams struct {
	Query    string
	Page     int
	PageSize int
}

type OffboardingWhitelistPage struct {
	Items    []OffboardingWhitelistEntry `json:"items"`
	Page     int                         `json:"page"`
	PageSize int                         `json:"page_size"`
	Total    int                         `json:"total"`
}

type AddOffboardingWhitelistRequest struct {
	UserID        int
	Reason        string
	AddedByUserID int
}

// ListOffboardingWhitelist returns whitelist entries with the local user facts
// they were created from. Entries whose local user disappeared are skipped,
// because a whitelist row without a user cannot suppress anything.
func (s *Service) ListOffboardingWhitelist(ctx context.Context, params OffboardingWhitelistListParams) (*OffboardingWhitelistPage, error) {
	if s == nil || s.client == nil {
		return nil, fmt.Errorf("directory sync service is not configured")
	}
	params = normalizeOffboardingWhitelistListParams(params)
	page := &OffboardingWhitelistPage{
		Items:    []OffboardingWhitelistEntry{},
		Page:     params.Page,
		PageSize: params.PageSize,
	}

	query := s.client.DirectoryOffboardingWhitelist.Query()
	if params.Query != "" {
		userIDs, err := s.whitelistUserIDsMatching(ctx, params.Query)
		if err != nil {
			return nil, err
		}
		reasonMatches := directoryoffboardingwhitelist.ReasonContainsFold(params.Query)
		if len(userIDs) == 0 {
			query = query.Where(reasonMatches)
		} else {
			query = query.Where(directoryoffboardingwhitelist.Or(
				directoryoffboardingwhitelist.UserIDIn(userIDs...),
				reasonMatches,
			))
		}
	}

	total, err := query.Clone().Count(ctx)
	if err != nil {
		return nil, fmt.Errorf("count directory offboarding whitelist: %w", err)
	}
	page.Total = total
	if total == 0 {
		return page, nil
	}
	if params.Page > (total-1)/params.PageSize+1 {
		return page, nil
	}

	entries, err := query.
		Order(ent.Desc(directoryoffboardingwhitelist.FieldCreatedAt), ent.Desc(directoryoffboardingwhitelist.FieldID)).
		Offset((params.Page - 1) * params.PageSize).
		Limit(params.PageSize).
		All(ctx)
	if err != nil {
		return nil, fmt.Errorf("list directory offboarding whitelist: %w", err)
	}
	if len(entries) == 0 {
		return page, nil
	}

	userIDs := make([]int, 0, len(entries))
	for _, entry := range entries {
		userIDs = append(userIDs, entry.UserID)
	}
	users, err := s.client.User.Query().
		Where(entuser.IDIn(userIDs...)).
		All(ctx)
	if err != nil {
		return nil, fmt.Errorf("load whitelisted users: %w", err)
	}
	userByID := make(map[int]*ent.User, len(users))
	for _, u := range users {
		userByID[u.ID] = u
	}

	inDirectory, err := s.emailsInCurrentDirectory(ctx, users)
	if err != nil {
		return nil, err
	}

	page.Items = make([]OffboardingWhitelistEntry, 0, len(entries))
	for _, entry := range entries {
		u := userByID[entry.UserID]
		if u == nil {
			continue
		}
		page.Items = append(page.Items, OffboardingWhitelistEntry{
			UserID:        u.ID,
			Username:      u.Username,
			Email:         u.Email,
			AuthSource:    string(u.AuthSource),
			RelayUserID:   entry.RelayUserID,
			Reason:        entry.Reason,
			AddedByUserID: entry.AddedByUserID,
			CreatedAt:     entry.CreatedAt.UTC().Format(timeFormatRFC3339),
			InDirectory:   inDirectory[normalizeEmail(u.Email)],
		})
	}
	return page, nil
}

const timeFormatRFC3339 = "2006-01-02T15:04:05Z07:00"

func normalizeOffboardingWhitelistListParams(params OffboardingWhitelistListParams) OffboardingWhitelistListParams {
	params.Query = strings.TrimSpace(params.Query)
	if params.Page <= 0 {
		params.Page = 1
	}
	if params.PageSize <= 0 {
		params.PageSize = defaultOffboardingWhitelistPageSize
	}
	if params.PageSize > maxOffboardingWhitelistPageSize {
		params.PageSize = maxOffboardingWhitelistPageSize
	}
	return params
}

func (s *Service) whitelistUserIDsMatching(ctx context.Context, q string) ([]int, error) {
	users, err := s.client.User.Query().
		Where(userSearchPredicate(q)).
		IDs(ctx)
	if err != nil {
		return nil, fmt.Errorf("search whitelisted users: %w", err)
	}
	return users, nil
}

// emailsInCurrentDirectory reports which of the given users currently exist in
// the pinned full-company snapshot. It is read-only and never mutates facts.
func (s *Service) emailsInCurrentDirectory(ctx context.Context, users []*ent.User) (map[string]bool, error) {
	result := make(map[string]bool, len(users))
	snapshot, err := s.resolveOffboardingSnapshot(ctx, 0)
	if err != nil {
		return nil, err
	}
	if snapshot == nil || len(users) == 0 {
		return result, nil
	}
	emails := make([]string, 0, len(users))
	for _, u := range users {
		if normalized := normalizeEmail(u.Email); normalized != "" {
			emails = append(emails, normalized)
		}
	}
	if len(emails) == 0 {
		return result, nil
	}
	members, err := s.client.DirectoryMember.Query().
		Where(
			directorymember.SourceIDEQ(snapshot.SourceID),
			directorymember.EmailNormalizedIn(emails...),
		).
		All(ctx)
	if err != nil {
		return nil, fmt.Errorf("load whitelist directory membership: %w", err)
	}
	for _, member := range members {
		result[member.EmailNormalized] = true
	}
	return result, nil
}

// AddOffboardingWhitelist exempts one local user from offboarding candidate
// selection. The user must exist and be Relay-bound; the reason is mandatory
// so the exemption stays auditable.
func (s *Service) AddOffboardingWhitelist(ctx context.Context, req AddOffboardingWhitelistRequest) (*OffboardingWhitelistEntry, error) {
	if s == nil || s.client == nil {
		return nil, fmt.Errorf("directory sync service is not configured")
	}
	reason := strings.TrimSpace(req.Reason)
	if reason == "" {
		return nil, &ValidationError{Message: "whitelist reason is required"}
	}
	if utf8.RuneCountInString(reason) > maxOffboardingWhitelistReasonLength {
		return nil, &ValidationError{Message: fmt.Sprintf("whitelist reason must be at most %d characters", maxOffboardingWhitelistReasonLength)}
	}
	u, err := s.client.User.Get(ctx, req.UserID)
	if err != nil {
		return nil, err
	}
	if u.RelayUserID == nil {
		return nil, &ValidationError{Message: "user does not have relay_user_id"}
	}
	if normalized := normalizeEmail(u.Email); normalized == "" {
		return nil, &ValidationError{Message: "user does not have an email"}
	}

	tx, err := s.client.Tx(ctx)
	if err != nil {
		return nil, err
	}
	entry, err := tx.DirectoryOffboardingWhitelist.Create().
		SetUserID(u.ID).
		SetRelayUserID(*u.RelayUserID).
		SetReason(reason).
		SetAddedByUserID(req.AddedByUserID).
		Save(ctx)
	if err != nil {
		_ = tx.Rollback()
		if ent.IsConstraintError(err) {
			return nil, &ConflictError{Message: "user is already on the offboarding whitelist"}
		}
		return nil, fmt.Errorf("create offboarding whitelist entry: %w", err)
	}
	if err := s.invalidateWorkItemCountsTx(ctx, tx); err != nil {
		_ = tx.Rollback()
		return nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, fmt.Errorf("commit offboarding whitelist entry: %w", err)
	}
	entry.Unwrap()
	return &OffboardingWhitelistEntry{
		UserID:        u.ID,
		Username:      u.Username,
		Email:         u.Email,
		AuthSource:    string(u.AuthSource),
		RelayUserID:   entry.RelayUserID,
		Reason:        entry.Reason,
		AddedByUserID: entry.AddedByUserID,
		CreatedAt:     entry.CreatedAt.UTC().Format(timeFormatRFC3339),
	}, nil
}

// RemoveOffboardingWhitelist retires an exemption. The user becomes a
// candidate again on the next read if they are still absent from the snapshot.
func (s *Service) RemoveOffboardingWhitelist(ctx context.Context, userID int) error {
	if s == nil || s.client == nil {
		return fmt.Errorf("directory sync service is not configured")
	}
	tx, err := s.client.Tx(ctx)
	if err != nil {
		return err
	}
	affected, err := tx.DirectoryOffboardingWhitelist.Delete().
		Where(directoryoffboardingwhitelist.UserIDEQ(userID)).
		Exec(ctx)
	if err != nil {
		_ = tx.Rollback()
		return fmt.Errorf("delete offboarding whitelist entry: %w", err)
	}
	if affected == 0 {
		_ = tx.Rollback()
		return &ValidationError{Message: "user is not on the offboarding whitelist"}
	}
	if err := s.invalidateWorkItemCountsTx(ctx, tx); err != nil {
		_ = tx.Rollback()
		return err
	}
	if err := tx.Commit(); err != nil {
		return fmt.Errorf("commit offboarding whitelist removal: %w", err)
	}
	return nil
}
