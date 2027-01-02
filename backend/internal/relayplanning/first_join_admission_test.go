package relayplanning

import (
	"context"
	"errors"
	"strconv"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent/directorydepartment"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
)

func TestFirstJoinSharesAdmissionWithAdministratorPlanning(t *testing.T) {
	ctx := context.Background()
	f := newMemberSourceFixture(t)
	person := f.carol
	row := f.client.RelayGroupMapping.Create().SetProviderID(f.mapping.ProviderID + 1).SetPlatform("anthropic").
		SetDepartmentExternalID("dept-other").SetGroupIds([]int64{20}).SaveX(ctx)
	representativeMapping := mappingFromEnt(row)
	req := f.request(20)
	adminPlan := f.preview(t, req)
	adminSteps := buildDurableStepPlans(adminPlan)
	ordinaryMove := false
	for _, step := range adminSteps {
		if step.RelationshipType == "managed_member" && step.LocalUserID == person.ID {
			ordinaryMove = step.Action == "move" && step.SourceGroupID == 20 && int64Value(step.ExpectedResult["from_mapping_id"]) == 0
		}
	}
	if !ordinaryMove {
		t.Fatalf("preview did not produce the ordinary Relay source-group move: %#v", adminSteps)
	}

	intent := &firstJoinIntent{UserID: person.ID, ActorID: f.alice.ID, ProviderID: row.ProviderID,
		Platform: row.Platform, GroupID: 20, MappingID: row.ID, MappingRevision: row.BaselineRevision,
		RelayUserID: int64(*person.RelayUserID), SubscriptionID: 501, SubscriptionEnd: time.Now().Add(time.Hour),
		LocalIdentity: reviewedLocalIdentity(person)}
	representativePlan := &Plan{MappingID: intent.MappingID, ProviderID: intent.ProviderID, Platform: intent.Platform,
		RepresentativeFirstJoin: intent, RelationshipFingerprint: jsonFingerprint(intent)}
	representativeStep := durableStepPlan{Key: firstJoinStep, Action: firstJoinAction, LocalUserID: person.ID,
		RelayUserID: int64(*person.RelayUserID), TargetGroupID: 20, RelationshipType: "managed_member", Direction: "target"}
	admit := func(key string) (*durableExecution, error) {
		tx, err := f.client.Tx(ctx)
		if err != nil {
			return nil, err
		}
		defer tx.Rollback()
		execution, err := persistDurableExecution(ctx, tx.Client(), []Mapping{representativeMapping}, representativePlan,
			ExecuteRequest{OperationKey: key, InitiatedByUserID: f.alice.ID}, []durableStepPlan{representativeStep})
		if err != nil {
			return nil, err
		}
		return execution, tx.Commit()
	}

	req.OperationKey, req.ExpectedRelationshipFingerprint = "admin-fixture", adminPlan.RelationshipFingerprint
	admin, err := f.service.beginReplanDurableExecution(ctx, mappingFromEnt(f.mapping), adminPlan, req)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := admit("representative-loses"); !errors.Is(err, ErrFirstJoinAssigned) {
		t.Fatalf("administrator in-flight assignment must block representative admission: %v", err)
	}
	f.client.RelationshipOperation.UpdateOneID(admin.operationID).SetLifecycle(relationshipoperation.LifecycleRestored).SaveX(ctx)
	f.client.RelationshipOperationMapping.Update().Where(relationshipoperationmapping.OperationIDEQ(admin.operationID)).SetActive(false).SaveX(ctx)
	representative, err := admit("representative-fixture")
	if err != nil {
		t.Fatal(err)
	}
	req.OperationKey = "admin-loses"
	if _, err := f.service.ExecuteReplan(ctx, f.mapping.ID, req); !errors.Is(err, ErrFirstJoinAssigned) {
		t.Fatalf("representative in-flight assignment must block administrator execution: %v", err)
	}
	f.client.RelayGroupMapping.UpdateOneID(row.ID).SetMemberAssignments(map[string]int64{strconv.Itoa(person.ID): 20}).
		AddBaselineRevision(1).SaveX(ctx)
	f.client.RelationshipOperation.UpdateOneID(representative.operationID).SetLifecycle(relationshipoperation.LifecycleApplied).
		SetCompletedAt(time.Now().UTC()).SaveX(ctx)
	req.OperationKey = "admin-after-completion"
	if _, err := f.service.ExecuteReplan(ctx, f.mapping.ID, req); !errors.Is(err, ErrFirstJoinAssigned) {
		t.Fatalf("ordinary source move missed completed representative first join: %v", err)
	}
	department := f.client.DirectoryDepartment.Query().Where(directorydepartment.ExternalIDEQ(f.mapping.DepartmentExternalID)).OnlyX(ctx)
	newDept := f.client.DirectoryDepartment.Create().SetSourceID(department.SourceID).SetLastSeenRunID(department.LastSeenRunID).
		SetExternalID("dept-initial").SetName("Initial Group").SetPath("initial").SaveX(ctx)
	initial := PreviewRequest{ProviderID: f.mapping.ProviderID, Platform: f.mapping.Platform, DepartmentID: newDept.ExternalID,
		SourceGroupID: 20, TemplateGroupID: 10, GroupCount: 1, WeeklyCostTarget: 2500, SelectedUserIDs: []int{person.ID}}
	initialPlan, err := f.service.Preview(ctx, initial)
	if err != nil {
		t.Fatal(err)
	}
	_, err = f.service.Execute(ctx, ExecuteRequest{PreviewRequest: initial, ExpectedRelationshipFingerprint: initialPlan.RelationshipFingerprint,
		OperationKey: "initial-after-first-join"})
	if !errors.Is(err, ErrFirstJoinAssigned) {
		t.Fatalf("ordinary initial planning missed completed representative first join: %v", err)
	}
	if got := f.carolSubscriptions(); got != "102,20" {
		t.Fatalf("rejected requests changed Relay subscriptions: %s", got)
	}
	if row := f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID); row.MemberAssignments[strconv.Itoa(person.ID)] > 0 {
		t.Fatal("rejected requests changed the target roster")
	}
	// This deliberate additional placement keeps the source subscription.
	req.MemberActions = map[string]MemberAction{strconv.Itoa(person.ID): {Mode: "add_additionally", FromMappingID: row.ID}}
	if _, err := f.execute(t, "admin-explicit-addition", req); err != nil {
		t.Fatalf("deliberate additional join must remain available: %v", err)
	}
}

func TestReviewedReplanCannotAdmitChangedMapping(t *testing.T) {
	ctx := context.Background()
	f := newMemberSourceFixture(t)
	req := f.request(0)
	plan := f.preview(t, req)
	req.OperationKey, req.ExpectedRelationshipFingerprint = "stale-target", plan.RelationshipFingerprint
	f.client.RelayGroupMapping.UpdateOneID(f.mapping.ID).AddBaselineRevision(1).SaveX(ctx)
	_, err := f.service.beginReplanDurableExecution(ctx, mappingFromEnt(f.mapping), plan, req)
	var stale *StalePlanError
	if !errors.As(err, &stale) {
		t.Fatalf("changed target must be rejected before durable admission: %v", err)
	}
	if got := f.client.RelationshipOperation.Query().CountX(ctx); got != 0 {
		t.Fatalf("stale review admitted %d Relationship Operations", got)
	}
}
