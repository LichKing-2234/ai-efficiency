package relayplanning

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"time"

	entsql "entgo.io/ent/dialect/sql"
	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/predicate"
	"github.com/ai-efficiency/backend/ent/relationshipoperation"
	"github.com/ai-efficiency/backend/ent/relationshipoperationattempt"
	"github.com/ai-efficiency/backend/ent/relationshipoperationmapping"
	"github.com/ai-efficiency/backend/ent/relationshipoperationstep"
	"github.com/ai-efficiency/backend/ent/relaygroupmapping"
	"github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/google/uuid"
)

const firstJoinAction = "representative_first_join"
const firstJoinStep = "representative:first-join"
const firstJoinDenial = "representative_first_join_not_admitted"

var (
	ErrFirstJoinInvalid     = errors.New("enter an exact AE email or local user ID")
	ErrFirstJoinUnavailable = errors.New("employee is unavailable for first assignment")
	ErrFirstJoinAssigned    = errors.New("employee is already assigned or has a pending assignment")
	ErrFirstJoinChanged     = errors.New("the reviewed membership changed; review again")
	ErrFirstJoinReadUnknown = errors.New("the target subscription could not be verified")
	ErrFirstJoinNotAdmitted = errors.New("the reviewed first join was not admitted")
	ErrFirstJoinDisabled    = errors.New("representative first assignment is not enabled")
)

func (s *Service) WithRepresentativeFirstJoin(enabled bool, previewSecret string) *Service {
	s.firstJoinPreviewSecret = strings.TrimSpace(previewSecret)
	s.representativeFirstJoinEnabled = enabled && s.firstJoinPreviewSecret != ""
	return s
}

type FirstJoinPreview struct {
	OperationKey string `json:"operation_key,omitempty"`
	UserID       int    `json:"user_id"`
	Username     string `json:"username"`
	GroupName    string `json:"group_name"`
	Subscription string `json:"subscription"`
	Fingerprint  string `json:"fingerprint"`
}

type FirstJoinResult struct {
	OperationKey string `json:"operation_key"`
	Status       string `json:"status"`
}

type firstJoinIntent struct {
	LocalIdentity     string
	UserID            int
	RelayUserID       int64
	ActorID           int
	ProviderID        int
	Platform          string
	ProviderVersion   int64
	MappingID         int
	MappingRevision   int64
	GroupID           int64
	GroupName         string
	SubscriptionID    int64
	SubscriptionStart time.Time
	SubscriptionEnd   time.Time
}

type firstJoinSubscriptionReader interface {
	ReadUserSubscriptionsForFirstJoin(context.Context, int64) ([]relay.UserSubscription, error)
}

func memberOperationPending(ctx context.Context, client *ent.Client, userIDs []int, firstOnly bool) (bool, error) {
	nonterminal := relationshipoperation.LifecycleNotIn(relationshipoperation.LifecycleApplied, relationshipoperation.LifecycleRestored)
	predicates := []predicate.RelationshipOperationStep{
		relationshipoperationstep.LocalUserIDIn(userIDs...),
		relationshipoperationstep.RelationshipTypeEQ("managed_member"),
		relationshipoperationstep.HasOperationWith(nonterminal),
	}
	if firstOnly {
		predicates = append(predicates, relationshipoperationstep.ActionEQ(firstJoinAction))
	}
	return client.RelationshipOperationStep.Query().Where(predicates...).Exist(ctx)
}

func checkFirstJoinMember(ctx context.Context, client *ent.Client, userID int) error {
	key := strconv.Itoa(userID)
	stateKey := "member:" + key
	present, err := client.RelayGroupMapping.Query().Where(func(s *entsql.Selector) {
		s.Where(entsql.P(func(b *entsql.Builder) {
			b.WriteString("(jsonb_exists(").Ident(s.C(relaygroupmapping.FieldMemberAssignments)).WriteString("::jsonb, ").Arg(key).
				WriteString(") OR jsonb_exists(").Ident(s.C(relaygroupmapping.FieldOperationState)).WriteString("::jsonb, ").Arg(stateKey).WriteString("))")
		}))
	}).Select(relaygroupmapping.FieldID, relaygroupmapping.FieldMemberAssignments, relaygroupmapping.FieldOperationState).All(ctx)
	if err != nil {
		return err
	}
	for _, m := range present {
		if m.MemberAssignments[key] > 0 {
			return ErrFirstJoinAssigned
		}
		if !operationEntryFailed(m.OperationState[stateKey]) {
			continue
		}
		settled, err := legacyMemberRetrySettled(ctx, client, m, userID, stateKey)
		if err != nil {
			return err
		}
		if !settled {
			return ErrFirstJoinAssigned
		}
	}
	return nil
}

// Older exact migrations leave the historical failure JSON in the Mapping.
// Only the verified terminal receipt for that same legacy member intent can
// supersede it. The original state remains available to administrators.
func legacyMemberRetrySettled(ctx context.Context, client *ent.Client, mapping *ent.RelayGroupMapping, userID int, stateKey string) (bool, error) {
	intentHash := mapping.OperationState["operation"]["intent_hash"]
	stepIdentity := mapping.OperationState[stateKey]["step_identity"]
	settledKey := mapping.OperationState[stateKey]["settled_legacy_operation"]
	if settledKey == "" && intentHash == "" {
		// Previously promoted rows may only retain the successful operation key.
		settledKey = mapping.OperationState["operation"]["key"]
	}
	if (intentHash == "" && settledKey == "") || stepIdentity == "" {
		return false, nil
	}
	steps, err := client.RelationshipOperationStep.Query().Where(
		relationshipoperationstep.StepKeyEQ(fmt.Sprintf("legacy:member:%d:intent", userID)),
		relationshipoperationstep.LocalUserIDEQ(userID),
		relationshipoperationstep.RelationshipTypeEQ("managed_member"),
		relationshipoperationstep.LifecycleEQ(relationshipoperationstep.LifecycleReadbackVerified),
		relationshipoperationstep.HasOperationWith(
			relationshipoperation.OperationKeyHasPrefix(fmt.Sprintf("legacy-migration:%d:", mapping.ID)),
			relationshipoperation.LifecycleEQ(relationshipoperation.LifecycleApplied),
			relationshipoperation.HasMappingsWith(relationshipoperationmapping.MappingIDEQ(mapping.ID),
				relationshipoperationmapping.ActiveEQ(false)),
		),
	).WithOperation().All(ctx)
	if err != nil {
		return false, err
	}
	for _, step := range steps {
		op := step.Edges.Operation
		if op == nil || stringValue(op.TerminalResult["direction"]) != string(RecoveryResume) ||
			stringValue(step.LatestVerifiedEffect["direction"]) != string(RecoveryResume) ||
			intValue(step.LatestVerifiedEffect["local_user_id"]) != userID ||
			stringValue(step.LatestVerifiedEffect["action"]) != step.Action {
			continue
		}
		var original struct {
			Mappings []Mapping `json:"mappings"`
		}
		if err := decodeJSONMap(op.BaselineSnapshot, &original); err != nil {
			return false, fmt.Errorf("read legacy member retry evidence: %w", err)
		}
		for _, before := range original.Mappings {
			sameOperation := before.OperationState["operation"]["intent_hash"] != "" &&
				((settledKey != "" && op.OperationKey == settledKey) ||
					(settledKey == "" && before.OperationState["operation"]["intent_hash"] == intentHash))
			if sameOperation && before.ID == mapping.ID &&
				before.OperationState[stateKey]["step_identity"] == stepIdentity {
				return true, nil
			}
		}
	}
	return false, nil
}

func guardMemberAssignmentAdmission(ctx context.Context, client *ent.Client, plan *Plan, req ExecuteRequest, steps []durableStepPlan) error {
	ids := make([]int, 0, len(steps))
	affected := make([]int, 0, len(steps))
	ordinary := make([]int, 0)
	var target *relationshipMappingFact
	for i := range plan.relationshipSnapshot.Mappings {
		if plan.relationshipSnapshot.Mappings[i].ID == plan.MappingID {
			target = &plan.relationshipSnapshot.Mappings[i]
			break
		}
	}
	for _, step := range steps {
		if step.RelationshipType != "managed_member" || step.LocalUserID <= 0 {
			continue
		}
		affected = append(affected, step.LocalUserID)
		if (step.Action == "add" || step.Action == "move") && !boolValue(step.ExpectedResult["additionally"]) &&
			int64Value(step.ExpectedResult["from_mapping_id"]) == 0 && mappingMemberGroup(target, step.LocalUserID) == 0 {
			ordinary = append(ordinary, step.LocalUserID)
		}
	}
	ids = append(ids, affected...)
	for _, member := range plan.relationshipSnapshot.Users {
		if member.LocalUserID > 0 {
			ids = append(ids, member.LocalUserID)
		}
	}
	if req.RequireCurrentAdmin {
		ids = append(ids, req.InitiatedByUserID)
	}
	if len(ids) > 0 {
		if err := client.LockRelayMembers(ctx, ids...); err != nil {
			return fmt.Errorf("lock Relay planning members: %w", err)
		}
	}
	if len(affected) == 0 {
		return nil
	}

	firstOnly := plan.RepresentativeFirstJoin == nil
	if !firstOnly {
		if err := checkFirstJoinMember(ctx, client, plan.RepresentativeFirstJoin.UserID); err != nil {
			return err
		}
	}
	busy, err := memberOperationPending(ctx, client, affected, firstOnly)
	if err != nil {
		return err
	}
	if busy {
		return ErrFirstJoinAssigned
	}
	if req.legacyMemberAdmission {
		ordinary = affected
	}
	if !firstOnly || len(ordinary) == 0 {
		return nil
	}
	completed, err := client.RelationshipOperationStep.Query().Where(
		relationshipoperationstep.LocalUserIDIn(ordinary...), relationshipoperationstep.ActionEQ(firstJoinAction),
		relationshipoperationstep.HasOperationWith(relationshipoperation.LifecycleEQ(relationshipoperation.LifecycleApplied)),
	).Select(relationshipoperationstep.FieldLocalUserID).All(ctx)
	if err != nil {
		return err
	}
	for _, step := range completed {
		if req.legacyMemberAdmission {
			return &LegacyOperationConflictError{Reason: "member_first_join_already_completed"}
		}
		if err := checkFirstJoinMember(ctx, client, *step.LocalUserID); err != nil {
			return err
		}
	}
	return nil
}

func firstJoinLookup(query string) ([]predicate.User, error) {
	query = strings.TrimSpace(query)
	if id, err := strconv.Atoi(query); err == nil && id > 0 {
		return []predicate.User{user.IDEQ(id)}, nil
	}
	if len(query) > 254 || strings.Count(query, "@") != 1 || strings.ContainsAny(query, " \t\r\n") ||
		strings.HasPrefix(query, "@") || strings.HasSuffix(query, "@") {
		return nil, ErrFirstJoinInvalid
	}
	return []predicate.User{user.EmailEqualFold(query)}, nil
}

func findFirstJoinUser(ctx context.Context, client *ent.Client, predicates ...predicate.User) (*ent.User, error) {
	member, err := client.User.Query().Where(predicates...).Only(ctx)
	switch {
	case ent.IsNotFound(err), ent.IsNotSingular(err):
		return nil, ErrFirstJoinUnavailable
	case err != nil:
		return nil, err
	case member.RelayUserID == nil || *member.RelayUserID <= 0 || member.RelayDisabledAt != nil || member.DirectoryAbsentSince != nil:
		return nil, ErrFirstJoinUnavailable
	}
	ambiguous, err := client.User.Query().Where(user.IDNEQ(member.ID),
		user.Or(user.EmailEqualFold(member.Email), user.RelayUserIDEQ(*member.RelayUserID))).Exist(ctx)
	if err != nil {
		return nil, err
	}
	if ambiguous {
		return nil, ErrFirstJoinUnavailable
	}
	return member, nil
}

func (s *Service) firstJoinGroup(ctx context.Context, req RepresentativeAccountPoolRequest) (*representativePoolFacts, error) {
	facts, err := s.readRepresentativeRelayFacts(ctx, req, false)
	if err != nil {
		return nil, err
	}
	reader, ok := facts.provider.(relay.GroupReader)
	if !ok {
		return nil, ErrFirstJoinReadUnknown
	}
	target, err := reader.GetGroup(ctx, req.GroupID)
	if err != nil {
		return nil, ErrFirstJoinReadUnknown
	}
	if target == nil || target.ID != req.GroupID || !sameAccountPlatform(target.Platform, facts.row.Platform) ||
		target.Status != "active" || target.SubscriptionType != "subscription" {
		return nil, ErrRepresentativeAccountScope
	}
	facts.target = *target
	return facts, nil
}

func readFirstJoinSubscription(ctx context.Context, provider relay.Provider, member *ent.User, groupID int64, currentTime func() time.Time) (*relay.UserSubscription, string, error) {
	relayID := int64(*member.RelayUserID)
	upstream, err := provider.GetUser(ctx, relayID)
	if err != nil {
		return nil, "", ErrFirstJoinReadUnknown
	}
	if upstream == nil || upstream.ID != relayID || strings.TrimSpace(upstream.Email) == "" ||
		!strings.EqualFold(strings.TrimSpace(member.Email), strings.TrimSpace(upstream.Email)) {
		return nil, "", ErrFirstJoinUnavailable
	}
	switch strings.ToLower(strings.TrimSpace(upstream.Status)) {
	case "active":
	case "disabled", "inactive", "suspended":
		return nil, "", ErrFirstJoinUnavailable
	default:
		return nil, "", ErrFirstJoinReadUnknown
	}
	reader, ok := provider.(firstJoinSubscriptionReader)
	if !ok {
		return nil, "", ErrFirstJoinReadUnknown
	}
	list, err := reader.ReadUserSubscriptionsForFirstJoin(ctx, relayID)
	if err != nil || list == nil {
		return nil, "", ErrFirstJoinReadUnknown
	}
	now := currentTime()
	var target *relay.UserSubscription
	for i := range list {
		item := &list[i]
		if item.UserID != relayID || item.GroupID <= 0 || item.ID <= 0 ||
			(item.Group != nil && item.Group.ID != item.GroupID) {
			return nil, "", ErrFirstJoinReadUnknown
		}
		if item.GroupID == groupID {
			if target != nil {
				return nil, "", ErrFirstJoinReadUnknown
			}
			target = item
		}
	}
	switch {
	case target == nil:
		return nil, "missing", nil
	case target.Status == "active" && !target.ExpiresAt.IsZero() && target.ExpiresAt.After(now) &&
		!target.StartsAt.IsZero() && !target.StartsAt.After(now):
		return target, "reuse", nil
	case target.Status == "expired" || target.Status == "suspended" || target.Status == "revoked" ||
		(target.Status == "active" && !target.ExpiresAt.IsZero() && !target.ExpiresAt.After(now)):
		return target, "inactive", nil
	default:
		return nil, "", ErrFirstJoinReadUnknown
	}
}

func (s *Service) firstJoinReview(ctx context.Context, req RepresentativeAccountPoolRequest, predicates ...predicate.User) (FirstJoinPreview, *firstJoinIntent, *representativePoolFacts, error) {
	facts, err := s.firstJoinGroup(ctx, req)
	if err != nil {
		return FirstJoinPreview{}, nil, nil, err
	}
	member, err := findFirstJoinUser(ctx, s.client, predicates...)
	if err != nil {
		return FirstJoinPreview{}, nil, nil, err
	}
	if err := checkFirstJoinMember(ctx, s.client, member.ID); err != nil {
		return FirstJoinPreview{}, nil, nil, err
	}
	if busy, err := memberOperationPending(ctx, s.client, []int{member.ID}, false); err != nil {
		return FirstJoinPreview{}, nil, nil, err
	} else if busy {
		return FirstJoinPreview{}, nil, nil, ErrFirstJoinAssigned
	}

	sub, disposition, err := readFirstJoinSubscription(ctx, facts.provider, member, req.GroupID, s.currentTime)
	if err != nil {
		return FirstJoinPreview{}, nil, nil, err
	}
	if _, err := sameRepresentativeGroupPlan(ctx, s.client, req, facts); err != nil {
		return FirstJoinPreview{}, nil, nil, err
	}
	intent := &firstJoinIntent{
		LocalIdentity: reviewedLocalIdentity(member),
		UserID:        member.ID, RelayUserID: int64(*member.RelayUserID), ActorID: req.ActorID, GroupID: req.GroupID, GroupName: facts.target.Name,
		ProviderID: req.ProviderID, Platform: facts.row.Platform,
		ProviderVersion: facts.mappings.providerVersions[req.ProviderID], MappingID: facts.row.ID, MappingRevision: facts.row.BaselineRevision,
	}
	if sub != nil {
		intent.SubscriptionID, intent.SubscriptionStart, intent.SubscriptionEnd = sub.ID, sub.StartsAt, sub.ExpiresAt
	}
	preview := FirstJoinPreview{UserID: member.ID, Username: member.Username, GroupName: intent.GroupName, Subscription: disposition}
	if disposition == "reuse" {
		preview.Fingerprint = jsonFingerprint(intent)
	}
	return preview, intent, facts, nil
}

func (s *Service) PreviewFirstJoin(ctx context.Context, req RepresentativeAccountPoolRequest, query string) (FirstJoinPreview, error) {
	if !s.representativeFirstJoinEnabled {
		return FirstJoinPreview{}, ErrFirstJoinDisabled
	}
	predicates, err := firstJoinLookup(query)
	if err != nil {
		return FirstJoinPreview{}, err
	}
	preview, _, _, err := s.firstJoinReview(ctx, req, predicates...)
	if err != nil || preview.Fingerprint == "" {
		return preview, err
	}
	preview.OperationKey = uuid.NewString()
	key, err := firstJoinOperationKey(req, preview.OperationKey)
	if err != nil {
		return FirstJoinPreview{}, err
	}
	preview.Fingerprint = s.signFirstJoinPreview(key, preview.UserID, preview.Fingerprint)
	return preview, nil
}

func firstJoinOperationKey(req RepresentativeAccountPoolRequest, operationKey string) (string, error) {
	if id, err := uuid.Parse(operationKey); err != nil || id.String() != operationKey || id == uuid.Nil {
		return "", ErrFirstJoinInvalid
	}
	return fmt.Sprintf("representative-first-join:%d:%d:%d:%s", req.ActorID, req.ProviderID, req.GroupID, operationKey), nil
}

func (s *Service) FirstJoinReceipt(ctx context.Context, req RepresentativeAccountPoolRequest, operationKey string) (*FirstJoinResult, error) {
	// Observe the published grant and operation in one snapshot so a later
	// terminal receipt cannot be paired with authorization read before a revocation.
	tx, err := s.client.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelRepeatableRead, ReadOnly: true})
	if err != nil {
		return nil, fmt.Errorf("start first-join receipt snapshot: %w", err)
	}
	defer tx.Rollback()
	client := tx.Client()
	if _, err := firstJoinAuthorizedMapping(ctx, client, req); err != nil {
		return nil, err
	}
	key, err := firstJoinOperationKey(req, operationKey)
	if err != nil {
		return nil, err
	}
	op, err := client.RelationshipOperation.Query().Where(relationshipoperation.OperationKeyEQ(key),
		relationshipoperation.InitiatedByUserIDEQ(req.ActorID),
		relationshipoperation.HasStepsWith(relationshipoperationstep.ActionIn(firstJoinAction, firstJoinDenial))).Only(ctx)
	if err != nil {
		return nil, err
	}
	if !firstJoinReceiptTrusted(op) {
		return nil, ErrFirstJoinUnavailable
	}
	status := "pending"
	switch op.Lifecycle {
	case relationshipoperation.LifecycleApplied:
		status = "completed"
	case relationshipoperation.LifecycleRestored:
		status = "rejected"
		if stringValue(op.TerminalResult["status"]) == "not_admitted" {
			status = "not_admitted"
		}
	}
	if err := tx.Commit(); err != nil {
		return nil, fmt.Errorf("commit first-join receipt snapshot: %w", err)
	}
	return &FirstJoinResult{OperationKey: operationKey, Status: status}, nil
}

func firstJoinReceiptTrusted(op *ent.RelationshipOperation) bool {
	return stringValue(op.TerminalResult["status"]) != "not_admitted" || boolValue(op.TerminalResult["reviewed_preview"])
}

func firstJoinAuthorizedMapping(ctx context.Context, client *ent.Client, req RepresentativeAccountPoolRequest) (*ent.RelayGroupMapping, error) {
	scope, err := resolveRepresentativeGroups(ctx, client, req.ActorID, req.ProviderID)
	if err != nil {
		return nil, err
	}
	mapping := scope.mappings[representativeGroupKey{req.ProviderID, req.GroupID}]
	if mapping == nil {
		return nil, ErrRepresentativeAccountScope
	}
	return mapping, nil
}

func (s *Service) loadFirstJoinIntent(ctx context.Context, key string, userID int, fingerprint string) (*ent.RelationshipOperation, *firstJoinIntent, error) {
	op, err := s.client.RelationshipOperation.Query().Where(relationshipoperation.OperationKeyEQ(key),
		relationshipoperation.HasStepsWith(relationshipoperationstep.ActionIn(firstJoinAction, firstJoinDenial))).Only(ctx)
	if err != nil {
		return nil, nil, err
	}
	if !firstJoinReceiptTrusted(op) {
		return nil, nil, ErrFirstJoinUnavailable
	}
	var intent firstJoinIntent
	snapshot, _ := op.TargetSnapshot["representative_first_join"].(map[string]any)
	if err := decodeJSONMap(snapshot, &intent); err != nil || intent.UserID != userID || op.TargetFingerprint != fingerprint {
		return nil, nil, ErrFirstJoinUnavailable
	}
	return op, &intent, nil
}

func (s *Service) firstJoinAdmissionFailure(ctx context.Context, req RepresentativeAccountPoolRequest, operationKey, key string, userID int, fingerprint string, cause error) (*FirstJoinResult, error) {
	// Another confirmation of the same original request may have won admission.
	// Return its receipt after rolling back our transaction and checking intent.
	ctx, cancel := OperationContext(context.WithoutCancel(ctx))
	defer cancel()
	if _, _, err := s.loadFirstJoinIntent(ctx, key, userID, fingerprint); err == nil {
		return s.FirstJoinReceipt(ctx, req, operationKey)
	} else if !ent.IsNotFound(err) {
		return nil, err
	}
	var busy *ActiveRelationshipOperationError
	if errors.Is(cause, ErrFirstJoinUnavailable) || errors.Is(cause, ErrFirstJoinAssigned) ||
		errors.Is(cause, ErrFirstJoinChanged) ||
		errors.Is(cause, ErrRepresentativeAccountScope) || errors.Is(cause, ErrRepresentativeAccountDraft) ||
		errors.Is(cause, ErrRepresentativeRenameChanged) || errors.As(cause, &busy) {
		if err := s.recordFirstJoinDenial(ctx, req, key, userID, fingerprint); err == nil {
			return nil, errors.Join(ErrFirstJoinNotAdmitted, cause)
		} else if errors.Is(err, ErrRepresentativeAccountScope) {
			return nil, err
		} else if !ent.IsConstraintError(err) {
			return nil, err
		}
		// A concurrent admission or denial won the unique operation key. Read
		// its exact intent after the attempted insert has rolled back.
		if _, _, err := s.loadFirstJoinIntent(ctx, key, userID, fingerprint); err != nil {
			return nil, err
		}
		return s.FirstJoinReceipt(ctx, req, operationKey)
	}
	return nil, cause
}

// A terminal refusal competes for the same durable key as admission, before
// reporting absence as final. This audit record owns no Mapping and cannot run
// a Relay or roster mutation. A later request using the key can only read it.
func (s *Service) recordFirstJoinDenial(ctx context.Context, req RepresentativeAccountPoolRequest, key string, userID int, fingerprint string) error {
	if _, ok := s.verifyFirstJoinPreview(key, userID, fingerprint); !ok {
		return ErrFirstJoinUnavailable
	}
	tx, err := s.client.Tx(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	client := tx.Client()
	intent := &firstJoinIntent{UserID: userID, ActorID: req.ActorID, ProviderID: req.ProviderID, GroupID: req.GroupID}
	if err := lockFirstJoinFacts(ctx, client, req, intent); err != nil {
		return err
	}
	mapping, err := firstJoinAuthorizedMapping(ctx, client, req)
	if err != nil {
		return err
	}
	if err := client.LockRelayMappings(ctx, mapping.ID); err != nil {
		return err
	}
	current, err := firstJoinAuthorizedMapping(ctx, client, req)
	if err != nil {
		return err
	}
	if current.ID != mapping.ID {
		return ErrRepresentativeAccountScope
	}
	intent.Platform = current.Platform
	op, err := client.RelationshipOperation.Create().SetOperationKey(key).SetProviderID(req.ProviderID).
		SetPlatform(intent.Platform).SetLifecycle(relationshipoperation.LifecycleRestored).
		SetBaselineSnapshot(map[string]any{}).SetBaselineFingerprint(jsonFingerprint(map[string]any{})).
		SetTargetSnapshot(jsonObject(Plan{RepresentativeFirstJoin: intent})).SetTargetFingerprint(fingerprint).
		SetSupportedDirections([]string{}).SetInitiatedByUserID(req.ActorID).
		SetTerminalResult(map[string]any{"status": "not_admitted", "reviewed_preview": true}).SetCompletedAt(s.currentTime()).Save(ctx)
	if err != nil {
		return err
	}
	_, err = client.RelationshipOperationStep.Create().SetOperationID(op.ID).SetStepKey(firstJoinStep).
		SetAction(firstJoinDenial).SetRelationshipType("first_join_decision").SetDirection(relationshipoperationstep.DirectionTarget).
		SetLocalUserID(userID).SetTargetGroupID(req.GroupID).SetReviewedResourceIds([]int64{}).
		SetExpectedResult(map[string]any{"status": "not_admitted"}).SetResumeSupported(false).SetRestoreSupported(false).Save(ctx)
	if err != nil {
		return err
	}
	return tx.Commit()
}

func (s *Service) ConfirmFirstJoin(ctx context.Context, req RepresentativeAccountPoolRequest, userID int, fingerprint, operationKey string) (*FirstJoinResult, error) {
	key, err := firstJoinOperationKey(req, operationKey)
	if err != nil || userID <= 0 || strings.TrimSpace(fingerprint) == "" {
		return nil, ErrFirstJoinInvalid
	}
	if _, err := firstJoinAuthorizedMapping(ctx, s.client, req); err != nil {
		return nil, err
	}
	old, original, err := s.loadFirstJoinIntent(ctx, key, userID, fingerprint)
	if err == nil {
		if !firstJoinPending(old) {
			return s.FirstJoinReceipt(ctx, req, operationKey)
		}
		if !s.representativeFirstJoinEnabled {
			return s.FirstJoinReceipt(ctx, req, operationKey)
		}
		attempt, err := s.client.RelationshipOperationAttempt.Query().Where(
			relationshipoperationattempt.OperationIDEQ(old.ID), relationshipoperationattempt.AttemptNumberEQ(1),
		).Only(ctx)
		if err != nil {
			return nil, err
		}
		execution := &durableExecution{client: s.client, operationID: old.ID, attemptID: attempt.ID}
		return s.completeFirstJoin(ctx, req, original, execution, operationKey)
	}
	if !ent.IsNotFound(err) {
		return nil, err
	}
	digest, verified := s.verifyFirstJoinPreview(key, userID, fingerprint)
	if !verified {
		return nil, ErrFirstJoinUnavailable
	}
	admissionFailure := func(cause error) (*FirstJoinResult, error) {
		return s.firstJoinAdmissionFailure(ctx, req, operationKey, key, userID, fingerprint, cause)
	}
	if !s.representativeFirstJoinEnabled {
		return admissionFailure(ErrFirstJoinDisabled)
	}
	preview, intent, facts, err := s.firstJoinReview(ctx, req, user.IDEQ(userID))
	if err != nil {
		return admissionFailure(err)
	}
	if preview.Subscription != "reuse" || digest != preview.Fingerprint {
		return admissionFailure(ErrFirstJoinChanged)
	}

	tx, err := s.client.Tx(ctx)
	if err != nil {
		return nil, err
	}
	defer tx.Rollback()
	rollback := func(cause error) (*FirstJoinResult, error) {
		if err := tx.Rollback(); err != nil {
			return nil, fmt.Errorf("rollback first join admission: %w", err)
		}
		return admissionFailure(cause)
	}
	if err := lockFirstJoinFacts(ctx, tx.Client(), req, intent); err != nil {
		return rollback(err)
	}
	if _, err := sameRepresentativeGroupPlan(ctx, tx.Client(), req, facts); err != nil {
		return rollback(err)
	}
	if err := s.checkFirstJoinLocalBinding(ctx, tx.Client(), intent); err != nil {
		return rollback(err)
	}
	plan := &Plan{MappingID: intent.MappingID, ProviderID: req.ProviderID, Platform: facts.row.Platform,
		RelationshipFingerprint: fingerprint, RepresentativeFirstJoin: intent}
	step := durableStepPlan{Key: firstJoinStep, Action: firstJoinAction, RelationshipType: "managed_member",
		Direction: relationshipoperationstep.DirectionTarget, LocalUserID: intent.UserID, RelayUserID: intent.RelayUserID, TargetGroupID: intent.GroupID}
	execution, err := persistDurableExecution(ctx, tx.Client(), []Mapping{mappingFromEnt(facts.row)}, plan,
		ExecuteRequest{OperationKey: key, InitiatedByUserID: req.ActorID}, []durableStepPlan{step})
	if err != nil {
		return rollback(err)
	}
	if err := tx.Commit(); err != nil {
		return admissionFailure(err)
	}
	execution.client = s.client
	return s.completeFirstJoin(ctx, req, intent, execution, operationKey)
}

func firstJoinPending(operation *ent.RelationshipOperation) bool {
	return operation.Lifecycle == relationshipoperation.LifecycleApplying ||
		operation.Lifecycle == relationshipoperation.LifecycleInterrupted
}

func lockFirstJoinFacts(ctx context.Context, client *ent.Client, req RepresentativeAccountPoolRequest, intent *firstJoinIntent) error {
	if err := client.LockRelayMembers(ctx, req.ActorID, intent.UserID); err != nil {
		return err
	}
	if err := client.LockRelayMembershipFacts(ctx); err != nil {
		return err
	}
	return client.LockRelayProviderVersion(ctx, req.ProviderID)
}

func (s *Service) checkFirstJoinLocalBinding(ctx context.Context, client *ent.Client, intent *firstJoinIntent) error {
	now := s.currentTime()
	if now.Before(intent.SubscriptionStart) || !now.Before(intent.SubscriptionEnd) {
		return ErrFirstJoinChanged
	}
	member, err := findFirstJoinUser(ctx, client, user.IDEQ(intent.UserID), user.RelayUserIDEQ(int(intent.RelayUserID)))
	if err == nil && reviewedLocalIdentity(member) != intent.LocalIdentity {
		return ErrFirstJoinChanged
	}
	return err
}

func (s *Service) completeFirstJoin(ctx context.Context, req RepresentativeAccountPoolRequest, intent *firstJoinIntent, execution *durableExecution, operationKey string) (*FirstJoinResult, error) {
	if err := s.finishFirstJoin(ctx, req, intent, execution); err != nil {
		rejected := errors.Is(err, ErrRepresentativeAccountScope) || errors.Is(err, ErrRepresentativeRenameChanged) ||
			errors.Is(err, ErrFirstJoinUnavailable) || errors.Is(err, ErrFirstJoinChanged) || errors.Is(err, ErrFirstJoinAssigned)
		if recordErr := s.recordFirstJoinOutcome(ctx, intent.UserID, execution, rejected, 0); recordErr != nil {
			return nil, recordErr
		}
	}
	return s.FirstJoinReceipt(context.WithoutCancel(ctx), req, operationKey)
}

// CancelReadOnlyFirstJoin allows an administrator to release an abandoned
// reuse-only operation. Its sole persisted step must have no Relay effect.
func (s *Service) CancelReadOnlyFirstJoin(ctx context.Context, id, actorID int) error {
	op, err := s.client.RelationshipOperation.Get(ctx, id)
	if err != nil {
		return err
	}
	step, err := s.client.RelationshipOperationStep.Query().Where(relationshipoperationstep.OperationIDEQ(id)).Only(ctx)
	if err != nil {
		return err
	}
	var intent firstJoinIntent
	snapshot, _ := op.TargetSnapshot["representative_first_join"].(map[string]any)
	if err := decodeJSONMap(snapshot, &intent); err != nil || intent.SubscriptionID <= 0 ||
		step.StepKey != firstJoinStep || step.Action != firstJoinAction || step.RelationshipType != "managed_member" ||
		step.LocalUserID == nil || *step.LocalUserID != intent.UserID || intent.UserID <= 0 ||
		step.ResumeSupported || step.RestoreSupported {
		return ErrFirstJoinChanged
	}
	attempt, err := s.client.RelationshipOperationAttempt.Query().Where(
		relationshipoperationattempt.OperationIDEQ(id), relationshipoperationattempt.AttemptNumberEQ(1),
	).Only(ctx)
	if err != nil {
		return err
	}
	if actorID <= 0 {
		return ErrRepresentativeAccountScope
	}
	return s.recordFirstJoinOutcome(ctx, intent.UserID, &durableExecution{operationID: id, attemptID: attempt.ID}, true, actorID)
}

func (s *Service) recordFirstJoinOutcome(ctx context.Context, userID int, execution *durableExecution, rejected bool, adminID int) error {
	ctx, cancel := OperationContext(context.WithoutCancel(ctx))
	defer cancel()
	tx, err := s.client.Tx(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	client := tx.Client()
	if err := client.LockRelayMembers(ctx, userID, adminID); err != nil {
		return err
	}
	if adminID > 0 {
		actor, err := client.User.Get(ctx, adminID)
		if ent.IsNotFound(err) || err == nil && actor.Role != user.RoleAdmin {
			return ErrRepresentativeAccountScope
		}
		if err != nil {
			return err
		}
	}
	op, err := client.RelationshipOperation.Get(ctx, execution.operationID)
	if err != nil || !firstJoinPending(op) {
		return err
	}
	now := s.currentTime()
	result := map[string]any{"status": "pending", "reason": "readback_or_local_commit_unverified"}
	update := client.RelationshipOperation.UpdateOneID(op.ID).SetLifecycle(relationshipoperation.LifecycleInterrupted)
	attemptStatus := relationshipoperationattempt.StatusInterrupted
	if rejected {
		result = map[string]any{"status": "rejected"}
		if adminID > 0 {
			result["closed_by_admin_id"] = adminID
		}
		if _, err := client.RelationshipOperationMapping.Update().Where(relationshipoperationmapping.OperationIDEQ(op.ID)).
			SetActive(false).SetReleasedAt(now).Save(ctx); err != nil {
			return err
		}
		update.SetLifecycle(relationshipoperation.LifecycleRestored).SetTerminalResult(result).SetCompletedAt(now)
		attemptStatus = relationshipoperationattempt.StatusFailed
	}
	if _, err := update.Save(ctx); err != nil {
		return err
	}
	if _, err := client.RelationshipOperationAttempt.UpdateOneID(execution.attemptID).SetStatus(attemptStatus).
		SetResult(result).SetCompletedAt(now).Save(ctx); err != nil {
		return err
	}
	return tx.Commit()
}

func (s *Service) finishFirstJoin(ctx context.Context, req RepresentativeAccountPoolRequest, intent *firstJoinIntent, execution *durableExecution) error {
	currentFacts, err := s.firstJoinGroup(ctx, req)
	if err != nil {
		return err
	}
	if currentFacts.target.Name != intent.GroupName || currentFacts.mappings.providerVersions[req.ProviderID] != intent.ProviderVersion ||
		currentFacts.row.ID != intent.MappingID || currentFacts.row.BaselineRevision != intent.MappingRevision ||
		req.ProviderID != intent.ProviderID || currentFacts.row.Platform != intent.Platform {
		return ErrFirstJoinChanged
	}
	member, err := findFirstJoinUser(ctx, s.client, user.IDEQ(intent.UserID))
	if err != nil {
		return err
	}
	if int64(*member.RelayUserID) != intent.RelayUserID {
		return ErrFirstJoinChanged
	}
	sub, disposition, err := readFirstJoinSubscription(ctx, currentFacts.provider, member, req.GroupID, s.currentTime)
	if err != nil {
		return err
	}
	if disposition != "reuse" || sub.ID != intent.SubscriptionID || !sub.StartsAt.Equal(intent.SubscriptionStart) ||
		!sub.ExpiresAt.Equal(intent.SubscriptionEnd) {
		return ErrFirstJoinChanged
	}

	tx, err := s.client.Tx(ctx)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	client := tx.Client()
	if err := lockFirstJoinFacts(ctx, client, req, intent); err != nil {
		return err
	}
	op, err := client.RelationshipOperation.Get(ctx, execution.operationID)
	if err != nil || !firstJoinPending(op) {
		return err
	}
	row, err := sameRepresentativeGroupPlan(ctx, client, req, currentFacts)
	if err != nil {
		return err
	}
	if err := s.checkFirstJoinLocalBinding(ctx, client, intent); err != nil {
		return err
	}
	if err := checkFirstJoinMember(ctx, client, intent.UserID); err != nil {
		return err
	}
	key := strconv.Itoa(intent.UserID)
	assignments, sources := cloneInt64Map(row.MemberAssignments), cloneInt64Map(row.MemberSources)
	assignments[key], sources[key] = intent.GroupID, 0
	count, err := client.RelayGroupMapping.Update().Where(relaygroupmapping.IDEQ(row.ID),
		relaygroupmapping.BaselineRevisionEQ(intent.MappingRevision)).SetMemberAssignments(assignments).
		SetMemberSources(sources).AddBaselineRevision(1).Save(ctx)
	if err != nil {
		return err
	}
	if count != 1 {
		return ErrFirstJoinChanged
	}
	current, err := client.RelayGroupMapping.Get(ctx, row.ID)
	if err != nil {
		return err
	}
	if current.MemberAssignments[key] != intent.GroupID {
		return ErrFirstJoinChanged
	}
	effect := map[string]any{"direction": "resume", "action": firstJoinAction, "local_user_id": intent.UserID,
		"relay_user_id": intent.RelayUserID, "source_group_id": 0, "target_group_id": intent.GroupID,
		"subscription_id": sub.ID, "subscription_expires_at": sub.ExpiresAt}
	// Keep evidence and the new Mapping baseline in the same transaction.
	if _, err := client.RelationshipOperationStep.Update().Where(relationshipoperationstep.OperationIDEQ(execution.operationID),
		relationshipoperationstep.StepKeyEQ(firstJoinStep)).SetLifecycle(relationshipoperationstep.LifecycleReadbackVerified).
		SetLatestVerifiedEffect(effect).Save(ctx); err != nil {
		return err
	}
	if err := execution.finishApplied(ctx, client, map[string]any{"status": "completed", "mapping_id": row.ID}, s.currentTime()); err != nil {
		return err
	}
	if !s.currentTime().Before(intent.SubscriptionEnd) {
		return ErrFirstJoinChanged
	}
	if err := tx.Commit(); err != nil {
		return err
	}
	s.invalidateProviderFacts(ctx, req.ProviderID, row.Platform)
	return nil
}
