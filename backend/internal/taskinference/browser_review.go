package taskinference

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"time"

	"github.com/ai-efficiency/backend/internal/authstate"
)

const browserReviewTTL = 10 * time.Minute

var ErrBrowserReviewNotFound = errors.New("AutoWonder browser review not found")

// BrowserReview is the identity scope of one temporary handoff. The original
// signed assertion and the employee's credentials are never stored here.
type BrowserReview struct {
	IntegrationID   string
	RootDispatch    string
	EmployeeIssuer  string
	EmployeeSubject string
	ExpiresAt       time.Time
	key             string
}

func (r BrowserReview) Matches(intent Assertion) bool {
	return r.IntegrationID == intent.IntegrationID && r.RootDispatch == intent.RootDispatch &&
		r.EmployeeIssuer == intent.EmployeeIssuer && r.EmployeeSubject == intent.EmployeeSubject
}

type BrowserReviewStore struct {
	state authstate.Store
}

func NewBrowserReviewStore(state authstate.Store) *BrowserReviewStore {
	return &BrowserReviewStore{state: state}
}

func (s *BrowserReviewStore) Start(ctx context.Context, intent Assertion, now time.Time) (string, BrowserReview, error) {
	if intent.Kind != AssertionConsent || !intent.ExpiresAt.After(now) {
		return "", BrowserReview{}, ErrBrowserReviewNotFound
	}
	review := BrowserReview{
		IntegrationID: intent.IntegrationID, RootDispatch: intent.RootDispatch,
		EmployeeIssuer: intent.EmployeeIssuer, EmployeeSubject: intent.EmployeeSubject,
		ExpiresAt: now.UTC().Add(browserReviewTTL).Truncate(time.Second),
	}
	value, err := json.Marshal(review)
	if err != nil {
		return "", BrowserReview{}, err
	}
	var random [32]byte
	if _, err := rand.Read(random[:]); err != nil {
		return "", BrowserReview{}, err
	}
	code := base64.RawURLEncoding.EncodeToString(random[:])
	review.key = browserReviewKey(random[:])
	stored, err := s.state.SetIfAbsent(ctx, review.key, value, review.ExpiresAt.Sub(now))
	if err != nil {
		return "", BrowserReview{}, err
	}
	if !stored {
		return "", BrowserReview{}, errors.New("could not allocate a unique AutoWonder browser review code")
	}
	return code, review, nil
}

func (s *BrowserReviewStore) Read(ctx context.Context, code string, now time.Time) (BrowserReview, error) {
	key, ok := parseBrowserReviewKey(code)
	if !ok {
		return BrowserReview{}, ErrBrowserReviewNotFound
	}
	value, found, err := s.state.Get(ctx, key)
	if err != nil {
		return BrowserReview{}, err
	}
	var review BrowserReview
	if !found || json.Unmarshal(value, &review) != nil || !review.ExpiresAt.After(now) {
		return BrowserReview{}, ErrBrowserReviewNotFound
	}
	review.key = key
	return review, nil
}

// Confirm records the terms the employee approved before PostgreSQL accepts
// the immutable grant. Result must verify both records. This makes a lost
// response between the stores retryable without issuing an early receipt.
func (s *BrowserReviewStore) Confirm(ctx context.Context, review BrowserReview, grant GrantInput, now time.Time) error {
	if review.key == "" || !review.ExpiresAt.After(now) {
		return ErrBrowserReviewNotFound
	}
	if !review.matchesGrant(grant) {
		return ErrGrantConflict
	}
	value, err := json.Marshal(grant)
	if err != nil {
		return err
	}
	key := review.key + ":confirmed"
	stored, err := s.state.SetIfAbsent(ctx, key, value, review.ExpiresAt.Sub(now))
	if err != nil || stored {
		return err
	}
	existing, found, err := s.state.Get(ctx, key)
	if err != nil {
		return err
	}
	if !found {
		return ErrBrowserReviewNotFound
	}
	if !bytes.Equal(value, existing) {
		return ErrGrantConflict
	}
	return nil
}

func (s *BrowserReviewStore) Confirmation(ctx context.Context, review BrowserReview, now time.Time) (*GrantInput, error) {
	if review.key == "" || !review.ExpiresAt.After(now) {
		return nil, ErrBrowserReviewNotFound
	}
	value, found, err := s.state.Get(ctx, review.key+":confirmed")
	if err != nil || !found {
		return nil, err
	}
	var grant GrantInput
	if err := json.Unmarshal(value, &grant); err != nil || !review.matchesGrant(grant) {
		return nil, ErrGrantConflict
	}
	return &grant, nil
}

func (r BrowserReview) matchesGrant(grant GrantInput) bool {
	return r.IntegrationID == grant.IntegrationID && r.RootDispatch == grant.RootDispatch &&
		r.EmployeeIssuer == grant.OIDCIssuer && r.EmployeeSubject == grant.OIDCSubject
}

func parseBrowserReviewKey(code string) (string, bool) {
	if len(code) != base64.RawURLEncoding.EncodedLen(32) {
		return "", false
	}
	raw, err := base64.RawURLEncoding.Strict().DecodeString(code)
	if err != nil || len(raw) != 32 {
		return "", false
	}
	return browserReviewKey(raw), true
}

func browserReviewKey(code []byte) string {
	sum := sha256.Sum256(code)
	return "autowonder-review:v1:" + hex.EncodeToString(sum[:])
}
