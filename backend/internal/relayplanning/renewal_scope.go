package relayplanning

import (
	"context"
	"fmt"
	"slices"
	"strconv"
	"strings"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/ent/relaygroupmapping"
	"github.com/ai-efficiency/backend/internal/adminuseraccess"
	"github.com/ai-efficiency/backend/internal/relay"
)

// An operation owns its whole mapping. Never turn an in-progress change into
// an apparently healthy subset just because the upstream reads succeeded.
func (s *Service) checkRenewalOwnership(ctx context.Context, row *ent.RelayGroupMapping) error {
	if err := blockUnrelatedLegacyMutation(row); err != nil {
		return err
	}
	if row.Status != "active" {
		return fmt.Errorf("方案当前不可续期")
	}
	busy, err := s.client.RelationshipOperationMapping.Query().Where(relationshipoperationmapping.MappingIDEQ(row.ID), relationshipoperationmapping.ActiveEQ(true)).Exist(ctx)
	if err != nil {
		return fmt.Errorf("read active mapping operations: %w", err)
	}
	if busy {
		return &ActiveRelationshipOperationError{MappingID: row.ID}
	}
	return nil
}

// A stale identity, another mapping's assignment, or an unavailable target
// can block one member without changing the action for other members.
func (s *Service) renewalBlocks(ctx context.Context, row *ent.RelayGroupMapping, ids []int, locals map[int]*ent.User, groups map[int64]relay.Group, snapshot *providerRelationshipSnapshot) (map[int]string, error) {
	offboard, err := adminuseraccess.OffboardingFactsForUsers(ctx, s.client, ids)
	if err != nil {
		return nil, err
	}
	bindings, err := relayBindingCounts(ctx, s.client)
	if err != nil {
		return nil, err
	}
	teams, err := loadOrganizationAccountRelayUserIDs(ctx, s.client)
	if err != nil {
		return nil, err
	}
	others, err := s.client.RelayGroupMapping.Query().Where(relaygroupmapping.ProviderIDEQ(row.ProviderID), relaygroupmapping.IDNEQ(row.ID)).Select(relaygroupmapping.FieldGroupIds, relaygroupmapping.FieldPlatform, relaygroupmapping.FieldMemberAssignments).All(ctx)
	if err != nil {
		return nil, err
	}
	shared := map[int64]bool{}
	conflicts := map[string]bool{}
	for _, other := range others {
		for _, group := range other.GroupIds {
			shared[group] = true
		}
		if strings.EqualFold(other.Platform, row.Platform) {
			for id := range other.MemberAssignments {
				conflicts[id] = true
			}
		}
	}
	remoteCounts := map[int64]int{}
	for _, r := range snapshot.relationships {
		remoteCounts[r.User.ID]++
	}
	blocked := make(map[int]string)
	for _, id := range ids {
		local := locals[id]
		if local == nil || local.RelayUserID == nil || *local.RelayUserID <= 0 {
			blocked[id] = "缺少 Relay 身份，请先核对账号绑定。"
			continue
		}
		rid := int64(*local.RelayUserID)
		remote := snapshot.byUserID[rid].User
		_, team := teams[rid]
		target := row.MemberAssignments[strconv.Itoa(id)]
		g := groups[target]
		switch {
		case remoteCounts[rid] != 1 || bindings[rid] != 1 || team || !sameRelayIdentity(local.Username, local.Email, rid, &remote):
			blocked[id] = "无法确认个人账号归属，请先核对 Relay 身份。"
		case conflicts[strconv.Itoa(id)]:
			blocked[id] = "成员同时分配在其他方案，请先核对归属。"
		case adminuseraccess.Disabled(local, offboard[id].Succeeded) || !strings.EqualFold(remote.Status, "active"):
			blocked[id] = "成员已停用或状态未知，无法续期。"
		case !slices.Contains(row.GroupIds, target) || shared[target] || g.ID <= 0 || !strings.EqualFold(g.Status, "active") || !strings.EqualFold(strings.TrimSpace(g.Platform), strings.TrimSpace(row.Platform)):
			blocked[id] = "目标分组不可用或由多个方案共用，请先核对分组。"
		}
	}
	return blocked, nil
}

func renewalSubscriptionBlock(expected *relay.UserSubscription, member MappingRenewalMember, groupIDs []int64) string {
	if expected == nil {
		return "缺少目标订阅，请先修复分组关系。"
	}
	if expected.ID <= 0 || expected.UserID != member.RelayUserID || (expected.Group != nil && expected.Group.ID > 0 && expected.Group.ID != expected.GroupID) {
		return "无法核实订阅编号或归属。"
	}
	// Use Relay's active flag just like ActiveSubscriptionGroupIDs, even
	// when an extra subscription's expiry is missing or contradictory.
	seenTarget := false
	for _, sub := range member.subscriptions {
		if sub.GroupID == expected.GroupID {
			if seenTarget {
				return "目标分组存在重复订阅，请先核对。"
			}
			seenTarget = true
			continue
		}
		if !slices.Contains(groupIDs, sub.GroupID) {
			continue
		}
		switch strings.ToLower(strings.TrimSpace(sub.Status)) {
		case "expired", "suspended":
			continue
		case "active":
			return "本方案内存在额外订阅，请先修复分组关系。"
		default:
			return "本方案内其他订阅状态未知，请先核对。"
		}
	}
	switch strings.ToLower(strings.TrimSpace(expected.Status)) {
	case "suspended":
		return "订阅已暂停，保持原状。"
	case "active", "expired":
		if member.Status == "unknown" {
			return "订阅有效期未知或与状态不符，无法续期。"
		}
	default:
		return "订阅状态未知，无法续期。"
	}
	return ""
}
