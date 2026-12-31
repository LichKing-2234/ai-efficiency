package relayplanning

import (
	"context"
	"errors"
	"fmt"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent/relaygroupmapping"
	"github.com/ai-efficiency/backend/ent/relayprovider"
	"github.com/ai-efficiency/backend/internal/relay"
)

var (
	ErrAccountBindingScope       = errors.New("Relay account or Group is outside the actor scope")
	ErrAccountBindingReview      = errors.New("Relay account binding review changed; refresh and review again")
	ErrAccountBindingSelection   = errors.New("invalid Relay account binding selection")
	ErrAccountBindingUnavailable = errors.New("Relay account binding readback is unavailable")
)

type AccountWorkspaceSearchRequest struct {
	ProviderID int
	Platform   string
	Type       string
	Status     string
	Query      string
	Page       int
	PageSize   int
}

type AccountWorkspaceGroup struct {
	ProviderID     int    `json:"provider_id"`
	GroupID        int64  `json:"group_id"`
	Name           string `json:"name"`
	Platform       string `json:"platform"`
	DepartmentName string `json:"department_name,omitempty"`
	MappingID      int    `json:"mapping_id,omitempty"`
}

type AccountWorkspaceBinding struct {
	AccountWorkspaceGroup
	Priority   int  `json:"priority"`
	Manageable bool `json:"manageable"`
}

type AccountWorkspaceAccount struct {
	ProviderID       int                       `json:"provider_id"`
	ProviderName     string                    `json:"provider_name"`
	ID               int64                     `json:"account_id"`
	Name             string                    `json:"name"`
	DisplayEmail     string                    `json:"display_email,omitempty"`
	Platform         string                    `json:"platform"`
	Type             string                    `json:"type"`
	Status           string                    `json:"status"`
	Schedulable      bool                      `json:"schedulable"`
	CurrentGroups    []AccountWorkspaceBinding `json:"current_groups"`
	ManageableGroups []AccountWorkspaceGroup   `json:"manageable_groups"`
	BindingStatus    string                    `json:"binding_status"`
}

type AccountWorkspacePage struct {
	Items    []AccountWorkspaceAccount `json:"items"`
	Total    int                       `json:"total"`
	Page     int                       `json:"page"`
	PageSize int                       `json:"page_size"`
}

type AccountBindingPreviewRequest struct {
	ProviderID int     `json:"provider_id"`
	AccountID  int64   `json:"account_id"`
	GroupIDs   []int64 `json:"group_ids"`
}

type AccountBindingPreview struct {
	Account         AccountWorkspaceAccount   `json:"account"`
	CurrentGroups   []AccountWorkspaceBinding `json:"current_groups"`
	AddedGroups     []AccountWorkspaceGroup   `json:"added_groups"`
	RemovedGroups   []AccountWorkspaceGroup   `json:"removed_groups"`
	PreservedGroups []AccountWorkspaceBinding `json:"preserved_groups"`
	RiskStatus      string                    `json:"risk_status,omitempty"`
	Fingerprint     string                    `json:"fingerprint"`
	Revision        string                    `json:"revision"`
}

type AccountBindingApplyRequest struct {
	ProviderID          int     `json:"provider_id"`
	AccountID           int64   `json:"account_id"`
	GroupIDs            []int64 `json:"group_ids"`
	ExpectedFingerprint string  `json:"expected_fingerprint"`
	ExpectedRevision    string  `json:"expected_revision"`
}

type AccountBindingApplyResult struct {
	Account     AccountWorkspaceAccount `json:"account"`
	Confirmed   bool                    `json:"confirmed"`
	Fingerprint string                  `json:"fingerprint"`
	Revision    string                  `json:"revision"`
}

type accountWorkspaceMappingGroup struct {
	group AccountWorkspaceGroup
	when  time.Time
}

type accountWorkspaceProviderFacts struct {
	providerID   int
	providerName string
	version      int64
	provider     relay.Provider
	groups       map[int64]relay.Group
	manageable   map[int64]accountWorkspaceMappingGroup
}

type accountWorkspaceScopeDigest struct {
	ActorID   int
	IsAdmin   bool
	Providers []accountWorkspaceProviderDigest
}

type accountWorkspaceProviderDigest struct {
	ProviderID int                           `json:"provider_id"`
	Version    int64                         `json:"version"`
	Groups     []accountWorkspaceGroupDigest `json:"groups"`
}

type accountWorkspaceGroupDigest struct {
	GroupID   int64     `json:"group_id"`
	Platform  string    `json:"platform"`
	MappingID int       `json:"mapping_id"`
	UpdatedAt time.Time `json:"updated_at"`
}

func (s *Service) accountWorkspaceScopes(ctx context.Context, actorID int, isAdmin bool, providerID int) ([]*accountWorkspaceProviderFacts, error) {
	providersQuery := s.client.RelayProvider.Query().Where(
		relayprovider.EnabledEQ(true), relayprovider.ServiceTypeEQ("sub2api"),
	)
	if providerID > 0 {
		providersQuery = providersQuery.Where(relayprovider.IDEQ(providerID))
	}
	providers, err := providersQuery.All(ctx)
	if err != nil {
		return nil, fmt.Errorf("list enabled Relay providers: %w", err)
	}
	if len(providers) == 0 {
		return []*accountWorkspaceProviderFacts{}, nil
	}

	allowed := make(map[int]map[int64]accountWorkspaceMappingGroup, len(providers))
	if isAdmin {
		ids := make([]int, 0, len(providers))
		for _, provider := range providers {
			ids = append(ids, provider.ID)
		}
		rows, err := s.client.RelayGroupMapping.Query().Where(
			relaygroupmapping.ProviderIDIn(ids...), relaygroupmapping.StatusEQ("active"),
		).All(ctx)
		if err != nil {
			return nil, fmt.Errorf("list active Relay mappings: %w", err)
		}
		for _, row := range rows {
			for _, groupID := range row.GroupIds {
				if groupID <= 0 {
					continue
				}
				if allowed[row.ProviderID] == nil {
					allowed[row.ProviderID] = make(map[int64]accountWorkspaceMappingGroup)
				}
				allowed[row.ProviderID][groupID] = accountWorkspaceMappingGroup{group: AccountWorkspaceGroup{
					ProviderID: row.ProviderID, GroupID: groupID, Platform: row.Platform,
					DepartmentName: row.DepartmentName, MappingID: row.ID,
				}, when: row.UpdatedAt}
			}
		}
	} else {
		scope, err := resolveRepresentativeGroups(ctx, s.client, actorID, providerID)
		if err != nil {
			return nil, err
		}
		for key, row := range scope.mappings {
			if allowed[key.providerID] == nil {
				allowed[key.providerID] = make(map[int64]accountWorkspaceMappingGroup)
			}
			allowed[key.providerID][key.groupID] = accountWorkspaceMappingGroup{group: AccountWorkspaceGroup{
				ProviderID: row.ProviderID, GroupID: key.groupID, Platform: row.Platform,
				DepartmentName: row.DepartmentName, MappingID: row.ID,
			}, when: row.UpdatedAt}
		}
	}

	result := make([]*accountWorkspaceProviderFacts, 0, len(providers))
	for _, providerRow := range providers {
		configured := allowed[providerRow.ID]
		if len(configured) == 0 {
			continue
		}
		provider, err := s.resolver.Resolve(ctx, providerRow.ID)
		if err != nil {
			return nil, fmt.Errorf("resolve Relay provider %d: %w", providerRow.ID, err)
		}
		groupReader, ok := provider.(relay.PlatformGroupLister)
		if !ok {
			return nil, fmt.Errorf("Relay provider %d cannot list Groups", providerRow.ID)
		}
		if _, ok := provider.(relay.AccountRelationshipReader); !ok {
			return nil, fmt.Errorf("Relay provider %d cannot read Account relationships", providerRow.ID)
		}
		groups, err := groupReader.ListPlatformGroups(ctx)
		if err != nil {
			return nil, fmt.Errorf("list Relay Groups for provider %d: %w", providerRow.ID, err)
		}
		upstreamGroups := make(map[int64]relay.Group, len(groups))
		for _, group := range groups {
			upstreamGroups[group.ID] = group
		}
		manageable := make(map[int64]accountWorkspaceMappingGroup, len(configured))
		for groupID, mappingGroup := range configured {
			group, exists := upstreamGroups[groupID]
			if !exists || !sameAccountPlatform(group.Platform, mappingGroup.group.Platform) ||
				(group.Status != "" && !strings.EqualFold(group.Status, "active")) {
				continue
			}
			mappingGroup.group.Name = group.Name
			mappingGroup.group.Platform = group.Platform
			manageable[groupID] = mappingGroup
		}
		if len(manageable) == 0 {
			continue
		}
		result = append(result, &accountWorkspaceProviderFacts{
			providerID: providerRow.ID, providerName: providerRow.DisplayName,
			version: providerRow.ConfigurationVersion, provider: provider,
			groups: upstreamGroups, manageable: manageable,
		})
	}
	sort.Slice(result, func(i, j int) bool { return result[i].providerID < result[j].providerID })
	return result, nil
}

func buildAccountWorkspaceScopeDigest(actorID int, isAdmin bool, scopes []*accountWorkspaceProviderFacts) accountWorkspaceScopeDigest {
	digest := accountWorkspaceScopeDigest{ActorID: actorID, IsAdmin: isAdmin, Providers: make([]accountWorkspaceProviderDigest, 0, len(scopes))}
	for _, scope := range scopes {
		provider := accountWorkspaceProviderDigest{ProviderID: scope.providerID, Version: scope.version}
		for _, item := range scope.manageable {
			provider.Groups = append(provider.Groups, accountWorkspaceGroupDigest{
				GroupID: item.group.GroupID, Platform: item.group.Platform, MappingID: item.group.MappingID, UpdatedAt: item.when,
			})
		}
		sort.Slice(provider.Groups, func(i, j int) bool { return provider.Groups[i].GroupID < provider.Groups[j].GroupID })
		digest.Providers = append(digest.Providers, provider)
	}
	return digest
}

func accountWorkspaceGroupBinding(account relay.Account, groupID int64, scope *accountWorkspaceProviderFacts) (AccountWorkspaceBinding, bool) {
	for _, relationship := range account.GroupRelationships {
		if relationship.GroupID != groupID {
			continue
		}
		group, exists := scope.groups[groupID]
		name, platform := fmt.Sprintf("Group #%d", groupID), account.Platform
		if exists {
			name, platform = group.Name, group.Platform
		}
		item := AccountWorkspaceGroup{ProviderID: scope.providerID, GroupID: groupID, Name: name, Platform: platform}
		manageable := scope.manageable[groupID]
		if manageable.group.GroupID > 0 {
			item = manageable.group
		}
		return AccountWorkspaceBinding{AccountWorkspaceGroup: item, Priority: relationship.Priority, Manageable: manageable.group.GroupID > 0}, true
	}
	return AccountWorkspaceBinding{}, false
}

func workspaceAccountProjection(account relay.Account, scope *accountWorkspaceProviderFacts) AccountWorkspaceAccount {
	current := make([]AccountWorkspaceBinding, 0, len(account.GroupRelationships))
	for _, relationship := range account.GroupRelationships {
		if binding, ok := accountWorkspaceGroupBinding(account, relationship.GroupID, scope); ok {
			current = append(current, binding)
		}
	}
	sort.Slice(current, func(i, j int) bool { return current[i].Priority < current[j].Priority })
	manageable := make([]AccountWorkspaceGroup, 0, len(scope.manageable))
	for _, item := range scope.manageable {
		if sameAccountPlatform(item.group.Platform, account.Platform) {
			manageable = append(manageable, item.group)
		}
	}
	sort.Slice(manageable, func(i, j int) bool { return manageable[i].GroupID < manageable[j].GroupID })
	managedCount := 0
	for _, group := range current {
		if group.Manageable {
			managedCount++
		}
	}
	bindingStatus := "unbound"
	if len(current) > 0 && managedCount == 0 {
		bindingStatus = "bound_elsewhere"
	} else if managedCount > 0 {
		bindingStatus = "managed"
	}
	return AccountWorkspaceAccount{
		ProviderID: scope.providerID, ProviderName: scope.providerName, ID: account.ID,
		Name: account.Name, DisplayEmail: account.DisplayEmail, Platform: account.Platform,
		Type: account.Type, Status: account.Status, Schedulable: account.Schedulable,
		CurrentGroups: current, ManageableGroups: manageable, BindingStatus: bindingStatus,
	}
}

func accountWorkspaceMatches(account AccountWorkspaceAccount, req AccountWorkspaceSearchRequest) bool {
	if req.Platform != "" && !strings.EqualFold(account.Platform, strings.TrimSpace(req.Platform)) {
		return false
	}
	if req.Type != "" && !strings.EqualFold(account.Type, strings.TrimSpace(req.Type)) {
		return false
	}
	if req.Status != "" && !strings.EqualFold(account.Status, strings.TrimSpace(req.Status)) {
		return false
	}
	query := strings.ToLower(strings.TrimSpace(req.Query))
	if query == "" {
		return true
	}
	haystack := strings.ToLower(strings.Join([]string{
		strconv.FormatInt(account.ID, 10), account.Name, account.DisplayEmail,
		account.Platform, account.Type, account.Status, account.BindingStatus,
	}, " "))
	return strings.Contains(haystack, query)
}

func (s *Service) SearchAccountWorkspace(ctx context.Context, actorID int, isAdmin bool, req AccountWorkspaceSearchRequest) (*AccountWorkspacePage, error) {
	if actorID <= 0 {
		return nil, ErrAccountBindingScope
	}
	if req.Page <= 0 {
		req.Page = 1
	}
	if req.PageSize <= 0 {
		req.PageSize = 50
	}
	if req.PageSize > 100 {
		req.PageSize = 100
	}
	scopes, err := s.accountWorkspaceScopes(ctx, actorID, isAdmin, req.ProviderID)
	if err != nil {
		return nil, err
	}
	items := make([]AccountWorkspaceAccount, 0)
	for _, scope := range scopes {
		reader := scope.provider.(relay.AccountRelationshipReader)
		platforms := make(map[string]struct{})
		for _, group := range scope.manageable {
			platforms[strings.ToLower(strings.TrimSpace(group.group.Platform))] = struct{}{}
		}
		for platform := range platforms {
			accounts, err := reader.ListAccountsForPlatform(ctx, platform)
			if err != nil {
				return nil, fmt.Errorf("list Relay accounts for provider %d platform %s: %w", scope.providerID, platform, err)
			}
			for _, account := range accounts {
				projected := workspaceAccountProjection(account, scope)
				if accountWorkspaceMatches(projected, req) {
					items = append(items, projected)
				}
			}
		}
	}
	sort.SliceStable(items, func(i, j int) bool {
		if items[i].ProviderID != items[j].ProviderID {
			return items[i].ProviderID < items[j].ProviderID
		}
		left, right := strings.ToLower(items[i].Name), strings.ToLower(items[j].Name)
		if left == right {
			return items[i].ID < items[j].ID
		}
		return left < right
	})
	// An account can be returned by two same-platform reads only when the
	// provider emits duplicate rows. Collapse that anomaly by Provider/ID.
	unique := items[:0]
	seen := make(map[string]struct{}, len(items))
	for _, item := range items {
		key := fmt.Sprintf("%d/%d", item.ProviderID, item.ID)
		if _, exists := seen[key]; exists {
			continue
		}
		seen[key] = struct{}{}
		unique = append(unique, item)
	}
	total := len(unique)
	start := (req.Page - 1) * req.PageSize
	if start > total {
		start = total
	}
	end := start + req.PageSize
	if end > total {
		end = total
	}
	return &AccountWorkspacePage{Items: unique[start:end], Total: total, Page: req.Page, PageSize: req.PageSize}, nil
}

func (s *Service) readWorkspaceAccount(ctx context.Context, actorID int, isAdmin bool, providerID int, accountID int64) (*accountWorkspaceProviderFacts, relay.Account, accountWorkspaceScopeDigest, error) {
	scopes, err := s.accountWorkspaceScopes(ctx, actorID, isAdmin, providerID)
	if err != nil {
		return nil, relay.Account{}, accountWorkspaceScopeDigest{}, err
	}
	digest := buildAccountWorkspaceScopeDigest(actorID, isAdmin, scopes)
	for _, scope := range scopes {
		reader := scope.provider.(relay.AccountRelationshipReader)
		platforms := make(map[string]struct{})
		for _, item := range scope.manageable {
			platforms[strings.ToLower(strings.TrimSpace(item.group.Platform))] = struct{}{}
		}
		for platform := range platforms {
			accounts, err := reader.ListAccountsForPlatform(ctx, platform)
			if err != nil {
				return nil, relay.Account{}, digest, err
			}
			for _, account := range accounts {
				if account.ID == accountID {
					return scope, account, digest, nil
				}
			}
		}
	}
	return nil, relay.Account{}, digest, ErrAccountBindingScope
}

func accountWorkspaceGroupsForAccount(scope *accountWorkspaceProviderFacts, account relay.Account) []AccountWorkspaceGroup {
	groups := make([]AccountWorkspaceGroup, 0)
	for _, item := range scope.manageable {
		if sameAccountPlatform(item.group.Platform, account.Platform) {
			groups = append(groups, item.group)
		}
	}
	sort.Slice(groups, func(i, j int) bool { return groups[i].GroupID < groups[j].GroupID })
	return groups
}

func accountRelationshipIDs(relationships []relay.AccountGroupRelationship) map[int64]bool {
	ids := make(map[int64]bool, len(relationships))
	for _, relationship := range relationships {
		ids[relationship.GroupID] = true
	}
	return ids
}

func workspaceSameAccountRelationships(left, right []relay.AccountGroupRelationship) bool {
	if len(left) != len(right) {
		return false
	}
	for index := range left {
		if left[index] != right[index] {
			return false
		}
	}
	return true
}

func (s *Service) PreviewAccountBinding(ctx context.Context, actorID int, isAdmin bool, req AccountBindingPreviewRequest) (*AccountBindingPreview, error) {
	if req.ProviderID <= 0 || req.AccountID <= 0 {
		return nil, ErrAccountBindingSelection
	}
	scope, account, digest, err := s.readWorkspaceAccount(ctx, actorID, isAdmin, req.ProviderID, req.AccountID)
	if err != nil {
		return nil, err
	}
	selected := uniquePositiveIDs(req.GroupIDs)
	if len(selected) != len(req.GroupIDs) {
		return nil, ErrAccountBindingSelection
	}
	manageable := accountWorkspaceGroupsForAccount(scope, account)
	allowed := make(map[int64]AccountWorkspaceGroup, len(manageable))
	for _, group := range manageable {
		allowed[group.GroupID] = group
	}
	for _, groupID := range selected {
		group, ok := allowed[groupID]
		if !ok || !sameAccountPlatform(group.Platform, account.Platform) {
			return nil, ErrAccountBindingScope
		}
	}
	current := workspaceAccountProjection(account, scope)
	currentIDs := accountRelationshipIDs(account.GroupRelationships)
	selectedIDs := make(map[int64]bool, len(selected))
	for _, groupID := range selected {
		selectedIDs[groupID] = true
	}
	added := make([]AccountWorkspaceGroup, 0)
	removed := make([]AccountWorkspaceGroup, 0)
	preserved := make([]AccountWorkspaceBinding, 0)
	for _, binding := range current.CurrentGroups {
		if !binding.Manageable {
			preserved = append(preserved, binding)
			continue
		}
		if selectedIDs[binding.GroupID] {
			preserved = append(preserved, binding)
		} else {
			removed = append(removed, binding.AccountWorkspaceGroup)
		}
	}
	for _, groupID := range selected {
		if !currentIDs[groupID] {
			added = append(added, allowed[groupID])
		}
	}
	scopeRevision := jsonFingerprint(digest)
	fingerprint := accountWorkspaceFingerprint(digest, scope.providerID, account, selected)
	risk := ""
	if !strings.EqualFold(strings.TrimSpace(account.Status), "active") {
		risk = "account_status_not_active"
	} else if !account.Schedulable {
		risk = "account_not_schedulable"
	}
	return &AccountBindingPreview{
		Account: workspaceAccountProjection(account, scope), CurrentGroups: current.CurrentGroups,
		AddedGroups: added, RemovedGroups: removed, PreservedGroups: preserved,
		RiskStatus: risk, Fingerprint: fingerprint, Revision: scopeRevision,
	}, nil
}

func accountWorkspaceFingerprint(digest accountWorkspaceScopeDigest, providerID int, account relay.Account, selected []int64) string {
	return jsonFingerprint(struct {
		Scope    accountWorkspaceScopeDigest
		Provider int
		Account  relay.Account
		Selected []int64
	}{digest, providerID, account, selected})
}

func (s *Service) ApplyAccountBinding(ctx context.Context, actorID int, isAdmin bool, req AccountBindingApplyRequest) (*AccountBindingApplyResult, error) {
	preview, err := s.PreviewAccountBinding(ctx, actorID, isAdmin, AccountBindingPreviewRequest{
		ProviderID: req.ProviderID, AccountID: req.AccountID, GroupIDs: req.GroupIDs,
	})
	if err != nil {
		return nil, err
	}
	if strings.TrimSpace(req.ExpectedFingerprint) == "" || strings.TrimSpace(req.ExpectedRevision) == "" ||
		preview.Fingerprint != req.ExpectedFingerprint || preview.Revision != req.ExpectedRevision {
		return nil, ErrAccountBindingReview
	}
	if preview.Account.ProviderID != req.ProviderID {
		return nil, ErrAccountBindingScope
	}
	if len(preview.AddedGroups) == 0 && len(preview.RemovedGroups) == 0 {
		return &AccountBindingApplyResult{Account: preview.Account, Confirmed: true, Fingerprint: preview.Fingerprint, Revision: preview.Revision}, nil
	}
	scope, account, digest, err := s.readWorkspaceAccount(ctx, actorID, isAdmin, req.ProviderID, req.AccountID)
	if err != nil {
		return nil, ErrAccountBindingUnavailable
	}
	selected := uniquePositiveIDs(req.GroupIDs)
	if len(selected) != len(req.GroupIDs) || jsonFingerprint(digest) != req.ExpectedRevision ||
		accountWorkspaceFingerprint(digest, scope.providerID, account, selected) != req.ExpectedFingerprint {
		return nil, ErrAccountBindingReview
	}
	currentIDs := accountRelationshipIDs(account.GroupRelationships)
	selectedSet := make(map[int64]bool, len(req.GroupIDs))
	for _, groupID := range req.GroupIDs {
		selectedSet[groupID] = true
	}
	desired := make([]relay.AccountGroupRelationship, 0, len(account.GroupRelationships)+len(req.GroupIDs))
	for _, relationship := range account.GroupRelationships {
		if _, manageable := scope.manageable[relationship.GroupID]; manageable && !selectedSet[relationship.GroupID] {
			continue
		}
		desired = append(desired, relationship)
	}
	for _, groupID := range req.GroupIDs {
		if currentIDs[groupID] {
			continue
		}
		desired = append(desired, relay.AccountGroupRelationship{GroupID: groupID, Priority: len(desired) + 1})
	}
	replacer, ok := scope.provider.(relay.AccountGroupRelationshipsReplacer)
	if !ok {
		return nil, fmt.Errorf("Relay provider does not support reviewed Account relationship replacement")
	}
	if err := replacer.ReplaceAccountGroupRelationships(ctx, account.ID, account.GroupRelationships, desired); err != nil {
		if errors.Is(err, relay.ErrAccountRelationshipsChanged) {
			return nil, ErrAccountBindingReview
		}
		return nil, ErrAccountBindingUnavailable
	}
	verifiedScope, verified, verifiedDigest, err := s.readWorkspaceAccount(ctx, actorID, isAdmin, req.ProviderID, req.AccountID)
	if err != nil || !workspaceSameAccountRelationships(verified.GroupRelationships, desired) {
		return nil, ErrAccountBindingUnavailable
	}
	if verified.Name != preview.Account.Name || verified.DisplayEmail != preview.Account.DisplayEmail ||
		verified.Platform != preview.Account.Platform || verified.Type != preview.Account.Type ||
		verified.Status != preview.Account.Status || verified.Schedulable != preview.Account.Schedulable ||
		jsonFingerprint(verifiedDigest) != req.ExpectedRevision {
		return nil, ErrAccountBindingUnavailable
	}
	verifiedProjection := workspaceAccountProjection(verified, verifiedScope)
	verifiedRevision := jsonFingerprint(verifiedDigest)
	verifiedFingerprint := accountWorkspaceFingerprint(verifiedDigest, verifiedScope.providerID, verified, selected)
	return &AccountBindingApplyResult{Account: verifiedProjection, Confirmed: true, Fingerprint: verifiedFingerprint, Revision: verifiedRevision}, nil
}
