package connectoraccess

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"database/sql"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/agoraconnectorgrant"
	"github.com/ai-efficiency/backend/ent/directoryoffboardingaction"
	"github.com/ai-efficiency/backend/ent/directorysource"
	"github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/adminuseraccess"
	"github.com/ai-efficiency/backend/internal/directoryfacts"
)

const (
	tokenPrefix = "ae_agora_"
	tokenBytes  = 32
	grantTTL    = 30 * 24 * time.Hour
)

var (
	ErrInvalid     = errors.New("invalid connector credential")
	ErrDenied      = errors.New("connector access denied")
	ErrUnavailable = errors.New("employee directory unavailable")
	ErrConflict    = errors.New("connector grant changed")
)

type Service struct {
	client   *ent.Client
	sourceID int
	pilotIDs []int
	now      func() time.Time
}

type Identity struct {
	UserID        int    `json:"-"`
	Subject       string `json:"subject"`
	EmployeeEmail string `json:"employee_email"`
}

type GrantStatus struct {
	Eligible bool       `json:"eligible"`
	Active   bool       `json:"active"`
	Expires  *time.Time `json:"expires_at,omitempty"`
}

type IssuedGrant struct {
	Token   string    `json:"token"`
	Expires time.Time `json:"expires_at"`
}

func New(client *ent.Client, sourceID int, pilotIDs []int) *Service {
	return &Service{client: client, sourceID: sourceID, pilotIDs: pilotIDs, now: time.Now}
}

func (s *Service) employee(ctx context.Context, client *ent.Client, userID int) (string, error) {
	if len(s.pilotIDs) > 0 {
		permitted := false
		for _, id := range s.pilotIDs {
			permitted = permitted || id == userID
		}
		if !permitted {
			return "", ErrDenied
		}
	}
	account, err := client.User.Get(ctx, userID)
	if ent.IsNotFound(err) {
		return "", ErrDenied
	}
	if err != nil {
		return "", fmt.Errorf("read connector user: %w", err)
	}
	disabledQuery, err := adminuseraccess.ApplyFilter(client.User.Query().Where(user.IDEQ(userID)), adminuseraccess.StatusDisabled)
	if err != nil {
		return "", err
	}
	disabled, err := disabledQuery.Exist(ctx)
	if err != nil {
		return "", fmt.Errorf("read connector access status: %w", err)
	}
	if disabled || account.LoginPolicy == user.LoginPolicySSOOnly {
		return "", ErrDenied
	}
	pending, err := client.DirectoryOffboardingAction.Query().Where(
		directoryoffboardingaction.UserIDEQ(userID),
		directoryoffboardingaction.ActionEQ(directoryoffboardingaction.ActionDisableRelayUser),
		directoryoffboardingaction.StatusIn(directoryoffboardingaction.StatusRunning, directoryoffboardingaction.StatusPartialFailed),
	).Exist(ctx)
	if err != nil {
		return "", fmt.Errorf("read connector offboarding status: %w", err)
	}
	if pending {
		return "", ErrDenied
	}
	enabled, err := client.DirectorySource.Query().Where(directorysource.IDEQ(s.sourceID), directorysource.EnabledEQ(true)).Exist(ctx)
	if err != nil {
		return "", fmt.Errorf("read connector directory source: %w", err)
	}
	view, available, err := directoryfacts.New(client).Current(ctx)
	if err != nil {
		return "", fmt.Errorf("read connector directory: %w", err)
	}
	if !enabled || !available || view.Snapshot().SourceID != s.sourceID {
		return "", ErrUnavailable
	}
	facts, err := view.Load(ctx, directoryfacts.Query{
		MemberUserIDs: []int{userID}, UserIDs: []int{userID}, PersonalUsersOnly: true,
	})
	if err != nil {
		return "", fmt.Errorf("load connector directory identity: %w", err)
	}
	members := facts.Members()
	email := directoryfacts.NormalizeEmail(account.Email)
	if len(members) != 1 || email == "" || members[0].Status != "active" ||
		members[0].EmailNormalized != email || members[0].MatchedUserID == nil || *members[0].MatchedUserID != userID || facts.User(userID) == nil {
		return "", ErrDenied
	}
	return email, nil
}

func (s *Service) Status(ctx context.Context, userID int) (GrantStatus, error) {
	email, err := s.employee(ctx, s.client, userID)
	if errors.Is(err, ErrDenied) {
		return GrantStatus{}, nil
	}
	if err != nil {
		return GrantStatus{}, err
	}
	status := GrantStatus{Eligible: true}
	grant, err := s.client.AgoraConnectorGrant.Query().Where(agoraconnectorgrant.UserIDEQ(userID)).Only(ctx)
	if ent.IsNotFound(err) {
		return status, nil
	}
	if err != nil {
		return status, fmt.Errorf("read connector grant status: %w", err)
	}
	status.Active = grant.TokenDigest != nil && grant.RevokedAt == nil && grant.EmployeeEmail == email && grant.ExpiresAt.After(s.now())
	status.Expires = &grant.ExpiresAt
	return status, nil
}

func (s *Service) Issue(ctx context.Context, userID int) (IssuedGrant, error) {
	tx, err := s.client.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelSerializable})
	if err != nil {
		return IssuedGrant{}, fmt.Errorf("begin connector grant update: %w", err)
	}
	defer tx.Rollback()
	store := tx.Client()
	email, err := s.employee(ctx, store, userID)
	if err != nil {
		return IssuedGrant{}, err
	}
	token := tokenPrefix + randomToken()
	expires := s.now().UTC().Add(grantTTL)
	digest := tokenDigest(token)
	current, err := store.AgoraConnectorGrant.Query().Where(agoraconnectorgrant.UserIDEQ(userID)).Only(ctx)
	switch {
	case ent.IsNotFound(err):
		err = store.AgoraConnectorGrant.Create().SetUserID(userID).SetSubject(randomToken()).
			SetEmployeeEmail(email).SetTokenDigest(digest).SetExpiresAt(expires).Exec(ctx)
		if ent.IsConstraintError(err) {
			return IssuedGrant{}, ErrConflict
		}
	case err == nil:
		revision := agoraconnectorgrant.TokenDigestIsNil()
		if current.TokenDigest != nil {
			revision = agoraconnectorgrant.TokenDigestEQ(*current.TokenDigest)
		}
		err = store.AgoraConnectorGrant.UpdateOneID(current.ID).Where(revision).
			SetEmployeeEmail(email).SetTokenDigest(digest).SetExpiresAt(expires).ClearRevokedAt().Exec(ctx)
		if ent.IsNotFound(err) {
			return IssuedGrant{}, ErrConflict
		}
	}
	if err != nil {
		return IssuedGrant{}, fmt.Errorf("write connector grant: %w", err)
	}
	if err := tx.Commit(); err != nil {
		return IssuedGrant{}, fmt.Errorf("commit connector grant: %w", err)
	}
	if _, err := s.Authenticate(ctx, token); err != nil {
		return IssuedGrant{}, err
	}
	return IssuedGrant{Token: token, Expires: expires}, nil
}

func (s *Service) Authenticate(ctx context.Context, token string) (Identity, error) {
	suffix, present := strings.CutPrefix(token, tokenPrefix)
	if !present || len(suffix) != base64.RawURLEncoding.EncodedLen(tokenBytes) {
		return Identity{}, ErrInvalid
	}
	if _, err := base64.RawURLEncoding.Strict().DecodeString(suffix); err != nil {
		return Identity{}, ErrInvalid
	}
	grant, err := s.client.AgoraConnectorGrant.Query().Where(agoraconnectorgrant.TokenDigestEQ(tokenDigest(token))).Only(ctx)
	if ent.IsNotFound(err) {
		return Identity{}, ErrInvalid
	}
	if err != nil {
		return Identity{}, fmt.Errorf("resolve connector grant: %w", err)
	}
	email, err := s.employee(ctx, s.client, grant.UserID)
	if err != nil {
		return Identity{}, err
	}
	if grant.RevokedAt != nil || !grant.ExpiresAt.After(s.now()) || grant.EmployeeEmail != email {
		return Identity{}, ErrInvalid
	}
	return Identity{UserID: grant.UserID, Subject: grant.Subject, EmployeeEmail: email}, nil
}

func RevokeForUser(ctx context.Context, client *ent.Client, userID int, now time.Time) error {
	err := client.AgoraConnectorGrant.Update().Where(agoraconnectorgrant.UserIDEQ(userID), agoraconnectorgrant.TokenDigestNotNil()).
		ClearTokenDigest().SetRevokedAt(now.UTC()).Exec(ctx)
	if err != nil {
		return fmt.Errorf("revoke connector credential: %w", err)
	}
	return nil
}

func randomToken() string {
	var secret [tokenBytes]byte
	rand.Read(secret[:])
	return base64.RawURLEncoding.EncodeToString(secret[:])
}

func tokenDigest(token string) string {
	digest := sha256.Sum256([]byte(token))
	return hex.EncodeToString(digest[:])
}
