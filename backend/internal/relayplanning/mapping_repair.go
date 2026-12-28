package relayplanning

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/ent/relationshipoperationstep"
	"github.com/ai-efficiency/backend/ent/relaygroupmapping"
	"github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/adminuseraccess"
	"github.com/ai-efficiency/backend/internal/relay"
)

var ErrStaleRepair = errors.New("关系已更新，请重新核对修复清单")
var ErrInvalidRepair = errors.New("请选择当前清单中可修复的项目")

type MappingRepairRequest struct {
	ExpectedRelationshipFingerprint string   `json:"expected_relationship_fingerprint"`
	ItemIDs                         []string `json:"item_ids"`
	OperationKey                    string   `json:"operation_key"`
	InitiatedByUserID               int      `json:"-"`
}

type MappingRepairItem struct {
	guard           repairGuard
	ID              string  `json:"id"`
	UserID          int     `json:"user_id"`
	RelayUserID     int64   `json:"relay_user_id"`
	Member          string  `json:"member"`
	TargetGroupID   int64   `json:"target_group_id"`
	TargetGroupName string  `json:"target_group_name"`
	TargetActive    bool    `json:"target_active"`
	SourceGroupID   int64   `json:"source_group_id"`
	SourceGroupName string  `json:"source_group_name"`
	SubscriptionID  int64   `json:"subscription_id"`
	APIKeyIDs       []int64 `json:"api_key_ids"`
	Action          string  `json:"action"`
	Reason          string  `json:"reason"`
}

type MappingRepairPreview struct {
	MappingID               int                 `json:"mapping_id"`
	RelationshipFingerprint string              `json:"relationship_fingerprint"`
	ValidityDays            int                 `json:"validity_days"`
	Items                   []MappingRepairItem `json:"items"`
	Warnings                []string            `json:"warnings"`
}

type MappingRepairResult struct {
	MappingID   int `json:"mapping_id"`
	OperationID int `json:"operation_id"`
	Applied     int `json:"applied"`
}

type repairSnapshot struct {
	populated map[int64]bool
	preview   MappingRepairPreview
	provider  relay.Provider
	mapping   Mapping
	groups    map[int64]relay.Group
	shared    map[int64]bool
}

type repairSubscriptionCreator interface {
	CreateRepairSubscription(context.Context, int64, int64, int, string) error
}

type reviewedSubscriptionRemover interface {
	RemoveReviewedSubscription(context.Context, int64, relay.ReviewedSubscription, relay.ReviewedSubscription) error
}

func (s *Service) PreviewMappingRepair(ctx context.Context, id int) (*MappingRepairPreview, error) {
	snap, err := s.repairSnapshot(ctx, id)
	if err != nil {
		return nil, err
	}
	return &snap.preview, nil
}

// A repair changes only live relationships inside the saved mapping. Do not
// use the roster, a client-supplied group, or a cached assignment as evidence.
func (s *Service) repairSnapshot(ctx context.Context, id int) (*repairSnapshot, error) {
	row, err := s.client.RelayGroupMapping.Get(ctx, id)
	if err != nil {
		return nil, err
	}
	if err = blockUnrelatedLegacyMutation(row); err != nil {
		return nil, err
	}
	if row.Status != "active" {
		return nil, ErrInvalidRepair
	}
	busy, err := s.client.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.MappingIDEQ(id), relationshipoperationmapping.ActiveEQ(true)).Exist(ctx)
	if err != nil {
		return nil, err
	}
	if busy {
		return nil, &ActiveRelationshipOperationError{MappingID: id}
	}
	if s.resolver == nil {
		return nil, fmt.Errorf("Relay provider unavailable")
	}
	provider, err := s.resolver.Resolve(ctx, row.ProviderID)
	if err != nil {
		return nil, err
	}
	gl, ok := provider.(relay.PlatformGroupLister)
	if !ok {
		return nil, fmt.Errorf("cannot inspect groups")
	}
	// Accounts and subscription facts are independent. Always fetch live
	// facts, including when this read is for the first review.
	mapping := mappingFromEnt(row)
	var pools sync.WaitGroup
	var populated map[int64]bool
	var poolErr error
	if row.AccountManagementInitialized {
		pools.Add(1)
		go func() {
			defer pools.Done()
			populated, poolErr = repairPools(ctx, provider, mapping)
		}()
	}
	live, err := s.readSubscriptionFacts(ctx, row.ProviderID, provider, gl, true)
	pools.Wait()
	if err != nil {
		return nil, err
	}
	if poolErr != nil {
		return nil, &InspectionReadError{collection: "账号绑定", cause: poolErr}
	}
	snapshot := live.snapshot
	facts, err := mappingRelationshipFactsFromSnapshot(ctx, s.client, snapshot)
	if err != nil {
		return nil, err
	}
	facts.organizationRelayUserIDs, err = loadOrganizationAccountRelayUserIDs(ctx, s.client)
	if err != nil {
		return nil, err
	}
	r := &repairSnapshot{provider: provider, mapping: mapping, populated: populated, groups: map[int64]relay.Group{}, shared: map[int64]bool{},
		preview: MappingRepairPreview{MappingID: id, ValidityDays: defaultValidityDays, Items: []MappingRepairItem{}, Warnings: []string{}}}
	labels := map[int64]string{}
	for _, g := range live.groups {
		r.groups[g.ID] = g
		labels[g.ID] = g.Name
	}
	others, err := s.client.RelayGroupMapping.Query().Where(relaygroupmapping.ProviderIDEQ(row.ProviderID), relaygroupmapping.IDNEQ(id)).All(ctx)
	if err != nil {
		return nil, err
	}
	conflicts := map[string]bool{}
	for _, m := range others {
		if strings.EqualFold(m.Platform, row.Platform) {
			for raw := range m.MemberAssignments {
				conflicts[raw] = true
			}
		}
		for _, gid := range m.GroupIds {
			r.shared[gid] = true
		}
	}
	for _, remote := range facts.users {
		if _, team := facts.organizationRelayUserIDs[remote.ID]; team {
			continue
		}
		localID := facts.localByRelay[remote.ID]
		if _, assigned := row.MemberAssignments[strconv.Itoa(localID)]; assigned {
			continue
		}
		for _, gid := range facts.activeGroupsByUserID[remote.ID] {
			if !slices.Contains(row.GroupIds, gid) || (localID == 0 && relayGroupAdopted(row.OperationState, remote.ID, gid)) {
				continue
			}
			msg := fmt.Sprintf("未纳管成员 %s（Relay #%d）已订阅 %s（#%d）。", relayUserWarningLabel(remote), remote.ID, labels[gid], gid)
			if localID > 0 {
				msg += "请核对该成员的方案归属。"
			} else {
				msg += "请在「未纳管」中核对后决定是否纳入方案。"
			}
			r.preview.Warnings = append(r.preview.Warnings, msg)
		}
	}
	sort.Strings(r.preview.Warnings)
	ids := make([]int, 0, len(row.MemberAssignments))
	for raw, gid := range row.MemberAssignments {
		uid, e := strconv.Atoi(raw)
		if e != nil || uid <= 0 || strconv.Itoa(uid) != raw || !slices.Contains(row.GroupIds, gid) || gid <= 0 {
			return nil, ErrInvalidRepair
		}
		ids = append(ids, uid)
	}
	sort.Ints(ids)
	locals, err := s.client.User.Query().Where(user.IDIn(ids...)).All(ctx)
	if err != nil {
		return nil, err
	}
	offboard, err := adminuseraccess.OffboardingFactsForUsers(ctx, s.client, ids)
	if err != nil {
		return nil, err
	}
	counts, err := relayBindingCounts(ctx, s.client)
	if err != nil {
		return nil, err
	}
	localByID := map[int]*ent.User{}
	for _, u := range locals {
		localByID[u.ID] = u
	}
	now := s.currentTime()
	for _, uid := range ids {
		target := row.MemberAssignments[strconv.Itoa(uid)]
		item := MappingRepairItem{UserID: uid, Member: fmt.Sprintf("成员 %d", uid), TargetGroupID: target, TargetGroupName: labels[target], APIKeyIDs: []int64{}}
		local := localByID[uid]
		if local == nil || local.RelayUserID == nil || *local.RelayUserID <= 0 {
			r.block(item, "缺少 Relay 身份，请先核对账号绑定。")
			continue
		}
		rid := int64(*local.RelayUserID)
		item.RelayUserID = rid
		if local.Email != "" {
			item.Member = local.Email
		} else if local.Username != "" {
			item.Member = local.Username
		}
		remote, found := snapshot.byUserID[rid]
		_, org := facts.organizationRelayUserIDs[rid]
		if org || !found || counts[rid] != 1 || facts.localByRelay[rid] != uid || !sameRelayIdentity(local.Username, local.Email, rid, &remote.User) {
			r.block(item, "成员归属无法确认，请核对个人账号和 Relay 绑定。")
			continue
		}
		if remote.SubscriptionsUnavailable {
			r.block(item, "未返回成员订阅列表，请刷新后重新核对。")
			continue
		}
		active := remote.ActiveSubscriptionGroupIDs()
		item.TargetActive = slices.Contains(active, target)
		extra := []int64{}
		for _, gid := range active {
			if gid != target && slices.Contains(row.GroupIds, gid) {
				extra = append(extra, gid)
			}
		}
		if len(extra) == 0 && item.TargetActive {
			continue
		}
		if conflicts[strconv.Itoa(uid)] {
			// Explain only this mapping's freshly observed differences. Membership
			// in another plan never implies that its subscription is unexpected.
			var differences []string
			if !item.TargetActive {
				differences = append(differences, fmt.Sprintf("分组 #%d 缺少有效订阅", target))
			}
			slices.Sort(extra)
			for _, gid := range extra {
				differences = append(differences, fmt.Sprintf("分组 #%d 多出有效订阅", gid))
			}
			r.block(item, strings.Join(differences, "，")+"。该成员也在其他方案中，请先核对归属。")
			continue
		}
		if adminuseraccess.Disabled(local, offboard[uid].Succeeded) || !strings.EqualFold(remote.User.Status, "active") {
			r.block(item, "成员已停用或状态未知，无法自动恢复订阅。")
			continue
		}
		if row.AccountManagementInitialized && !r.populated[target] {
			r.block(item, "目标组没有绑定账号，请先配置方案账号。")
			continue
		}
		if len(extra) == 0 {
			extra = append(extra, 0)
		}
		if err := r.inspectMember(ctx, item, extra, now); err != nil {
			return nil, err
		}
	}
	r.preview.RelationshipFingerprint = jsonFingerprint([]any{id, row.ProviderID, row.Platform, row.BaselineRevision, row.MemberAssignments, row.GroupIds, r.preview})
	return r, nil
}

func (r *repairSnapshot) block(item MappingRepairItem, reason string) {
	item.ID = fmt.Sprintf("blocked-%d-%d", item.UserID, item.SourceGroupID)
	item.Action = "blocked"
	item.Reason = reason
	r.preview.Items = append(r.preview.Items, item)
}

func (r *repairSnapshot) usable(gid int64) bool {
	g, ok := r.groups[gid]
	return ok && !r.shared[gid] && strings.EqualFold(g.Platform, r.mapping.Platform) && strings.EqualFold(g.Status, "active")
}

type repairKey struct {
	ID, Group int64
	Status    string
}

func repairKeys(keys []relay.APIKey, uid, src, dst int64) ([]repairKey, []int64, bool) {
	safe := []repairKey{}
	moved := []int64{}
	seen := map[int64]bool{}
	for _, k := range keys {
		gid := apiKeyGroupID(k)
		if gid != dst && (src == 0 || gid != src) {
			continue
		}
		if k.ID <= 0 || k.UserID != uid || seen[k.ID] {
			return nil, nil, false
		}
		seen[k.ID] = true
		safe = append(safe, repairKey{k.ID, gid, k.Status})
		if gid == src {
			if !strings.EqualFold(k.Status, "active") {
				return nil, nil, false
			}
			moved = append(moved, k.ID)
		}
	}
	sort.Slice(safe, func(i, j int) bool { return safe[i].ID < safe[j].ID })
	slices.Sort(moved)
	return safe, moved, true
}

// Frozen in the operation journal. Recovery may only continue these changes,
// never infer a new deletion from the latest membership.
type repairGuard struct {
	Target       int64
	Source       int64
	BeforeTarget relay.ReviewedSubscription
	BeforeSource relay.ReviewedSubscription
	Keys         []repairKey
}

func (r *repairSnapshot) inspectMember(ctx context.Context, base MappingRepairItem, extra []int64, now time.Time) error {
	lister, ok := r.provider.(relay.UserSubscriptionLister)
	if !ok {
		return fmt.Errorf("cannot read subscriptions")
	}
	uid := base.RelayUserID
	subs, err := lister.ListUserSubscriptions(ctx, uid)
	if err != nil {
		return &InspectionReadError{collection: "个人订阅", cause: err}
	}
	target, ok := relay.ReviewSubscription(subs, uid, base.TargetGroupID, now)
	if !ok || !r.usable(base.TargetGroupID) {
		r.block(base, "目标组不可用、由多方案共用，或已有到期、暂停等异常订阅。请先核对分组与订阅状态。")
		return nil
	}
	if (target.ID != 0) != base.TargetActive {
		return ErrStaleRepair
	}
	keys, err := r.provider.ListUserAPIKeys(ctx, uid)
	if err != nil {
		return &InspectionReadError{collection: "成员 API Key", cause: err}
	}
	for _, src := range extra {
		i := base
		i.SourceGroupID = src
		i.SourceGroupName = r.groups[src].Name
		guard := repairGuard{Target: i.TargetGroupID, Source: src, BeforeTarget: target}
		i.Action = "add"
		if src > 0 {
			sub, valid := relay.ReviewSubscription(subs, uid, src, now)
			if !valid || sub.ID == 0 || !r.usable(src) {
				r.block(i, "来源组不可用、由多方案共用或订阅不唯一，请先核对。")
				continue
			}
			if _, ok := r.provider.(reviewedSubscriptionRemover); !ok {
				r.block(i, "当前 Relay 不支持按已核对的订阅编号取消。")
				continue
			}
			guard.BeforeSource = sub
			i.SubscriptionID = sub.ID
			i.Action = "move"
			if i.TargetActive {
				i.Action = "remove"
			}
		}
		safe, moved, valid := repairKeys(keys, uid, src, i.TargetGroupID)
		if !valid {
			r.block(i, "存在无法安全迁移的 Key，请先核对 Key 归属和状态。")
			continue
		}
		if len(moved) > 0 {
			if _, ok := r.provider.(relay.APIKeyGroupBinder); !ok {
				r.block(i, "当前 Relay 无法迁移 Key。")
				continue
			}
		}
		if !i.TargetActive {
			if _, ok := r.provider.(repairSubscriptionCreator); !ok {
				r.block(i, "当前 Relay 无法新增订阅。")
				continue
			}
		}
		guard.Keys = safe
		i.guard = guard
		i.APIKeyIDs = moved
		i.ID = jsonFingerprint([]any{i, guard})
		r.preview.Items = append(r.preview.Items, i)
	}
	return nil
}

func (r *repairSnapshot) selectItems(req MappingRepairRequest) ([]MappingRepairItem, error) {
	if req.InitiatedByUserID <= 0 || strings.TrimSpace(req.OperationKey) == "" || len(req.OperationKey) > 120 || len(req.ItemIDs) == 0 {
		return nil, ErrInvalidRepair
	}
	if req.ExpectedRelationshipFingerprint != r.preview.RelationshipFingerprint {
		return nil, ErrStaleRepair
	}
	selected := map[string]bool{}
	for _, id := range req.ItemIDs {
		selected[id] = true
	}
	var items []MappingRepairItem
	for _, i := range r.preview.Items {
		if selected[i.ID] && i.Action != "blocked" {
			items = append(items, i)
		}
	}
	if len(items) != len(req.ItemIDs) {
		return nil, ErrInvalidRepair
	}
	return items, nil
}

func repairSteps(items []MappingRepairItem) []durableStepPlan {
	var adds, moves, drops []durableStepPlan
	adding := map[int]bool{}
	for _, i := range items {
		step := func(action, kind string, group int64, expected map[string]any) durableStepPlan {
			expected["repair"] = jsonObject(i.guard)
			return durableStepPlan{Key: fmt.Sprintf("repair:%d:%s:%d", i.UserID, action, i.SourceGroupID), LocalUserID: i.UserID, RelayUserID: i.RelayUserID, Action: action, RelationshipType: kind, Direction: relationshipoperationstep.DirectionTarget, TargetGroupID: group, ExpectedResult: expected, ResumeSupported: true}
		}
		if !i.TargetActive && !adding[i.UserID] {
			adds = append(adds, step("add", "subscription", i.TargetGroupID, map[string]any{"target_active": true, "baseline_active": false}))
			adding[i.UserID] = true
		}
		if len(i.APIKeyIDs) > 0 {
			move := step("move", "api_keys", i.TargetGroupID, map[string]any{"target_group_id": i.TargetGroupID, "baseline_group_id": i.SourceGroupID})
			move.SourceGroupID = i.SourceGroupID
			move.ReviewedResourceIDs = i.APIKeyIDs
			moves = append(moves, move)
		}
		if i.SourceGroupID > 0 {
			drop := step("remove", "subscription", i.SourceGroupID, map[string]any{"target_active": false, "baseline_active": true})
			drop.ReviewedResourceIDs = []int64{i.SubscriptionID}
			drops = append(drops, drop)
		}
	}
	return append(append(adds, moves...), drops...)
}

func (s *Service) ExecuteMappingRepair(ctx context.Context, id int, req MappingRepairRequest) (*MappingRepairResult, error) {
	ctx, cancel := OperationContext(ctx)
	defer cancel()
	r, err := s.repairSnapshot(ctx, id)
	if err != nil {
		return nil, err
	}
	items, err := r.selectItems(req)
	if err != nil {
		return nil, err
	}
	m := r.mapping
	plan := &Plan{MappingID: id, ProviderID: m.ProviderID, Platform: m.Platform, RelationshipFingerprint: r.preview.RelationshipFingerprint, RepairItems: items}
	tx, err := s.client.Tx(ctx)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback()
	exe, err := persistDurableExecution(ctx, tx.Client(), []Mapping{m}, plan, ExecuteRequest{InitiatedByUserID: req.InitiatedByUserID, OperationKey: req.OperationKey}, repairSteps(items))
	if err != nil {
		return nil, err
	}
	current, err := tx.RelayGroupMapping.Get(ctx, id)
	if err != nil {
		return nil, err
	}
	if current.BaselineRevision != m.BaselineRevision || !current.UpdatedAt.Equal(m.UpdatedAt) || current.Status != "active" {
		return nil, ErrStaleRepair
	}
	if err := tx.Commit(); err != nil {
		return nil, err
	}
	exe.client = s.client
	defer exe.interrupt(ctx)
	defer s.invalidateProviderFacts(ctx, m.ProviderID, m.Platform)
	if err = exe.dispatch(ctx); err != nil {
		return nil, err
	}
	if err = s.verifyInitialOperationSteps(ctx, r.provider, exe, m.Platform, nil); err != nil {
		// Once dispatched, earlier steps may already have written. Never report
		// a no-write preview conflict or invite a blind retry.
		return nil, fmt.Errorf("repair %d interrupted: %v", exe.operationID, err)
	}
	result := &MappingRepairResult{MappingID: id, OperationID: exe.operationID, Applied: len(items)}
	closeCtx := context.WithoutCancel(ctx)
	done, err := s.client.Tx(closeCtx)
	if err != nil {
		return nil, err
	}
	defer done.Rollback()
	if err = exe.finishApplied(closeCtx, done.Client(), jsonObject(result), s.currentTime()); err != nil {
		return nil, err
	}
	if err = done.Commit(); err != nil {
		return nil, err
	}
	exe.finished = true
	return result, nil
}

// Recheck before each irreversible step, including after an interruption. A
// newly created source subscription or an unreviewed Key must never be used.
func (s *Service) reconcileRepairStep(ctx context.Context, p relay.Provider, step *ent.RelationshipOperationStep, platform string, previewOnly bool) (map[string]any, error) {
	raw, ok := step.ExpectedResult["repair"].(map[string]any)
	var g repairGuard
	if !ok || decodeJSONMap(raw, &g) != nil || g.Target <= 0 || g.Source == g.Target {
		return nil, ErrInvalidRepair
	}
	if err := s.checkRepairScope(ctx, p, step, platform, g); err != nil {
		return nil, err
	}
	uid := int64PointerValue(step.RelayUserID)
	reader, ok := p.(relay.UserSubscriptionLister)
	if !ok {
		return nil, ErrInvalidRepair
	}
	list, err := reader.ListUserSubscriptions(ctx, uid)
	if err != nil {
		return nil, err
	}
	now := s.currentTime()
	dst, ok := relay.ReviewSubscription(list, uid, g.Target, now)
	if !ok || (g.BeforeTarget.ID > 0 && dst != g.BeforeTarget) {
		return nil, ErrStaleRepair
	}
	var src relay.ReviewedSubscription
	if g.Source > 0 {
		src, ok = relay.ReviewSubscription(list, uid, g.Source, now)
		if !ok || (src.ID != 0 && src != g.BeforeSource) {
			return nil, ErrStaleRepair
		}
	}
	keys, err := p.ListUserAPIKeys(ctx, uid)
	if err != nil {
		return nil, err
	}
	safe, moves, valid := repairKeys(keys, uid, g.Source, g.Target)
	if !valid {
		return nil, ErrStaleRepair
	}
	// Other selected sources may already have moved Keys to the target. Only
	// allow the exact reviewed source IDs to be moved or cancelled.
	byID := map[int64]repairKey{}
	for _, k := range safe {
		byID[k.ID] = k
	}
	reviewed := map[int64]bool{}
	for _, k := range g.Keys {
		current, ok := byID[k.ID]
		if !ok || current.Status != k.Status || (current.Group != k.Group && current.Group != g.Target) {
			return nil, ErrStaleRepair
		}
		if k.Group == g.Source {
			reviewed[k.ID] = true
		}
	}
	for _, id := range moves {
		if !reviewed[id] {
			return nil, ErrStaleRepair
		}
	}
	if g.BeforeTarget.ID == 0 {
		// All selected sources for this user share one reviewed destination. Only
		// the add step can create it. A later step has to find its verified ID.
		add, err := s.client.RelationshipOperationStep.Query().Where(
			relationshipoperationstep.OperationIDEQ(step.OperationID),
			relationshipoperationstep.RelayUserIDEQ(uid),
			relationshipoperationstep.ActionEQ("add"),
			relationshipoperationstep.TargetGroupIDEQ(g.Target)).Only(ctx)
		if err != nil {
			return nil, err
		}
		if prior, ok := int64Evidence(add.LatestVerifiedEffect, "subscription_id"); ok {
			if prior != dst.ID || stringValue(add.LatestVerifiedEffect["expiry"]) != dst.Expiry {
				return nil, ErrStaleRepair
			}
		} else if dst.ID != 0 || (!previewOnly && step.Action != "add") {
			// We cannot prove who created this subscription. Never remove a source
			// using an unrelated replacement as the destination.
			return nil, ErrStaleRepair
		}
	}
	if dst.ID == 0 && g.Source > 0 && src.ID == 0 {
		return nil, ErrStaleRepair
	}
	if previewOnly {
		return map[string]any{"target": dst, "source": src, "keys": safe}, nil
	}
	if step.Action == "add" {
		if dst.ID == 0 {
			writer, ok := p.(repairSubscriptionCreator)
			if !ok {
				return nil, ErrInvalidRepair
			}
			key := fmt.Sprintf("ae-repair-%d-%d-%d", step.OperationID, uid, g.Target)
			if err = writer.CreateRepairSubscription(ctx, uid, g.Target, defaultValidityDays, key); err != nil {
				return nil, err
			}
			after, readErr := reader.ListUserSubscriptions(ctx, uid)
			if readErr != nil {
				return nil, readErr
			}
			dst, ok = relay.ReviewSubscription(after, uid, g.Target, s.currentTime())
			if !ok || dst.ID == 0 {
				return nil, fmt.Errorf("cannot verify created subscription")
			}
		}
		return map[string]any{"relay_user_id": uid, "group_id": g.Target, "active": true, "subscription_id": dst.ID, "expiry": dst.Expiry}, nil
	}
	if dst.ID == 0 {
		return nil, ErrStaleRepair
	}
	if step.RelationshipType == "api_keys" {
		if src.ID == 0 && len(moves) > 0 {
			return nil, ErrStaleRepair
		}
		return recoverAPIKeyStep(ctx, p, step, "target", nil)
	}
	if step.Action != "remove" || g.Source <= 0 || len(moves) > 0 || g.BeforeSource.ID == 0 {
		return nil, ErrStaleRepair
	}
	if src.ID > 0 {
		writer, ok := p.(reviewedSubscriptionRemover)
		if !ok {
			return nil, ErrInvalidRepair
		}
		if err = writer.RemoveReviewedSubscription(ctx, uid, src, dst); err != nil {
			return nil, err
		}
		list, err = reader.ListUserSubscriptions(ctx, uid)
		if err != nil {
			return nil, err
		}
		current, ok := relay.ReviewSubscription(list, uid, g.Target, s.currentTime())
		left, clean := relay.ReviewSubscription(list, uid, g.Source, s.currentTime())
		if !ok || current != dst || !clean || left.ID != 0 {
			return nil, fmt.Errorf("repair subscription readback did not match")
		}
	}
	return map[string]any{"relay_user_id": uid, "group_id": g.Source, "active": false, "subscription_id": g.BeforeSource.ID}, nil
}

func (s *Service) checkRepairScope(ctx context.Context, p relay.Provider, step *ent.RelationshipOperationStep, platform string, g repairGuard) error {
	owner, err := s.client.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.OperationIDEQ(step.OperationID), relationshipoperationmapping.ActiveEQ(true)).Only(ctx)
	if err != nil {
		return err
	}
	row, err := s.client.RelayGroupMapping.Get(ctx, owner.MappingID)
	if err != nil {
		return err
	}
	uid, rid := intPointerValue(step.LocalUserID), int64PointerValue(step.RelayUserID)
	if row.BaselineRevision != owner.BaselineRevision || row.MemberAssignments[strconv.Itoa(uid)] != g.Target || row.Status != "active" || !strings.EqualFold(row.Platform, platform) {
		return ErrStaleRepair
	}
	local, err := s.client.User.Get(ctx, uid)
	if err != nil {
		return err
	}
	org, err := loadOrganizationAccountRelayUserIDs(ctx, s.client)
	if err != nil {
		return err
	}
	if _, team := org[rid]; team || local.RelayUserID == nil || int64(*local.RelayUserID) != rid {
		return ErrStaleRepair
	}
	n, err := s.client.User.Query().Where(user.RelayUserIDEQ(int(rid))).Count(ctx)
	if err != nil {
		return err
	}
	disabled, err := adminuseraccess.OffboardingFactsForUsers(ctx, s.client, []int{uid})
	if err != nil {
		return err
	}
	if n != 1 || adminuseraccess.Disabled(local, disabled[uid].Succeeded) {
		return ErrStaleRepair
	}
	if row.AccountManagementInitialized {
		populated, err := repairPools(ctx, p, mappingFromEnt(row))
		if err != nil {
			return err
		}
		if !populated[g.Target] {
			return ErrStaleRepair
		}
	}
	remote, err := p.GetUser(ctx, rid)
	if err != nil {
		return err
	}
	if !sameRelayIdentity(local.Username, local.Email, rid, remote) || !strings.EqualFold(remote.Status, "active") {
		return ErrStaleRepair
	}
	groups, ok := p.(relay.GroupReader)
	if !ok {
		return ErrInvalidRepair
	}
	others, err := s.client.RelayGroupMapping.Query().Where(relaygroupmapping.ProviderIDEQ(row.ProviderID), relaygroupmapping.IDNEQ(row.ID)).All(ctx)
	if err != nil {
		return err
	}
	for _, m := range others {
		if _, present := m.MemberAssignments[strconv.Itoa(uid)]; present && strings.EqualFold(m.Platform, row.Platform) {
			return ErrStaleRepair
		}
	}
	for _, gid := range []int64{g.Target, g.Source} {
		if gid == 0 {
			continue
		}
		if !slices.Contains(row.GroupIds, gid) {
			return ErrStaleRepair
		}
		for _, m := range others {
			if slices.Contains(m.GroupIds, gid) {
				return ErrStaleRepair
			}
		}
		group, err := groups.GetGroup(ctx, gid)
		if err != nil {
			return err
		}
		if group == nil || group.ID != gid || !strings.EqualFold(group.Status, "active") || !strings.EqualFold(group.Platform, platform) {
			return ErrStaleRepair
		}
	}
	return nil
}

func relayBindingCounts(ctx context.Context, client *ent.Client) (map[int64]int, error) {
	rows, err := client.User.Query().Where(user.RelayUserIDNotNil()).Select(user.FieldRelayUserID).All(ctx)
	if err != nil {
		return nil, err
	}
	counts := map[int64]int{}
	for _, u := range rows {
		if u.RelayUserID != nil {
			counts[int64(*u.RelayUserID)]++
		}
	}
	return counts, nil
}

func repairPools(ctx context.Context, p relay.Provider, m Mapping) (map[int64]bool, error) {
	reader, ok := p.(relay.AccountRelationshipReader)
	if !ok {
		return nil, fmt.Errorf("account relationship readback unavailable")
	}
	accounts, err := reader.ListAccountsForPlatform(ctx, m.Platform)
	if err != nil {
		return nil, err
	}
	populated := map[int64]bool{}
	for _, pool := range accountPools(m, accounts) {
		populated[pool.TargetGroupID] = len(pool.Current) > 0
	}
	return populated, nil
}
