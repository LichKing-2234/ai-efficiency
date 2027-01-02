package relayplanning

import (
	"context"
	dbsql "database/sql"
	"fmt"
	"slices"
	"strconv"
	"strings"

	"entgo.io/ent/dialect/sql"
	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/ent/relaygroupmapping"
	"github.com/ai-efficiency/backend/ent/relayprovider"
	"github.com/ai-efficiency/backend/internal/relay"
)

// Serialize the short local transactions that can claim a department for a
// Provider. Ordinary planning retains its per-Platform conflict rules.
func lockPlanningProvider(ctx context.Context, client *ent.Client, providerID int) error {
	_, err := client.RelayProvider.Query().Where(relayprovider.IDEQ(providerID),
		func(q *sql.Selector) { q.ForUpdate() }).Select(relayprovider.FieldID).Only(ctx)
	if err != nil {
		return fmt.Errorf("lock Relay planning provider: %w", err)
	}
	return nil
}

func (s *Service) beginMappingWrite(ctx context.Context, providerID int) (*ent.Tx, error) {
	tx, err := s.client.BeginTx(ctx, &dbsql.TxOptions{Isolation: dbsql.LevelReadCommitted})
	if err != nil {
		return nil, err
	}
	if err := lockPlanningProvider(ctx, tx.Client(), providerID); err != nil {
		_ = tx.Rollback()
		return nil, err
	}
	return tx, nil
}

// A missing destination is itself a reviewed fact. Never discover and merge a
// new destination implicitly at promotion. Directory labels are not identity.
type DepartmentChange struct {
	SourceDepartmentID     string           `json:"source_department_id"`
	SourceFingerprint      string           `json:"source_fingerprint"`
	DepartmentID           string           `json:"department_id"`
	DestinationID          int              `json:"destination_id"`
	DestinationRevision    int64            `json:"destination_revision,omitempty"`
	DestinationFingerprint string           `json:"destination_fingerprint,omitempty"`
	DestinationGroupIDs    []int64          `json:"destination_group_ids,omitempty"`
	DestinationAssignments map[string]int64 `json:"destination_assignments,omitempty"`
	Blocker                string           `json:"blocker,omitempty"`
}

func reviewedDepartmentChange(source, destination *ent.RelayGroupMapping, department string) *DepartmentChange {
	change := &DepartmentChange{SourceDepartmentID: source.DepartmentExternalID, SourceFingerprint: jsonFingerprint(mappingFromEnt(source)), DepartmentID: department}
	if destination != nil {
		change.DestinationID = destination.ID
		change.DestinationRevision = destination.BaselineRevision
		change.DestinationFingerprint = jsonFingerprint(mappingFromEnt(destination))
		change.DestinationGroupIDs = destination.GroupIds
		change.DestinationAssignments = destination.MemberAssignments
	}
	return change
}

func (s *Service) departmentChangeBlocker(ctx context.Context, p relay.Provider, facts *planningRequestFacts, source, destination *ent.RelayGroupMapping, plan *Plan, req PreviewRequest) (string, error) {
	var live *mappingRelationshipFacts
	var err error
	if facts.relationships != nil {
		live, err = mappingRelationshipFactsFromSnapshot(ctx, s.client, facts.relationships)
		if err == nil {
			live.organizationRelayUserIDs, err = loadOrganizationAccountRelayUserIDs(ctx, s.client)
		}
	} else {
		live, err = s.loadMappingRelationshipFacts(ctx, source.ProviderID, p, req.bypassFactsCache)
	}
	if err != nil {
		return "", fmt.Errorf("check department subscriptions: %w", err)
	}
	if live == nil {
		return "unverified", nil
	}
	rows := []*ent.RelayGroupMapping{source}
	if destination != nil {
		rows = append(rows, destination)
		for _, a := range req.MemberActions {
			if a.Mode == "move_here" && a.FromMappingID == destination.ID {
				return "shared", nil
			}
		}
		for _, a := range plan.Assignments {
			for _, id := range a.UserIDs {
				if old, ok := destination.MemberAssignments[strconv.Itoa(id)]; ok && old != a.TargetGroupID {
					return "shared", nil
				}
			}
		}
	}
	for _, row := range rows {
		busy, err := s.client.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.MappingIDEQ(row.ID), relationshipoperationmapping.ActiveEQ(true)).Exist(ctx)
		if err != nil {
			return "", fmt.Errorf("check mapping operation: %w", err)
		}
		if busy || blockUnrelatedLegacyMutation(row) != nil {
			return "busy", nil
		}
		for _, id := range row.GroupIds {
			if group, err := findGroupForPlatform(facts.groups, id, row.Platform, "target"); err != nil || (group.Status != "" && !strings.EqualFold(group.Status, "active")) {
				return "group", nil
			}
		}
		m := mappingFromEnt(row)
		m.checkMemberRelationships(live, nil)
		if len(m.UnknownSubscriptionMemberIDs) > 0 {
			return "unverified", nil
		}
		if len(m.AlignmentIssues) > 0 {
			return "drift", nil
		}
		shared, err := s.hasSharedAssignments(ctx, row)
		if err != nil {
			return "", err
		}
		if shared {
			return "shared", nil
		}
	}
	return "", nil
}

// Lock the reviewed rows in ID order for the short transaction which either
// acquires durable ownership or promotes a verified result. Never hold a
// database transaction open for Relay I/O.
func checkDepartmentChange(ctx context.Context, client *ent.Client, plan *Plan, operationID int) error {
	change := plan.DepartmentChange
	if change == nil {
		return nil
	}
	if change.Blocker != "" {
		return &StalePlanError{Differences: []string{change.Blocker}, RefreshedPlan: plan}
	}
	name, err := (&Service{client: client}).departmentName(ctx, plan.DepartmentID)
	if err != nil {
		return &StalePlanError{Differences: []string{"destination department unavailable"}}
	}
	plan.DepartmentName = name
	rows, err := client.RelayGroupMapping.Query().Where(relaygroupmapping.ProviderIDEQ(plan.ProviderID), relaygroupmapping.PlatformEQ(plan.Platform),
		relaygroupmapping.Or(relaygroupmapping.IDEQ(plan.MappingID), relaygroupmapping.DepartmentExternalIDEQ(plan.DepartmentID)),
		func(q *sql.Selector) { q.ForUpdate() }).Order(ent.Asc(relaygroupmapping.FieldID)).All(ctx)
	if err != nil {
		return fmt.Errorf("lock reviewed department mappings: %w", err)
	}
	var source, destination *ent.RelayGroupMapping
	for _, row := range rows {
		if row.ID == plan.MappingID {
			source = row
		} else {
			destination = row
		}
	}
	if source == nil || change.DepartmentID != plan.DepartmentID || change.SourceFingerprint != jsonFingerprint(mappingFromEnt(source)) ||
		(destination == nil && change.DestinationID != 0) ||
		(destination != nil && (destination.ID != change.DestinationID || change.DestinationFingerprint != jsonFingerprint(mappingFromEnt(destination)))) {
		return &StalePlanError{Differences: []string{"department mapping changed"}}
	}
	for _, row := range rows {
		owner, err := client.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.MappingIDEQ(row.ID), relationshipoperationmapping.ActiveEQ(true)).Only(ctx)
		if ent.IsNotFound(err) && operationID == 0 {
			continue
		}
		if err != nil && !ent.IsNotFound(err) {
			return fmt.Errorf("check department ownership: %w", err)
		}
		if owner == nil || owner.OperationID != operationID {
			return &ActiveRelationshipOperationError{MappingID: row.ID}
		}
	}
	return nil
}

// A legacy cross-department operation did not record whether a destination
// existed. Do not replay into an unreviewed mapping. Restore remains available
// for reversible operations and never requires the withdrawn department.
func (s *Service) checkRecoveryDepartment(ctx context.Context, operation *ent.RelationshipOperation, direction RecoveryDirection, steps []*ent.RelationshipOperationStep) (*Plan, error) {
	if direction != RecoveryResume || operation.TargetSnapshot["department_id"] == nil {
		return nil, nil
	}
	var plan Plan
	if err := decodeJSONMap(operation.TargetSnapshot, &plan); err != nil {
		return nil, err
	}
	if plan.DepartmentChange != nil {
		if err := checkDepartmentChange(ctx, s.client, &plan, operation.ID); err != nil {
			return nil, &StaleRecoveryError{Reason: "department_change"}
		}
		return &plan, s.verifyMergeScope(ctx, &plan, true, steps)
	}
	if plan.MappingID > 0 && plan.DepartmentID != "" {
		primary, err := s.client.RelayGroupMapping.Get(ctx, plan.MappingID)
		if err != nil {
			return nil, err
		}
		if primary.DepartmentExternalID != plan.DepartmentID {
			return nil, &StaleRecoveryError{Reason: "unreviewed_department_change"}
		}
	}
	return nil, nil
}

// Retained relationships on both sides are not operation steps. Read them
// independently, before allowing a retry and again after any Relay actions.
// Use only fresh groups and the batch snapshot, never a per-member Key scan.
type MergeRelationshipError struct {
	MappingID int
	GroupID   int64
	MemberID  int
	Reason    string
}

func (e *MergeRelationshipError) Error() string {
	if e.Reason == "residual_subscription" {
		return fmt.Sprintf("The original subscription still exists for member #%d in group #%d. Verify removal before resuming.", e.MemberID, e.GroupID)
	}
	if e.Reason == "subscription_identity" {
		return fmt.Sprintf("Cannot verify the reviewed subscription for member #%d in group #%d. Check the original record manually before retrying.", e.MemberID, e.GroupID)
	}
	return fmt.Sprintf("Cannot verify retained relationships in mapping #%d (%s). Check groups and subscriptions before resuming.", e.MappingID, e.Reason)
}

// Verify the union of both scopes, including old operations whose stored
// targets predate this check. Source and destination are both fingerprinted
// in the reviewed change. Never infer a new scope from current Relay facts.
func (s *Service) verifyMergeScope(ctx context.Context, plan *Plan, beforeReplay bool, steps []*ent.RelationshipOperationStep) error {
	change := plan.DepartmentChange
	if change == nil || change.DestinationID == 0 {
		return nil
	}
	blocked := &MergeRelationshipError{MappingID: change.DestinationID, Reason: "unverified"}
	source, err := s.client.RelayGroupMapping.Get(ctx, plan.MappingID)
	if err != nil || jsonFingerprint(mappingFromEnt(source)) != change.SourceFingerprint {
		blocked.MappingID = plan.MappingID
		return blocked
	}
	destination, err := s.client.RelayGroupMapping.Get(ctx, change.DestinationID)
	if err != nil || jsonFingerprint(mappingFromEnt(destination)) != change.DestinationFingerprint {
		return blocked
	}
	provider, err := s.resolver.Resolve(ctx, plan.ProviderID)
	if err != nil {
		return blocked
	}
	groups, err := listPlatformGroups(ctx, provider)
	if err != nil {
		return blocked
	}
	live, err := s.loadMappingRelationshipFacts(ctx, plan.ProviderID, provider, true)
	if err != nil || live == nil {
		return blocked
	}
	expected := mappingFromEnt(destination)
	expected.OperationState = mergeOperationState(destination.OperationState, source.OperationState)
	expected.GroupIDs = mergeGroupIDs(destination.GroupIds, source.GroupIds)
	selected := map[string]bool{}
	for _, a := range plan.Assignments {
		for _, id := range a.UserIDs {
			selected[strconv.Itoa(id)] = true
		}
		if a.TargetGroupID <= 0 {
			continue
		}
		if !slices.Contains(expected.GroupIDs, a.TargetGroupID) {
			expected.GroupIDs = append(expected.GroupIDs, a.TargetGroupID)
		}
		for _, id := range a.UserIDs {
			expected.MemberAssignments[strconv.Itoa(id)] = a.TargetGroupID
		}
	}
	for _, id := range expected.GroupIDs {
		group, readErr := findGroupForPlatform(groups, id, plan.Platform, "target")
		if readErr == nil && (group.Status == "" || strings.EqualFold(group.Status, "active")) {
			continue
		}
		// A reviewed last Account removal can itself deactivate an empty
		// Target. Never extend that exception to an occupied or unrelated one.
		if reviewedEmptyTarget(plan, id, expected.MemberAssignments) {
			reader, ok := provider.(relay.GroupReader)
			if ok {
				actual, err := reader.GetGroup(ctx, id)
				if err == nil && actual != nil && actual.ID == id && strings.EqualFold(actual.Platform, plan.Platform) && strings.EqualFold(actual.Status, "inactive") {
					continue
				}
			}
		}
		blocked.Reason = "group"
		blocked.GroupID = id
		if slices.Contains(source.GroupIds, id) {
			blocked.MappingID = plan.MappingID
		}
		return blocked
	}
	// A user removed from the result is still in the scope of this review.
	// Do not infer a reviewed removal from a missing assignment, especially
	// when reading a snapshot produced by an earlier version.
	removals := map[string]int64{}
	for _, target := range plan.TargetSummaries {
		for _, member := range target.Members {
			if member.Action == "remove" && member.UserID > 0 {
				removals[strconv.Itoa(member.UserID)] = member.FromGroupID
			}
		}
	}
	for key, id := range source.MemberAssignments {
		if !selected[key] && removals[key] != id {
			return &MergeRelationshipError{MappingID: source.ID, MemberID: atoiOrZero(key), GroupID: id, Reason: "unverified"}
		}
	}
	guard := s.mergeGuard(provider, plan)
	if err := guard.verify(ctx, live, 0, 0, !beforeReplay); err != nil {
		return err
	}
	if beforeReplay {
		if err := guard.verifyCompletedEffects(ctx, steps, live); err != nil {
			return err
		}
		excludePendingSubscriptions(plan, &expected, live)
	}
	expected.checkMemberRelationships(live, nil)
	if len(expected.UnknownSubscriptionMemberIDs) > 0 {
		blocked.MemberID = expected.UnknownSubscriptionMemberIDs[0]
		blocked.GroupID = expected.MemberAssignments[strconv.Itoa(blocked.MemberID)]
	} else if len(expected.AlignmentIssues) > 0 {
		issue := expected.AlignmentIssues[0]
		blocked.Reason = "drift"
		blocked.MemberID = issue.UserID
		if len(issue.GroupIDs) > 0 {
			blocked.GroupID = issue.GroupIDs[0]
		}
	} else {
		return nil
	}
	if blocked.MemberID > 0 && destination.MemberAssignments[strconv.Itoa(blocked.MemberID)] == 0 {
		blocked.MappingID = plan.MappingID
	}
	return blocked
}

// During Resume only, a reviewed subscription may still be on either side
// of its step. Mask the exact user/group pair, never that user's other
// groups or other members of the group. Final promotion has no such mask.
func excludePendingSubscriptions(plan *Plan, expected *Mapping, live *mappingRelationshipFacts) {
	for _, target := range plan.TargetSummaries {
		for _, sub := range target.Subscriptions {
			if sub.GroupID <= 0 || sub.RelayUserID <= 0 {
				continue
			}
			key := strconv.Itoa(sub.UserID)
			if sub.Action == "add" && expected.MemberAssignments[key] == sub.GroupID {
				delete(expected.MemberAssignments, key)
			}
			observed := live.activeGroupsByUserID[sub.RelayUserID]
			live.activeGroupsByUserID[sub.RelayUserID] = slices.DeleteFunc(slices.Clone(observed), func(group int64) bool { return group == sub.GroupID })
		}
	}
}

func reviewedEmptyTarget(plan *Plan, id int64, assignments map[string]int64) bool {
	for _, target := range assignments {
		if target == id {
			return false
		}
	}
	for _, change := range plan.TargetSummaries {
		if change.TargetGroupID != id || change.Index < 0 || change.Index >= len(plan.Assignments) {
			continue
		}
		a := plan.Assignments[change.Index]
		if a.TargetGroupID == id && a.DesiredAccounts != nil && len(a.DesiredAccounts) == 0 {
			return slices.ContainsFunc(change.Accounts, func(action AccountChange) bool { return action.Action == "remove" })
		}
	}
	return false
}

// A subscription step may legitimately be before or after the action, but
// that never makes the identity or the rest of its subscriptions optional.
// Compare personal reads only for the users with reviewed subscription
// effects, and compare only the groups covered by this merge and its steps.
type mergeSubscriptionGuard struct {
	steps     []*ent.RelationshipOperationStep
	execution *durableExecution
	service   *Service
	provider  relay.Provider
	plan      *Plan
}

func (s *Service) mergeGuard(p relay.Provider, plan *Plan) *mergeSubscriptionGuard {
	if plan == nil || plan.DepartmentChange == nil || plan.DepartmentChange.DestinationID == 0 {
		return nil
	}
	return &mergeSubscriptionGuard{service: s, provider: p, plan: plan}
}

// Re-read at the actual mutation boundary as well: an earlier successful
// grant or Key move can be separated from source removal by a directory fault.
func (g *mergeSubscriptionGuard) beforeWrite(ctx context.Context, relayID, receivingGroup int64) error {
	if g == nil {
		return nil
	}
	live, err := g.service.loadMappingRelationshipFacts(ctx, g.plan.ProviderID, g.provider, true)
	if err != nil || live == nil {
		return &MergeRelationshipError{MappingID: g.plan.MappingID, Reason: "unverified"}
	}
	if err := g.verify(ctx, live, relayID, receivingGroup, false); err != nil {
		return err
	}
	// The receiving subscription was just read back. Keep the receipt even
	// if the following Key move or removal fails during initial dispatch.
	if g.execution != nil && receivingGroup > 0 {
		for _, target := range g.plan.TargetSummaries {
			for _, sub := range target.Subscriptions {
				if sub.RelayUserID == relayID && sub.Action == "add" && sub.GroupID == receivingGroup {
					key := fmt.Sprintf("target:%d:subscription:%d:add:%d", target.Index, relayID, receivingGroup)
					return g.execution.verifyStep(ctx, key, map[string]any{"relay_user_id": relayID, "group_id": receivingGroup, "active": true})
				}
			}
		}
	}
	return nil
}

func (g *mergeSubscriptionGuard) verify(ctx context.Context, live *mappingRelationshipFacts, onlyUser, receivingGroup int64, final bool) error {
	if g == nil {
		return nil
	}
	reader, ok := g.provider.(relay.UserSubscriptionLister)
	if !ok {
		return &MergeRelationshipError{MappingID: g.plan.MappingID, Reason: "unverified"}
	}
	// The operation may own a group on either side, but an individual
	// transition only covers its own old/new pair. Do not treat every
	// subscription of an in-flight user as a reviewed change.
	scope := make(map[int64]bool)
	for _, id := range g.plan.DepartmentChange.DestinationGroupIDs {
		scope[id] = true
	}
	assigned := make(map[int]int64)
	for _, a := range g.plan.Assignments {
		if a.TargetGroupID > 0 {
			scope[a.TargetGroupID] = true
		}
		for _, uid := range a.UserIDs {
			assigned[uid] = a.TargetGroupID
		}
	}
	type transition struct {
		uid                      int
		add, remove, destination int64
		deletedTarget            int64
		reviewedID               int64
	}
	subjects := make(map[int64]transition)
	for _, target := range g.plan.TargetSummaries {
		// Member intent includes an already-active return group that requires
		// no grant and consequently never appears in the subscription steps.
		for _, member := range target.Members {
			if member.UserID == 0 || onlyUser > 0 && onlyUser != member.RelayUserID {
				continue
			}
			if member.RelayUserID <= 0 {
				return &MergeRelationshipError{MappingID: g.plan.MappingID, MemberID: member.UserID, Reason: "unverified"}
			}
			item := subjects[member.RelayUserID]
			item.uid = member.UserID
			item.destination = member.ToGroupID
			if member.Action == "remove" {
				item.deletedTarget = member.FromGroupID
			}
			subjects[member.RelayUserID] = item
		}
		for _, sub := range target.Subscriptions {
			if onlyUser > 0 && onlyUser != sub.RelayUserID {
				continue
			}
			if sub.RelayUserID <= 0 || sub.UserID <= 0 {
				return &MergeRelationshipError{MappingID: g.plan.MappingID, MemberID: sub.UserID, Reason: "unverified"}
			}
			item := subjects[sub.RelayUserID]
			item.uid = sub.UserID
			switch sub.Action {
			case "add":
				item.add = sub.GroupID
			case "remove":
				item.remove = sub.GroupID
				item.reviewedID = sub.ReviewedSubscriptionID
			}
			subjects[sub.RelayUserID] = item
		}
	}
	if onlyUser > 0 && len(subjects) == 0 {
		return &MergeRelationshipError{MappingID: g.plan.MappingID, Reason: "unverified"}
	}
	seen := make(map[int64]bool, len(subjects))
	for _, u := range live.users {
		if _, relevant := subjects[u.ID]; relevant {
			seen[u.ID] = true
		}
	}
	for relayID, item := range subjects {
		uid := item.uid
		blocked := &MergeRelationshipError{MappingID: g.plan.MappingID, MemberID: uid, Reason: "unverified"}
		if !seen[relayID] || live.localByRelay[relayID] != uid || live.unknownSubscriptions[uid] {
			return blocked
		}
		subs, err := reader.ListUserSubscriptions(ctx, relayID)
		if err != nil {
			return blocked
		}
		if item.deletedTarget > 0 {
			// Only the reviewed active subscription can still be removed.
			// A paused record cannot be converged by an active-only step,
			// and would fail the final absence check even with no writes.
			stillPresent := func(sub relay.UserSubscription) bool {
				return renewalGroupID(sub) == item.deletedTarget && (final || !strings.EqualFold(strings.TrimSpace(sub.Status), "active"))
			}
			if slices.ContainsFunc(subs, stillPresent) || live.snapshot != nil && slices.ContainsFunc(live.snapshot.byUserID[relayID].Subscriptions, stillPresent) {
				blocked.GroupID = item.deletedTarget
				blocked.Reason = "residual_subscription"
				return blocked
			}
		}
		detail := (relay.UserRelationship{Subscriptions: subs}).ActiveSubscriptionGroupIDs()
		observed := live.activeGroupsByUserID[relayID]
		// A missing old receipt is safe only if no deletion remains.
		// A new subscription to the same group is not the reviewed record.
		if item.remove > 0 && (slices.Contains(observed, item.remove) || slices.Contains(detail, item.remove)) {
			if !relay.MatchesMappingSubscription(subs, relayID, item.remove, item.reviewedID) ||
				live.snapshot != nil && !relay.MatchesMappingSubscription(live.snapshot.byUserID[relayID].Subscriptions, relayID, item.remove, item.reviewedID) {
				blocked.Reason = "subscription_identity"
				blocked.GroupID = item.remove
				return blocked
			}
		}
		required := receivingGroup
		if final || item.add == 0 && required == 0 {
			required = item.destination
			if required == 0 {
				required = assigned[uid]
			}
		}
		if required > 0 && (!slices.Contains(observed, required) || !slices.Contains(detail, required)) {
			blocked.GroupID = required
			return blocked
		}
		// Both sides may be active between grant and removal. Neither side
		// active is not a valid intermediate state of a reviewed migration.
		if item.add > 0 && item.remove > 0 && !slices.Contains(observed, item.add) && !slices.Contains(observed, item.remove) {
			blocked.GroupID = item.add
			return blocked
		}
		relevant := func(id int64) bool { return scope[id] || id == item.add || id == item.remove || id == item.destination }
		for _, id := range observed {
			transitioning := !final && (id == item.remove || id == item.add)
			unexpected := scope[id] && id != assigned[uid] && !transitioning
			if unexpected || final && id == item.remove {
				blocked.Reason = "drift"
				blocked.GroupID = id
				return blocked
			}
			if relevant(id) && !slices.Contains(detail, id) {
				blocked.GroupID = id
				return blocked
			}
		}
		for _, id := range detail {
			if relevant(id) && !slices.Contains(observed, id) {
				blocked.GroupID = id
				return blocked
			}
		}
	}
	return nil
}

// Target-only removals keep the reviewed Keys in place. These IDs are
// evidence to check, even though there is no Key mutation or move receipt.
func retainedKeyStep(step *ent.RelationshipOperationStep) bool {
	return step.RelationshipType == "managed_member" && step.Action == "remove" && len(step.ReviewedResourceIds) > 0
}

// Check only the frozen IDs. A prior receipt cannot establish ownership
// at the next destructive write or at final promotion.
func (g *mergeSubscriptionGuard) verifyReviewedKeys(ctx context.Context, steps []*ent.RelationshipOperationStep) error {
	if g == nil {
		return nil
	}
	read := map[int64]map[int64]int64{}
	for _, step := range steps {
		if len(step.ReviewedResourceIds) == 0 {
			continue
		}
		var want int64
		switch {
		case step.RelationshipType == "api_keys":
			want = int64PointerValue(step.TargetGroupID)
			// During first dispatch a proposed Target has only just been
			// created. Its ID is in the resolved assignment, not the step.
			if want == 0 && g.execution != nil {
				for _, assignment := range g.plan.Assignments {
					if slices.Contains(assignment.UserIDs, intPointerValue(step.LocalUserID)) {
						want = assignment.TargetGroupID
						break
					}
				}
			}
		case retainedKeyStep(step):
			want = int64PointerValue(step.SourceGroupID)
		default:
			continue
		}
		uid := int64PointerValue(step.RelayUserID)
		blocked := &MergeRelationshipError{MappingID: g.plan.MappingID, MemberID: intPointerValue(step.LocalUserID), GroupID: want, Reason: "key"}
		if uid <= 0 || want <= 0 {
			return blocked
		}
		if read[uid] == nil {
			keys, err := g.provider.ListUserAPIKeys(ctx, uid)
			if err != nil {
				return blocked
			}
			read[uid] = map[int64]int64{}
			for _, key := range keys {
				group := apiKeyGroupID(key)
				if _, duplicate := read[uid][key.ID]; duplicate || key.UserID != 0 && key.UserID != uid {
					// Ambiguous data must not become valid by row ordering.
					group = 0
				}
				read[uid][key.ID] = group
			}
		}
		for _, key := range step.ReviewedResourceIds {
			if read[uid][key] != want {
				return blocked
			}
		}
	}
	return nil
}

// A later change to a verified target effect is new drift. It cannot
// authorize deleting a replacement subscription or rebinding a Key again.
// Restore receipts describe the opposite side and are not target evidence.
func mergeTargetVerified(step *ent.RelationshipOperationStep) bool {
	group, ok := int64Evidence(step.LatestVerifiedEffect, "group_id")
	if !ok || group <= 0 || group != int64PointerValue(step.TargetGroupID) {
		return false
	}
	switch step.RelationshipType {
	case "subscription":
		active, ok := boolEvidence(step.LatestVerifiedEffect, "active")
		return ok && active == boolValue(step.ExpectedResult["target_active"])
	case "api_keys":
		ids, ok := int64SliceEvidence(step.LatestVerifiedEffect, "reviewed_api_key_ids")
		return ok && slices.Equal(ids, step.ReviewedResourceIds)
	}
	return false
}

func (g *mergeSubscriptionGuard) verifyCompletedEffects(ctx context.Context, steps []*ent.RelationshipOperationStep, live *mappingRelationshipFacts) error {
	var keys []*ent.RelationshipOperationStep
	for _, step := range steps {
		if retainedKeyStep(step) {
			keys = append(keys, step)
			continue
		}
		if !mergeTargetVerified(step) {
			continue
		}
		if step.RelationshipType == "api_keys" {
			keys = append(keys, step)
			continue
		}
		uid, id := int64PointerValue(step.RelayUserID), int64PointerValue(step.TargetGroupID)
		if slices.Contains(live.activeGroupsByUserID[uid], id) != boolValue(step.ExpectedResult["target_active"]) {
			return &MergeRelationshipError{MappingID: g.plan.MappingID, MemberID: intPointerValue(step.LocalUserID), GroupID: id, Reason: "drift"}
		}
	}
	return g.verifyReviewedKeys(ctx, keys)
}

// Bind the active record to both the durable step and its effects fingerprint.
// Only merge removals opt in. Other relationship fingerprints stay unchanged.
func pinMergeRemovals(targets []TargetChangeSummary, users []relationshipUserFact) {
	byID := make(map[int64][]relationshipSubscriptionFact, len(users))
	for _, user := range users {
		byID[user.RelayUserID] = user.Subscriptions
	}
	for _, target := range targets {
		for i := range target.Subscriptions {
			change := &target.Subscriptions[i]
			if change.Action != "remove" {
				continue
			}
			for _, sub := range byID[change.RelayUserID] {
				if sub.GroupID == change.GroupID && sub.Status == "active" {
					change.ReviewedSubscriptionID = sub.subscriptionID
					break
				}
			}
		}
	}
}

type exactSubscriptionRemover interface {
	RemoveSubscriptionByID(context.Context, int64, int64, int64) error
}

func (g *mergeSubscriptionGuard) remove(ctx context.Context, writer subscriptionRemover, uid, group int64) error {
	if g == nil {
		return writer.RemoveSubscriptionForUser(ctx, uid, group)
	}
	for _, target := range g.plan.TargetSummaries {
		for _, sub := range target.Subscriptions {
			if sub.Action != "remove" || sub.RelayUserID != uid || sub.GroupID != group || sub.ReviewedSubscriptionID <= 0 {
				continue
			}
			// The review can become stale after an attempt starts. Verify
			// this member's retained or moved Keys immediately before DELETE.
			var keys []*ent.RelationshipOperationStep
			for _, step := range g.steps {
				if int64PointerValue(step.RelayUserID) == uid && int64PointerValue(step.SourceGroupID) == group &&
					(retainedKeyStep(step) || step.RelationshipType == "api_keys") {
					keys = append(keys, step)
				}
			}
			if err := g.verifyReviewedKeys(ctx, keys); err != nil {
				return err
			}
			if exact, ok := writer.(exactSubscriptionRemover); ok {
				return exact.RemoveSubscriptionByID(ctx, uid, group, sub.ReviewedSubscriptionID)
			}
			// Legacy in-memory providers expose a synchronous group mutation.
			// beforeWrite has just compared both reads with the reviewed ID.
			return writer.RemoveSubscriptionForUser(ctx, uid, group)
		}
	}
	return &MergeRelationshipError{MappingID: g.plan.MappingID, GroupID: group, Reason: "subscription_identity"}
}

// Do not wait for source deletion to succeed before recording verified Keys.
func (g *mergeSubscriptionGuard) recordKeyReadback(ctx context.Context, uid, from, to int64, ids []int64) error {
	if g == nil || g.execution == nil {
		return nil
	}
	for _, target := range g.plan.TargetSummaries {
		if plannedAPIKeyChange(g.plan, target.Index, uid, from, to) {
			return g.execution.verifyStep(ctx, fmt.Sprintf("target:%d:api-keys:%d:%d:%d", target.Index, uid, from, to), map[string]any{"reviewed_api_key_ids": slices.Clone(ids), "group_id": to})
		}
	}
	return nil
}
