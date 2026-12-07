package owneraccount

import (
	"context"
	"sync"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

const (
	// ownerAccountHealthWindow is the "current" window shown on the owner page.
	ownerAccountHealthWindow = time.Hour
	// ownerAccountHealthBudget bounds the whole per-account read so one slow
	// upstream cannot hold the page indefinitely.
	ownerAccountHealthBudget = 5 * time.Second
	// ownerAccountHealthCallTimeout bounds one account's two ops reads.
	ownerAccountHealthCallTimeout = 2 * time.Second
	// ownerAccountHealthConcurrency keeps the fan-out small for a typical owner.
	ownerAccountHealthConcurrency = 4
)

// HealthResponse is the batch health read for the owner's current page.
type HealthResponse struct {
	Window string                   `json:"window"`
	Items  []relay.AccountOpsHealth `json:"items"`
	Errors []UsageError             `json:"errors"`
}

// Health reads the current upstream error rate and derived health for the
// requested owned accounts. Non-owned and unknown ids are indistinguishable and
// reported as account-not-found, exactly like the usage batch.
func (s *Service) Health(ctx context.Context, actorUserID int, accountIDs []int64) (*HealthResponse, error) {
	requested := normalizeAccountIDs(accountIDs)
	response := &HealthResponse{Window: "1h", Items: []relay.AccountOpsHealth{}, Errors: []UsageError{}}
	if len(requested) == 0 {
		return response, nil
	}
	if len(requested) > s.options.UsageRequestLimit {
		return nil, errUsageBatchTooLarge()
	}
	actor, err := s.loadActor(ctx, actorUserID)
	if err != nil {
		return nil, err
	}
	provider, err := s.primaryProvider(ctx)
	if err != nil {
		return nil, err
	}
	if provider == nil {
		for _, accountID := range requested {
			response.Errors = append(response.Errors, UsageError{AccountID: accountID, Code: CodeAccountNotFound})
		}
		return response, nil
	}
	accounts, err := s.directory(ctx, provider)
	if err != nil {
		return nil, classifyUpstream(err)
	}
	ownedByID := make(map[int64]relay.OwnerAccount, len(accounts))
	for _, account := range ownedAccounts(accounts, actor.Email) {
		ownedByID[account.ID] = account
	}
	ownedIDs := make([]int64, 0, len(requested))
	for _, accountID := range requested {
		if _, ok := ownedByID[accountID]; ok {
			ownedIDs = append(ownedIDs, accountID)
			continue
		}
		response.Errors = append(response.Errors, UsageError{AccountID: accountID, Code: CodeAccountNotFound})
	}
	if len(ownedIDs) == 0 {
		return response, nil
	}
	reader, ok := s.healthReader(ctx, provider)
	if !ok {
		for _, accountID := range ownedIDs {
			response.Errors = append(response.Errors, UsageError{AccountID: accountID, Code: CodeCapabilityUnsupported})
		}
		return response, nil
	}

	budgetCtx, cancel := context.WithTimeout(ctx, ownerAccountHealthBudget)
	defer cancel()
	end := time.Now().UTC()
	start := end.Add(-ownerAccountHealthWindow)
	results := make(map[int64]relay.AccountOpsHealth, len(ownedIDs))
	var mu sync.Mutex
	var wg sync.WaitGroup
	sem := make(chan struct{}, ownerAccountHealthConcurrency)
	for _, accountID := range ownedIDs {
		wg.Add(1)
		go func(id int64) {
			defer wg.Done()
			select {
			case sem <- struct{}{}:
				defer func() { <-sem }()
			case <-budgetCtx.Done():
				return
			}
			callCtx, callCancel := context.WithTimeout(budgetCtx, ownerAccountHealthCallTimeout)
			defer callCancel()
			health, readErr := reader.ReadAccountOpsHealth(callCtx, id, start, end)
			if readErr != nil {
				return
			}
			mu.Lock()
			results[id] = *health
			mu.Unlock()
		}(accountID)
	}
	wg.Wait()

	for _, accountID := range ownedIDs {
		if health, ok := results[accountID]; ok {
			response.Items = append(response.Items, health)
			continue
		}
		response.Items = append(response.Items, relay.AccountOpsHealth{AccountID: accountID, Status: "unavailable"})
	}
	return response, nil
}
