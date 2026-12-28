package usersetup_test

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/ai-efficiency/backend/internal/usersetup"
	"github.com/google/go-cmp/cmp"
)

type fakeRelayProvider struct {
	keysByUser                 map[int64][]relay.APIKey
	usersByID                  map[int64]relay.User
	usersByEmail               map[string]relay.User
	usersByUsername            map[string]relay.User
	requireExistingUser        bool
	createUserCalls            []relay.CreateUserRequest
	nextUserID                 int64
	createResult               *relay.APIKeyWithSecret
	createErr                  error
	updatedStatuses            map[int64]string
	updatedUsers               map[int64]relay.UpdateUserRequest
	createCredentialLogin      string
	createCredentialPassword   string
	createCredentialUserID     int64
	updateCredentialLogin      string
	updateCredentialPassword   string
	lastCreateReq              relay.APIKeyCreateRequest
	requireUpdatedPassword     bool
	listUserAPIKeysFn          func(ctx context.Context, userID int64) ([]relay.APIKey, error)
	createUserAPIKeyFn         func(ctx context.Context, userID int64, req relay.APIKeyCreateRequest) (*relay.APIKeyWithSecret, error)
	listAllowedGroupsForUserFn func(ctx context.Context, userID int64) ([]relay.Group, error)
}

type versionedGroupResolver struct {
	provider             relay.Provider
	groups               []relay.Group
	providerID           int
	configurationVersion int64
	userID               int64
	calls                int
}

func (r *versionedGroupResolver) Resolve(_ context.Context, _ int) (relay.Provider, error) {
	return r.provider, nil
}

func (r *versionedGroupResolver) ListAllowedGroupsForUser(_ context.Context, providerID int, configurationVersion, userID int64) ([]relay.Group, error) {
	r.calls++
	r.providerID = providerID
	r.configurationVersion = configurationVersion
	r.userID = userID
	return append([]relay.Group(nil), r.groups...), nil
}

func (f *fakeRelayProvider) Ping(ctx context.Context) error { return nil }
func (f *fakeRelayProvider) Name() string                   { return "fake-relay" }
func (f *fakeRelayProvider) Authenticate(ctx context.Context, username, password string) (*relay.User, error) {
	return nil, errors.New("not implemented")
}
func (f *fakeRelayProvider) GetUser(ctx context.Context, userID int64) (*relay.User, error) {
	if f.usersByID != nil {
		if u, ok := f.usersByID[userID]; ok {
			copy := u
			return &copy, nil
		}
	}
	if f.requireExistingUser {
		return nil, nil
	}
	if _, ok := f.keysByUser[userID]; ok {
		return &relay.User{ID: userID}, nil
	}
	return nil, errors.New("not implemented")
}
func (f *fakeRelayProvider) ListAllowedGroupsForUser(ctx context.Context, userID int64) ([]relay.Group, error) {
	if f.listAllowedGroupsForUserFn != nil {
		return f.listAllowedGroupsForUserFn(ctx, userID)
	}
	return nil, nil
}
func (f *fakeRelayProvider) FindUserByEmail(ctx context.Context, email string) (*relay.User, error) {
	if f.usersByEmail != nil {
		if u, ok := f.usersByEmail[email]; ok {
			copy := u
			return &copy, nil
		}
	}
	return nil, nil
}
func (f *fakeRelayProvider) FindUserByUsername(ctx context.Context, username string) (*relay.User, error) {
	if f.usersByUsername != nil {
		if u, ok := f.usersByUsername[username]; ok {
			copy := u
			return &copy, nil
		}
	}
	return nil, nil
}
func (f *fakeRelayProvider) CreateUser(ctx context.Context, req relay.CreateUserRequest) (*relay.User, error) {
	f.createUserCalls = append(f.createUserCalls, req)
	id := f.nextUserID
	if id == 0 {
		id = 99
	}
	role := req.Role
	if strings.TrimSpace(role) == "" {
		role = "user"
	}
	u := relay.User{ID: id, Username: req.Username, Email: req.Email, Role: role, Notes: req.Notes}
	if f.usersByID == nil {
		f.usersByID = map[int64]relay.User{}
	}
	f.usersByID[id] = u
	if f.usersByEmail == nil {
		f.usersByEmail = map[string]relay.User{}
	}
	f.usersByEmail[req.Email] = u
	if f.usersByUsername == nil {
		f.usersByUsername = map[string]relay.User{}
	}
	f.usersByUsername[req.Username] = u
	return &u, nil
}
func (f *fakeRelayProvider) UpdateUser(ctx context.Context, userID int64, req relay.UpdateUserRequest) (*relay.User, error) {
	if f.updatedUsers == nil {
		f.updatedUsers = map[int64]relay.UpdateUserRequest{}
	}
	f.updatedUsers[userID] = req
	return &relay.User{ID: userID, Username: req.Username, Email: req.Email, Role: "user"}, nil
}
func (f *fakeRelayProvider) ChatCompletion(ctx context.Context, req relay.ChatCompletionRequest) (*relay.ChatCompletionResponse, error) {
	return nil, errors.New("not implemented")
}
func (f *fakeRelayProvider) ChatCompletionWithTools(ctx context.Context, req relay.ChatCompletionRequest, tools []relay.ToolDef) (*relay.ChatCompletionWithToolsResponse, error) {
	return nil, errors.New("not implemented")
}
func (f *fakeRelayProvider) GetUsageStats(ctx context.Context, userID int64, from, to time.Time) (*relay.UsageStats, error) {
	return nil, errors.New("not implemented")
}
func (f *fakeRelayProvider) ListUserAPIKeys(ctx context.Context, userID int64) ([]relay.APIKey, error) {
	if f.listUserAPIKeysFn != nil {
		return f.listUserAPIKeysFn(ctx, userID)
	}
	if f.requireExistingUser {
		if _, ok := f.usersByID[userID]; !ok {
			return nil, errors.New("relay user missing")
		}
	}
	if keys, ok := f.keysByUser[userID]; ok {
		cloned := make([]relay.APIKey, len(keys))
		copy(cloned, keys)
		return cloned, nil
	}
	return nil, nil
}
func (f *fakeRelayProvider) CreateUserAPIKey(ctx context.Context, userID int64, req relay.APIKeyCreateRequest) (*relay.APIKeyWithSecret, error) {
	if f.createUserAPIKeyFn != nil {
		return f.createUserAPIKeyFn(ctx, userID, req)
	}
	login, password, _ := relay.UserCredentialsFromContext(ctx)
	f.createCredentialLogin = login
	f.createCredentialPassword = password
	f.createCredentialUserID = userID
	f.lastCreateReq = req
	if f.requireUpdatedPassword {
		updateReq, ok := f.updatedUsers[userID]
		if !ok || strings.TrimSpace(updateReq.Password) == "" || password != updateReq.Password {
			return nil, relay.ErrInvalidCredentials
		}
	}
	if f.createErr != nil {
		return nil, f.createErr
	}
	return f.createResult, nil
}
func (f *fakeRelayProvider) UpdateUserAPIKeyStatus(ctx context.Context, keyID int64, status string) error {
	login, password, _ := relay.UserCredentialsFromContext(ctx)
	f.updateCredentialLogin = login
	f.updateCredentialPassword = password
	if f.updatedStatuses == nil {
		f.updatedStatuses = map[int64]string{}
	}
	f.updatedStatuses[keyID] = status
	return nil
}
func (f *fakeRelayProvider) RevokeUserAPIKey(ctx context.Context, keyID int64) error {
	return errors.New("not implemented")
}
func (f *fakeRelayProvider) ListUsageLogsByAPIKeyExact(ctx context.Context, apiKeyID int64, from, to time.Time) ([]relay.UsageLog, error) {
	return nil, errors.New("not implemented")
}
func (f *fakeRelayProvider) GetUserUsageDashboard(ctx context.Context, login, password string, params relay.UserUsageDashboardParams) (*relay.UserUsageDashboardResponse, error) {
	return nil, errors.New("not implemented")
}

func TestListProvidersOverlapsIndependentProvidersAndKeepsPrimaryFirst(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	secondary := client.RelayProvider.Create().
		SetName("secondary").SetDisplayName("Secondary").SetBaseURL("https://secondary.example.org").
		SetAdminAPIKey("test-admin-key").SetEnabled(true).SaveX(ctx)
	primary := client.RelayProvider.Create().
		SetName("primary").SetDisplayName("Primary").SetBaseURL("https://primary.example.org").
		SetAdminAPIKey("test-admin-key").SetEnabled(true).SetIsPrimary(true).SaveX(ctx)
	actor := client.User.Create().SetUsername("alice").SetEmail("alice@example.org").
		SetAuthSource(user.AuthSourceRelaySSO).SetRelayUserID(17).SaveX(ctx)
	secondaryStarted := make(chan struct{})
	primaryRelay := &fakeRelayProvider{
		listUserAPIKeysFn: func(ctx context.Context, _ int64) ([]relay.APIKey, error) {
			select {
			case <-secondaryStarted:
				return nil, nil
			case <-ctx.Done():
				return nil, ctx.Err()
			}
		},
		listAllowedGroupsForUserFn: func(context.Context, int64) ([]relay.Group, error) {
			return []relay.Group{{ID: 42, Name: "Group Alpha", Platform: "openai"}}, nil
		},
	}
	secondaryRelay := &fakeRelayProvider{
		listUserAPIKeysFn: func(context.Context, int64) ([]relay.APIKey, error) {
			close(secondaryStarted)
			return nil, nil
		},
		listAllowedGroupsForUserFn: func(context.Context, int64) ([]relay.Group, error) {
			return []relay.Group{{ID: 43, Name: "Group Beta", Platform: "anthropic"}}, nil
		},
	}
	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, id int) (relay.Provider, error) {
		switch id {
		case primary.ID:
			return primaryRelay, nil
		case secondary.ID:
			return secondaryRelay, nil
		default:
			return nil, fmt.Errorf("unexpected provider %d", id)
		}
	}))
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()

	result, err := svc.ListProviders(ctx, usersetup.ListProvidersRequest{UserID: actor.ID})
	if err != nil {
		t.Fatalf("ListProviders() unexpected error: %v", err)
	}
	if len(result.Providers) != 2 || result.Providers[0].ID != primary.ID || result.Providers[1].ID != secondary.ID {
		t.Fatalf("expected primary and secondary result order, got %+v", result.Providers)
	}
	if len(result.Providers[0].Groups) != 1 || result.Providers[0].Groups[0].GroupID != "42" ||
		len(result.Providers[1].Groups) != 1 || result.Providers[1].Groups[0].GroupID != "43" {
		t.Fatalf("expected each provider's own eligible group, got %+v", result.Providers)
	}
}

func TestListProvidersCancelsRemainingReadsWithoutReturningPartialCredentials(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	primary := client.RelayProvider.Create().
		SetName("primary").SetDisplayName("Primary").SetBaseURL("https://primary.example.org").
		SetAdminAPIKey("test-admin-key").SetEnabled(true).SetIsPrimary(true).SaveX(ctx)
	secondary := client.RelayProvider.Create().
		SetName("secondary").SetDisplayName("Secondary").SetBaseURL("https://secondary.example.org").
		SetAdminAPIKey("test-admin-key").SetEnabled(true).SaveX(ctx)
	actor := client.User.Create().SetUsername("alice").SetEmail("alice@example.org").
		SetAuthSource(user.AuthSourceRelaySSO).SetRelayUserID(17).SaveX(ctx)
	primaryStarted := make(chan struct{})
	primaryCanceled := make(chan struct{})
	failure := errors.New("test upstream failure")
	primaryRelay := &fakeRelayProvider{
		listUserAPIKeysFn: func(ctx context.Context, _ int64) ([]relay.APIKey, error) {
			close(primaryStarted)
			<-ctx.Done()
			close(primaryCanceled)
			return nil, ctx.Err()
		},
	}
	secondaryRelay := &fakeRelayProvider{
		listUserAPIKeysFn: func(ctx context.Context, _ int64) ([]relay.APIKey, error) {
			select {
			case <-primaryStarted:
				return nil, failure
			case <-ctx.Done():
				return nil, ctx.Err()
			}
		},
	}
	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, id int) (relay.Provider, error) {
		switch id {
		case primary.ID:
			return primaryRelay, nil
		case secondary.ID:
			return secondaryRelay, nil
		default:
			return nil, fmt.Errorf("unexpected provider %d", id)
		}
	}))
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()

	result, err := svc.ListProviders(ctx, usersetup.ListProvidersRequest{UserID: actor.ID})
	if result != nil || !errors.Is(err, failure) {
		t.Fatalf("expected the upstream error without a partial result, got result=%v error=%v", result, err)
	}
	select {
	case <-primaryCanceled:
	default:
		t.Fatal("remaining provider read was not canceled before returning")
	}
}

func TestListProvidersReturnsOnlyAllowedGroups(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceRelaySSO).
		SetRole(user.RoleAdmin).
		SetRelayUserID(1).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		keysByUser: map[int64][]relay.APIKey{
			1: {
				{ID: 20, UserID: 1, Key: "sk-existing-openai-123456", Name: "alice", Status: "active", Group: &relay.Group{ID: 6, Name: "Group Alpha", Platform: "openai"}, CreatedAt: time.Now()},
				{ID: 21, UserID: 1, Name: "other", Status: "active", Group: &relay.Group{ID: 99, Name: "Other", Platform: "openai"}, CreatedAt: time.Now()},
			},
		},
		listAllowedGroupsForUserFn: func(_ context.Context, userID int64) ([]relay.Group, error) {
			if userID != 1 {
				t.Fatalf("userID = %d, want 1", userID)
			}
			return []relay.Group{
				{ID: 5, Name: "Group Gamma", Platform: "anthropic"},
				{ID: 6, Name: "Group Alpha", Platform: "openai", AllowMessagesDispatch: true},
				{ID: 7, Name: "Group Gemini", Platform: "gemini"},
				{ID: 8, Name: "Group Antigravity", Platform: "antigravity"},
				{ID: 9, Name: "Group Grok", Platform: "grok"},
				{ID: 10, Name: "Group OpenAI Strict", Platform: "openai"},
				{ID: 11, Name: "Group Composite", Platform: "composite"},
				{ID: 12, Name: "Group DeepSeek", Platform: "deepseek"},
			}, nil
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		if providerID != provider.ID {
			t.Fatalf("providerID = %d, want %d", providerID, provider.ID)
		}
		return fakeRelay, nil
	}), "d98460dc58409c713d1586802217c23932d58c95479641e4b0fec1c740386696")

	resp, err := svc.ListProviders(ctx, usersetup.ListProvidersRequest{UserID: localUser.ID})
	if err != nil {
		t.Fatalf("ListProviders() unexpected error: %v", err)
	}
	if len(resp.Providers) != 1 {
		t.Fatalf("providers len = %d, want 1", len(resp.Providers))
	}
	got := resp.Providers[0]
	if diff := cmp.Diff([]string{"5", "8", "11", "12", "7", "9", "10", "6"}, groupIDs(got.Groups)); diff != "" {
		t.Fatalf("group mismatch (-want +got):\n%s", diff)
	}
	groupsByID := make(map[string]usersetup.GroupCredentialSummary, len(got.Groups))
	for _, group := range got.Groups {
		groupsByID[group.GroupID] = group
	}
	anthropicGroup := groupsByID["5"]
	openAIGroup := groupsByID["6"]
	geminiGroup := groupsByID["7"]
	antigravityGroup := groupsByID["8"]
	grokGroup := groupsByID["9"]
	strictOpenAIGroup := groupsByID["10"]
	compositeGroup := groupsByID["11"]
	deepSeekGroup := groupsByID["12"]
	if anthropicGroup.GroupName != "Group Gamma" || anthropicGroup.Platform != "anthropic" {
		t.Fatalf("unexpected anthropic group: %+v", anthropicGroup)
	}
	if diff := cmp.Diff([]string{"messages", "responses", "chat_completions"}, anthropicGroup.SupportedProtocols); diff != "" {
		t.Fatalf("anthropic protocols mismatch (-want +got):\n%s", diff)
	}
	if anthropicGroup.RecommendedProtocol != "messages" {
		t.Fatalf("anthropic recommended protocol = %q, want messages", anthropicGroup.RecommendedProtocol)
	}
	if diff := cmp.Diff([]string{"responses", "chat_completions", "messages"}, openAIGroup.SupportedProtocols); diff != "" {
		t.Fatalf("openai protocols mismatch (-want +got):\n%s", diff)
	}
	if openAIGroup.RecommendedProtocol != "responses" {
		t.Fatalf("openai recommended protocol = %q, want responses", openAIGroup.RecommendedProtocol)
	}
	if deepSeekGroup.Platform != "deepseek" {
		t.Fatalf("unexpected deepseek group: %+v", deepSeekGroup)
	}
	if diff := cmp.Diff([]string{"responses", "chat_completions"}, deepSeekGroup.SupportedProtocols); diff != "" {
		t.Fatalf("deepseek protocols mismatch (-want +got):\n%s", diff)
	}
	if deepSeekGroup.RecommendedProtocol != "responses" {
		t.Fatalf("deepseek recommended protocol = %q, want responses", deepSeekGroup.RecommendedProtocol)
	}
	if diff := cmp.Diff([]string{"chat_completions", "responses", "messages", "generate_content"}, compositeGroup.SupportedProtocols); diff != "" {
		t.Fatalf("composite protocols mismatch (-want +got):\n%s", diff)
	}
	if compositeGroup.RecommendedProtocol != "chat_completions" {
		t.Fatalf("composite recommended protocol = %q, want chat_completions", compositeGroup.RecommendedProtocol)
	}
	if diff := cmp.Diff([]string{"generate_content", "chat_completions"}, geminiGroup.SupportedProtocols); diff != "" {
		t.Fatalf("gemini protocols mismatch (-want +got):\n%s", diff)
	}
	if geminiGroup.RecommendedProtocol != "generate_content" {
		t.Fatalf("gemini recommended protocol = %q, want generate_content", geminiGroup.RecommendedProtocol)
	}
	if diff := cmp.Diff([]string{"messages", "antigravity_generate_content"}, antigravityGroup.SupportedProtocols); diff != "" {
		t.Fatalf("antigravity protocols mismatch (-want +got):\n%s", diff)
	}
	if antigravityGroup.RecommendedProtocol != "messages" {
		t.Fatalf("antigravity recommended protocol = %q, want messages", antigravityGroup.RecommendedProtocol)
	}
	if diff := cmp.Diff([]string{"responses", "chat_completions", "messages"}, grokGroup.SupportedProtocols); diff != "" {
		t.Fatalf("grok protocols mismatch (-want +got):\n%s", diff)
	}
	if grokGroup.RecommendedProtocol != "responses" {
		t.Fatalf("grok recommended protocol = %q, want responses", grokGroup.RecommendedProtocol)
	}
	if diff := cmp.Diff([]string{"responses", "chat_completions"}, strictOpenAIGroup.SupportedProtocols); diff != "" {
		t.Fatalf("strict openai protocols mismatch (-want +got):\n%s", diff)
	}
	if openAIGroup.Credential.APIKeyID != 20 {
		t.Fatalf("group credential api key id = %d, want 20", openAIGroup.Credential.APIKeyID)
	}
	if openAIGroup.Credential.Key != "sk-existing-openai-123456" {
		t.Fatalf("group credential key = %q, want full API key", openAIGroup.Credential.Key)
	}
}

func TestAllowedGroupsUseVersionedSharedResolver(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("Sub2API").
		SetBaseURL("https://relay.example.com").
		SetAdminAPIKey("test-admin-key").
		SetEnabled(true).
		SetIsPrimary(true).
		SaveX(ctx)
	localUser := client.User.Create().
		SetUsername("alice").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceRelaySSO).
		SetRole(user.RoleUser).
		SetRelayUserID(42).
		SaveX(ctx)
	fakeRelay := &fakeRelayProvider{
		keysByUser: map[int64][]relay.APIKey{42: {}},
		listAllowedGroupsForUserFn: func(context.Context, int64) ([]relay.Group, error) {
			return nil, errors.New("uncached group resolver was called")
		},
	}
	resolver := &versionedGroupResolver{
		provider: fakeRelay,
		groups:   []relay.Group{{ID: 5, Name: "Group Alpha", Platform: "openai"}},
	}
	svc := usersetup.NewService(client, resolver, "d98460dc58409c713d1586802217c23932d58c95479641e4b0fec1c740386696")

	response, err := svc.ListProviders(ctx, usersetup.ListProvidersRequest{UserID: localUser.ID})
	if err != nil {
		t.Fatalf("ListProviders() unexpected error: %v", err)
	}
	if resolver.calls != 1 || resolver.providerID != provider.ID || resolver.configurationVersion != provider.ConfigurationVersion || resolver.userID != 42 {
		t.Fatalf("versioned group resolver calls=%d provider=%d version=%d user=%d", resolver.calls, resolver.providerID, resolver.configurationVersion, resolver.userID)
	}
	if len(response.Providers) != 1 || len(response.Providers[0].Groups) != 1 || response.Providers[0].Groups[0].GroupID != "5" {
		t.Fatalf("provider groups = %#v", response.Providers)
	}
}

func TestCreateGroupCredentialUsesSelectedGroupID(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	encryptedPassword, err := pkg.Encrypt("sso-password", encryptionKey)
	if err != nil {
		t.Fatalf("Encrypt() unexpected error: %v", err)
	}

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceRelaySSO).
		SetRole(user.RoleAdmin).
		SetRelayUserID(1).
		SetRelayAuthPassword(encryptedPassword).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		keysByUser: map[int64][]relay.APIKey{1: {}},
		usersByID: map[int64]relay.User{
			1: {ID: 1, Email: "alice@example.com", Username: "alice@example.com", Role: "user"},
		},
		createResult: &relay.APIKeyWithSecret{
			APIKey: relay.APIKey{
				ID:        701,
				UserID:    1,
				Name:      "alice",
				Status:    "active",
				CreatedAt: time.Now(),
				Group:     &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"},
			},
			Secret: "sk-openai",
		},
		listAllowedGroupsForUserFn: func(_ context.Context, userID int64) ([]relay.Group, error) {
			return []relay.Group{
				{ID: 42, Name: "Group Alpha", Platform: "openai"},
				{ID: 43, Name: "Group Beta", Platform: "openai"},
			}, nil
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	got, err := svc.CreateGroupCredential(ctx, usersetup.CreateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if err != nil {
		t.Fatalf("CreateGroupCredential() unexpected error: %v", err)
	}
	if got.Name != "alice" {
		t.Fatalf("name = %q, want alice", got.Name)
	}
	if fakeRelay.lastCreateReq.GroupID != "42" {
		t.Fatalf("group id = %q, want 42", fakeRelay.lastCreateReq.GroupID)
	}
	if fakeRelay.createCredentialLogin != "alice@example.com" || fakeRelay.createCredentialPassword != "sso-password" {
		t.Fatalf("create credentials = (%q, %q), want stored SSO credentials", fakeRelay.createCredentialLogin, fakeRelay.createCredentialPassword)
	}
}

func TestCreateGroupCredentialConcurrentCallsAreIdempotent(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	encryptedPassword, err := pkg.Encrypt("sso-password", encryptionKey)
	if err != nil {
		t.Fatalf("Encrypt() unexpected error: %v", err)
	}

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceRelaySSO).
		SetRole(user.RoleUser).
		SetRelayUserID(1).
		SetRelayAuthPassword(encryptedPassword).
		SaveX(ctx)

	var keysMu sync.Mutex
	var keys []relay.APIKey
	var listCalls int32
	var createCalls int32
	fakeRelay := &fakeRelayProvider{
		usersByID: map[int64]relay.User{
			1: {ID: 1, Email: "alice@example.com", Username: "alice@example.com", Role: "user"},
		},
	}
	fakeRelay.listUserAPIKeysFn = func(_ context.Context, userID int64) ([]relay.APIKey, error) {
		keysMu.Lock()
		snapshot := append([]relay.APIKey(nil), keys...)
		keysMu.Unlock()
		call := atomic.AddInt32(&listCalls, 1)
		if call == 1 {
			deadline := time.After(100 * time.Millisecond)
			for atomic.LoadInt32(&listCalls) < 2 {
				select {
				case <-deadline:
					return snapshot, nil
				default:
					time.Sleep(time.Millisecond)
				}
			}
		}
		return snapshot, nil
	}
	fakeRelay.createUserAPIKeyFn = func(ctx context.Context, userID int64, req relay.APIKeyCreateRequest) (*relay.APIKeyWithSecret, error) {
		login, password, _ := relay.UserCredentialsFromContext(ctx)
		if login != "alice@example.com" || password != "sso-password" {
			t.Fatalf("create credentials = (%q, %q), want stored SSO credentials", login, password)
		}
		id := int64(700 + atomic.AddInt32(&createCalls, 1))
		created := relay.APIKey{
			ID:        id,
			UserID:    userID,
			Key:       fmt.Sprintf("sk-created-%d", id),
			Name:      req.Name,
			Status:    "active",
			CreatedAt: time.Now(),
			Group:     &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"},
		}
		keysMu.Lock()
		keys = append(keys, created)
		keysMu.Unlock()
		return &relay.APIKeyWithSecret{APIKey: created, Secret: created.Key}, nil
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	type result struct {
		got *usersetup.CreateGroupCredentialResult
		err error
	}
	results := make(chan result, 2)
	for i := 0; i < 2; i++ {
		go func() {
			got, err := svc.CreateGroupCredential(ctx, usersetup.CreateGroupCredentialRequest{
				UserID:     localUser.ID,
				ProviderID: provider.ID,
				GroupID:    "42",
			})
			results <- result{got: got, err: err}
		}()
	}

	first := <-results
	second := <-results
	if first.err != nil || second.err != nil {
		t.Fatalf("CreateGroupCredential() errors = (%v, %v), want nil", first.err, second.err)
	}
	if first.got == nil || second.got == nil {
		t.Fatalf("CreateGroupCredential() returned nil result: %#v %#v", first.got, second.got)
	}
	if first.got.APIKeyID != second.got.APIKeyID {
		t.Fatalf("api key ids = (%d, %d), want same id", first.got.APIKeyID, second.got.APIKeyID)
	}
	if got := atomic.LoadInt32(&createCalls); got != 1 {
		t.Fatalf("create calls = %d, want 1", got)
	}
}

func TestCreateGroupCredentialCreatesRelayUserWhenLocalUserHasNoRelayBinding(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceLdap).
		SetRole(user.RoleUser).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		nextUserID: 55,
		createResult: &relay.APIKeyWithSecret{
			APIKey: relay.APIKey{
				ID:     701,
				UserID: 55,
				Name:   "alice",
				Status: "active",
				Group:  &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"},
			},
			Secret: "sk-openai",
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	got, err := svc.CreateGroupCredential(ctx, usersetup.CreateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if err != nil {
		t.Fatalf("CreateGroupCredential() unexpected error: %v", err)
	}
	if got.Secret != "sk-openai" {
		t.Fatalf("secret = %q, want sk-openai", got.Secret)
	}
	if len(fakeRelay.createUserCalls) != 1 {
		t.Fatalf("expected relay user creation, got %+v", fakeRelay.createUserCalls)
	}
	createdUserReq := fakeRelay.createUserCalls[0]
	if createdUserReq.Username != "alice" || createdUserReq.Email != "alice@example.com" || strings.TrimSpace(createdUserReq.Password) == "" {
		t.Fatalf("unexpected relay create user request: %+v", createdUserReq)
	}
	if fakeRelay.createCredentialUserID != 55 {
		t.Fatalf("create key user id = %d, want 55", fakeRelay.createCredentialUserID)
	}
	if fakeRelay.createCredentialLogin != "alice@example.com" || fakeRelay.createCredentialPassword != createdUserReq.Password {
		t.Fatalf("create credentials = (%q, %q), want generated relay credentials", fakeRelay.createCredentialLogin, fakeRelay.createCredentialPassword)
	}

	reloaded, err := client.User.Get(ctx, localUser.ID)
	if err != nil {
		t.Fatalf("reload user: %v", err)
	}
	if reloaded.RelayUserID == nil || *reloaded.RelayUserID != 55 {
		t.Fatalf("relay_user_id = %v, want 55", reloaded.RelayUserID)
	}
	if reloaded.RelayAuthPassword == nil || strings.TrimSpace(*reloaded.RelayAuthPassword) == "" {
		t.Fatal("expected generated relay password to be stored")
	}
	decrypted, err := pkg.Decrypt(*reloaded.RelayAuthPassword, encryptionKey)
	if err != nil {
		t.Fatalf("Decrypt() unexpected error: %v", err)
	}
	if decrypted != createdUserReq.Password {
		t.Fatalf("stored relay password does not match created relay password")
	}
}

func TestCreateGroupCredentialRecreatesRelayUserWhenStoredRelayBindingIsMissingUpstream(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceLdap).
		SetRole(user.RoleUser).
		SetRelayUserID(1).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		requireExistingUser: true,
		nextUserID:          55,
		createResult: &relay.APIKeyWithSecret{
			APIKey: relay.APIKey{
				ID:     701,
				UserID: 55,
				Name:   "alice",
				Status: "active",
				Group:  &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"},
			},
			Secret: "sk-openai",
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	got, err := svc.CreateGroupCredential(ctx, usersetup.CreateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if err != nil {
		t.Fatalf("CreateGroupCredential() unexpected error: %v", err)
	}
	if got.Secret != "sk-openai" {
		t.Fatalf("secret = %q, want sk-openai", got.Secret)
	}
	if len(fakeRelay.createUserCalls) != 1 {
		t.Fatalf("expected relay user recreation, got %+v", fakeRelay.createUserCalls)
	}
	createdUserReq := fakeRelay.createUserCalls[0]
	if createdUserReq.Username != "alice" || createdUserReq.Email != "alice@example.com" || strings.TrimSpace(createdUserReq.Password) == "" {
		t.Fatalf("unexpected relay create user request: %+v", createdUserReq)
	}
	if fakeRelay.createCredentialUserID != 55 {
		t.Fatalf("create key user id = %d, want 55", fakeRelay.createCredentialUserID)
	}
	if fakeRelay.createCredentialLogin != "alice@example.com" || fakeRelay.createCredentialPassword != createdUserReq.Password {
		t.Fatalf("create credentials = (%q, %q), want generated relay credentials", fakeRelay.createCredentialLogin, fakeRelay.createCredentialPassword)
	}

	reloaded, err := client.User.Get(ctx, localUser.ID)
	if err != nil {
		t.Fatalf("reload user: %v", err)
	}
	if reloaded.RelayUserID == nil || *reloaded.RelayUserID != 55 {
		t.Fatalf("relay_user_id = %v, want 55", reloaded.RelayUserID)
	}
	if reloaded.RelayAuthPassword == nil || strings.TrimSpace(*reloaded.RelayAuthPassword) == "" {
		t.Fatal("expected generated relay password to be stored")
	}
	decrypted, err := pkg.Decrypt(*reloaded.RelayAuthPassword, encryptionKey)
	if err != nil {
		t.Fatalf("Decrypt() unexpected error: %v", err)
	}
	if decrypted != createdUserReq.Password {
		t.Fatalf("stored relay password does not match recreated relay password")
	}
}

func TestCreateGroupCredentialRotatesRelayPasswordForExistingLDAPUserWithoutStoredRelayPassword(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceLdap).
		SetRole(user.RoleUser).
		SetRelayUserID(1).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		keysByUser: map[int64][]relay.APIKey{1: {}},
		usersByID: map[int64]relay.User{
			1: {ID: 1, Email: "alice@example.com", Username: "alice@example.com", Role: "user"},
		},
		createResult: &relay.APIKeyWithSecret{
			APIKey: relay.APIKey{
				ID:     701,
				UserID: 1,
				Name:   "alice",
				Status: "active",
				Group:  &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"},
			},
			Secret: "sk-openai",
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	got, err := svc.CreateGroupCredential(ctx, usersetup.CreateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if err != nil {
		t.Fatalf("CreateGroupCredential() unexpected error: %v", err)
	}
	if got.Secret != "sk-openai" {
		t.Fatalf("secret = %q, want sk-openai", got.Secret)
	}
	updateReq, ok := fakeRelay.updatedUsers[1]
	if !ok || strings.TrimSpace(updateReq.Password) == "" {
		t.Fatalf("expected generated relay password update, got %+v", fakeRelay.updatedUsers)
	}
	if fakeRelay.createCredentialLogin != "alice@example.com" || fakeRelay.createCredentialPassword != updateReq.Password {
		t.Fatalf("create credentials = (%q, %q), want generated relay credentials", fakeRelay.createCredentialLogin, fakeRelay.createCredentialPassword)
	}

	reloaded, err := client.User.Get(ctx, localUser.ID)
	if err != nil {
		t.Fatalf("reload user: %v", err)
	}
	if reloaded.RelayAuthPassword == nil || strings.TrimSpace(*reloaded.RelayAuthPassword) == "" {
		t.Fatal("expected generated relay password to be stored")
	}
	decrypted, err := pkg.Decrypt(*reloaded.RelayAuthPassword, encryptionKey)
	if err != nil {
		t.Fatalf("Decrypt() unexpected error: %v", err)
	}
	if decrypted != updateReq.Password {
		t.Fatalf("stored relay password does not match generated password")
	}
}

func TestCreateGroupCredentialRotatesRelayPasswordForExistingRelaySSOUserWithoutStoredRelayPassword(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceRelaySSO).
		SetRole(user.RoleUser).
		SetRelayUserID(1).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		keysByUser: map[int64][]relay.APIKey{1: {}},
		usersByID: map[int64]relay.User{
			1: {ID: 1, Email: "alice@example.com", Username: "alice@example.com", Role: "user"},
		},
		createResult: &relay.APIKeyWithSecret{
			APIKey: relay.APIKey{
				ID:     711,
				UserID: 1,
				Name:   "alice",
				Status: "active",
				Group:  &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"},
			},
			Secret: "sk-openai",
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	got, err := svc.CreateGroupCredential(ctx, usersetup.CreateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if err != nil {
		t.Fatalf("CreateGroupCredential() unexpected error: %v", err)
	}
	if got.Secret != "sk-openai" {
		t.Fatalf("secret = %q, want sk-openai", got.Secret)
	}
	updateReq, ok := fakeRelay.updatedUsers[1]
	if !ok || strings.TrimSpace(updateReq.Password) == "" {
		t.Fatalf("expected generated relay password update, got %+v", fakeRelay.updatedUsers)
	}
	if fakeRelay.createCredentialLogin != "alice@example.com" || fakeRelay.createCredentialPassword != updateReq.Password {
		t.Fatalf("create credentials = (%q, %q), want generated relay credentials", fakeRelay.createCredentialLogin, fakeRelay.createCredentialPassword)
	}
}

func TestCreateGroupCredentialRetriesWithRotatedPasswordWhenStoredRelayPasswordIsInvalid(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	encryptedPassword, err := pkg.Encrypt("stale-password", encryptionKey)
	if err != nil {
		t.Fatalf("Encrypt() unexpected error: %v", err)
	}

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceLdap).
		SetRole(user.RoleUser).
		SetRelayUserID(1).
		SetRelayAuthPassword(encryptedPassword).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		keysByUser:             map[int64][]relay.APIKey{1: {}},
		requireUpdatedPassword: true,
		usersByID: map[int64]relay.User{
			1: {ID: 1, Email: "alice@example.com", Username: "alice@example.com", Role: "user"},
		},
		createResult: &relay.APIKeyWithSecret{
			APIKey: relay.APIKey{
				ID:     711,
				UserID: 1,
				Name:   "alice",
				Status: "active",
				Group:  &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"},
			},
			Secret: "sk-openai",
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	got, err := svc.CreateGroupCredential(ctx, usersetup.CreateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if err != nil {
		t.Fatalf("CreateGroupCredential() unexpected error: %v", err)
	}
	if got.Secret != "sk-openai" {
		t.Fatalf("secret = %q, want sk-openai", got.Secret)
	}
	updateReq, ok := fakeRelay.updatedUsers[1]
	if !ok || strings.TrimSpace(updateReq.Password) == "" || updateReq.Password == "stale-password" {
		t.Fatalf("expected stale password to be rotated, got %+v", fakeRelay.updatedUsers)
	}
	if fakeRelay.createCredentialLogin != "alice@example.com" || fakeRelay.createCredentialPassword != updateReq.Password {
		t.Fatalf("create credentials = (%q, %q), want rotated relay credentials", fakeRelay.createCredentialLogin, fakeRelay.createCredentialPassword)
	}

	reloaded, err := client.User.Get(ctx, localUser.ID)
	if err != nil {
		t.Fatalf("reload user: %v", err)
	}
	decrypted, err := pkg.Decrypt(*reloaded.RelayAuthPassword, encryptionKey)
	if err != nil {
		t.Fatalf("Decrypt() unexpected error: %v", err)
	}
	if decrypted != updateReq.Password {
		t.Fatalf("stored relay password does not match rotated password")
	}
}

func TestCreateGroupCredentialRotatesRelayPasswordForRelayAdminUserWithoutStoredRelayPassword(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceLdap).
		SetRole(user.RoleUser).
		SetRelayUserID(1).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		keysByUser: map[int64][]relay.APIKey{1: {}},
		usersByID: map[int64]relay.User{
			1: {ID: 1, Email: "alice@example.com", Username: "alice@example.com", Role: "admin"},
		},
		createResult: &relay.APIKeyWithSecret{
			APIKey: relay.APIKey{
				ID:     721,
				UserID: 1,
				Name:   "alice",
				Status: "active",
				Group:  &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"},
			},
			Secret: "sk-openai",
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	got, err := svc.CreateGroupCredential(ctx, usersetup.CreateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if err != nil {
		t.Fatalf("CreateGroupCredential() unexpected error: %v", err)
	}
	if got.Secret != "sk-openai" {
		t.Fatalf("secret = %q, want sk-openai", got.Secret)
	}
	updateReq, ok := fakeRelay.updatedUsers[1]
	if !ok || strings.TrimSpace(updateReq.Password) == "" {
		t.Fatalf("expected generated relay password update, got %+v", fakeRelay.updatedUsers)
	}
	if fakeRelay.createCredentialLogin != "alice@example.com" || fakeRelay.createCredentialPassword != updateReq.Password {
		t.Fatalf("create credentials = (%q, %q), want generated relay credentials", fakeRelay.createCredentialLogin, fakeRelay.createCredentialPassword)
	}
	reloaded, err := client.User.Get(ctx, localUser.ID)
	if err != nil {
		t.Fatalf("reload user: %v", err)
	}
	if reloaded.RelayAuthPassword == nil || strings.TrimSpace(*reloaded.RelayAuthPassword) == "" {
		t.Fatalf("expected generated relay password to be stored locally")
	}
	decrypted, err := pkg.Decrypt(*reloaded.RelayAuthPassword, encryptionKey)
	if err != nil {
		t.Fatalf("Decrypt() unexpected error: %v", err)
	}
	if decrypted != updateReq.Password {
		t.Fatalf("stored relay password does not match generated password")
	}
}

func TestCreateGroupCredentialUsesStoredRelayPasswordForRelayAdminUser(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	encryptedPassword, err := pkg.Encrypt("sso-password", encryptionKey)
	if err != nil {
		t.Fatalf("Encrypt() unexpected error: %v", err)
	}

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceLdap).
		SetRole(user.RoleAdmin).
		SetRelayUserID(1).
		SetRelayAuthPassword(encryptedPassword).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		keysByUser: map[int64][]relay.APIKey{1: {}},
		usersByID: map[int64]relay.User{
			1: {ID: 1, Email: "alice@example.com", Username: "alice@example.com", Role: "admin"},
		},
		createResult: &relay.APIKeyWithSecret{
			APIKey: relay.APIKey{
				ID:     722,
				UserID: 1,
				Name:   "alice",
				Status: "active",
				Group:  &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"},
			},
			Secret: "sk-openai",
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	got, err := svc.CreateGroupCredential(ctx, usersetup.CreateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if err != nil {
		t.Fatalf("CreateGroupCredential() unexpected error: %v", err)
	}
	if got.Secret != "sk-openai" {
		t.Fatalf("secret = %q, want sk-openai", got.Secret)
	}
	if len(fakeRelay.updatedUsers) != 0 {
		t.Fatalf("relay admin user password must not be repaired, got updates: %+v", fakeRelay.updatedUsers)
	}
	if fakeRelay.createCredentialLogin != "alice@example.com" || fakeRelay.createCredentialPassword != "sso-password" {
		t.Fatalf("create credentials = (%q, %q), want stored SSO credentials", fakeRelay.createCredentialLogin, fakeRelay.createCredentialPassword)
	}
	reloaded, err := client.User.Get(ctx, localUser.ID)
	if err != nil {
		t.Fatalf("reload user: %v", err)
	}
	if reloaded.RelayAuthPassword == nil || strings.TrimSpace(*reloaded.RelayAuthPassword) == "" {
		t.Fatalf("relay admin user stored password must be preserved")
	}
	decrypted, err := pkg.Decrypt(*reloaded.RelayAuthPassword, encryptionKey)
	if err != nil {
		t.Fatalf("Decrypt() unexpected error: %v", err)
	}
	if decrypted != "sso-password" {
		t.Fatalf("stored relay password = %q, want sso-password", decrypted)
	}
}

func TestRegenerateGroupCredentialUsesStoredRelayPasswordForRelayAdminUser(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	encryptedPassword, err := pkg.Encrypt("sso-password", encryptionKey)
	if err != nil {
		t.Fatalf("Encrypt() unexpected error: %v", err)
	}

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceLdap).
		SetRole(user.RoleAdmin).
		SetRelayUserID(1).
		SetRelayAuthPassword(encryptedPassword).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		keysByUser: map[int64][]relay.APIKey{
			1: {
				{ID: 801, UserID: 1, Name: "alice", Status: "active", Group: &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"}, CreatedAt: time.Now()},
			},
		},
		usersByID: map[int64]relay.User{
			1: {ID: 1, Email: "alice@example.com", Username: "alice@example.com", Role: "admin"},
		},
		createResult: &relay.APIKeyWithSecret{
			APIKey: relay.APIKey{ID: 802, UserID: 1, Name: "alice", Status: "active", Group: &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"}},
			Secret: "sk-regenerated",
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	got, err := svc.RegenerateGroupCredential(ctx, usersetup.RegenerateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if err != nil {
		t.Fatalf("RegenerateGroupCredential() unexpected error: %v", err)
	}
	if got.Secret != "sk-regenerated" {
		t.Fatalf("secret = %q, want sk-regenerated", got.Secret)
	}
	if len(fakeRelay.updatedUsers) != 0 {
		t.Fatalf("relay admin user password must not be repaired, got updates: %+v", fakeRelay.updatedUsers)
	}
	if fakeRelay.createCredentialLogin != "alice@example.com" || fakeRelay.createCredentialPassword != "sso-password" {
		t.Fatalf("create credentials = (%q, %q), want stored SSO credentials", fakeRelay.createCredentialLogin, fakeRelay.createCredentialPassword)
	}
	if fakeRelay.updateCredentialLogin != "alice@example.com" || fakeRelay.updateCredentialPassword != "sso-password" {
		t.Fatalf("update credentials = (%q, %q), want stored SSO credentials", fakeRelay.updateCredentialLogin, fakeRelay.updateCredentialPassword)
	}
	if diff := cmp.Diff(map[int64]string{801: "inactive"}, fakeRelay.updatedStatuses); diff != "" {
		t.Fatalf("updated statuses mismatch (-want +got):\n%s", diff)
	}
	reloaded, err := client.User.Get(ctx, localUser.ID)
	if err != nil {
		t.Fatalf("reload user: %v", err)
	}
	if reloaded.RelayAuthPassword == nil || strings.TrimSpace(*reloaded.RelayAuthPassword) == "" {
		t.Fatalf("relay admin user stored password must be preserved")
	}
	decrypted, err := pkg.Decrypt(*reloaded.RelayAuthPassword, encryptionKey)
	if err != nil {
		t.Fatalf("Decrypt() unexpected error: %v", err)
	}
	if decrypted != "sso-password" {
		t.Fatalf("stored relay password = %q, want sso-password", decrypted)
	}
}

func TestRegenerateGroupCredentialOnlyTouchesSelectedGroup(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	encryptedPassword, err := pkg.Encrypt("test-password", encryptionKey)
	if err != nil {
		t.Fatalf("Encrypt() unexpected error: %v", err)
	}

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceRelaySSO).
		SetRole(user.RoleAdmin).
		SetRelayUserID(1).
		SetRelayAuthPassword(encryptedPassword).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		keysByUser: map[int64][]relay.APIKey{
			1: {
				{ID: 801, UserID: 1, Name: "alice", Status: "active", Group: &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"}, CreatedAt: time.Now().Add(-time.Hour)},
				{ID: 802, UserID: 1, Name: "alice", Status: "active", Group: &relay.Group{ID: 43, Name: "Group Beta", Platform: "openai"}, CreatedAt: time.Now()},
			},
		},
		createResult: &relay.APIKeyWithSecret{
			APIKey: relay.APIKey{ID: 803, UserID: 1, Name: "alice", Status: "active", Group: &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"}},
			Secret: "sk-regenerated",
		},
		listAllowedGroupsForUserFn: func(_ context.Context, userID int64) ([]relay.Group, error) {
			return []relay.Group{
				{ID: 42, Name: "Group Alpha", Platform: "openai"},
				{ID: 43, Name: "Group Beta", Platform: "openai"},
			}, nil
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	got, err := svc.RegenerateGroupCredential(ctx, usersetup.RegenerateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if err != nil {
		t.Fatalf("RegenerateGroupCredential() unexpected error: %v", err)
	}
	if diff := cmp.Diff(map[int64]string{801: "inactive"}, fakeRelay.updatedStatuses); diff != "" {
		t.Fatalf("updated statuses mismatch (-want +got):\n%s", diff)
	}
	if fakeRelay.updateCredentialLogin != "alice@example.com" || fakeRelay.updateCredentialPassword != "test-password" {
		t.Fatalf("update credentials = (%q, %q), want (%q, %q)", fakeRelay.updateCredentialLogin, fakeRelay.updateCredentialPassword, "alice@example.com", "test-password")
	}
	if got.Secret != "sk-regenerated" {
		t.Fatalf("secret = %q, want sk-regenerated", got.Secret)
	}
	if fakeRelay.lastCreateReq.GroupID != "42" {
		t.Fatalf("create group id = %q, want 42", fakeRelay.lastCreateReq.GroupID)
	}
}

func TestRegenerateGroupCredentialRotatesRelayPasswordForExistingLDAPUserWithoutStoredRelayPassword(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceLdap).
		SetRole(user.RoleUser).
		SetRelayUserID(1).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		keysByUser: map[int64][]relay.APIKey{
			1: {
				{ID: 801, UserID: 1, Name: "alice", Status: "active", Group: &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"}, CreatedAt: time.Now()},
			},
		},
		usersByID: map[int64]relay.User{
			1: {ID: 1, Email: "alice@example.com", Username: "alice@example.com", Role: "user"},
		},
		createResult: &relay.APIKeyWithSecret{
			APIKey: relay.APIKey{ID: 802, UserID: 1, Name: "alice", Status: "active", Group: &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"}},
			Secret: "sk-regenerated",
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	got, err := svc.RegenerateGroupCredential(ctx, usersetup.RegenerateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if err != nil {
		t.Fatalf("RegenerateGroupCredential() unexpected error: %v", err)
	}
	if got.Secret != "sk-regenerated" {
		t.Fatalf("secret = %q, want sk-regenerated", got.Secret)
	}
	updateReq, ok := fakeRelay.updatedUsers[1]
	if !ok || strings.TrimSpace(updateReq.Password) == "" {
		t.Fatalf("expected generated relay password update, got %+v", fakeRelay.updatedUsers)
	}
	if diff := cmp.Diff(map[int64]string{801: "inactive"}, fakeRelay.updatedStatuses); diff != "" {
		t.Fatalf("updated statuses mismatch (-want +got):\n%s", diff)
	}
	if fakeRelay.createCredentialLogin != "alice@example.com" || fakeRelay.createCredentialPassword != updateReq.Password {
		t.Fatalf("create credentials = (%q, %q), want generated relay credentials", fakeRelay.createCredentialLogin, fakeRelay.createCredentialPassword)
	}
	if fakeRelay.updateCredentialLogin != "alice@example.com" || fakeRelay.updateCredentialPassword != updateReq.Password {
		t.Fatalf("update credentials = (%q, %q), want generated relay credentials", fakeRelay.updateCredentialLogin, fakeRelay.updateCredentialPassword)
	}

	reloaded, err := client.User.Get(ctx, localUser.ID)
	if err != nil {
		t.Fatalf("reload user: %v", err)
	}
	if reloaded.RelayAuthPassword == nil || strings.TrimSpace(*reloaded.RelayAuthPassword) == "" {
		t.Fatal("expected generated relay password to be stored")
	}
	decrypted, err := pkg.Decrypt(*reloaded.RelayAuthPassword, encryptionKey)
	if err != nil {
		t.Fatalf("Decrypt() unexpected error: %v", err)
	}
	if decrypted != updateReq.Password {
		t.Fatalf("stored relay password does not match generated password")
	}
}

func groupIDs(groups []usersetup.GroupCredentialSummary) []string {
	out := make([]string, 0, len(groups))
	for _, group := range groups {
		out = append(out, group.GroupID)
	}
	return out
}

func TestListProvidersReportsGroupAvailabilityFromUpstreamStatus(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceRelaySSO).
		SetRole(user.RoleAdmin).
		SetRelayUserID(1).
		SaveX(ctx)

	// A subscription stays valid while its Group is switched off upstream, so
	// the Group must still be projected - just not as usable.
	fakeRelay := &fakeRelayProvider{
		listAllowedGroupsForUserFn: func(_ context.Context, userID int64) ([]relay.Group, error) {
			if userID != 1 {
				t.Fatalf("userID = %d, want 1", userID)
			}
			return []relay.Group{
				{ID: 5, Name: "Group Active", Platform: "openai", Status: "active"},
				{ID: 6, Name: "Group Inactive", Platform: "openai", Status: "inactive"},
				{ID: 7, Name: "Group Legacy Payload", Platform: "openai"},
			}, nil
		},
	}

	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, providerID int) (relay.Provider, error) {
		if providerID != provider.ID {
			t.Fatalf("providerID = %d, want %d", providerID, provider.ID)
		}
		return fakeRelay, nil
	}), "d98460dc58409c713d1586802217c23932d58c95479641e4b0fec1c740386696")

	resp, err := svc.ListProviders(ctx, usersetup.ListProvidersRequest{UserID: localUser.ID})
	if err != nil {
		t.Fatalf("ListProviders() unexpected error: %v", err)
	}
	if len(resp.Providers) != 1 {
		t.Fatalf("providers len = %d, want 1", len(resp.Providers))
	}
	byID := make(map[string]usersetup.GroupCredentialSummary, len(resp.Providers[0].Groups))
	for _, group := range resp.Providers[0].Groups {
		byID[group.GroupID] = group
	}
	if got := byID["5"].Availability; got != usersetup.GroupAvailabilityActive {
		t.Fatalf("active group availability = %q, want %q", got, usersetup.GroupAvailabilityActive)
	}
	if got := byID["6"].Availability; got != usersetup.GroupAvailabilityInactive {
		t.Fatalf("inactive group availability = %q, want %q", got, usersetup.GroupAvailabilityInactive)
	}
	if got := byID["6"].GroupName; got != "Group Inactive" {
		t.Fatalf("inactive group name = %q, want it preserved", got)
	}
	if got := byID["7"].Availability; got != usersetup.GroupAvailabilityActive {
		t.Fatalf("status-less group availability = %q, want %q", got, usersetup.GroupAvailabilityActive)
	}
}

// A closed Group still accepts the Relay write and returns a key that every
// request later rejects with GROUP_DISABLED. Creating one must fail here so the
// user is never handed a key that cannot work.
func TestCreateGroupCredentialRejectsInactiveGroup(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceRelaySSO).
		SetRole(user.RoleAdmin).
		SetRelayUserID(1).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		keysByUser: map[int64][]relay.APIKey{1: {}},
		createResult: &relay.APIKeyWithSecret{
			APIKey: relay.APIKey{ID: 702, UserID: 1, Name: "alice", Status: "active",
				Group: &relay.Group{ID: 42, Name: "Group Alpha", Platform: "openai"}},
			Secret: "sk-should-not-exist",
		},
		listAllowedGroupsForUserFn: func(_ context.Context, _ int64) ([]relay.Group, error) {
			return []relay.Group{
				{ID: 42, Name: "Group Alpha", Platform: "composite", SubscriptionType: "subscription", Status: "inactive"},
			}, nil
		},
	}
	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, _ int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	_, err := svc.CreateGroupCredential(ctx, usersetup.CreateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if !errors.Is(err, usersetup.ErrGroupNotAvailable) {
		t.Fatalf("CreateGroupCredential() error = %v, want ErrGroupNotAvailable", err)
	}
	if fakeRelay.lastCreateReq.GroupID != "" {
		t.Fatalf("Relay key creation was attempted for a closed group: %+v", fakeRelay.lastCreateReq)
	}
}

// Regenerate revokes the existing key before creating a new one, so a closed
// Group must be rejected before that revoke leaves the user with no key.
func TestRegenerateGroupCredentialRejectsInactiveGroupBeforeRevoking(t *testing.T) {
	ctx := context.Background()
	client := testdb.Open(t)
	encryptionKey := "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
	encryptedPassword, err := pkg.Encrypt("sso-password", encryptionKey)
	if err != nil {
		t.Fatalf("Encrypt() unexpected error: %v", err)
	}

	provider := client.RelayProvider.Create().
		SetName("sub2api").
		SetDisplayName("sub2api").
		SetBaseURL("https://relay.example.com/").
		SetAdminAPIKey("test-admin-key").
		SetDefaultModel("gpt-5.4").
		SetIsPrimary(true).
		SetEnabled(true).
		SaveX(ctx)

	localUser := client.User.Create().
		SetUsername("alice@example.com").
		SetEmail("alice@example.com").
		SetAuthSource(user.AuthSourceRelaySSO).
		SetRole(user.RoleAdmin).
		SetRelayUserID(1).
		SetRelayAuthPassword(encryptedPassword).
		SaveX(ctx)

	fakeRelay := &fakeRelayProvider{
		keysByUser: map[int64][]relay.APIKey{1: {
			{ID: 55, UserID: 1, Key: "sk-old", Name: "alice", Status: "active",
				Group: &relay.Group{ID: 42, Name: "Group Alpha", Platform: "composite"}, CreatedAt: time.Now()},
		}},
		listAllowedGroupsForUserFn: func(_ context.Context, _ int64) ([]relay.Group, error) {
			return []relay.Group{
				{ID: 42, Name: "Group Alpha", Platform: "composite", SubscriptionType: "subscription", Status: "inactive"},
			}, nil
		},
	}
	svc := usersetup.NewService(client, usersetup.ProviderResolverFunc(func(_ context.Context, _ int) (relay.Provider, error) {
		return fakeRelay, nil
	}), encryptionKey)

	_, err = svc.RegenerateGroupCredential(ctx, usersetup.RegenerateGroupCredentialRequest{
		UserID:     localUser.ID,
		ProviderID: provider.ID,
		GroupID:    "42",
	})
	if !errors.Is(err, usersetup.ErrGroupNotAvailable) {
		t.Fatalf("RegenerateGroupCredential() error = %v, want ErrGroupNotAvailable", err)
	}
	if len(fakeRelay.updatedStatuses) != 0 {
		t.Fatalf("existing key was revoked before the availability check: %v", fakeRelay.updatedStatuses)
	}
}
