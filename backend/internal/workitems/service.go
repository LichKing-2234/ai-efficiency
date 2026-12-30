package workitems

import (
	"context"
	"fmt"

	"entgo.io/ent/dialect/sql"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/quotaresetrequest"
	"github.com/ai-efficiency/backend/internal/usersetup"
)

type CountsResponse struct {
	AIAccessPending         bool `json:"ai_access_pending,omitempty"`
	AIAccessUnavailable     bool `json:"ai_access_unavailable,omitempty"`
	QuotaResetApprovalCount int  `json:"quota_reset_approval_count"`
	QuotaResetAdminCount    int  `json:"quota_reset_admin_count"`
	AIAccessSetupCount      int  `json:"ai_access_setup_count"`
	OffboardingCount        int  `json:"offboarding_count"`
	TotalCount              int  `json:"total_count"`
}

type providerLister interface {
	ListProviders(ctx context.Context, req usersetup.ListProvidersRequest) (*usersetup.ListProvidersResponse, error)
}

type offboardingCounter interface {
	CountOffboardingCandidates(ctx context.Context, sourceID int) (int, error)
}

type Service struct {
	client             *ent.Client
	providerLister     providerLister
	offboardingCounter offboardingCounter
	countsCache        *CountsCache
}

func NewService(client *ent.Client, offboardingCounter offboardingCounter, providerListers ...providerLister) *Service {
	var lister providerLister
	if len(providerListers) > 0 {
		lister = providerListers[0]
	}
	return &Service{client: client, providerLister: lister, offboardingCounter: offboardingCounter}
}

func (s *Service) WithCountsCache(cache *CountsCache) *Service {
	if s != nil {
		s.countsCache = cache
	}
	return s
}

func (s *Service) Counts(ctx context.Context, userID int, admin bool) (*CountsResponse, error) {
	if s == nil || s.client == nil {
		return nil, fmt.Errorf("work items service is not configured")
	}
	if s.countsCache == nil {
		result, err := s.loadCounts(ctx, userID, admin)
		// Without a shared refresh this deadline belongs to the caller.
		if err == nil && ctx.Err() != nil {
			return nil, ctx.Err()
		}
		return result.Counts, err
	}
	return s.countsCache.GetOrLoad(ctx, userID, countsRole(admin), func(loadCtx context.Context) (CountsLoadResult, error) {
		return s.loadCounts(loadCtx, userID, admin)
	})
}

func countsRole(admin bool) string {
	if admin {
		return "admin"
	}
	return "user"
}

// BadgeCounts never waits on a Relay read or joins a cold full-count flight.
// Pending counts are request-local and cannot replace a complete cached answer.
func (s *Service) BadgeCounts(ctx context.Context, userID int, admin bool) (*CountsResponse, error) {
	if s == nil || s.client == nil || userID <= 0 {
		return nil, fmt.Errorf("invalid work items badge request")
	}
	if s.providerLister == nil {
		return s.Counts(ctx, userID, admin)
	}
	if s.countsCache != nil {
		if counts, ok := s.countsCache.peek(ctx, userID, countsRole(admin)); ok {
			return counts, nil
		}
	}
	counts, err := s.localCounts(ctx, userID, admin)
	if err != nil {
		return nil, err
	}
	counts.AIAccessPending = true
	return counts, nil
}

func (s *Service) loadCounts(ctx context.Context, userID int, admin bool) (CountsLoadResult, error) {
	counts, err := s.localCounts(ctx, userID, admin)
	if err != nil {
		return CountsLoadResult{}, err
	}
	access, err := s.countAIAccessSetup(ctx, userID)
	if err != nil || ctx.Err() != nil {
		// Local queues stay actionable, but unknown access is not a fresh zero.
		counts.AIAccessUnavailable = true
		return CountsLoadResult{Counts: counts}, nil
	}
	counts.AIAccessSetupCount = access
	counts.TotalCount += access
	return CountsLoadResult{Counts: counts, Cacheable: true}, nil
}

func (s *Service) localCounts(ctx context.Context, userID int, admin bool) (*CountsResponse, error) {
	approvalCount, err := s.countAssignedQuotaApprovals(ctx, userID)
	if err != nil {
		return nil, err
	}
	counts := &CountsResponse{QuotaResetApprovalCount: approvalCount, TotalCount: approvalCount}
	if admin {
		adminQuotaCount, err := s.countAdminQuotaApprovals(ctx)
		if err != nil {
			return nil, err
		}
		offboardingCount, err := s.countOffboardingCandidates(ctx)
		if err != nil {
			return nil, err
		}
		counts.QuotaResetAdminCount = adminQuotaCount
		counts.OffboardingCount = offboardingCount
		counts.TotalCount = adminQuotaCount + offboardingCount
	}
	return counts, nil
}

func (s *Service) countAIAccessSetup(ctx context.Context, userID int) (int, error) {
	if s.providerLister == nil {
		return 0, nil
	}
	resp, err := s.providerLister.ListProviders(ctx, usersetup.ListProvidersRequest{UserID: userID})
	if err != nil {
		return 0, fmt.Errorf("count ai access setup work item: %w", err)
	}
	if resp == nil {
		return 1, nil
	}
	var hasPausedCredential, canSetUp bool
	for _, provider := range resp.Providers {
		for _, group := range provider.Groups {
			// Older summaries omitted availability for open groups.
			available := group.Availability == "" || group.Availability == usersetup.GroupAvailabilityActive
			switch group.Credential.State {
			case "existing_hidden":
				if available {
					return 0, nil
				}
				hasPausedCredential = true
			case "missing":
				canSetUp = canSetUp || available
			}
		}
	}
	// A paused credential alone should not prompt an impossible action.
	if hasPausedCredential && !canSetUp {
		return 0, nil
	}
	return 1, nil
}

func (s *Service) countAssignedQuotaApprovals(ctx context.Context, userID int) (int, error) {
	count, err := s.client.QuotaResetRequest.Query().
		Where(
			quotaresetrequest.StatusIn(actionableQuotaResetStatuses()...),
			quotaresetrequest.RequesterUserIDNEQ(userID),
			func(selector *sql.Selector) {
				resolved := jsonbContainsInt(selector, quotaresetrequest.FieldResolvedApproverUserIds, userID)
				selector.Where(sql.Or(
					sql.And(
						sql.In(selector.C(quotaresetrequest.FieldStatus), quotaresetrequest.StatusPending, quotaresetrequest.StatusWorkflowPending),
						resolved,
					),
					sql.And(
						sql.EQ(selector.C(quotaresetrequest.FieldStatus), quotaresetrequest.StatusApprovedResetFailed),
						sql.Or(
							sql.And(sql.EQ(selector.C(quotaresetrequest.FieldWorkflowVersion), 1), resolved),
							sql.And(sql.EQ(selector.C(quotaresetrequest.FieldWorkflowVersion), 2), sql.EQ(selector.C(quotaresetrequest.FieldApprovedByUserID), userID)),
						),
					),
				))
			},
		).
		Count(ctx)
	if err != nil {
		return 0, fmt.Errorf("count assigned quota reset approvals: %w", err)
	}
	return count, nil
}

func jsonbContainsInt(selector *sql.Selector, field string, value int) *sql.Predicate {
	return sql.P(func(builder *sql.Builder) {
		builder.WriteString(selector.C(field)).
			WriteString("::jsonb @> ").
			Arg(fmt.Sprintf("[%d]", value))
	})
}

func (s *Service) countAdminQuotaApprovals(ctx context.Context) (int, error) {
	count, err := s.client.QuotaResetRequest.Query().
		Where(quotaresetrequest.StatusIn(actionableQuotaResetStatuses()...)).
		Count(ctx)
	if err != nil {
		return 0, fmt.Errorf("count admin quota reset approvals: %w", err)
	}
	return count, nil
}

func actionableQuotaResetStatuses() []quotaresetrequest.Status {
	return []quotaresetrequest.Status{
		quotaresetrequest.StatusPending,
		quotaresetrequest.StatusWorkflowPending,
		quotaresetrequest.StatusApprovedResetFailed,
	}
}

func (s *Service) countOffboardingCandidates(ctx context.Context) (int, error) {
	if s.offboardingCounter == nil {
		return 0, nil
	}
	count, err := s.offboardingCounter.CountOffboardingCandidates(ctx, 0)
	if err != nil {
		return 0, fmt.Errorf("count directory offboarding candidates: %w", err)
	}
	return count, nil
}
