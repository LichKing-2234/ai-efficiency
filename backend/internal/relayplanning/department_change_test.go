package relayplanning

import (
	"context"
	"errors"
	"slices"
	"testing"

	"github.com/ai-efficiency/backend/internal/testdb"
)

func TestMergeRecoveryOnlyExcludesReviewedSubscriptionPairs(t *testing.T) {
	plan := &Plan{TargetSummaries: []TargetChangeSummary{{Subscriptions: []SubscriptionChange{
		{Action: "add", UserID: 6, RelayUserID: 46, GroupID: 102},
		{Action: "remove", UserID: 6, RelayUserID: 46, GroupID: 101},
	}}}}
	for _, initial := range [][]int64{{101, 999, 901}, {101, 102, 999, 901}, {102, 999, 901}} {
		current := &Mapping{MemberAssignments: map[string]int64{"1": 101, "6": 102, "7": 999}}
		live := &mappingRelationshipFacts{activeGroupsByUserID: map[int64][]int64{41: {101, 102}, 46: initial, 47: {999, 101}}}
		excludePendingSubscriptions(plan, current, live)
		if len(current.MemberAssignments) != 2 || current.MemberAssignments["1"] != 101 || current.MemberAssignments["7"] != 999 ||
			!slices.Equal(live.activeGroupsByUserID[46], []int64{999, 901}) || !slices.Equal(live.activeGroupsByUserID[41], []int64{101, 102}) ||
			!slices.Equal(live.activeGroupsByUserID[47], []int64{999, 101}) {
			t.Fatalf("unreviewed change hidden: %+v, %+v", current.MemberAssignments, live.activeGroupsByUserID)
		}
	}
}

func TestMergeOnlyAllowsReviewedEmptyPoolDeactivation(t *testing.T) {
	plan := &Plan{Assignments: []Assignment{{TargetGroupID: 102, DesiredAccounts: []AccountIntent{}}},
		TargetSummaries: []TargetChangeSummary{{Index: 0, TargetGroupID: 102, Accounts: []AccountChange{{AccountID: 71, Action: "remove"}}}}}
	if !reviewedEmptyTarget(plan, 102, nil) || reviewedEmptyTarget(plan, 101, nil) || reviewedEmptyTarget(plan, 102, map[string]int64{"1": 102}) {
		t.Fatal("deactivation must be scoped to the reviewed empty target")
	}
	plan.Assignments[0].DesiredAccounts = nil
	if reviewedEmptyTarget(plan, 102, nil) {
		t.Fatal("omitted pool was treated as reviewed empty")
	}
}

func TestLegacyDepartmentRecoveryRequiresReviewedMerge(t *testing.T) {
	ctx := context.Background()
	service, provider, mapping, operation := createRecoveryFixture(t, ctx, testdb.Open(t), false)
	operation.TargetSnapshot = jsonObject(&Plan{MappingID: mapping.ID, DepartmentID: "different"})
	if _, err := service.checkRecoveryDepartment(ctx, operation, RecoveryResume, nil); err == nil {
		t.Fatal("legacy cross-department target cannot establish reviewed ownership")
	} else {
		var stale *StaleRecoveryError
		if !errors.As(err, &stale) || stale.Reason != "unreviewed_department_change" {
			t.Fatal(err)
		}
	}
	if _, err := service.checkRecoveryDepartment(ctx, operation, RecoveryRestore, nil); err != nil {
		t.Fatal(err)
	}
	operation.TargetSnapshot = jsonObject(&Plan{MappingID: mapping.ID, DepartmentID: mapping.DepartmentExternalID})
	if _, err := service.checkRecoveryDepartment(ctx, operation, RecoveryResume, nil); err != nil {
		t.Fatal(err)
	}
	if provider.assignmentCalls != 0 || len(provider.bound) != 0 {
		t.Fatal("unexpected legacy write")
	}
}
