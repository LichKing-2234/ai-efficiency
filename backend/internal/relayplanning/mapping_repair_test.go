package relayplanning

import (
	"context"
	"errors"
	"fmt"
	"reflect"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/internal/relay"
)

type repairProvider struct {
	*replanRetryProvider
	removed     []int64
	failRemoval bool
	falseDelete bool
}

func (p *repairProvider) ListUserRelationships(ctx context.Context) ([]relay.UserRelationship, error) {
	var result []relay.UserRelationship
	for _, u := range p.relayUsers {
		subs, _ := p.ListUserSubscriptions(ctx, u.ID)
		result = append(result, relay.UserRelationship{User: u, Subscriptions: subs})
	}
	return result, nil
}
func (p *repairProvider) RemoveReviewedSubscription(ctx context.Context, uid int64, source, target relay.ReviewedSubscription) error {
	gid, id := source.GroupID, source.ID
	if p.falseDelete {
		p.subscriptions[4].Status = "ACTIVE"
		return nil
	}
	if p.failRemoval {
		return errors.New("provider interrupted")
	}
	for _, s := range p.subscriptions {
		if s.UserID == uid && s.GroupID == gid && s.ID == id {
			p.removed = append(p.removed, id)
			return p.RemoveSubscriptionForUser(ctx, uid, gid)
		}
	}
	return errors.New("wrong subscription")
}
func (p *repairProvider) CreateRepairSubscription(ctx context.Context, user, group int64, days int, key string) error {
	if key == "" {
		return errors.New("missing operation key")
	}
	err := p.replanRetryProvider.AssignSubscriptionForUser(ctx, user, group, days)
	for i := range p.subscriptions {
		if p.subscriptions[i].ID == 0 {
			p.subscriptions[i].ID = 900 + int64(i)
		}
	}
	return err
}

func newRepairFixture(t *testing.T) (*memberSourceFixture, *repairProvider) {
	t.Helper()
	return seedRepairFixture(newMemberSourceFixture(t))
}

func seedRepairFixture(f *memberSourceFixture) (*memberSourceFixture, *repairProvider) {
	p := &repairProvider{replanRetryProvider: f.provider}
	for id, u := range p.relayUsers {
		u.Status = "active"
		p.relayUsers[id] = u
	}
	f.service = NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
	for i := range p.groups {
		p.groups[i].Status = "active"
	}
	for i := range p.subscriptions {
		p.subscriptions[i].ID = int64(i + 1)
	}
	p.subscriptions = append(p.subscriptions, relay.UserSubscription{ID: 55, UserID: 1002, GroupID: 102, Status: "active"})
	p.keys = append(p.keys, relay.APIKey{ID: 61, UserID: 1002, GroupID: 101, Status: "active", Key: "never return"})
	return f, p
}

func repairRequest(t *testing.T, f *memberSourceFixture, action string) MappingRepairRequest {
	t.Helper()
	preview, err := f.service.PreviewMappingRepair(context.Background(), f.mapping.ID)
	if err != nil || len(preview.Items) != 1 || preview.Items[0].Action != action {
		t.Fatalf("unexpected preview %+v error %v", preview, err)
	}
	return MappingRepairRequest{OperationKey: "repair-fixture", InitiatedByUserID: f.dave.ID, ExpectedRelationshipFingerprint: preview.RelationshipFingerprint, ItemIDs: []string{preview.Items[0].ID}}
}

func TestMappingRepairExtraPreservesTargetAndMapping(t *testing.T) {
	ctx := context.Background()
	f, p := newRepairFixture(t)
	req := repairRequest(t, f, "remove")
	if len(p.removed) != 0 || len(p.bound) != 0 || p.assignmentCalls != 0 || f.client.RelationshipOperation.Query().CountX(ctx) != 0 {
		t.Fatal("preview wrote")
	}
	res, err := f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req)
	if err != nil || res.Applied != 1 || !reflect.DeepEqual(p.removed, []int64{55}) || len(p.bound) != 0 || p.assignmentCalls != 0 {
		t.Fatalf("result %+v %v removed %v", res, err, p.removed)
	}
	current := f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID)
	if !reflect.DeepEqual(current.MemberAssignments, f.mapping.MemberAssignments) || !reflect.DeepEqual(current.MemberSources, f.mapping.MemberSources) || current.BaselineRevision != f.mapping.BaselineRevision {
		t.Fatal("rewrote baseline")
	}
	op := f.client.RelationshipOperation.GetX(ctx, res.OperationID)
	if op.Lifecycle != relationshipoperation.LifecycleApplied || len(op.SupportedDirections) != 1 {
		t.Fatalf("operation %v", op.Lifecycle)
	}
	fresh, err := f.service.PreviewMappingRepair(ctx, f.mapping.ID)
	if err != nil || len(fresh.Items) != 0 {
		t.Fatalf("post-repair %+v %v", fresh, err)
	}
	if _, err := f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); err == nil || len(p.removed) != 1 {
		t.Fatal("replay")
	}
}
func TestMappingRepairRejectsUnreviewed(t *testing.T) {
	for _, change := range []string{"id", "renew", "key", "foreign", "empty", "duplicate", "target", "revision"} {
		t.Run(change, func(t *testing.T) {
			ctx := context.Background()
			f, p := newRepairFixture(t)
			req := repairRequest(t, f, "remove")
			switch change {
			case "id":
				p.subscriptions[4].ID++
			case "renew":
				p.subscriptions[4].ExpiresAt = time.Now().Add(720 * time.Hour)
			case "key":
				p.keys[1].GroupID = 102
			case "target":
				p.subscriptions[0].ID++
			case "revision":
				f.mapping.Update().AddBaselineRevision(1).SaveX(ctx)
			case "foreign":
				req.ItemIDs = append(req.ItemIDs, "foreign")
			case "empty":
				req.ItemIDs = nil
			case "duplicate":
				req.ItemIDs = append(req.ItemIDs, req.ItemIDs...)
			}
			if _, err := f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); err == nil || len(p.removed) != 0 || len(p.bound) != 0 || p.assignmentCalls != 0 || f.client.RelationshipOperation.Query().CountX(ctx) != 0 {
				t.Fatalf("unreviewed action %v", err)
			}
		})
	}
}
func TestMappingRepairWrongGroupAndMissing(t *testing.T) {
	for _, action := range []string{"move", "add"} {
		t.Run(action, func(t *testing.T) {
			f, p := newRepairFixture(t)
			p.subscriptions = p.subscriptions[1:]
			if action == "add" {
				p.subscriptions = p.subscriptions[:3]
			} else {
				p.keys[1].GroupID = 102
			}
			req := repairRequest(t, f, action)
			res, err := f.service.ExecuteMappingRepair(context.Background(), f.mapping.ID, req)
			if err != nil || res.Applied != 1 || p.assignmentCalls != 1 || p.keys[1].GroupID != 101 || len(p.removed) != len(p.bound) || (len(p.removed) == 1) != (action == "move") {
				t.Fatalf("result %+v %v removed %v bound %v", res, err, p.removed, p.bound)
			}
		})
	}
}
func TestMappingRepairInterrupted(t *testing.T) {
	ctx := context.Background()
	f, p := newRepairFixture(t)
	p.failRemoval = true
	req := repairRequest(t, f, "remove")
	if _, err := f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); err == nil {
		t.Fatal("reported false success")
	}
	op := f.client.RelationshipOperation.Query().OnlyX(ctx)
	if op.Lifecycle != relationshipoperation.LifecycleInterrupted {
		t.Fatalf("operation %v", op.Lifecycle)
	}
	p.failRemoval = false
	_, err := f.service.Recover(ctx, RecoveryRequest{OperationID: op.ID, Direction: RecoveryResume, InitiatedByUserID: f.dave.ID})
	if err != nil || fmt.Sprint(p.removed) != "[55]" || f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID).BaselineRevision != f.mapping.BaselineRevision {
		t.Fatalf("resume %v %v", err, p.removed)
	}
}

func (p *repairProvider) GetGroup(_ context.Context, id int64) (*relay.Group, error) {
	for _, g := range p.groups {
		if g.ID == id {
			return &g, nil
		}
	}
	return nil, errors.New("not found")
}

func TestMappingRepairSelectiveAndBlocked(t *testing.T) {
	ctx := context.Background()
	f, p := newRepairFixture(t)
	p.subscriptions = append(p.subscriptions, relay.UserSubscription{ID: 80, UserID: 1005, GroupID: 102, Status: "active"})
	preview, err := f.service.PreviewMappingRepair(ctx, f.mapping.ID)
	if err != nil || len(preview.Items) != 2 {
		t.Fatalf("items %+v err %v", preview, err)
	}
	if len(preview.Warnings) != 1 {
		t.Fatalf("unmanaged member must be explained: %v", preview.Warnings)
	}
	req := MappingRepairRequest{OperationKey: "selective", InitiatedByUserID: f.dave.ID, ExpectedRelationshipFingerprint: preview.RelationshipFingerprint, ItemIDs: []string{preview.Items[1].ID}}
	if _, err = f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); err != nil || fmt.Sprint(p.removed) != "[80]" {
		t.Fatalf("selective removal %v %v", p.removed, err)
	}
	p.groups[2].Status = "inactive"
	preview, err = f.service.PreviewMappingRepair(ctx, f.mapping.ID)
	if err != nil || len(preview.Items) != 1 || preview.Items[0].Action != "blocked" {
		t.Fatalf("inactive group %+v err %v", preview, err)
	}
	req.OperationKey = "forged"
	req.ExpectedRelationshipFingerprint = preview.RelationshipFingerprint
	req.ItemIDs = []string{preview.Items[0].ID}
	if _, err = f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); !errors.Is(err, ErrInvalidRepair) || len(p.removed) != 1 {
		t.Fatal("blocked action accepted")
	}
}

func TestMappingRepairKeyFailureDoesNotDeleteSource(t *testing.T) {
	ctx := context.Background()
	f, p := newRepairFixture(t)
	p.keys[1].GroupID = 102
	p.bindFailures = 1
	req := repairRequest(t, f, "remove")
	if _, err := f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); err == nil || len(p.removed) != 0 {
		t.Fatal("failed migration removed source")
	}
	op := f.client.RelationshipOperation.Query().OnlyX(ctx)
	if _, err := f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); err == nil {
		t.Fatal("active operation was not locked")
	}
	// A new unreviewed key appears on the source. No old plan can remove it.
	p.keys = append(p.keys, relay.APIKey{ID: 62, UserID: 1002, GroupID: 102, Status: "active"})
	if _, err := f.service.Recover(ctx, RecoveryRequest{OperationID: op.ID, Direction: RecoveryResume, InitiatedByUserID: f.dave.ID}); err == nil || len(p.removed) != 0 || len(p.bound) != 0 {
		t.Fatal("resume moved or removed unreviewed resources")
	}
}

func TestMappingRepairResumeProtectsReplacement(t *testing.T) {
	ctx := context.Background()
	for _, change := range []string{"rebind", "disabled", "replacement", "renewed", "missing_target"} {
		t.Run(change, func(t *testing.T) {
			f, p := newRepairFixture(t)
			req := repairRequest(t, f, "remove")
			p.failRemoval = true
			if _, err := f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); err == nil {
				t.Fatal("unexpected success")
			}
			p.failRemoval = false
			switch change {
			case "rebind":
				f.alice.Update().ClearRelayUserID().SaveX(ctx)
			case "disabled":
				p.groups[2].Status = "inactive"
			case "replacement":
				p.subscriptions[4].ID++
			case "renewed":
				p.subscriptions[4].ExpiresAt = time.Now().Add(48 * time.Hour)
			case "missing_target":
				p.subscriptions = p.subscriptions[1:]
			}
			op := f.client.RelationshipOperation.Query().OnlyX(ctx)
			if _, err := f.service.Recover(ctx, RecoveryRequest{OperationID: op.ID, Direction: RecoveryResume, InitiatedByUserID: f.dave.ID}); err == nil || len(p.removed) != 0 || len(p.bound) != 0 || p.assignmentCalls != 0 {
				t.Fatalf("unsafe resume %v", err)
			}
		})
	}
}

func TestMappingRepairSafetyChecks(t *testing.T) {
	ctx := context.Background()
	for _, change := range []string{"disabled", "offboard", "remote", "multiple", "empty_pool", "group"} {
		t.Run(change, func(t *testing.T) {
			f, p := newRepairFixture(t)
			req := repairRequest(t, f, "remove")
			switch change {
			case "disabled":
				f.alice.Update().SetRelayDisabledAt(time.Now()).SaveX(ctx)
			case "offboard":
				p.subscriptions = p.subscriptions[1:]
				f.alice.Update().SetRelayDisabledAt(time.Now()).SaveX(ctx)
			case "remote":
				u := p.relayUsers[1002]
				u.Status = "disabled"
				p.relayUsers[1002] = u
			case "multiple":
				f.carol.Update().SetRelayUserID(1002).SaveX(ctx)
			case "empty_pool":
				f.mapping.Update().SetAccountManagementInitialized(true).SaveX(ctx)
			case "group":
				p.groups[3].Status = "inactive"
			}
			if _, err := f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); err == nil || len(p.removed) > 0 || p.assignmentCalls != 0 {
				t.Fatalf("unsafe action %v", err)
			}
			preview, err := f.service.PreviewMappingRepair(ctx, f.mapping.ID)
			if err != nil || len(preview.Items) != 1 || preview.Items[0].Action != "blocked" {
				t.Fatalf("expected blocked: %+v %v", preview, err)
			}
		})
	}
}

func TestMappingRepairResumePinsCreatedTarget(t *testing.T) {
	ctx := context.Background()
	f, p := newRepairFixture(t)
	p.subscriptions = p.subscriptions[1:]
	p.keys[1].GroupID = 102
	p.bindFailures = 1
	req := repairRequest(t, f, "move")
	if _, err := f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); err == nil || p.assignmentCalls != 1 {
		t.Fatalf("expected partial %v", err)
	}
	op := f.client.RelationshipOperation.Query().OnlyX(ctx)
	p.subscriptions[len(p.subscriptions)-1].ID++
	recovery, err := f.service.PreviewRecovery(ctx, op.ID, RecoveryResume)
	if err != nil || recovery.ExternalBlocker == nil {
		t.Fatalf("replacement blocker %+v %v", recovery, err)
	}
	if _, err = f.service.Recover(ctx, RecoveryRequest{OperationID: op.ID, Direction: RecoveryResume, InitiatedByUserID: f.dave.ID}); err == nil || len(p.removed) != 0 || len(p.bound) != 0 || p.assignmentCalls != 1 {
		t.Fatalf("unsafe migration after replacement %v", err)
	}
}

type unavailableRepairProvider struct{ *repairProvider }

func (*unavailableRepairProvider) ListUserRelationships(context.Context) ([]relay.UserRelationship, error) {
	return nil, errors.New("unavailable")
}
func TestMappingRepairRelationshipReadFailureIsNotAligned(t *testing.T) {
	f, p := newRepairFixture(t)
	svc := NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return &unavailableRepairProvider{p}, nil }), nil)
	maps, err := svc.ListMappings(context.Background(), f.mapping.ProviderID)
	if err != nil || len(maps) != 1 || maps[0].Alignment != "unknown" {
		t.Fatalf("missing data shown as aligned: %v %v", maps[0].Alignment, err)
	}
}
func TestMappingRepairResumeOnlyWithReviewedTarget(t *testing.T) {
	f, p := newRepairFixture(t)
	ctx := context.Background()
	p.subscriptions = p.subscriptions[1:]
	p.keys[1].GroupID = 102
	p.bindFailures = 1
	req := repairRequest(t, f, "move")
	if _, err := f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); err == nil || p.assignmentCalls != 1 {
		t.Fatal("expected key move interruption")
	}
	op := f.client.RelationshipOperation.Query().OnlyX(ctx)
	preview, err := f.service.PreviewRecovery(ctx, op.ID, RecoveryResume)
	if err != nil || preview.ExternalBlocker != nil || len(preview.RepairItems) != 1 || preview.RepairItems[0].SubscriptionID != 55 || preview.RepairValidityDays != 365 {
		t.Fatalf("recovery: %+v %v", preview, err)
	}
	_, err = f.service.ConfirmRecovery(ctx, RecoveryConfirmRequest{OperationID: op.ID, Direction: RecoveryResume, ExpectedBaselineRevisions: preview.BaselineRevisions, ExpectedRelationshipFingerprint: preview.RelationshipFingerprint, InitiatedByUserID: f.dave.ID})
	if err != nil || fmt.Sprint(p.removed) != "[55]" || p.assignmentCalls != 1 || p.keys[1].GroupID != 101 {
		t.Fatalf("resume: %v, removed %v", err, p.removed)
	}
}

func TestMappingRepairRequiresAbsentSourceAfterDelete(t *testing.T) {
	f, p := newRepairFixture(t)
	p.falseDelete = true
	req := repairRequest(t, f, "remove")
	if _, err := f.service.ExecuteMappingRepair(context.Background(), f.mapping.ID, req); err == nil {
		t.Fatal("subscription still present after delete")
	}
}

type synchronizedRepairProvider struct {
	*repairProvider
	ready   chan string
	release chan struct{}
}

func (p *synchronizedRepairProvider) ListPlatformGroups(ctx context.Context) ([]relay.Group, error) {
	p.ready <- "groups"
	<-p.release
	return p.repairProvider.ListPlatformGroups(ctx)
}
func (p *synchronizedRepairProvider) ListAccountsForPlatform(ctx context.Context, platform string) ([]relay.Account, error) {
	p.ready <- "accounts"
	<-p.release
	return []relay.Account{{ID: 71, Platform: platform, GroupRelationships: []relay.AccountGroupRelationship{{GroupID: 101, Priority: 1}}}}, nil
}
func (p *synchronizedRepairProvider) ListUserRelationships(ctx context.Context) ([]relay.UserRelationship, error) {
	p.ready <- "relationships"
	<-p.release
	return p.repairProvider.ListUserRelationships(ctx)
}

func TestRepairOverlapsIndependentReads(t *testing.T) {
	ctx := context.Background()
	f, base := newRepairFixture(t)
	f.client.RelayGroupMapping.UpdateOneID(f.mapping.ID).SetAccountManagementInitialized(true).SaveX(ctx)
	p := &synchronizedRepairProvider{repairProvider: base, ready: make(chan string, 3), release: make(chan struct{})}
	service := NewService(f.client, relayPlanningProviderResolver(func(context.Context, int) (relay.Provider, error) { return p, nil }), nil)
	done := make(chan struct{})
	var preview *MappingRepairPreview
	var err error
	go func() { defer close(done); preview, err = service.PreviewMappingRepair(ctx, f.mapping.ID) }()
	started := map[string]bool{}
	timer := time.NewTimer(2 * time.Second)
	defer timer.Stop()
	for len(started) < 3 {
		select {
		case name := <-p.ready:
			started[name] = true
		case <-timer.C:
			close(p.release)
			<-done
			t.Fatalf("only %v started independently: %v", started, err)
		}
	}
	close(p.release)
	<-done
	if err != nil || len(preview.Items) != 1 || preview.Items[0].Action != "remove" {
		t.Fatalf("unexpected preview %v %v", preview, err)
	}
}

func TestInterruptedRepairLocksMaintenanceEvenAfterExternalAlignment(t *testing.T) {
	ctx := context.Background()
	f, p := newRepairFixture(t)
	req := repairRequest(t, f, "remove")
	p.failRemoval = true
	if _, err := f.service.ExecuteMappingRepair(ctx, f.mapping.ID, req); err == nil {
		t.Fatal("expected interrupted repair")
	}
	previous := p.subscriptions
	p.subscriptions = p.subscriptions[:3]
	before := f.client.RelayGroupMapping.GetX(ctx, f.mapping.ID)
	_, err := f.service.Rebind(ctx, before.ID, "", 10, 20, []int64{102, 101}, "active")
	_, adoptErr := f.service.AdoptCurrentAccounts(ctx, before.ID)
	after := f.client.RelayGroupMapping.GetX(ctx, before.ID)
	if err == nil || adoptErr == nil || before.UpdatedAt != after.UpdatedAt || !reflect.DeepEqual(before.GroupIds, after.GroupIds) || after.AccountManagementInitialized || len(p.removed)+len(p.bound)+p.assignmentCalls != 0 {
		t.Fatalf("rebind=%v adopt=%v groups=%v adopted=%t", err, adoptErr, after.GroupIds, after.AccountManagementInitialized)
	}

	p.subscriptions = append(previous[:3:3], previous[4])
	p.failRemoval = false
	op := f.client.RelationshipOperation.Query().OnlyX(ctx)
	if _, err := f.service.Recover(ctx, RecoveryRequest{OperationID: op.ID, Direction: RecoveryResume, InitiatedByUserID: f.dave.ID}); err != nil {
		t.Fatal(err)
	}
	rebound, err := f.service.Rebind(ctx, before.ID, "", 10, 20, []int64{102, 101}, "active")
	if err != nil || !reflect.DeepEqual(rebound.GroupIDs, []int64{102, 101}) || !reflect.DeepEqual(p.removed, []int64{55}) {
		t.Fatalf("post-recovery rebind: %v removed=%v", err, p.removed)
	}
}
