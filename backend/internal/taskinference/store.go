package taskinference

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/autowondertaskgrant"
	"github.com/ai-efficiency/backend/ent/autowondertaskoperation"
	"github.com/google/uuid"
)

var (
	ErrGrantConflict = errors.New("root dispatch already has a different task grant")
	ErrGrantInactive = errors.New("task grant is expired or revoked")
	ErrBudget        = errors.New("task grant reservation exceeds approved budget")
	ErrOperation     = errors.New("operation key already binds a different request")
	ErrReceipt       = errors.New("Relay receipt conflicts with the operation")
)

// Store persists the employee's decision and the operation admission before the
// broker contacts Relay. A reservation is retained while settlement is unknown.
type Store struct {
	client *ent.Client
}

func NewStore(client *ent.Client) *Store { return &Store{client: client} }

type GrantInput struct {
	IntegrationID, RootDispatch          string
	UserID, ProviderID                   int
	OIDCIssuer, OIDCSubject              string
	TokenValidAfter                      *time.Time
	UserUpdatedAt                        time.Time
	ProviderOrigin                       string
	ProviderVersion                      int64
	RelayUserID, GroupID, KeyID          int64
	BillingBucket                        string
	SubscriptionID                       int64
	Platform, Protocol, Model            string
	BudgetMicros, OperationMaximumMicros int64
	ExpiresAt                            time.Time
}

func (s *Store) Approve(ctx context.Context, input GrantInput, now time.Time) (*ent.AutoWonderTaskGrant, error) {
	input.ExpiresAt = input.ExpiresAt.UTC().Truncate(time.Microsecond)
	if !input.ExpiresAt.After(now) || input.ExpiresAt.After(now.Add(24*time.Hour)) {
		return nil, ErrGrantInactive
	}
	if input.OperationMaximumMicros <= 0 || input.BudgetMicros < input.OperationMaximumMicros {
		return nil, ErrBudget
	}
	id, err := uuid.NewRandom()
	if err != nil {
		return nil, fmt.Errorf("generate task grant ID: %w", err)
	}
	grant, err := s.client.AutoWonderTaskGrant.Create().
		SetPublicID(id.String()).SetIntegrationID(input.IntegrationID).SetRootDispatch(input.RootDispatch).
		SetUserID(input.UserID).SetOidcIssuer(input.OIDCIssuer).SetOidcSubject(input.OIDCSubject).
		SetNillableTokenValidAfter(input.TokenValidAfter).SetUserUpdatedAt(input.UserUpdatedAt).
		SetProviderID(input.ProviderID).SetProviderOrigin(input.ProviderOrigin).SetProviderVersion(input.ProviderVersion).
		SetRelayUserID(input.RelayUserID).SetGroupID(input.GroupID).SetKeyID(input.KeyID).
		SetBillingBucket(autowondertaskgrant.BillingBucket(input.BillingBucket)).SetSubscriptionID(input.SubscriptionID).
		SetPlatform(input.Platform).SetProtocol(input.Protocol).SetModel(input.Model).
		SetBudgetMicros(input.BudgetMicros).SetOperationMaximumMicros(input.OperationMaximumMicros).
		SetExpiresAt(input.ExpiresAt).SetApprovedAt(now).Save(ctx)
	if ent.IsConstraintError(err) {
		existing, lookupErr := s.client.AutoWonderTaskGrant.Query().Where(
			autowondertaskgrant.IntegrationIDEQ(input.IntegrationID), autowondertaskgrant.RootDispatchEQ(input.RootDispatch),
		).Only(ctx)
		if lookupErr != nil {
			return nil, fmt.Errorf("read existing root task grant: %w", lookupErr)
		}
		if !sameApproval(existing, input) {
			return nil, ErrGrantConflict
		}
		if existing.RevokedAt != nil || !existing.ExpiresAt.After(now) {
			return nil, ErrGrantInactive
		}
		return existing, nil
	}
	if err != nil {
		return nil, fmt.Errorf("persist root task grant: %w", err)
	}
	return grant, nil
}

func sameApproval(grant *ent.AutoWonderTaskGrant, input GrantInput) bool {
	return grant.UserID == input.UserID && grant.OidcIssuer == input.OIDCIssuer && grant.OidcSubject == input.OIDCSubject &&
		sameTimestamp(grant.TokenValidAfter, input.TokenValidAfter) &&
		grant.UserUpdatedAt.Equal(input.UserUpdatedAt) &&
		grant.ProviderID == input.ProviderID && grant.ProviderOrigin == input.ProviderOrigin &&
		grant.ProviderVersion == input.ProviderVersion && grant.RelayUserID == input.RelayUserID &&
		grant.GroupID == input.GroupID && grant.KeyID == input.KeyID && grant.Platform == input.Platform &&
		string(grant.BillingBucket) == input.BillingBucket && grant.SubscriptionID == input.SubscriptionID &&
		grant.Protocol == input.Protocol && grant.Model == input.Model && grant.BudgetMicros == input.BudgetMicros &&
		grant.OperationMaximumMicros == input.OperationMaximumMicros && grant.ExpiresAt.Equal(input.ExpiresAt)
}

func sameTimestamp(left, right *time.Time) bool {
	if left == nil || right == nil {
		return left == right
	}
	return left.Truncate(time.Microsecond).Equal(right.Truncate(time.Microsecond))
}

// ReadReviewedGrant observes a committed approval for exactly this employee
// and root dispatch. If this review recorded a confirmation, the persisted
// grant must also match its terms.
func (s *Store) ReadReviewedGrant(ctx context.Context, review BrowserReview, confirmed *GrantInput, now time.Time) (*ent.AutoWonderTaskGrant, error) {
	grant, err := s.client.AutoWonderTaskGrant.Query().Where(
		autowondertaskgrant.IntegrationIDEQ(review.IntegrationID),
		autowondertaskgrant.RootDispatchEQ(review.RootDispatch),
		autowondertaskgrant.OidcIssuerEQ(review.EmployeeIssuer),
		autowondertaskgrant.OidcSubjectEQ(review.EmployeeSubject),
	).Only(ctx)
	if ent.IsNotFound(err) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	if confirmed != nil && !sameApproval(grant, *confirmed) {
		return nil, ErrGrantConflict
	}
	if grant.ApprovedAt.IsZero() || grant.RevokedAt != nil || !grant.ExpiresAt.After(now) {
		return nil, ErrGrantInactive
	}
	return grant, nil
}

func (s *Store) Read(ctx context.Context, publicID, integrationID, rootDispatch string) (*ent.AutoWonderTaskGrant, error) {
	return s.client.AutoWonderTaskGrant.Query().Where(
		autowondertaskgrant.PublicIDEQ(publicID), autowondertaskgrant.IntegrationIDEQ(integrationID),
		autowondertaskgrant.RootDispatchEQ(rootDispatch),
	).Only(ctx)
}

func (s *Store) Revoke(ctx context.Context, publicID string, userID int, now time.Time) error {
	matched, err := s.client.AutoWonderTaskGrant.Update().Where(
		autowondertaskgrant.PublicIDEQ(publicID), autowondertaskgrant.UserIDEQ(userID), autowondertaskgrant.RevokedAtIsNil(),
	).SetRevokedAt(now).Save(ctx)
	if err != nil || matched == 1 {
		return err
	}
	_, err = s.client.AutoWonderTaskGrant.Query().Where(
		autowondertaskgrant.PublicIDEQ(publicID), autowondertaskgrant.UserIDEQ(userID), autowondertaskgrant.RevokedAtNotNil(),
	).OnlyID(ctx)
	return err
}

// Claim returns admitted=true only to the caller that reserved budget and
// recorded this logical operation. An existing row is never permission to send.
func (s *Store) Claim(ctx context.Context, grant *ent.AutoWonderTaskGrant, operationKey, requestSHA256 string, now time.Time) (*ent.AutoWonderTaskOperation, bool, error) {
	existing, err := lookupOperation(ctx, s.client, grant.ID, operationKey, requestSHA256)
	if !ent.IsNotFound(err) {
		return existing, false, err
	}
	tx, err := s.client.Tx(ctx)
	if err != nil {
		return nil, false, err
	}
	defer tx.Rollback()
	cost := grant.OperationMaximumMicros
	if cost <= 0 || cost > grant.BudgetMicros {
		return nil, false, ErrBudget
	}
	count, err := tx.AutoWonderTaskGrant.Update().Where(
		autowondertaskgrant.IDEQ(grant.ID), autowondertaskgrant.RevokedAtIsNil(), autowondertaskgrant.ExpiresAtGT(now),
		autowondertaskgrant.ReservedMicrosLTE(grant.BudgetMicros-cost),
	).AddReservedMicros(cost).Save(ctx)
	if err != nil {
		return nil, false, err
	}
	if count == 0 {
		existing, lookupErr := lookupOperation(ctx, tx.Client(), grant.ID, operationKey, requestSHA256)
		if !ent.IsNotFound(lookupErr) {
			return existing, false, lookupErr
		}
		current, loadErr := tx.AutoWonderTaskGrant.Get(ctx, grant.ID)
		if loadErr != nil {
			return nil, false, loadErr
		}
		if current.RevokedAt != nil || !current.ExpiresAt.After(now) {
			return nil, false, ErrGrantInactive
		}
		return nil, false, ErrBudget
	}
	relayID, err := uuid.NewV7()
	if err != nil {
		return nil, false, fmt.Errorf("generate Relay operation ID: %w", err)
	}
	op, err := tx.AutoWonderTaskOperation.Create().SetGrantID(grant.ID).SetOperationKey(operationKey).
		SetRequestSha256(requestSHA256).SetRelayOperationID(relayID.String()).
		SetReservedMicros(cost).SetAdmittedAt(now).Save(ctx)
	if ent.IsConstraintError(err) {
		if rollbackErr := tx.Rollback(); rollbackErr != nil {
			return nil, false, rollbackErr
		}
		existing, lookupErr := lookupOperation(ctx, s.client, grant.ID, operationKey, requestSHA256)
		return existing, false, lookupErr
	}
	if err != nil {
		return nil, false, err
	}
	if err := tx.Commit(); err != nil {
		return nil, false, err
	}
	return op, true, nil
}

func lookupOperation(ctx context.Context, client *ent.Client, grantID int, operationKey, requestSHA256 string) (*ent.AutoWonderTaskOperation, error) {
	op, err := client.AutoWonderTaskOperation.Query().Where(
		autowondertaskoperation.GrantIDEQ(grantID), autowondertaskoperation.OperationKeyEQ(operationKey),
	).Only(ctx)
	if err != nil {
		return nil, err
	}
	if op.RequestSha256 != requestSHA256 {
		return nil, ErrOperation
	}
	return op, nil
}

func (s *Store) RecordReceipt(ctx context.Context, operation *ent.AutoWonderTaskOperation, requestID string) error {
	id, err := uuid.Parse(requestID)
	if err != nil || id.Version() != 4 || id.Variant() != uuid.RFC4122 || id.String() != requestID {
		return ErrReceipt
	}
	count, err := s.client.AutoWonderTaskOperation.Update().Where(
		autowondertaskoperation.IDEQ(operation.ID), autowondertaskoperation.RelayOperationIDEQ(operation.RelayOperationID),
		autowondertaskoperation.FirstRelayRequestIDIsNil(),
	).SetFirstRelayRequestID(requestID).Save(ctx)
	if err != nil || count == 1 {
		return err
	}
	existing, err := s.client.AutoWonderTaskOperation.Get(ctx, operation.ID)
	if err != nil {
		return err
	}
	if existing.RelayOperationID != operation.RelayOperationID || existing.FirstRelayRequestID == nil ||
		*existing.FirstRelayRequestID != requestID {
		return ErrReceipt
	}
	return nil
}
