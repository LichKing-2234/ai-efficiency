package relayplanning

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/internal/testdb"
)

func TestFirstJoinSharesAdmissionWithAdministratorPlanning(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	person := client.User.Create().SetUsername("alex").SetEmail("alex@example.com").SetAuthSource("ldap").SaveX(ctx)
	newMapping := func(provider int, platform, department string, groupID int64) Mapping {
		row := client.RelayGroupMapping.Create().SetProviderID(provider).SetPlatform(platform).
			SetDepartmentExternalID(department).SetGroupIds([]int64{groupID}).SaveX(ctx)
		return mappingFromEnt(row)
	}
	adminMapping := newMapping(1, "openai", "dept-alpha", 10)
	representativeMapping := newMapping(2, "anthropic", "dept-beta", 20)
	reviewedAt := time.Now().UTC()
	adminPlan := &Plan{MappingID: adminMapping.ID, ProviderID: adminMapping.ProviderID, Platform: adminMapping.Platform, GeneratedAt: reviewedAt}
	representativePlan := &Plan{MappingID: representativeMapping.ID, ProviderID: representativeMapping.ProviderID,
		Platform: representativeMapping.Platform, RepresentativeFirstJoin: &firstJoinIntent{UserID: person.ID}}
	newStep := func(action string, targetGroupID int64, additional bool) durableStepPlan {
		return durableStepPlan{Key: action, Action: action, LocalUserID: person.ID, TargetGroupID: targetGroupID,
			RelationshipType: "managed_member", Direction: "target", ExpectedResult: map[string]any{"additionally": additional}}
	}
	adminStep := newStep("add", 10, false)
	representativeStep := newStep(firstJoinAction, 20, false)
	admit := func(key string, mapping Mapping, plan *Plan, step durableStepPlan) (*durableExecution, error) {
		tx, err := client.Tx(ctx)
		if err != nil {
			return nil, err
		}
		defer tx.Rollback()
		execution, err := persistDurableExecution(ctx, tx.Client(), []Mapping{mapping}, plan,
			ExecuteRequest{OperationKey: key, InitiatedByUserID: person.ID}, []durableStepPlan{step})
		if err != nil {
			return nil, err
		}
		return execution, tx.Commit()
	}
	admin, err := admit("admin-fixture", adminMapping, adminPlan, adminStep)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := admit("representative-loses", representativeMapping, representativePlan, representativeStep); !errors.Is(err, ErrFirstJoinAssigned) {
		t.Fatalf("administrator in-flight assignment must block representative admission: %v", err)
	}
	client.RelationshipOperation.UpdateOneID(admin.operationID).SetLifecycle(relationshipoperation.LifecycleRestored).SaveX(ctx)
	client.RelationshipOperationMapping.Update().Where(relationshipoperationmapping.OperationIDEQ(admin.operationID)).SetActive(false).SaveX(ctx)
	representative, err := admit("representative-fixture", representativeMapping, representativePlan, representativeStep)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := admit("admin-loses", adminMapping, adminPlan, adminStep); !errors.Is(err, ErrFirstJoinAssigned) {
		t.Fatalf("representative in-flight assignment must block administrator admission: %v", err)
	}
	client.RelationshipOperation.UpdateOneID(representative.operationID).SetLifecycle(relationshipoperation.LifecycleApplied).
		SetCompletedAt(time.Now().UTC()).SaveX(ctx)
	if _, err := admit("admin-stale", adminMapping, adminPlan, adminStep); !errors.Is(err, ErrFirstJoinAssigned) {
		t.Fatalf("an ordinary reviewed admin add must see concurrent representative completion: %v", err)
	}
	additionally := newStep("add", 10, true)
	if _, err := admit("admin-explicit-copy", adminMapping, adminPlan, additionally); err != nil {
		t.Fatalf("a deliberate administrator additional join must remain available: %v", err)
	}
}
