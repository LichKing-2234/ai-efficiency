package handler

import (
	"context"
	"errors"
	"net/url"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/internal/relay"
)

type autoWonderRelaySelection struct {
	ProviderID int
	GroupID    int64
	Platform   string
	Protocol   string
	Model      string
}

type autoWonderRelayBinding struct {
	UserID          int
	OIDCIssuer      string
	OIDCSubject     string
	TokenValidAfter *time.Time
	UserUpdatedAt   time.Time
	ProviderID      int
	ProviderVersion int64
	ProviderOrigin  string
	RelayUserID     int64
	KeyID           int64
	GroupID         int64
	BillingBucket   string
	SubscriptionID  int64
	Platform        string
	Protocol        string
	Model           string
}

var errAutoWonderRelayAccess = errors.New("current personal Relay access could not be verified")

type autoWonderTaskAuthorizationProvider interface {
	ForAutoWonderTaskAuthorization() relay.Provider
}

// resolveAutoWonderRelayConsent takes the local user ID authenticated by AE.
// The requested provider, group, protocol and model are choices to verify, not
// authority to select a payer. Only the durable binding leaves this method.
func (h *ProviderHandler) resolveAutoWonderRelayConsent(ctx context.Context, userID int, selection autoWonderRelaySelection) (autoWonderRelayBinding, error) {
	selection.Platform = strings.ToLower(strings.TrimSpace(selection.Platform))
	selection.Protocol = strings.ToLower(strings.TrimSpace(selection.Protocol))
	selection.Model = strings.TrimSpace(selection.Model)
	current, _, err := h.resolveAutoWonderRelay(ctx, userID, selection, nil)
	return current, err
}

// resolveAutoWonderRelayExecution accepts only a server-side binding read from
// the grant store. It never chooses a different payer, key, provider or model.
func (h *ProviderHandler) resolveAutoWonderRelayExecution(ctx context.Context, binding autoWonderRelayBinding) (relay.Provider, error) {
	if binding.KeyID <= 0 {
		return nil, errAutoWonderRelayAccess
	}
	selection := autoWonderRelaySelection{
		ProviderID: binding.ProviderID,
		GroupID:    binding.GroupID,
		Platform:   binding.Platform,
		Protocol:   binding.Protocol,
		Model:      binding.Model,
	}
	_, scoped, err := h.resolveAutoWonderRelay(ctx, binding.UserID, selection, &binding)
	return scoped, err
}

func (h *ProviderHandler) resolveAutoWonderRelay(ctx context.Context, userID int, selection autoWonderRelaySelection, frozen *autoWonderRelayBinding) (autoWonderRelayBinding, relay.Provider, error) {
	if userID <= 0 || selection.ProviderID <= 0 || selection.GroupID <= 0 || selection.Platform == "" ||
		selection.Model == "" || !autoWonderTextProtocol(selection.Protocol) {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}

	binding, provider, err := h.autoWonderRelayIdentity(ctx, userID, selection)
	if err != nil {
		return autoWonderRelayBinding{}, nil, err
	}
	if frozen != nil {
		binding.KeyID = frozen.KeyID
		binding.BillingBucket = frozen.BillingBucket
		binding.SubscriptionID = frozen.SubscriptionID
		if !sameAutoWonderRelayBinding(binding, *frozen) {
			return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
		}
	}

	admin, err := h.runtime.ResolveEntity(provider)
	if err != nil {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}
	admin = autoWonderTaskProvider(admin)
	if admin == nil {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}
	bucket, subscriptionID, ok := currentAutoWonderRelayBilling(ctx, admin, binding)
	if !ok || frozen != nil && (bucket != frozen.BillingBucket || subscriptionID != frozen.SubscriptionID) {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}
	binding.BillingBucket = bucket
	binding.SubscriptionID = subscriptionID
	keys, err := admin.ListUserAPIKeys(ctx, binding.RelayUserID)
	if err != nil {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}
	selected, ok := selectAutoWonderRelayKey(keys, binding, time.Now())
	if !ok {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}
	binding.KeyID = selected.ID

	scoped, err := h.runtime.NewUserScopedProvider(provider, selected.Key, binding.Model)
	if err != nil {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}
	scoped = autoWonderTaskProvider(scoped)
	lister, ok := scoped.(relay.PlatformModelLister)
	if !ok {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}
	models, err := lister.ListModelsForPlatform(ctx, binding.Platform)
	if err != nil || !slices.ContainsFunc(models, func(model relay.ModelOption) bool {
		return model.ID == binding.Model
	}) {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}

	// Relay lookups go over the network. Repeat the local revocable checks after
	// them and avoid forwarding with a changed local account or provider row.
	confirmed, confirmedProvider, err := h.autoWonderRelayIdentity(ctx, userID, selection)
	confirmed.KeyID = selected.ID
	confirmed.BillingBucket = bucket
	confirmed.SubscriptionID = subscriptionID
	if err != nil || !sameAutoWonderRelayBinding(binding, confirmed) || confirmedProvider.BaseURL != provider.BaseURL ||
		selected.ExpiresAt != nil && !selected.ExpiresAt.After(time.Now()) {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}
	if frozen != nil {
		inference, err := h.runtime.NewAutoWonderInferenceProvider(confirmedProvider, selected.Key, binding.Model)
		if err != nil {
			return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
		}
		scoped = autoWonderTaskProvider(inference)
		if scoped == nil {
			return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
		}
	}
	return binding, scoped, nil
}

func (h *ProviderHandler) autoWonderRelayIdentity(ctx context.Context, userID int, selection autoWonderRelaySelection) (autoWonderRelayBinding, *ent.RelayProvider, error) {
	user, err := h.entClient.User.Get(ctx, userID)
	if err != nil || user.RelayDisabledAt != nil || user.UpdatedAt.IsZero() || user.RelayUserID == nil || *user.RelayUserID <= 0 ||
		user.OidcIssuer == nil || strings.TrimSpace(*user.OidcIssuer) == "" ||
		user.OidcSubject == nil || strings.TrimSpace(*user.OidcSubject) == "" {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}
	provider, err := h.entClient.RelayProvider.Get(ctx, selection.ProviderID)
	if err != nil || !provider.Enabled || provider.ServiceType != "sub2api" || provider.ConfigurationVersion <= 0 {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}
	origin, ok := autoWonderRelayOrigin(provider.BaseURL)
	if !ok {
		return autoWonderRelayBinding{}, nil, errAutoWonderRelayAccess
	}
	return autoWonderRelayBinding{
		UserID:          user.ID,
		OIDCIssuer:      *user.OidcIssuer,
		OIDCSubject:     *user.OidcSubject,
		TokenValidAfter: user.TokenValidAfter,
		UserUpdatedAt:   user.UpdatedAt.UTC(),
		ProviderID:      provider.ID,
		ProviderVersion: provider.ConfigurationVersion,
		ProviderOrigin:  origin,
		RelayUserID:     int64(*user.RelayUserID),
		GroupID:         selection.GroupID,
		Platform:        selection.Platform,
		Protocol:        selection.Protocol,
		Model:           selection.Model,
	}, provider, nil
}

func autoWonderRelayOrigin(raw string) (string, bool) {
	parsed, err := url.Parse(raw)
	if err != nil || parsed.Scheme != "https" || parsed.Hostname() == "" || parsed.User != nil ||
		strings.ContainsAny(raw, "?#") || parsed.RawPath != "" {
		return "", false
	}
	switch parsed.Path {
	case "", "/", "/v1", "/v1/":
		return parsed.Scheme + "://" + parsed.Host, true
	default:
		return "", false
	}
}

func autoWonderTaskProvider(provider relay.Provider) relay.Provider {
	protected, ok := provider.(autoWonderTaskAuthorizationProvider)
	if !ok {
		return nil
	}
	return protected.ForAutoWonderTaskAuthorization()
}

func autoWonderTextProtocol(protocol string) bool {
	switch protocol {
	case relay.ProtocolChatCompletions, relay.ProtocolResponses, relay.ProtocolMessages:
		return true
	default:
		return false
	}
}

func currentAutoWonderRelayBilling(ctx context.Context, provider relay.Provider, binding autoWonderRelayBinding) (string, int64, bool) {
	user, err := provider.GetUser(ctx, binding.RelayUserID)
	if err != nil || user == nil || user.ID != binding.RelayUserID || user.Status != "active" {
		return "", 0, false
	}
	reader, ok := provider.(relay.GroupReader)
	if !ok {
		return "", 0, false
	}
	group, err := reader.GetGroup(ctx, binding.GroupID)
	if err != nil || group == nil || group.ID != binding.GroupID || group.Status != "active" ||
		!strings.EqualFold(group.Platform, binding.Platform) ||
		!slices.Contains(relay.StableProtocolCapabilities(*group).Supported, binding.Protocol) {
		return "", 0, false
	}
	switch group.SubscriptionType {
	case "standard":
		allowed := findAllowedGroup(user.AllowedGroups, strconv.FormatInt(group.ID, 10), binding.Platform) != nil ||
			slices.Contains(user.AllowedGroupIDs, group.ID)
		return "wallet", 0, allowed
	case "subscription":
		lister, ok := provider.(relay.UserSubscriptionLister)
		if !ok {
			return "", 0, false
		}
		subscriptions, err := lister.ListUserSubscriptions(ctx, binding.RelayUserID)
		if err != nil {
			return "", 0, false
		}
		now := time.Now()
		var id int64
		for _, subscription := range subscriptions {
			if subscription.UserID != binding.RelayUserID {
				return "", 0, false
			}
			if subscription.GroupID != binding.GroupID || subscription.Status != "active" || !subscription.ExpiresAt.After(now) {
				continue
			}
			if subscription.ID <= 0 || id != 0 {
				return "", 0, false
			}
			id = subscription.ID
		}
		return "subscription", id, id > 0
	default:
		return "", 0, false
	}
}

func selectAutoWonderRelayKey(keys []relay.APIKey, binding autoWonderRelayBinding, now time.Time) (relay.APIKey, bool) {
	var selected relay.APIKey
	seen := make(map[int64]struct{}, len(keys))
	for _, key := range keys {
		if key.ID > 0 {
			if _, duplicate := seen[key.ID]; duplicate {
				return relay.APIKey{}, false
			}
			seen[key.ID] = struct{}{}
		}
		if key.GroupID != binding.GroupID || key.Status != "active" ||
			(key.Group != nil && (key.Group.ID != binding.GroupID || !strings.EqualFold(key.Group.Platform, binding.Platform))) ||
			!eligiblePersonalProbeKey(key, binding.RelayUserID, binding.GroupID, now) ||
			(binding.KeyID != 0 && key.ID != binding.KeyID) {
			continue
		}
		if selected.ID == 0 || key.ID < selected.ID {
			selected = key
		}
	}
	return selected, selected.ID > 0
}

func sameAutoWonderRelayBinding(left, right autoWonderRelayBinding) bool {
	if !left.UserUpdatedAt.Equal(right.UserUpdatedAt) {
		return false
	}
	left.UserUpdatedAt, right.UserUpdatedAt = time.Time{}, time.Time{}
	leftBoundary, rightBoundary := left.TokenValidAfter, right.TokenValidAfter
	left.TokenValidAfter, right.TokenValidAfter = nil, nil
	return left == right && (leftBoundary == nil && rightBoundary == nil ||
		leftBoundary != nil && rightBoundary != nil && leftBoundary.Equal(*rightBoundary))
}
