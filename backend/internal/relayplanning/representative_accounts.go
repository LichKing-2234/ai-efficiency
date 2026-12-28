package relayplanning

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/ent/relaygroupmapping"
	"github.com/ai-efficiency/backend/ent/relayprovider"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/representativescope"
)

var (
	ErrRepresentativeAccountScope     = errors.New("Relay group is outside your representative scope")
	ErrRepresentativeAccountDraft     = errors.New("Relay account draft changed or is unavailable; refresh and try again")
	ErrRepresentativeAccountSelection = errors.New("invalid Relay account selection")
)

type RepresentativeAccountGroup struct {
	ProviderID     int    `json:"provider_id"`
	ProviderName   string `json:"provider_name"`
	GroupID        int64  `json:"group_id,string"`
	Platform       string `json:"platform"`
	DepartmentName string `json:"department_name"`
}

type RepresentativeAccount struct {
	ID            int64  `json:"id"`
	Name          string `json:"name"`
	Type          string `json:"type"`
	Status        string `json:"status"`
	Attached      bool   `json:"attached"`
	Desired       bool   `json:"desired"`
	GroupPriority *int   `json:"group_priority,omitempty"`
}

type RepresentativeAccountPool struct {
	GroupName            string                  `json:"group_name"`
	Revision             time.Time               `json:"revision"`
	Editable             bool                    `json:"editable"`
	Accounts             []RepresentativeAccount `json:"accounts"`
	CreateAPIKeyAccount  bool                    `json:"create_api_key_account"`
	PreviewAccountPool   bool                    `json:"preview_account_pool"`
	PendingPoolOperation string                  `json:"pending_pool_operation,omitempty"`
}

type RepresentativeAccountDetail struct {
	AccountID             int64                      `json:"account_id"`
	Name                  string                     `json:"name"`
	Schedulable           bool                       `json:"schedulable"`
	Configuration         relay.AccountConfiguration `json:"configuration"`
	ResetCreditsAvailable *int                       `json:"reset_credits_available"`
}

type RepresentativeAccountPoolRequest struct {
	ActorID              int
	ProviderID           int
	GroupID              int64
	AccessTokenIssuedAt  time.Time `json:"-"`
	AccessTokenExpiresAt time.Time `json:"-"`
}

type representativeGroupKey struct {
	providerID int
	groupID    int64
}

type representativeGroups struct {
	options          []RepresentativeAccountGroup
	mappings         map[representativeGroupKey]*ent.RelayGroupMapping
	providerVersions map[int]int64
	providerOrigins  map[int]string
}

func resolveRepresentativeGroups(ctx context.Context, client *ent.Client, actorID, providerID int) (representativeGroups, error) {
	out := representativeGroups{
		options:          make([]RepresentativeAccountGroup, 0),
		mappings:         make(map[representativeGroupKey]*ent.RelayGroupMapping),
		providerVersions: make(map[int]int64),
		providerOrigins:  make(map[int]string),
	}
	providers, err := client.RelayProvider.Query().Where(relayprovider.EnabledEQ(true), relayprovider.ServiceTypeEQ("sub2api")).All(ctx)
	if err != nil {
		return out, err
	}
	providerNames := make(map[int]string, len(providers))
	for _, provider := range providers {
		if providerID == 0 || provider.ID == providerID {
			providerNames[provider.ID] = provider.DisplayName
			out.providerVersions[provider.ID] = provider.ConfigurationVersion
			out.providerOrigins[provider.ID] = provider.BaseURL
		}
	}
	if len(providerNames) == 0 {
		return out, nil
	}
	providerIDs := make([]int, 0, len(providerNames))
	for id := range providerNames {
		providerIDs = append(providerIDs, id)
	}
	rows, err := client.RelayGroupMapping.Query().
		Where(relaygroupmapping.ProviderIDIn(providerIDs...)).All(ctx)
	if err != nil {
		return out, err
	}
	departmentIDs := make([]string, 0, len(rows))
	for _, row := range rows {
		if row.Status == "active" {
			departmentIDs = append(departmentIDs, row.DepartmentExternalID)
		}
	}
	direct, err := representativescope.New(client).ResolveDirectDepartments(ctx, actorID, departmentIDs)
	if err != nil {
		return out, err
	}
	claims := make(map[representativeGroupKey]int)
	for _, row := range rows {
		for _, id := range row.GroupIds {
			claims[representativeGroupKey{row.ProviderID, id}]++
		}
	}
	for _, row := range rows {
		if row.Status != "active" || !slices.Contains(direct, row.DepartmentExternalID) {
			continue
		}
		for _, id := range row.GroupIds {
			key := representativeGroupKey{row.ProviderID, id}
			if id <= 0 || claims[key] != 1 {
				continue
			}
			out.mappings[key] = row
			out.options = append(out.options, RepresentativeAccountGroup{
				ProviderID: row.ProviderID, ProviderName: providerNames[row.ProviderID],
				GroupID: id, Platform: row.Platform, DepartmentName: row.DepartmentName,
			})
		}
	}
	slices.SortFunc(out.options, func(a, b RepresentativeAccountGroup) int {
		if a.ProviderID != b.ProviderID {
			return a.ProviderID - b.ProviderID
		}
		if a.GroupID < b.GroupID {
			return -1
		}
		if a.GroupID > b.GroupID {
			return 1
		}
		return 0
	})
	return out, nil
}

func (s *Service) RepresentativeAccountGroups(ctx context.Context, actorID int) ([]RepresentativeAccountGroup, error) {
	scope, err := resolveRepresentativeGroups(ctx, s.client, actorID, 0)
	return scope.options, err
}

type representativePoolFacts struct {
	provider  relay.Provider
	name      string
	target    relay.Group
	groupList []relay.Group
	row       *ent.RelayGroupMapping
	groups    map[int64]string
	mappings  representativeGroups
	visible   map[int64]relay.Account
}

func (s *Service) readRepresentativePool(ctx context.Context, req RepresentativeAccountPoolRequest) (*representativePoolFacts, error) {
	return s.readRepresentativeRelayFacts(ctx, req, true)
}

func (s *Service) readRepresentativeRelayFacts(ctx context.Context, req RepresentativeAccountPoolRequest, includeAccounts bool) (*representativePoolFacts, error) {
	scope, err := resolveRepresentativeGroups(ctx, s.client, req.ActorID, req.ProviderID)
	if err != nil {
		return nil, err
	}
	row := scope.mappings[representativeGroupKey{req.ProviderID, req.GroupID}]
	if row == nil {
		return nil, ErrRepresentativeAccountScope
	}
	provider, err := s.resolver.Resolve(ctx, row.ProviderID)
	if err != nil {
		return nil, err
	}
	groupReader, groupsOK := provider.(relay.PlatformGroupLister)
	accountReader, accountsOK := provider.(relay.AccountRelationshipReader)
	if !groupsOK || !accountsOK {
		return nil, fmt.Errorf("provider cannot read Relay group accounts")
	}
	groups, err := groupReader.ListPlatformGroups(ctx)
	if err != nil {
		return nil, err
	}
	platforms := make(map[int64]string, len(groups))
	var target relay.Group
	for _, group := range groups {
		platforms[group.ID] = group.Platform
		if group.ID == req.GroupID {
			target = group
		}
	}
	if !sameAccountPlatform(platforms[req.GroupID], row.Platform) {
		return nil, ErrRepresentativeAccountScope
	}
	var accounts []relay.Account
	if includeAccounts {
		accounts, err = accountReader.ListAccountsForPlatform(ctx, row.Platform)
		if err != nil {
			return nil, err
		}
	}

	// Recheck the actor and mapping after the upstream read, before projecting
	// accounts or using those observations to save a draft.
	current, err := resolveRepresentativeGroups(ctx, s.client, req.ActorID, req.ProviderID)
	if err != nil {
		return nil, err
	}
	key := representativeGroupKey{req.ProviderID, req.GroupID}
	if next := current.mappings[key]; next == nil || next.ID != row.ID {
		return nil, ErrRepresentativeAccountScope
	} else if !next.UpdatedAt.Equal(row.UpdatedAt) || current.providerVersions[req.ProviderID] != scope.providerVersions[req.ProviderID] {
		return nil, ErrRepresentativeAccountDraft
	}
	facts := &representativePoolFacts{
		provider: provider, name: target.Name, target: target, groupList: groups, row: row, groups: platforms, mappings: current,
		visible: make(map[int64]relay.Account),
	}
	for _, account := range accounts {
		if account.ID <= 0 || !sameAccountPlatform(account.Platform, row.Platform) {
			continue
		}
		for _, rel := range account.GroupRelationships {
			groupKey := representativeGroupKey{req.ProviderID, rel.GroupID}
			initial, latest := scope.mappings[groupKey], current.mappings[groupKey]
			if initial != nil && latest != nil && initial.ID == latest.ID &&
				sameAccountPlatform(latest.Platform, row.Platform) && sameAccountPlatform(platforms[rel.GroupID], row.Platform) {
				facts.visible[account.ID] = account
				break
			}
		}
	}
	return facts, nil
}

func sameAccountPlatform(a, b string) bool {
	return strings.TrimSpace(a) != "" && strings.EqualFold(strings.TrimSpace(a), strings.TrimSpace(b))
}

func belongsToAccountGroup(account relay.Account, groupID int64) bool {
	return slices.ContainsFunc(account.GroupRelationships, func(rel relay.AccountGroupRelationship) bool {
		return rel.GroupID == groupID
	})
}

func (s *Service) RepresentativeAccountPool(ctx context.Context, req RepresentativeAccountPoolRequest) (*RepresentativeAccountPool, error) {
	facts, err := s.readRepresentativePool(ctx, req)
	if err != nil {
		return nil, err
	}
	return s.representativeAccountPool(ctx, req, facts)
}

func (s *Service) representativeAccountPool(ctx context.Context, req RepresentativeAccountPoolRequest, facts *representativePoolFacts) (*RepresentativeAccountPool, error) {
	editable, err := representativeDraftEditable(ctx, s.client, facts.row)
	if err != nil {
		return nil, err
	}
	poolEditable := editable && strings.EqualFold(facts.target.Status, "active")
	for _, groupID := range facts.row.GroupIds {
		mapping := facts.mappings.mappings[representativeGroupKey{req.ProviderID, groupID}]
		if mapping == nil || mapping.ID != facts.row.ID || !sameAccountPlatform(facts.groups[groupID], facts.row.Platform) {
			editable = false
		}
	}
	desired := make(map[int64]bool)
	for _, item := range facts.row.DesiredAccounts[strconv.FormatInt(req.GroupID, 10)] {
		id := item["account_id"]
		desired[id] = true
		if _, visible := facts.visible[id]; !visible {
			editable = false
		}
	}
	pool := &RepresentativeAccountPool{
		GroupName: facts.name, Revision: facts.row.UpdatedAt,
		Editable: editable, Accounts: make([]RepresentativeAccount, 0, len(facts.visible)),
	}
	writer := s.representativeAccountWriter(req, facts)
	pool.CreateAPIKeyAccount = writer != nil && writer.CanCreate()
	pool.PreviewAccountPool = poolEditable && s.representativePoolWriter(req, facts, []int64{req.GroupID}).AccountPoolPreviewAvailable(ctx)
	if !poolEditable {
		pool.PendingPoolOperation = s.pendingRepresentativePool(ctx, req, facts.row.ID)
	}
	for _, account := range facts.visible {
		attached := belongsToAccountGroup(account, req.GroupID)
		pool.Accounts = append(pool.Accounts, RepresentativeAccount{
			ID: account.ID, Name: account.Name, Type: account.Type, Status: account.Status,
			Attached: attached, Desired: desired[account.ID] || !facts.row.AccountManagementInitialized && attached,
			GroupPriority: representativePoolPriority(account, req.GroupID),
		})
	}
	sort.Slice(pool.Accounts, func(i, j int) bool {
		left, right := strings.ToLower(pool.Accounts[i].Name), strings.ToLower(pool.Accounts[j].Name)
		if left == right {
			return pool.Accounts[i].ID < pool.Accounts[j].ID
		}
		return left < right
	})
	return pool, nil
}

func (s *Service) RepresentativeAccountDetail(ctx context.Context, req RepresentativeAccountPoolRequest, accountID int64) (*RepresentativeAccountDetail, error) {
	facts, err := s.readRepresentativePool(ctx, req)
	if err != nil {
		return nil, err
	}
	if !belongsToAccountGroup(facts.visible[accountID], req.GroupID) {
		return nil, ErrRepresentativeAccountScope
	}
	reader, ok := facts.provider.(relay.AccountConfigurationReader)
	if !ok {
		return nil, fmt.Errorf("provider cannot read Relay account configuration")
	}
	records, err := reader.ReadAccountConfigurations(ctx, facts.row.Platform)
	if err != nil {
		return nil, err
	}
	current, err := s.readRepresentativePool(ctx, req)
	if err != nil {
		return nil, err
	}
	account := current.visible[accountID]
	if !belongsToAccountGroup(account, req.GroupID) || current.row.ID != facts.row.ID ||
		!sameAccountPlatform(current.row.Platform, facts.row.Platform) ||
		current.mappings.providerVersions[req.ProviderID] != facts.mappings.providerVersions[req.ProviderID] {
		return nil, ErrRepresentativeAccountScope
	}
	record, present := records[accountID]
	if !present {
		return nil, ErrRepresentativeAccountScope
	}
	return &RepresentativeAccountDetail{
		AccountID: account.ID, Name: account.Name, Schedulable: account.Schedulable,
		Configuration: record.Configuration, ResetCreditsAvailable: record.ResetCreditsAvailable,
	}, nil
}

func representativeDraftEditable(ctx context.Context, client *ent.Client, row *ent.RelayGroupMapping) (bool, error) {
	if err := blockUnrelatedLegacyMutation(row); err != nil {
		return false, nil
	}
	active, err := client.RelationshipOperationMapping.Query().Where(
		relationshipoperationmapping.MappingIDEQ(row.ID),
		relationshipoperationmapping.ActiveEQ(true),
	).Exist(ctx)
	return !active, err
}

// SaveRepresentativeAccountDraft changes only AE's desired pool for one
// managed Group. Relay Planning's existing administrator Confirm remains the
// path that applies a reviewed draft to Relay.
func (s *Service) SaveRepresentativeAccountDraft(ctx context.Context, req RepresentativeAccountPoolRequest, revision time.Time, ids []int64) error {
	if ids == nil || revision.IsZero() || len(ids) > MaxAccountConfigurationCopyTargets {
		return ErrRepresentativeAccountSelection
	}
	selected := uniquePositiveIDs(ids)
	if len(selected) != len(ids) {
		return ErrRepresentativeAccountSelection
	}
	facts, err := s.readRepresentativePool(ctx, req)
	if err != nil {
		return err
	}
	if !facts.row.UpdatedAt.Equal(revision) {
		return ErrRepresentativeAccountDraft
	}
	for _, id := range selected {
		if _, visible := facts.visible[id]; !visible {
			return ErrRepresentativeAccountScope
		}
	}

	tx, err := s.client.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelSerializable})
	if err != nil {
		return err
	}
	defer tx.Rollback()
	client := tx.Client()
	current, err := resolveRepresentativeGroups(ctx, client, req.ActorID, req.ProviderID)
	if err != nil {
		return err
	}
	row := current.mappings[representativeGroupKey{req.ProviderID, req.GroupID}]
	if row == nil || row.ID != facts.row.ID {
		return ErrRepresentativeAccountScope
	}
	if !row.UpdatedAt.Equal(revision) || current.providerVersions[req.ProviderID] != facts.mappings.providerVersions[req.ProviderID] {
		return ErrRepresentativeAccountDraft
	}
	editable, err := representativeDraftEditable(ctx, client, row)
	if err != nil {
		return err
	}
	if !editable {
		return ErrRepresentativeAccountDraft
	}
	for _, id := range selected {
		account := facts.visible[id]
		if !slices.ContainsFunc(account.GroupRelationships, func(rel relay.AccountGroupRelationship) bool {
			granted := current.mappings[representativeGroupKey{req.ProviderID, rel.GroupID}]
			return granted != nil && sameAccountPlatform(granted.Platform, row.Platform) &&
				sameAccountPlatform(facts.groups[rel.GroupID], row.Platform)
		}) {
			return ErrRepresentativeAccountScope
		}
	}

	key := strconv.FormatInt(req.GroupID, 10)
	desired := row.DesiredAccounts
	if desired == nil {
		desired = make(map[string][]map[string]int64)
	}
	for _, existing := range desired[key] {
		if _, visible := facts.visible[existing["account_id"]]; !visible {
			return ErrRepresentativeAccountDraft
		}
	}
	for _, groupID := range row.GroupIds {
		mapping := current.mappings[representativeGroupKey{req.ProviderID, groupID}]
		if mapping == nil || mapping.ID != row.ID || !sameAccountPlatform(facts.groups[groupID], row.Platform) {
			return ErrRepresentativeAccountScope
		}
	}
	if !row.AccountManagementInitialized {
		// Initialize the same current account pools an administrator adopts. Only
		// the selected group receives a new desired pool.
		for _, groupID := range row.GroupIds {
			adopted := make([]int64, 0)
			for _, account := range facts.visible {
				if belongsToAccountGroup(account, groupID) {
					adopted = append(adopted, account.ID)
				}
			}
			slices.Sort(adopted)
			desired[strconv.FormatInt(groupID, 10)] = storedRepresentativeAccountIDs(adopted)
		}
	}
	desired[key] = storedRepresentativeAccountIDs(selected)
	if err := row.Update().SetAccountManagementInitialized(true).SetDesiredAccounts(desired).Exec(ctx); err != nil {
		return err
	}
	return tx.Commit()
}

func storedRepresentativeAccountIDs(ids []int64) []map[string]int64 {
	intents := make([]map[string]int64, 0, len(ids))
	for _, id := range ids {
		intents = append(intents, map[string]int64{"account_id": id, "priority": accountPriority})
	}
	return intents
}
