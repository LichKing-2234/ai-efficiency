package usersetup

import (
	"context"
	"crypto/rand"
	"encoding/base64"
	"errors"
	"fmt"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/relayprovider"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/relay"
)

var ErrManagedKeyAlreadyExists = errors.New("managed key already exists")

// ErrGroupNotAvailable rejects a key write for a Group the Relay operator has
// switched off. The Relay would accept the write and return a key that fails
// every request with GROUP_DISABLED, so the platform refuses earlier with a
// message the user can act on.
var ErrGroupNotAvailable = errors.New("access group is not open yet")

var groupCredentialCreateLocks sync.Map

const providerSummaryConcurrency = 2

type ProviderResolver interface {
	Resolve(ctx context.Context, providerID int) (relay.Provider, error)
}

type ProviderResolverFunc func(ctx context.Context, providerID int) (relay.Provider, error)

func (f ProviderResolverFunc) Resolve(ctx context.Context, providerID int) (relay.Provider, error) {
	return f(ctx, providerID)
}

type allowedGroupLister interface {
	ListAllowedGroupsForUser(ctx context.Context, userID int64) ([]relay.Group, error)
}

type versionedAllowedGroupLister interface {
	ListAllowedGroupsForUser(ctx context.Context, providerID int, configurationVersion, userID int64) ([]relay.Group, error)
}

type Service struct {
	entClient     *ent.Client
	resolver      ProviderResolver
	encryptionKey string
}

type ListProvidersRequest struct {
	UserID int
}

type ListProvidersResponse struct {
	Providers []ProviderSummary `json:"providers"`
	Message   string            `json:"message,omitempty"`
}

type GroupCredentialState struct {
	State      string     `json:"state"`
	APIKeyID   int64      `json:"api_key_id,omitempty"`
	Key        string     `json:"key,omitempty"`
	Name       string     `json:"name,omitempty"`
	Status     string     `json:"status,omitempty"`
	CreatedAt  *time.Time `json:"created_at,omitempty"`
	LastUsedAt *time.Time `json:"last_used_at,omitempty"`
}

type GroupCredentialSummary struct {
	GroupID             string   `json:"group_id"`
	GroupName           string   `json:"group_name"`
	Platform            string   `json:"platform"`
	SupportedProtocols  []string `json:"supported_protocols"`
	RecommendedProtocol string   `json:"recommended_protocol"`
	// Availability mirrors the upstream Group lifecycle state. A Group whose
	// subscription is still active but which the Relay operator has switched to
	// "inactive" is listed with availability "inactive": the user may see it,
	// but the Relay rejects key writes for it and it serves no traffic.
	Availability string               `json:"availability"`
	Credential   GroupCredentialState `json:"credential"`
}

const (
	// GroupAvailabilityActive means the upstream Group accepts key writes.
	GroupAvailabilityActive = "active"
	// GroupAvailabilityInactive means the upstream Group exists and the user's
	// subscription is active, but the Group itself is switched off upstream.
	GroupAvailabilityInactive = "inactive"
)

type ProviderSummary struct {
	ID           int                      `json:"id"`
	Name         string                   `json:"name"`
	DisplayName  string                   `json:"display_name"`
	BaseURL      string                   `json:"base_url"`
	DefaultModel string                   `json:"default_model"`
	IsPrimary    bool                     `json:"is_primary"`
	Groups       []GroupCredentialSummary `json:"groups"`
}

type CreateGroupCredentialRequest struct {
	UserID     int
	ProviderID int
	GroupID    string
}

type RegenerateGroupCredentialRequest struct {
	UserID     int
	ProviderID int
	GroupID    string
}

type CreateGroupCredentialResult struct {
	APIKeyID int64  `json:"api_key_id"`
	Name     string `json:"name"`
	Status   string `json:"status"`
	Secret   string `json:"secret"`
}

func NewService(entClient *ent.Client, resolver ProviderResolver, encryptionKeys ...string) *Service {
	return &Service{
		entClient:     entClient,
		resolver:      resolver,
		encryptionKey: firstNonEmptyString(encryptionKeys...),
	}
}

func (s *Service) ListProviders(ctx context.Context, req ListProvidersRequest) (*ListProvidersResponse, error) {
	u, err := s.entClient.User.Get(ctx, req.UserID)
	if err != nil {
		return nil, fmt.Errorf("get user: %w", err)
	}
	if u.RelayUserID == nil {
		return &ListProvidersResponse{
			Providers: []ProviderSummary{},
			Message:   "current account is not linked to a relay user",
		}, nil
	}

	providers, err := s.entClient.RelayProvider.Query().
		Where(relayprovider.EnabledEQ(true), relayprovider.ServiceTypeEQ("sub2api")).
		Order(ent.Desc(relayprovider.FieldIsPrimary), ent.Asc(relayprovider.FieldID)).
		All(ctx)
	if err != nil {
		return nil, fmt.Errorf("list providers: %w", err)
	}

	result := &ListProvidersResponse{
		Providers: make([]ProviderSummary, len(providers)),
	}
	if len(providers) == 0 {
		return result, nil
	}

	// Each provider still checks its allowed groups after reading its keys.
	// Providers are independent, and indexing the results preserves display order.
	ctx, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)
	jobs := make(chan int, len(providers))
	for index := range providers {
		jobs <- index
	}
	close(jobs)
	var workers sync.WaitGroup
	for range min(providerSummaryConcurrency, len(providers)) {
		workers.Add(1)
		go func() {
			defer workers.Done()
			for index := range jobs {
				if ctx.Err() != nil {
					return
				}
				summary, err := s.readProviderSummary(ctx, providers[index], u)
				if err != nil {
					cancel(err)
					return
				}
				result.Providers[index] = summary
			}
		}()
	}
	workers.Wait()
	if err := context.Cause(ctx); err != nil {
		return nil, err
	}
	return result, nil
}

func (s *Service) readProviderSummary(ctx context.Context, provider *ent.RelayProvider, u *ent.User) (ProviderSummary, error) {
	rp, err := s.resolver.Resolve(ctx, provider.ID)
	if err != nil {
		return ProviderSummary{}, fmt.Errorf("resolve relay provider %d: %w", provider.ID, err)
	}
	relayUserID := int64(*u.RelayUserID)
	keys, err := rp.ListUserAPIKeys(ctx, relayUserID)
	if err != nil {
		return ProviderSummary{}, fmt.Errorf("list user api keys for provider %d: %w", provider.ID, err)
	}
	groups, err := s.summarizeGroups(ctx, provider, rp, relayUserID, u.Username, u.Email, keys)
	if err != nil {
		return ProviderSummary{}, fmt.Errorf("summarize provider %d groups: %w", provider.ID, err)
	}
	return ProviderSummary{
		ID:           provider.ID,
		Name:         provider.Name,
		DisplayName:  provider.DisplayName,
		BaseURL:      provider.BaseURL,
		DefaultModel: provider.DefaultModel,
		IsPrimary:    provider.IsPrimary,
		Groups:       groups,
	}, nil
}

func (s *Service) CreateGroupCredential(ctx context.Context, req CreateGroupCredentialRequest) (*CreateGroupCredentialResult, error) {
	groupID := strings.TrimSpace(req.GroupID)
	if groupID == "" {
		return nil, fmt.Errorf("group_id is required")
	}
	unlock := lockGroupCredentialCreate(req.UserID, req.ProviderID, groupID)
	defer unlock()

	u, rp, err := s.resolveUserAndProvider(ctx, req.UserID, req.ProviderID)
	if err != nil {
		return nil, err
	}
	providerRow, err := s.entClient.RelayProvider.Get(ctx, req.ProviderID)
	if err != nil {
		return nil, fmt.Errorf("get provider: %w", err)
	}
	u, err = s.ensureRelayUserForWrite(ctx, u, rp)
	if err != nil {
		return nil, err
	}
	keys, err := rp.ListUserAPIKeys(ctx, int64(*u.RelayUserID))
	if err != nil {
		return nil, fmt.Errorf("list user api keys: %w", err)
	}
	if selected := selectReusableKeyByGroup(keys, groupID, strings.TrimSpace(u.Username), strings.TrimSpace(u.Email)); selected != nil {
		return toExistingCreateResult(selected), nil
	}
	// A closed Group still accepts the Relay write but hands back a key that
	// every request rejects with GROUP_DISABLED, so refuse before writing.
	// A reusable key is returned above: it exists already and the user must
	// keep seeing it even while the Group is closed.
	if err := s.requireGroupAvailable(ctx, providerRow, rp, int64(*u.RelayUserID), groupID); err != nil {
		return nil, err
	}
	createCtx, u, err := s.withRelayWriteCredentials(ctx, u, rp)
	if err != nil {
		return nil, err
	}
	if _, _, ok := relay.UserCredentialsFromContext(createCtx); !ok {
		return nil, fmt.Errorf("create group credential: relay user credentials are required")
	}
	created, err := rp.CreateUserAPIKey(createCtx, int64(*u.RelayUserID), relay.APIKeyCreateRequest{
		Name:    preferredCredentialName(strings.TrimSpace(u.Username), strings.TrimSpace(u.Email)),
		GroupID: groupID,
	})
	if err != nil {
		retryCtx, reloaded, resetErr := s.rotateRelayWriteCredential(ctx, u, rp)
		if resetErr != nil {
			return nil, fmt.Errorf("create group credential: %w; reset relay write credential: %v", err, resetErr)
		}
		u = reloaded
		created, err = rp.CreateUserAPIKey(retryCtx, int64(*u.RelayUserID), relay.APIKeyCreateRequest{
			Name:    preferredCredentialName(strings.TrimSpace(u.Username), strings.TrimSpace(u.Email)),
			GroupID: groupID,
		})
		if err != nil {
			return nil, fmt.Errorf("create group credential: %w", err)
		}
	}
	return toCreateResult(created), nil
}

func (s *Service) RegenerateGroupCredential(ctx context.Context, req RegenerateGroupCredentialRequest) (*CreateGroupCredentialResult, error) {
	u, rp, err := s.resolveUserAndProvider(ctx, req.UserID, req.ProviderID)
	if err != nil {
		return nil, err
	}
	groupID := strings.TrimSpace(req.GroupID)
	if groupID == "" {
		return nil, fmt.Errorf("group_id is required")
	}
	u, err = s.ensureRelayUserForWrite(ctx, u, rp)
	if err != nil {
		return nil, err
	}
	keys, err := rp.ListUserAPIKeys(ctx, int64(*u.RelayUserID))
	if err != nil {
		return nil, fmt.Errorf("list user api keys: %w", err)
	}
	// Regenerating revokes the current key first, so a closed Group must be
	// rejected before that revoke would leave the user with no key at all.
	providerRow, err := s.entClient.RelayProvider.Get(ctx, req.ProviderID)
	if err != nil {
		return nil, fmt.Errorf("get provider: %w", err)
	}
	if err := s.requireGroupAvailable(ctx, providerRow, rp, int64(*u.RelayUserID), groupID); err != nil {
		return nil, err
	}
	updateCtx, u, err := s.withRelayWriteCredentials(ctx, u, rp)
	if err != nil {
		return nil, err
	}
	_, _, hasUserCredentials := relay.UserCredentialsFromContext(updateCtx)
	if !hasUserCredentials {
		return nil, fmt.Errorf("regenerate group credential: relay user credentials are required")
	}
	for _, key := range filterReusableKeysByGroup(keys, groupID, preferredCredentialName(strings.TrimSpace(u.Username), strings.TrimSpace(u.Email))) {
		if err := rp.UpdateUserAPIKeyStatus(updateCtx, key.ID, "inactive"); err != nil {
			return nil, fmt.Errorf("revoke group credential %d: %w", key.ID, err)
		}
	}
	created, err := rp.CreateUserAPIKey(updateCtx, int64(*u.RelayUserID), relay.APIKeyCreateRequest{
		Name:    preferredCredentialName(strings.TrimSpace(u.Username), strings.TrimSpace(u.Email)),
		GroupID: groupID,
	})
	if err != nil {
		retryCtx, reloaded, resetErr := s.rotateRelayWriteCredential(ctx, u, rp)
		if resetErr != nil {
			return nil, fmt.Errorf("create group credential: %w; reset relay write credential: %v", err, resetErr)
		}
		u = reloaded
		created, err = rp.CreateUserAPIKey(retryCtx, int64(*u.RelayUserID), relay.APIKeyCreateRequest{
			Name:    preferredCredentialName(strings.TrimSpace(u.Username), strings.TrimSpace(u.Email)),
			GroupID: groupID,
		})
		if err != nil {
			return nil, fmt.Errorf("create group credential: %w", err)
		}
	}
	return toCreateResult(created), nil
}

func (s *Service) summarizeGroups(ctx context.Context, provider *ent.RelayProvider, rp relay.Provider, relayUserID int64, username, email string, keys []relay.APIKey) ([]GroupCredentialSummary, error) {
	var allowedGroups []relay.Group
	var err error
	if lister, ok := s.resolver.(versionedAllowedGroupLister); ok {
		allowedGroups, err = lister.ListAllowedGroupsForUser(ctx, provider.ID, provider.ConfigurationVersion, relayUserID)
	} else if lister, ok := rp.(allowedGroupLister); ok {
		allowedGroups, err = lister.ListAllowedGroupsForUser(ctx, relayUserID)
	} else {
		return []GroupCredentialSummary{}, nil
	}
	if err != nil {
		return nil, fmt.Errorf("list allowed groups: %w", err)
	}
	groupMap := map[string]GroupCredentialSummary{}
	for _, group := range allowedGroups {
		groupID := strconv.FormatInt(group.ID, 10)
		if strings.TrimSpace(groupID) == "" || strings.TrimSpace(group.Platform) == "" {
			continue
		}
		capabilities := relay.StableProtocolCapabilities(group)
		groupMap[groupID] = GroupCredentialSummary{
			GroupID:             groupID,
			GroupName:           firstNonEmptyString(strings.TrimSpace(group.Name), groupID),
			Platform:            strings.TrimSpace(group.Platform),
			SupportedProtocols:  capabilities.Supported,
			RecommendedProtocol: capabilities.Recommended,
			Availability:        groupAvailability(group),
			Credential: GroupCredentialState{
				State: "missing",
			},
		}
	}

	for groupID, summary := range groupMap {
		if selected := selectReusableKeyByGroup(keys, groupID, strings.TrimSpace(username), strings.TrimSpace(email)); selected != nil {
			summary.Credential = GroupCredentialState{
				State:      "existing_hidden",
				APIKeyID:   selected.ID,
				Key:        selected.Key,
				Name:       selected.Name,
				Status:     selected.Status,
				CreatedAt:  timePtr(selected.CreatedAt),
				LastUsedAt: selected.LastUsedAt,
			}
			if selected.Group != nil {
				summary.GroupName = firstNonEmptyString(strings.TrimSpace(selected.Group.Name), summary.GroupName)
				summary.Platform = firstNonEmptyString(strings.TrimSpace(selected.Group.Platform), summary.Platform)
			}
			groupMap[groupID] = summary
		}
	}

	groups := make([]GroupCredentialSummary, 0, len(groupMap))
	for _, summary := range groupMap {
		groups = append(groups, summary)
	}
	canonicalGroupOrder(groups)
	return groups, nil
}

// groupAvailability maps the upstream Group lifecycle state onto the projection
// the user surface renders. A Group is writable only while upstream reports it
// active; an inactive Group still appears because the user's subscription to it
// is valid, but the Relay rejects key writes for it and it serves no traffic.
// An absent status keeps the historical behaviour (treated as active) so an
// older Relay payload never turns every Group read-only.
// requireGroupAvailable fails the write when the target Group exists but is not
// active. An unknown Group is left to the Relay to reject: only a Group the
// platform can see and that is switched off is turned away here.
func (s *Service) requireGroupAvailable(ctx context.Context, provider *ent.RelayProvider, rp relay.Provider, relayUserID int64, groupID string) error {
	if strings.TrimSpace(groupID) == "" {
		return nil
	}
	var groups []relay.Group
	var err error
	if lister, ok := s.resolver.(versionedAllowedGroupLister); ok {
		groups, err = lister.ListAllowedGroupsForUser(ctx, provider.ID, provider.ConfigurationVersion, relayUserID)
	} else if lister, ok := rp.(allowedGroupLister); ok {
		groups, err = lister.ListAllowedGroupsForUser(ctx, relayUserID)
	} else {
		return nil
	}
	if err != nil {
		return fmt.Errorf("list allowed groups: %w", err)
	}
	for _, group := range groups {
		if strconv.FormatInt(group.ID, 10) != groupID {
			continue
		}
		if groupAvailability(group) != GroupAvailabilityActive {
			return ErrGroupNotAvailable
		}
		return nil
	}
	return nil
}

func groupAvailability(group relay.Group) string {
	switch strings.ToLower(strings.TrimSpace(group.Status)) {
	case "", GroupAvailabilityActive:
		return GroupAvailabilityActive
	default:
		return GroupAvailabilityInactive
	}
}

func selectReusableKeyByGroup(keys []relay.APIKey, groupID, username, email string) *relay.APIKey {
	usernameMatches := filterReusableKeysByGroup(keys, groupID, preferredCredentialName(username, ""))
	if selected := pickReusableKey(usernameMatches); selected != nil {
		return selected
	}
	emailPrefix := preferredCredentialName("", email)
	return pickReusableKey(filterReusableKeysByGroup(keys, groupID, emailPrefix))
}

func filterReusableKeysByGroup(keys []relay.APIKey, groupID, name string) []relay.APIKey {
	if strings.TrimSpace(name) == "" || strings.TrimSpace(groupID) == "" {
		return nil
	}
	filtered := make([]relay.APIKey, 0, len(keys))
	for _, key := range keys {
		if !strings.EqualFold(strings.TrimSpace(key.Status), "active") {
			continue
		}
		if key.Group == nil {
			continue
		}
		if strconv.FormatInt(key.Group.ID, 10) != strings.TrimSpace(groupID) {
			continue
		}
		if key.Name != name {
			continue
		}
		filtered = append(filtered, key)
	}
	return filtered
}

func (s *Service) resolveUserAndProvider(ctx context.Context, userID, providerID int) (*ent.User, relay.Provider, error) {
	u, err := s.entClient.User.Get(ctx, userID)
	if err != nil {
		return nil, nil, fmt.Errorf("get user: %w", err)
	}
	if _, err := s.entClient.RelayProvider.Get(ctx, providerID); err != nil {
		return nil, nil, fmt.Errorf("get provider: %w", err)
	}
	rp, err := s.resolver.Resolve(ctx, providerID)
	if err != nil {
		return nil, nil, fmt.Errorf("resolve relay provider %d: %w", providerID, err)
	}
	return u, rp, nil
}

func toCreateResult(created *relay.APIKeyWithSecret) *CreateGroupCredentialResult {
	return &CreateGroupCredentialResult{
		APIKeyID: created.ID,
		Name:     created.Name,
		Status:   created.Status,
		Secret:   created.Secret,
	}
}

func toExistingCreateResult(existing *relay.APIKey) *CreateGroupCredentialResult {
	if existing == nil {
		return nil
	}
	return &CreateGroupCredentialResult{
		APIKeyID: existing.ID,
		Name:     existing.Name,
		Status:   existing.Status,
		Secret:   existing.Key,
	}
}

func lockGroupCredentialCreate(userID, providerID int, groupID string) func() {
	key := fmt.Sprintf("%d:%d:%s", userID, providerID, strings.TrimSpace(groupID))
	actual, _ := groupCredentialCreateLocks.LoadOrStore(key, &sync.Mutex{})
	mu := actual.(*sync.Mutex)
	mu.Lock()
	return mu.Unlock
}

func timePtr(v time.Time) *time.Time {
	if v.IsZero() {
		return nil
	}
	copy := v
	return &copy
}

func (s *Service) withStoredRelayCredentials(ctx context.Context, u *ent.User) context.Context {
	credentialCtx, _ := s.withStoredRelayCredentialsIfAvailable(ctx, u)
	return credentialCtx
}

func (s *Service) withStoredRelayCredentialsIfAvailable(ctx context.Context, u *ent.User) (context.Context, bool) {
	if u == nil || u.RelayAuthPassword == nil || strings.TrimSpace(*u.RelayAuthPassword) == "" || strings.TrimSpace(s.encryptionKey) == "" {
		return ctx, false
	}
	password, err := pkg.Decrypt(strings.TrimSpace(*u.RelayAuthPassword), s.encryptionKey)
	if err != nil || strings.TrimSpace(password) == "" {
		return ctx, false
	}
	login := firstNonEmptyString(u.Email, u.Username)
	if strings.TrimSpace(login) == "" {
		return ctx, false
	}
	return relay.WithUserCredentials(ctx, login, password), true
}

func (s *Service) withRelayWriteCredentials(ctx context.Context, u *ent.User, rp relay.Provider) (context.Context, *ent.User, error) {
	if u == nil || u.RelayUserID == nil {
		return ctx, u, nil
	}
	if credentialCtx, ok := s.withStoredRelayCredentialsIfAvailable(ctx, u); ok {
		return credentialCtx, u, nil
	}
	return s.rotateRelayWriteCredential(ctx, u, rp)
}

func (s *Service) ensureRelayUserForWrite(ctx context.Context, u *ent.User, rp relay.Provider) (*ent.User, error) {
	if u == nil {
		return nil, fmt.Errorf("user is required")
	}
	if u.RelayUserID != nil {
		relayUser, err := rp.GetUser(ctx, int64(*u.RelayUserID))
		if err != nil {
			return nil, fmt.Errorf("verify relay user binding: %w", err)
		}
		if relayUser != nil && relayUser.ID > 0 {
			return u, nil
		}
	}

	relayUser, err := s.findRelayUserForLocalUser(ctx, u, rp)
	if err != nil {
		return nil, err
	}
	password := ""
	if relayUser == nil {
		password, err = generatedRelayPassword()
		if err != nil {
			return nil, fmt.Errorf("generate relay password: %w", err)
		}
		email := firstNonEmptyString(u.Email, u.Username)
		relayUser, err = rp.CreateUser(ctx, relay.CreateUserRequest{
			Username:    relayProvisionUsername(firstNonEmptyString(u.Username, email)),
			Email:       email,
			Password:    password,
			Notes:       "provisioned_by_ai_efficiency_user_setup",
			Concurrency: 5,
		})
		if err != nil {
			return nil, fmt.Errorf("create relay user: %w", err)
		}
	}
	if relayUser == nil || relayUser.ID <= 0 {
		return nil, fmt.Errorf("resolve relay user: missing relay user id")
	}

	update := u.Update().SetRelayUserID(int(relayUser.ID))
	if strings.TrimSpace(password) != "" {
		encrypted, err := s.encryptRelayPassword(password)
		if err != nil {
			return nil, err
		}
		update.SetRelayAuthPassword(encrypted)
	}
	updated, err := update.Save(ctx)
	if err != nil {
		return nil, fmt.Errorf("persist relay user binding: %w", err)
	}
	return updated, nil
}

func (s *Service) findRelayUserForLocalUser(ctx context.Context, u *ent.User, rp relay.Provider) (*relay.User, error) {
	if strings.TrimSpace(u.Email) != "" {
		relayUser, err := rp.FindUserByEmail(ctx, strings.TrimSpace(u.Email))
		if err != nil {
			return nil, fmt.Errorf("find relay user by email: %w", err)
		}
		if relayUser != nil {
			return relayUser, nil
		}
	}
	username := relayProvisionUsername(u.Username)
	if username != "" {
		relayUser, err := rp.FindUserByUsername(ctx, username)
		if err != nil {
			return nil, fmt.Errorf("find relay user by username: %w", err)
		}
		if relayUser != nil {
			return relayUser, nil
		}
	}
	if strings.TrimSpace(u.Username) != "" && strings.TrimSpace(u.Username) != username {
		relayUser, err := rp.FindUserByUsername(ctx, strings.TrimSpace(u.Username))
		if err != nil {
			return nil, fmt.Errorf("find relay user by legacy username: %w", err)
		}
		if relayUser != nil {
			return relayUser, nil
		}
	}
	return nil, nil
}

func (s *Service) rotateRelayWriteCredential(ctx context.Context, u *ent.User, rp relay.Provider) (context.Context, *ent.User, error) {
	if u == nil || u.RelayUserID == nil {
		return ctx, u, fmt.Errorf("user is not linked to a relay user")
	}
	password, err := generatedRelayPassword()
	if err != nil {
		return ctx, u, fmt.Errorf("generate relay password: %w", err)
	}
	if _, err := rp.UpdateUser(ctx, int64(*u.RelayUserID), relay.UpdateUserRequest{Password: password}); err != nil {
		return ctx, u, fmt.Errorf("update relay user password: %w", err)
	}
	encrypted, err := s.encryptRelayPassword(password)
	if err != nil {
		return ctx, u, err
	}
	updated, err := u.Update().SetRelayAuthPassword(encrypted).Save(ctx)
	if err != nil {
		return ctx, u, fmt.Errorf("persist relay auth password: %w", err)
	}
	login := firstNonEmptyString(updated.Email, updated.Username)
	if strings.TrimSpace(login) == "" {
		return ctx, updated, fmt.Errorf("relay credential login is required")
	}
	return relay.WithUserCredentials(ctx, login, password), updated, nil
}

func (s *Service) encryptRelayPassword(password string) (string, error) {
	if strings.TrimSpace(s.encryptionKey) == "" {
		return "", fmt.Errorf("encrypt relay auth password: encryption key is required")
	}
	encrypted, err := pkg.Encrypt(strings.TrimSpace(password), s.encryptionKey)
	if err != nil {
		return "", fmt.Errorf("encrypt relay auth password: %w", err)
	}
	return encrypted, nil
}

func generatedRelayPassword() (string, error) {
	var buf [32]byte
	if _, err := rand.Read(buf[:]); err != nil {
		return "", err
	}
	return base64.RawURLEncoding.EncodeToString(buf[:]), nil
}

func relayProvisionUsername(username string) string {
	username = strings.TrimSpace(username)
	if username == "" {
		return ""
	}
	if i := strings.Index(username, "@"); i > 0 {
		return strings.TrimSpace(username[:i])
	}
	return username
}

func firstNonEmptyString(values ...string) string {
	for _, value := range values {
		if strings.TrimSpace(value) != "" {
			return strings.TrimSpace(value)
		}
	}
	return ""
}
