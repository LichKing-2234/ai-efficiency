package owneraccount

import (
	"context"
	"sync"
	"time"

	"github.com/ai-efficiency/backend/internal/relay"
)

const (
	// ownerAccountHealthWindow is the "current" window shown on the owner page.
	// It matches the admin Ops Monitoring default so both surfaces agree.
	ownerAccountHealthWindow = time.Hour
	// ownerAccountHealthBudget bounds the whole per-group read so one slow
	// upstream cannot hold the page indefinitely.
	ownerAccountHealthBudget = 5 * time.Second
	// ownerAccountHealthCallTimeout bounds one group's ops read.
	ownerAccountHealthCallTimeout = 2 * time.Second
	// ownerAccountHealthConcurrency keeps the fan-out small for a typical owner.
	ownerAccountHealthConcurrency = 4
)

// HealthResponse is the batch health read for the owner's current page. Every
// item is the Sub2API group ops overview subset for the account's primary
// group, copied verbatim: this platform never recomputes a health score.
type HealthResponse struct {
	Window string               `json:"window"`
	Items  []GroupAccountHealth `json:"items"`
	Errors []UsageError         `json:"errors"`
}

// Health reads the current Ops Monitoring group health for the requested owned
// accounts. Health is group-scoped in Sub2API, so it is keyed by the account's
// primary group: two accounts in the same group legitimately share one score.
// Non-owned and unknown ids are indistinguishable and reported as
// account-not-found, exactly like the usage batch.
func (s *Service) Health(ctx context.Context, actorUserID int, accountIDs []int64) (*HealthResponse, error) {
	requested := normalizeAccountIDs(accountIDs)
	response := &HealthResponse{Window: "1h", Items: []GroupAccountHealth{}, Errors: []UsageError{}}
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

	// Resolve each owned account to its primary group. The account projection
	// keeps groups in upstream priority order, so the first group that exists
	// is the routing group whose ops overview answers for this account. The
	// response carries one GroupAccountHealth per requested account so the page
	// can address each row even when several accounts share one group.
	accountGroups := make(map[int64]int64, len(requested))
	groupIDs := make([]int64, 0, len(requested))
	seenGroups := make(map[int64]struct{}, len(requested))
	for _, accountID := range requested {
		account, ok := ownedByID[accountID]
		if !ok {
			response.Errors = append(response.Errors, UsageError{AccountID: accountID, Code: CodeAccountNotFound})
			continue
		}
		primary, ok := primaryGroupID(account)
		if !ok {
			response.Errors = append(response.Errors, UsageError{AccountID: accountID, Code: CodeUsageUnavailable})
			continue
		}
		accountGroups[accountID] = primary
		if _, seen := seenGroups[primary]; seen {
			continue
		}
		seenGroups[primary] = struct{}{}
		groupIDs = append(groupIDs, primary)
	}
	if len(groupIDs) == 0 {
		return response, nil
	}

	reader, ok := s.groupOpsReader(ctx, provider)
	if !ok {
		for _, accountID := range requested {
			if _, owned := ownedByID[accountID]; owned {
				response.Errors = append(response.Errors, UsageError{AccountID: accountID, Code: CodeCapabilityUnsupported})
			}
		}
		return response, nil
	}

	budgetCtx, cancel := context.WithTimeout(ctx, ownerAccountHealthBudget)
	defer cancel()
	end := time.Now().UTC()
	start := end.Add(-ownerAccountHealthWindow)
	results := make(map[int64]relay.GroupOpsSummary, len(groupIDs))
	var mu sync.Mutex
	var wg sync.WaitGroup
	sem := make(chan struct{}, ownerAccountHealthConcurrency)
	for _, groupID := range groupIDs {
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
			health, readErr := reader.ReadGroupOpsHealth(callCtx, id, start, end)
			if readErr != nil {
				return
			}
			summary := relay.ParseGroupOpsSummary(id, health.Overview)
			mu.Lock()
			results[id] = summary
			mu.Unlock()
		}(groupID)
	}
	wg.Wait()

	for _, accountID := range requested {
		groupID, owned := accountGroups[accountID]
		if !owned {
			continue
		}
		item := GroupAccountHealth{AccountID: accountID, GroupID: groupID}
		if summary, ok := results[groupID]; ok {
			item.GroupOps = &summary
		}
		response.Items = append(response.Items, item)
	}
	return response, nil
}

// GroupAccountHealth binds one owned account to its primary group's ops
// overview. GroupOps is nil when the upstream read failed or timed out.
type GroupAccountHealth struct {
	AccountID int64                  `json:"account_id"`
	GroupID   int64                  `json:"group_id"`
	GroupOps  *relay.GroupOpsSummary `json:"group_ops,omitempty"`
}

// primaryGroupID returns the account's routing group: the first group in
// upstream priority order. A group without a decodable id is skipped rather
// than fabricated.
func primaryGroupID(account relay.OwnerAccount) (int64, bool) {
	for _, group := range account.Groups {
		if group.ID > 0 {
			return group.ID, true
		}
	}
	return 0, false
}
