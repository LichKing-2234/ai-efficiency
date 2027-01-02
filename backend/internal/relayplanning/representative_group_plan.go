package relayplanning

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strconv"
	"strings"
	"unicode"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationattempt"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/ent/relationshipoperationstep"
	"github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/relay"
)

var (
	ErrRepresentativeRenameInvalid     = errors.New("invalid Relay group name or confirmation")
	ErrRepresentativeRenameUnavailable = errors.New("Relay group rename is unavailable for this plan")
	ErrRepresentativeRenameChanged     = errors.New("the Relay group or its planning record changed; review the new state")
)

type RepresentativePlannedMember struct {
	UserID   int    `json:"user_id"`
	Username string `json:"username"`
}

type RepresentativeGroupPlan struct {
	RepresentativeAccountPool
	PlannedMembers     []RepresentativePlannedMember `json:"planned_members"`
	RenameAvailable    bool                          `json:"rename_available"`
	FirstJoinAvailable bool                          `json:"first_join_available"`
}

type RepresentativeGroupRenamePreview struct {
	GroupID     int64  `json:"group_id,string"`
	CurrentName string `json:"current_name"`
	NewName     string `json:"new_name"`
	Fingerprint string `json:"fingerprint"`
}

type RepresentativeGroupRenameResult struct {
	OperationID int    `json:"operation_id"`
	Name        string `json:"name"`
}

type representativeRenameTarget struct {
	RepresentativeGroupRenamePreview
	ProviderVersion int64 `json:"provider_version"`
}

func (s *Service) checkRepresentativeRenameRecoveryProvider(ctx context.Context, operation *ent.RelationshipOperation) error {
	raw, exists := operation.TargetSnapshot["representative_rename"]
	if !exists {
		return nil
	}
	fields, ok := raw.(map[string]any)
	if !ok {
		return ErrRepresentativeRenameChanged
	}
	var target representativeRenameTarget
	if err := decodeJSONMap(fields, &target); err != nil || target.ProviderVersion <= 0 {
		return ErrRepresentativeRenameChanged
	}
	provider, err := s.client.RelayProvider.Get(ctx, operation.ProviderID)
	if ent.IsNotFound(err) || err == nil && (!provider.Enabled || provider.ServiceType != "sub2api" ||
		provider.ConfigurationVersion != target.ProviderVersion) {
		return &StaleRecoveryError{Reason: "provider_configuration"}
	}
	return err
}

func sameRepresentativeGroupPlan(ctx context.Context, client *ent.Client, req RepresentativeAccountPoolRequest, facts *representativePoolFacts) (*ent.RelayGroupMapping, error) {
	scope, err := resolveRepresentativeGroups(ctx, client, req.ActorID, req.ProviderID)
	if err != nil {
		return nil, err
	}
	current := scope.mappings[representativeGroupKey{req.ProviderID, req.GroupID}]
	if current == nil || current.ID != facts.row.ID {
		return nil, ErrRepresentativeAccountScope
	}
	if current.BaselineRevision != facts.row.BaselineRevision || !current.UpdatedAt.Equal(facts.row.UpdatedAt) ||
		scope.providerVersions[req.ProviderID] != facts.mappings.providerVersions[req.ProviderID] {
		return nil, ErrRepresentativeRenameChanged
	}
	return current, nil
}

func representativeRenameSupported(facts *representativePoolFacts) bool {
	_, canRename := facts.provider.(relay.GroupRenamer)
	_, canRead := facts.provider.(relay.GroupReader)
	return canRename && canRead && strings.EqualFold(facts.target.Status, "active")
}

func (s *Service) RepresentativeGroupPlan(ctx context.Context, req RepresentativeAccountPoolRequest) (*RepresentativeGroupPlan, error) {
	facts, err := s.readRepresentativePool(ctx, req)
	if err != nil {
		return nil, err
	}
	pool, err := s.representativeAccountPool(ctx, req, facts)
	if err != nil {
		return nil, err
	}
	pool.CreateAPIKeyAccount = false
	ids := make([]int, 0)
	for key, groupID := range facts.row.MemberAssignments {
		if id, err := strconv.Atoi(key); err == nil && id > 0 && groupID == req.GroupID {
			ids = append(ids, id)
		}
	}
	slices.Sort(ids)
	ids = slices.Compact(ids)
	names := make(map[int]string, len(ids))
	if len(ids) > 0 {
		users, err := s.client.User.Query().Where(user.IDIn(ids...)).Select(user.FieldUsername).All(ctx)
		if err != nil {
			return nil, err
		}
		for _, row := range users {
			names[row.ID] = row.Username
		}
	}
	members := make([]RepresentativePlannedMember, 0, len(ids))
	for _, id := range ids {
		members = append(members, RepresentativePlannedMember{UserID: id, Username: names[id]})
	}
	editable, err := representativeDraftEditable(ctx, s.client, facts.row)
	if err != nil {
		return nil, err
	}
	if _, err := sameRepresentativeGroupPlan(ctx, s.client, req, facts); err != nil {
		return nil, err
	}
	return &RepresentativeGroupPlan{
		RepresentativeAccountPool: *pool,
		PlannedMembers:            members,
		RenameAvailable:           editable && representativeRenameSupported(facts),
		FirstJoinAvailable:        s.representativeFirstJoinEnabled,
	}, nil
}

func (s *Service) PreviewRepresentativeGroupRename(ctx context.Context, req RepresentativeAccountPoolRequest, name string) (*RepresentativeGroupRenamePreview, error) {
	preview, _, err := s.representativeRenameReview(ctx, req, name)
	return preview, err
}

func (s *Service) representativeRenameReview(ctx context.Context, req RepresentativeAccountPoolRequest, name string) (*RepresentativeGroupRenamePreview, *representativePoolFacts, error) {
	facts, err := s.readRepresentativeRelayFacts(ctx, req, false)
	if err != nil {
		return nil, nil, err
	}
	editable, err := representativeDraftEditable(ctx, s.client, facts.row)
	if err != nil {
		return nil, nil, err
	}
	if !editable || !representativeRenameSupported(facts) {
		return nil, nil, ErrRepresentativeRenameUnavailable
	}
	assignments := []Assignment{{TargetGroupID: req.GroupID, TargetGroupName: name}}
	if validateTargetGroupNames(assignments, facts.groupList) != nil || assignments[0].TargetGroupName == facts.target.Name {
		return nil, nil, ErrRepresentativeRenameInvalid
	}
	name = assignments[0].TargetGroupName
	preview := &RepresentativeGroupRenamePreview{GroupID: req.GroupID, CurrentName: facts.target.Name, NewName: name}
	preview.Fingerprint = jsonFingerprint([]any{
		req, facts.row.ID, facts.row.UpdatedAt.UTC(), facts.row.BaselineRevision,
		facts.mappings.providerVersions[req.ProviderID], facts.row.Platform, facts.target.Name, name,
	})
	return preview, facts, nil
}

func (s *Service) ConfirmRepresentativeGroupRename(ctx context.Context, req RepresentativeAccountPoolRequest, name, fingerprint, operationKey string) (*RepresentativeGroupRenameResult, error) {
	ctx, cancel := OperationContext(ctx)
	defer cancel()
	if len(operationKey) < 12 || len(operationKey) > 80 || strings.TrimSpace(operationKey) != operationKey ||
		strings.IndexFunc(operationKey, unicode.IsControl) >= 0 {
		return nil, ErrRepresentativeRenameInvalid
	}
	review, facts, err := s.representativeRenameReview(ctx, req, name)
	if err != nil {
		return nil, err
	}
	if review.Fingerprint != fingerprint {
		return nil, ErrRepresentativeRenameChanged
	}
	tx, err := s.client.Tx(ctx)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback()
	row, err := sameRepresentativeGroupPlan(ctx, tx.Client(), req, facts)
	if err != nil {
		return nil, err
	}
	key := fmt.Sprintf("representative-rename:%d:%s", req.ActorID, operationKey)
	used, err := tx.RelationshipOperation.Query().Where(relationshipoperation.OperationKeyEQ(key)).Exist(ctx)
	if err != nil {
		return nil, err
	}
	if used {
		return nil, ErrRepresentativeRenameChanged
	}
	plan := &Plan{MappingID: row.ID, ProviderID: row.ProviderID, Platform: row.Platform,
		DepartmentID: row.DepartmentExternalID, DepartmentName: row.DepartmentName,
		RelationshipFingerprint: fingerprint, RepresentativeRename: &representativeRenameTarget{
			RepresentativeGroupRenamePreview: *review,
			ProviderVersion:                  facts.mappings.providerVersions[req.ProviderID],
		}}
	step := durableStepPlan{
		Key: "representative:rename", Action: "rename", RelationshipType: "group",
		Direction: relationshipoperationstep.DirectionTarget, TargetGroupID: req.GroupID,
		ExpectedResult: map[string]any{"baseline_name": review.CurrentName, "target_name": review.NewName,
			"representative_rename": true, "platform": row.Platform},
		ResumeSupported: true, RestoreSupported: true,
	}
	execution, err := persistDurableExecution(ctx, tx.Client(), []Mapping{mappingFromEnt(row)}, plan,
		ExecuteRequest{OperationKey: key, InitiatedByUserID: req.ActorID}, []durableStepPlan{step})
	if err != nil {
		return nil, err
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}

	execution.client = s.client
	defer execution.interrupt(ctx)
	reader := facts.provider.(relay.GroupReader)
	group, err := reader.GetGroup(ctx, req.GroupID)
	if err == nil && (group == nil || group.ID != req.GroupID || group.Name != review.CurrentName ||
		!sameAccountPlatform(group.Platform, row.Platform) || !strings.EqualFold(group.Status, "active")) {
		err = ErrRepresentativeRenameChanged
	}
	if err == nil {
		_, err = sameRepresentativeGroupPlan(ctx, s.client, req, facts)
	}
	if err != nil {
		if closeErr := s.cancelUndispatchedRepresentativeRename(ctx, execution); closeErr != nil {
			return nil, closeErr
		}
		return nil, err
	}
	if err := execution.dispatch(ctx); err != nil {
		return nil, err
	}
	defer s.invalidateProviderFacts(ctx, plan.ProviderID, plan.Platform)
	renamer := facts.provider.(relay.GroupRenamer)
	if _, err := renamer.RenameGroup(ctx, req.GroupID, review.NewName); err != nil {
		return nil, relay.ErrUpstreamOutcomeUnknown
	}
	current, err := reader.GetGroup(ctx, req.GroupID)
	if err != nil || current == nil || current.ID != req.GroupID || current.Name != review.NewName ||
		!sameAccountPlatform(current.Platform, row.Platform) {
		return nil, relay.ErrUpstreamOutcomeUnknown
	}
	closeCtx := context.WithoutCancel(ctx)
	if err := execution.verifyStep(closeCtx, step.Key, map[string]any{"group_id": current.ID, "name": current.Name}); err != nil {
		return nil, relay.ErrUpstreamOutcomeUnknown
	}
	done, err := s.client.Tx(closeCtx)
	if err != nil {
		return nil, relay.ErrUpstreamOutcomeUnknown
	}
	defer done.Rollback()
	result := &RepresentativeGroupRenameResult{OperationID: execution.operationID, Name: current.Name}
	if err := execution.finishApplied(closeCtx, done.Client(), jsonObject(result), s.currentTime()); err != nil {
		return nil, relay.ErrUpstreamOutcomeUnknown
	}
	if err := done.Commit(); err != nil {
		return nil, relay.ErrUpstreamOutcomeUnknown
	}
	execution.finished = true
	return result, nil
}

// A pre-write rejection leaves no Relay effect to restore. Release the Mapping
// and keep the attempted confirmation in the audit record.
func (s *Service) cancelUndispatchedRepresentativeRename(ctx context.Context, execution *durableExecution) error {
	closeCtx := context.WithoutCancel(ctx)
	tx, err := s.client.Tx(closeCtx)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	now := s.currentTime()
	result := map[string]any{"status": "not_dispatched"}
	if _, err := tx.RelationshipOperationMapping.Update().Where(relationshipoperationmapping.OperationIDEQ(execution.operationID)).
		SetActive(false).SetReleasedAt(now).Save(closeCtx); err != nil {
		return err
	}
	if _, err := tx.RelationshipOperation.UpdateOneID(execution.operationID).
		SetLifecycle(relationshipoperation.LifecycleRestored).SetTerminalResult(result).SetCompletedAt(now).Save(closeCtx); err != nil {
		return err
	}
	if _, err := tx.RelationshipOperationAttempt.UpdateOneID(execution.attemptID).
		SetStatus(relationshipoperationattempt.StatusFailed).SetResult(result).SetCompletedAt(now).Save(closeCtx); err != nil {
		return err
	}
	if err := tx.Commit(); err != nil {
		return err
	}
	execution.finished = true
	return nil
}
