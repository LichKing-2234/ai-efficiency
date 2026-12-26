package relayplanning

import (
	"context"
	"errors"
	"strings"
	"unicode/utf8"

	"github.com/ai-efficiency/backend/internal/relay"
)

var ErrRepresentativeAccountWriterUnavailable = errors.New("Relay direct account writes are unavailable for this group")

// Bound a batch to the synchronous request budget and validate all rows before
// sending credentials to Relay.
const MaxRepresentativeAccountCreateBatch = 10

type RepresentativeAPIKeyAccountInput struct {
	Name   string `json:"name"`
	APIKey string `json:"api_key"`
}

type RepresentativeAccountCreateResult struct {
	Status    string `json:"status"`
	AccountID int64  `json:"account_id,omitempty"`
}

const (
	representativeAccountCreated      = "created"
	representativeAccountRejected     = "rejected"
	representativeAccountUnverified   = "unverified"
	representativeAccountNotAttempted = "not_attempted"
)

func (s *Service) WithRepresentativeAccountWriters(writers *relay.ScopedAccountWriters) *Service {
	s.representativeAccountWriters = writers
	return s
}

func (s *Service) representativeAccountWriter(req RepresentativeAccountPoolRequest, facts *representativePoolFacts) *relay.ScopedAccountWriter {
	writer := s.representativeAccountWriters.ForGroup(req.ProviderID, facts.mappings.providerOrigins[req.ProviderID], facts.row.Platform, req.GroupID)
	if writer == nil {
		return nil
	}
	for _, id := range writer.GroupIDs() {
		mapping := facts.mappings.mappings[representativeGroupKey{req.ProviderID, id}]
		if mapping == nil || !sameAccountPlatform(mapping.Platform, facts.row.Platform) || !sameAccountPlatform(facts.groups[id], facts.row.Platform) {
			return nil
		}
	}
	return writer
}

func (s *Service) resolveRepresentativeAccountCreator(ctx context.Context, req RepresentativeAccountPoolRequest) (*relay.ScopedAccountWriter, error) {
	facts, err := s.readRepresentativeRelayFacts(ctx, req, false)
	if err != nil {
		return nil, err
	}
	writer := s.representativeAccountWriter(req, facts)
	if writer == nil || !writer.CanCreate() {
		return nil, ErrRepresentativeAccountWriterUnavailable
	}
	return writer, nil
}

func (s *Service) CreateRepresentativeAPIKeyAccount(ctx context.Context, req RepresentativeAccountPoolRequest, name, apiKey string) (int64, error) {
	results, err := s.CreateRepresentativeAPIKeyAccounts(ctx, req, []RepresentativeAPIKeyAccountInput{{Name: name, APIKey: apiKey}})
	if err != nil {
		return 0, err
	}
	switch results[0].Status {
	case representativeAccountCreated:
		return results[0].AccountID, nil
	case representativeAccountRejected:
		return 0, relay.ErrScopedAccountWriteRejected
	default:
		return 0, relay.ErrUpstreamOutcomeUnknown
	}
}

func (s *Service) CreateRepresentativeAPIKeyAccounts(ctx context.Context, req RepresentativeAccountPoolRequest, inputs []RepresentativeAPIKeyAccountInput) ([]RepresentativeAccountCreateResult, error) {
	if len(inputs) < 1 || len(inputs) > MaxRepresentativeAccountCreateBatch {
		return nil, ErrRepresentativeAccountSelection
	}
	accounts := make([]RepresentativeAPIKeyAccountInput, len(inputs))
	for i, input := range inputs {
		name, key := strings.TrimSpace(input.Name), strings.TrimSpace(input.APIKey)
		if name == "" || utf8.RuneCountInString(name) > 100 || key == "" || len(key) > 4096 || strings.ContainsAny(key, "\r\n\t ") {
			return nil, ErrRepresentativeAccountSelection
		}
		accounts[i] = RepresentativeAPIKeyAccountInput{Name: name, APIKey: key}
	}

	writer, err := s.resolveRepresentativeAccountCreator(ctx, req)
	if err != nil {
		return nil, err
	}
	results := make([]RepresentativeAccountCreateResult, len(accounts))
	idByRow := make([]int64, len(accounts))
	for i := range results {
		results[i].Status = representativeAccountNotAttempted
	}
	for i, account := range accounts {
		if i > 0 {
			current, err := s.resolveRepresentativeAccountCreator(ctx, req)
			if err != nil || current != writer {
				break
			}
		}
		id, err := writer.CreateAPIKeyAccount(ctx, req.GroupID, account.Name, account.APIKey)
		if err != nil {
			results[i].Status = representativeAccountUnverified
			if errors.Is(err, relay.ErrScopedAccountWriteRejected) {
				results[i].Status = representativeAccountRejected
			}
			// Each upstream create is its own transaction. Stop before a new
			// create if the previous row could not be confirmed as accepted.
			break
		}
		results[i].Status = representativeAccountUnverified
		idByRow[i] = id
	}
	if idByRow[0] == 0 {
		return results, nil
	}

	verified, err := s.readRepresentativePool(ctx, req)
	if err != nil || s.representativeAccountWriter(req, verified) != writer {
		return results, nil
	}
	receiptCounts := make(map[int64]int, len(idByRow))
	for _, id := range idByRow {
		receiptCounts[id]++
	}
	for i, id := range idByRow {
		account := verified.visible[id]
		if id > 0 && receiptCounts[id] == 1 && account.Name == accounts[i].Name && account.Type == "apikey" && len(account.GroupRelationships) == 1 && belongsToAccountGroup(account, req.GroupID) {
			results[i] = RepresentativeAccountCreateResult{Status: representativeAccountCreated, AccountID: id}
		}
	}
	return results, nil
}
