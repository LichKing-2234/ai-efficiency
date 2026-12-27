package relayplanning

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"sort"
	"strings"

	"github.com/ai-efficiency/backend/internal/relay"
)

// MaxAccountConfigurationCopyTargets bounds a synchronous batch and read-back.
const MaxAccountConfigurationCopyTargets = 100

var ErrAccountGroupReviewChanged = errors.New("account groups changed, refresh and review the copy again")

// AccountConfigurationItem is one account with its allow-listed configuration,
// the cached reset-credit count the copy page displays, and, when a baseline was
// chosen, its distance from that baseline. Counts and expiry details are
// display-only. A nil count means no balance could be verified.
type AccountConfigurationItem struct {
	Account               relay.Account                   `json:"account"`
	Configuration         relay.AccountConfiguration      `json:"configuration"`
	ResetCreditsAvailable *int                            `json:"reset_credits_available"`
	ResetCreditExpiries   []string                        `json:"reset_credit_expiries"`
	Diff                  *relay.AccountConfigurationDiff `json:"diff,omitempty"`
}

// AccountConfigurationPage is the read-only view an administrator uses to decide
// which accounts still need configuration copied onto them.
type AccountConfigurationPage struct {
	BaselineAccountID int64                       `json:"baseline_account_id"`
	Baseline          *relay.AccountConfiguration `json:"baseline_configuration,omitempty"`
	Items             []AccountConfigurationItem  `json:"items"`
	Total             int                         `json:"total"`
}

type ListAccountConfigurationsRequest struct {
	ProviderID        int      `json:"provider_id"`
	Platform          string   `json:"platform"`
	BaselineAccountID int64    `json:"baseline_account_id"`
	IgnoreKeys        []string `json:"ignore_keys,omitempty"`
	CopyGroups        bool     `json:"copy_groups,omitempty"`
	GroupsOnly        bool     `json:"groups_only,omitempty"`
}

type ApplyAccountConfigurationRequest struct {
	ProviderID        int               `json:"provider_id"`
	Platform          string            `json:"platform"`
	BaselineAccountID int64             `json:"baseline_account_id"`
	TargetAccountIDs  []int64           `json:"target_account_ids"`
	IgnoreKeys        []string          `json:"ignore_keys,omitempty"`
	CopyGroups        bool              `json:"copy_groups,omitempty"`
	GroupsOnly        bool              `json:"groups_only,omitempty"`
	ExpectedGroupIDs  map[int64][]int64 `json:"expected_group_ids,omitempty"`
}

// AccountConfigurationApplyResult is one target's outcome. Applied is decided by
// the read-back, never by the write response.
type AccountConfigurationApplyResult struct {
	AccountID int64                          `json:"account_id"`
	Applied   bool                           `json:"applied"`
	Error     string                         `json:"error,omitempty"`
	Diff      relay.AccountConfigurationDiff `json:"diff"`
}

type AccountConfigurationApplyResponse struct {
	BaselineAccountID int64                             `json:"baseline_account_id"`
	Results           []AccountConfigurationApplyResult `json:"results"`
}

func accountConfigurationBaseline(records map[int64]relay.AccountConfigurationRecord, id int64, platform string, copyGroups bool) (relay.AccountConfigurationRecord, error) {
	record, ok := records[id]
	if ok && record.Account.ID == id && normalizeFactsPlatform(record.Account.Platform) != "" {
		return record, nil
	}
	// Membership determines visibility in Composite even for settings-only copies.
	if copyGroups || normalizeFactsPlatform(platform) == "composite" {
		return relay.AccountConfigurationRecord{}, ErrAccountGroupReviewChanged
	}
	return relay.AccountConfigurationRecord{}, fmt.Errorf("baseline account %d was not found on platform %s", id, platform)
}

func (s *Service) ListAccountConfigurations(ctx context.Context, req ListAccountConfigurationsRequest) (*AccountConfigurationPage, error) {
	if req.ProviderID <= 0 || strings.TrimSpace(req.Platform) == "" {
		return nil, fmt.Errorf("provider_id and platform are required")
	}
	if req.GroupsOnly && !req.CopyGroups {
		return nil, fmt.Errorf("groups_only requires copy_groups")
	}
	provider, err := s.resolver.Resolve(ctx, req.ProviderID)
	if err != nil {
		return nil, fmt.Errorf("resolve relay provider: %w", err)
	}
	configReader, ok := provider.(relay.AccountConfigurationReader)
	if !ok {
		return nil, fmt.Errorf("relay provider does not support account configuration reading")
	}
	records, err := configReader.ReadAccountConfigurations(ctx, req.Platform)
	if err != nil {
		return nil, fmt.Errorf("read relay account configurations: %w", err)
	}

	ignoredKeys := normalizeIgnoredKeys(req.IgnoreKeys)
	page := &AccountConfigurationPage{BaselineAccountID: req.BaselineAccountID, Items: make([]AccountConfigurationItem, 0, len(records))}
	var baseline relay.AccountConfiguration
	var groupIDs []int64
	var native string
	if req.BaselineAccountID > 0 {
		record, err := accountConfigurationBaseline(records, req.BaselineAccountID, req.Platform, req.CopyGroups)
		if err != nil {
			return nil, err
		}
		page.Baseline = &record.Configuration
		native = normalizeFactsPlatform(record.Account.Platform)
		if !req.GroupsOnly {
			baseline = relay.FilterAccountConfiguration(record.Configuration, ignoredKeys)
		}
		if req.CopyGroups {
			groupIDs = orderedAccountGroupIDs(record.Account)
		}
	}

	for _, record := range records {
		item := AccountConfigurationItem{
			Account:               record.Account,
			Configuration:         record.Configuration,
			ResetCreditsAvailable: record.ResetCreditsAvailable,
			ResetCreditExpiries:   append([]string{}, record.ResetCreditExpiries...),
		}
		if native != "" && normalizeFactsPlatform(record.Account.Platform) == native {
			diff := compareAccountCopy(baseline, groupIDs, record, ignoredKeys)
			item.Diff = &diff
		}
		page.Items = append(page.Items, item)
	}
	sort.SliceStable(page.Items, func(i, j int) bool {
		left, right := strings.ToLower(page.Items[i].Account.Name), strings.ToLower(page.Items[j].Account.Name)
		if left == right {
			return page.Items[i].Account.ID < page.Items[j].Account.ID
		}
		return left < right
	})
	page.Total = len(page.Items)
	return page, nil
}

// ApplyAccountConfiguration copies one account's allow-listed configuration onto
// the selected targets and reports each target's outcome. The upstream endpoint
// reports success for account IDs that do not exist and does not report partial
// application, so every target is verified by a read-back before it is called
// applied.
func (s *Service) ApplyAccountConfiguration(ctx context.Context, req ApplyAccountConfigurationRequest) (*AccountConfigurationApplyResponse, error) {
	if req.ProviderID <= 0 || strings.TrimSpace(req.Platform) == "" {
		return nil, fmt.Errorf("provider_id and platform are required")
	}
	if req.BaselineAccountID <= 0 {
		return nil, fmt.Errorf("baseline_account_id is required")
	}
	if !req.CopyGroups && (req.GroupsOnly || req.ExpectedGroupIDs != nil) {
		return nil, fmt.Errorf("group review requires copy_groups")
	}
	targets := uniquePositiveIDs(req.TargetAccountIDs)
	if len(targets) == 0 {
		return nil, fmt.Errorf("at least one target account is required")
	}
	if len(targets) > MaxAccountConfigurationCopyTargets {
		return nil, fmt.Errorf("at most %d target accounts may be copied to at once", MaxAccountConfigurationCopyTargets)
	}
	for _, id := range targets {
		if id == req.BaselineAccountID {
			return nil, fmt.Errorf("the baseline account cannot also be a target")
		}
	}

	provider, err := s.resolver.Resolve(ctx, req.ProviderID)
	if err != nil {
		return nil, fmt.Errorf("resolve relay provider: %w", err)
	}
	reader, ok := provider.(relay.AccountConfigurationReader)
	if !ok {
		return nil, fmt.Errorf("relay provider does not support account configuration reading")
	}
	applier, ok := provider.(relay.AccountConfigurationApplier)
	if !ok {
		return nil, fmt.Errorf("relay provider does not support account configuration application")
	}

	records, err := reader.ReadAccountConfigurations(ctx, req.Platform)
	if err != nil {
		return nil, fmt.Errorf("read relay account configurations: %w", err)
	}
	// A changed membership can make the account disappear from Composite.
	// Check the submitted review before treating missing IDs as invalid input.
	var groupIDs []int64
	if req.CopyGroups {
		groupIDs, err = req.reviewedGroups(records, targets)
		if err != nil {
			return nil, err
		}
	}
	baselineRecord, err := accountConfigurationBaseline(records, req.BaselineAccountID, req.Platform, req.CopyGroups)
	if err != nil {
		return nil, err
	}
	native := normalizeFactsPlatform(baselineRecord.Account.Platform)
	for _, id := range targets {
		target, ok := records[id]
		if !ok || target.Account.ID != id || normalizeFactsPlatform(target.Account.Platform) != native {
			return nil, fmt.Errorf("target account %d is outside the baseline account's platform", id)
		}
	}
	ignoredKeys := normalizeIgnoredKeys(req.IgnoreKeys)
	baseline := relay.FilterAccountConfiguration(baselineRecord.Configuration, ignoredKeys)
	if req.GroupsOnly {
		baseline = relay.AccountConfiguration{}
	}
	if !req.CopyGroups && len(baseline.ModelMapping) == 0 && len(baseline.Extra) == 0 {
		return nil, fmt.Errorf("baseline account %d has no allow-listed configuration to copy", req.BaselineAccountID)
	}
	// A copy writes the provider defaults for values the baseline's own shape
	// makes inert, so an account is not materialized with a threshold nothing
	// reads. Verification compares against the baseline as stored; the inert
	// comparison rule in relay.CompareAccountConfiguration accepts both shapes.
	copyConfiguration := relay.NormalizeAccountConfigurationForCopy(baseline)
	// A copy can change which Account relationships are reviewable; invalidate
	// cached provider facts even if verification below fails.
	defer s.invalidateProviderFacts(ctx, req.ProviderID, req.Platform, native)
	if err := applier.ApplyAccountConfiguration(ctx, targets, copyConfiguration, groupIDs); err != nil {
		return nil, fmt.Errorf("apply relay account configuration: %w", err)
	}

	verified, err := reader.ReadAccountConfigurations(ctx, req.Platform)
	if err != nil {
		return nil, fmt.Errorf("verify relay account configurations: %w", err)
	}
	response := &AccountConfigurationApplyResponse{
		BaselineAccountID: req.BaselineAccountID,
		Results:           make([]AccountConfigurationApplyResult, 0, len(targets)),
	}
	for _, id := range targets {
		result := AccountConfigurationApplyResult{AccountID: id}
		after, present := verified[id]
		if !present || after.Account.ID != id || normalizeFactsPlatform(after.Account.Platform) != native {
			result.Error = "account was not found when the copy was verified"
			response.Results = append(response.Results, result)
			continue
		}
		result.Diff = compareAccountCopy(baseline, groupIDs, after, ignoredKeys)
		result.Applied = result.Diff.Matches
		if slices.Contains(result.Diff.DifferingKeys, "group_ids") {
			result.Error = "group membership or order did not match the baseline after copying"
		} else if !result.Applied {
			result.Error = "configuration did not converge on the baseline"
		}
		response.Results = append(response.Results, result)
	}
	return response, nil
}

// The client only echoes what was reviewed. The destination relationships
// always come from the server's fresh baseline, never from the request.
func (req ApplyAccountConfigurationRequest) reviewedGroups(records map[int64]relay.AccountConfigurationRecord, targets []int64) ([]int64, error) {
	if len(req.ExpectedGroupIDs) != len(targets)+1 {
		return nil, ErrAccountGroupReviewChanged
	}
	var groups []int64
	for _, id := range append([]int64{req.BaselineAccountID}, targets...) {
		record, ok := records[id]
		expected := req.ExpectedGroupIDs[id]
		if !ok || record.Account.ID != id || expected == nil {
			return nil, ErrAccountGroupReviewChanged
		}
		current := orderedAccountGroupIDs(record.Account)
		if !slices.Equal(expected, current) || len(uniquePositiveIDs(current)) != len(current) {
			return nil, ErrAccountGroupReviewChanged
		}
		if id == req.BaselineAccountID {
			groups = current
		}
	}
	return groups, nil
}

// The Relay bulk API assigns priority by position. Empty means clear the
// reviewed memberships, while nil is reserved for settings-only copies.
func orderedAccountGroupIDs(account relay.Account) []int64 {
	relationships := slices.Clone(account.GroupRelationships)
	sort.SliceStable(relationships, func(i, j int) bool {
		return relationships[i].Priority < relationships[j].Priority
	})
	ids := make([]int64, len(relationships))
	for i, rel := range relationships {
		ids[i] = rel.GroupID
	}
	return ids
}

func compareAccountCopy(baseline relay.AccountConfiguration, groups []int64, target relay.AccountConfigurationRecord, ignored []string) relay.AccountConfigurationDiff {
	diff := relay.AccountConfigurationDiff{Matches: true}
	if groups == nil || len(baseline.ModelMapping) > 0 || len(baseline.Extra) > 0 {
		diff = relay.CompareAccountConfiguration(baseline, relay.FilterAccountConfiguration(target.Configuration, ignored))
	}
	if groups != nil && !slices.Equal(groups, orderedAccountGroupIDs(target.Account)) {
		diff.DifferingKeys = append(diff.DifferingKeys, "group_ids")
		slices.Sort(diff.DifferingKeys)
		diff.Matches = false
	}
	return diff
}

// normalizeIgnoredKeys trims, drops empty names and dedupes the per-operation
// ignore list. Ignored names never widen what a copy may read or write: the
// allow-list still decides that, so an unknown name is harmless.
func normalizeIgnoredKeys(keys []string) []string {
	if len(keys) == 0 {
		return nil
	}
	seen := make(map[string]struct{}, len(keys))
	out := make([]string, 0, len(keys))
	for _, key := range keys {
		key = strings.TrimSpace(key)
		if key == "" {
			continue
		}
		if _, ok := seen[key]; ok {
			continue
		}
		seen[key] = struct{}{}
		out = append(out, key)
	}
	return out
}

func uniquePositiveIDs(ids []int64) []int64 {
	seen := make(map[int64]struct{}, len(ids))
	out := make([]int64, 0, len(ids))
	for _, id := range ids {
		if id <= 0 {
			continue
		}
		if _, ok := seen[id]; ok {
			continue
		}
		seen[id] = struct{}{}
		out = append(out, id)
	}
	sort.Slice(out, func(i, j int) bool { return out[i] < out[j] })
	return out
}
