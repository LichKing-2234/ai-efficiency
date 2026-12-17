package handler

import (
	"bytes"
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/ent"
	authpkg "github.com/ai-efficiency/backend/internal/auth"
	"github.com/ai-efficiency/backend/internal/pkg"
	"github.com/ai-efficiency/backend/internal/relay"
	"github.com/ai-efficiency/backend/internal/relayruntime"
	"github.com/ai-efficiency/backend/internal/usersetup"
	"github.com/gin-gonic/gin"
	"go.uber.org/zap"
)

// ProviderHandler handles relay provider management and API key delivery.
type ProviderHandler struct {
	entClient     *ent.Client
	encryptionKey string
	logger        *zap.Logger
	runtime       *relayruntime.Manager
}

// NewProviderHandler creates a provider handler with an explicit Relay runtime.
func NewProviderHandler(entClient *ent.Client, encryptionKey string, logger *zap.Logger, runtime *relayruntime.Manager) (*ProviderHandler, error) {
	if entClient == nil {
		return nil, fmt.Errorf("provider handler Ent client is required")
	}
	if logger == nil {
		return nil, fmt.Errorf("provider handler logger is required")
	}
	if runtime == nil {
		return nil, fmt.Errorf("provider handler relay runtime is required")
	}
	return &ProviderHandler{
		entClient:     entClient,
		encryptionKey: encryptionKey,
		logger:        logger,
		runtime:       runtime,
	}, nil
}

func normalizeProviderServiceType(value string) (string, error) {
	switch strings.TrimSpace(value) {
	case "", "sub2api":
		return "sub2api", nil
	case "kiro2cc":
		return "kiro2cc", nil
	default:
		return "", fmt.Errorf("unsupported service_type %q", value)
	}
}

func (h *ProviderHandler) getOrCreateRelayProvider(p *ent.RelayProvider) (relay.Provider, error) {
	return h.runtime.ResolveEntity(p)
}

func (h *ProviderHandler) invalidateProvider(ctx context.Context, providerID int, configurationVersion int64) {
	if err := h.runtime.Invalidate(ctx, providerID, configurationVersion); err != nil {
		h.logger.Warn("relay provider invalidation publish failed",
			zap.Int("provider_id", providerID),
			zap.Int64("configuration_version", configurationVersion),
			zap.Error(err),
		)
	}
}

func (h *ProviderHandler) Resolve(ctx context.Context, providerID int) (relay.Provider, error) {
	return h.runtime.Resolve(ctx, providerID)
}

func (h *ProviderHandler) ListAllowedGroupsForUser(ctx context.Context, providerID int, configurationVersion, userID int64) ([]relay.Group, error) {
	return h.runtime.ListAllowedGroupsForUser(ctx, providerID, configurationVersion, userID)
}

type providerResponse struct {
	ID           int    `json:"id"`
	Name         string `json:"name"`
	DisplayName  string `json:"display_name"`
	BaseURL      string `json:"base_url"`
	APIKey       string `json:"api_key"`
	APIKeyID     int64  `json:"api_key_id"`
	DefaultModel string `json:"default_model"`
	IsPrimary    bool   `json:"is_primary"`
}

// ListForUser handles GET /api/v1/providers — returns providers with user's API keys.
func (h *ProviderHandler) ListForUser(c *gin.Context) {
	ctx := c.Request.Context()

	uc := authpkg.GetUserContext(c)
	if uc == nil {
		pkg.Error(c, http.StatusUnauthorized, "unauthorized")
		return
	}

	userSetupSvc := usersetup.NewService(h.entClient, h, h.encryptionKey)
	providerSummaries, err := userSetupSvc.ListProviders(ctx, usersetup.ListProvidersRequest{UserID: uc.UserID})
	if err != nil {
		pkg.Error(c, http.StatusUnprocessableEntity, err.Error())
		return
	}

	result := make([]providerResponse, 0, len(providerSummaries.Providers))
	for _, p := range providerSummaries.Providers {
		var apiKey string
		var apiKeyID int64
		for _, group := range p.Groups {
			if group.Credential.APIKeyID > 0 {
				apiKeyID = group.Credential.APIKeyID
				apiKey = group.Credential.Key
				break
			}
		}
		if apiKeyID == 0 && len(p.Groups) > 0 {
			created, err := userSetupSvc.CreateGroupCredential(ctx, usersetup.CreateGroupCredentialRequest{
				UserID:     uc.UserID,
				ProviderID: p.ID,
				GroupID:    p.Groups[0].GroupID,
			})
			if err != nil {
				if errors.Is(err, usersetup.ErrManagedKeyAlreadyExists) {
					refreshed, refreshErr := userSetupSvc.ListProviders(ctx, usersetup.ListProvidersRequest{UserID: uc.UserID})
					if refreshErr == nil {
						for _, refreshedProvider := range refreshed.Providers {
							if refreshedProvider.ID != p.ID {
								continue
							}
							for _, group := range refreshedProvider.Groups {
								if group.Credential.APIKeyID > 0 {
									apiKeyID = group.Credential.APIKeyID
									apiKey = group.Credential.Key
									break
								}
							}
						}
					}
				} else {
					h.logger.Warn("failed to create API key", zap.String("provider", p.Name), zap.Error(err))
				}
			} else {
				apiKey = created.Secret
				apiKeyID = created.APIKeyID
			}
		}
		if apiKeyID == 0 {
			for _, group := range p.Groups {
				if group.Credential.APIKeyID > 0 {
					apiKeyID = group.Credential.APIKeyID
					apiKey = group.Credential.Key
					break
				}
			}
		}

		result = append(result, providerResponse{
			ID:           p.ID,
			Name:         p.Name,
			DisplayName:  p.DisplayName,
			BaseURL:      p.BaseURL,
			APIKey:       apiKey,
			APIKeyID:     apiKeyID,
			DefaultModel: p.DefaultModel,
			IsPrimary:    p.IsPrimary,
		})
	}

	pkg.Success(c, gin.H{"providers": result})
}

type adminProviderResponse struct {
	ID           int    `json:"id"`
	Name         string `json:"name"`
	DisplayName  string `json:"display_name"`
	BaseURL      string `json:"base_url"`
	RelayType    string `json:"relay_type"`
	ServiceType  string `json:"service_type"`
	AdminAPIKey  string `json:"admin_api_key"`
	DefaultModel string `json:"default_model"`
	IsPrimary    bool   `json:"is_primary"`
	Enabled      bool   `json:"enabled"`
}

type userProviderTestRequest struct {
	Platform string `json:"platform"`
	GroupID  string `json:"group_id"`
	Model    string `json:"model"`
	Protocol string `json:"protocol"`
}

const userProviderTestPrompt = "Reply with OK"

func toAdminProviderResponse(p *ent.RelayProvider) adminProviderResponse {
	return adminProviderResponse{
		ID:           p.ID,
		Name:         p.Name,
		DisplayName:  p.DisplayName,
		BaseURL:      p.BaseURL,
		RelayType:    p.RelayType,
		ServiceType:  p.ServiceType,
		AdminAPIKey:  "***",
		DefaultModel: p.DefaultModel,
		IsPrimary:    p.IsPrimary,
		Enabled:      p.Enabled,
	}
}

// List handles GET /api/v1/admin/providers — admin list all providers.
func (h *ProviderHandler) List(c *gin.Context) {
	ctx := c.Request.Context()
	providers, err := h.entClient.RelayProvider.Query().All(ctx)
	if err != nil {
		pkg.Error(c, http.StatusInternalServerError, "failed to list providers")
		return
	}
	var result []adminProviderResponse
	for _, p := range providers {
		result = append(result, toAdminProviderResponse(p))
	}
	pkg.Success(c, result)
}

// Create handles POST /api/v1/admin/providers
func (h *ProviderHandler) Create(c *gin.Context) {
	var req struct {
		Name         string `json:"name" binding:"required"`
		DisplayName  string `json:"display_name" binding:"required"`
		BaseURL      string `json:"base_url" binding:"required"`
		RelayType    string `json:"relay_type"`
		ServiceType  string `json:"service_type"`
		AdminAPIKey  string `json:"admin_api_key" binding:"required"`
		DefaultModel string `json:"default_model"`
		IsPrimary    bool   `json:"is_primary"`
		Enabled      bool   `json:"enabled"`
	}
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, err.Error())
		return
	}

	serviceType, err := normalizeProviderServiceType(req.ServiceType)
	if err != nil {
		pkg.Error(c, http.StatusBadRequest, err.Error())
		return
	}
	if serviceType == "kiro2cc" && req.IsPrimary {
		pkg.Error(c, http.StatusBadRequest, "kiro2cc 服务入口只能用于用量展示，不能设为主入口")
		return
	}

	ctx := c.Request.Context()

	// Encrypt admin API key before storing
	encryptedKey, err := encryptAESGCM(req.AdminAPIKey, h.encryptionKey)
	if err != nil {
		pkg.Error(c, http.StatusInternalServerError, "failed to encrypt API key")
		return
	}

	create := h.entClient.RelayProvider.Create().
		SetName(req.Name).
		SetDisplayName(req.DisplayName).
		SetBaseURL(req.BaseURL).
		SetServiceType(serviceType).
		SetAdminAPIKey(encryptedKey).
		SetIsPrimary(req.IsPrimary).
		SetEnabled(req.Enabled)

	if req.RelayType != "" {
		create.SetRelayType(req.RelayType)
	}
	if req.DefaultModel != "" {
		create.SetDefaultModel(req.DefaultModel)
	}

	p, err := create.Save(ctx)
	if err != nil {
		pkg.Error(c, http.StatusInternalServerError, "failed to create provider")
		return
	}
	h.invalidateProvider(ctx, p.ID, p.ConfigurationVersion)
	c.JSON(http.StatusCreated, gin.H{
		"code": 201,
		"data": toAdminProviderResponse(p),
	})
}

// Update handles PUT /api/v1/admin/providers/:id
func (h *ProviderHandler) Update(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	if err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid provider id")
		return
	}

	var req struct {
		DisplayName  string `json:"display_name"`
		BaseURL      string `json:"base_url"`
		RelayType    string `json:"relay_type"`
		ServiceType  string `json:"service_type"`
		AdminAPIKey  string `json:"admin_api_key"`
		DefaultModel string `json:"default_model"`
		IsPrimary    *bool  `json:"is_primary"`
		Enabled      *bool  `json:"enabled"`
	}
	if err := c.ShouldBindJSON(&req); err != nil {
		pkg.Error(c, http.StatusBadRequest, err.Error())
		return
	}

	ctx := c.Request.Context()
	current, err := h.entClient.RelayProvider.Get(ctx, id)
	if err != nil {
		if ent.IsNotFound(err) {
			pkg.Error(c, http.StatusNotFound, "provider not found")
			return
		}
		pkg.Error(c, http.StatusInternalServerError, "failed to get provider")
		return
	}
	serviceType := current.ServiceType
	if strings.TrimSpace(req.ServiceType) != "" {
		normalized, err := normalizeProviderServiceType(req.ServiceType)
		if err != nil {
			pkg.Error(c, http.StatusBadRequest, err.Error())
			return
		}
		serviceType = normalized
	}
	if serviceType == "kiro2cc" && req.IsPrimary != nil && *req.IsPrimary {
		pkg.Error(c, http.StatusBadRequest, "kiro2cc 服务入口只能用于用量展示，不能设为主入口")
		return
	}

	update := h.entClient.RelayProvider.UpdateOneID(id).
		AddConfigurationVersion(1)
	// A usage-only service entry can never stay the primary relay provider.
	if serviceType == "kiro2cc" && current.IsPrimary {
		update.SetIsPrimary(false)
	}

	if req.DisplayName != "" {
		update.SetDisplayName(req.DisplayName)
	}
	if req.BaseURL != "" {
		update.SetBaseURL(req.BaseURL)
	}
	if req.RelayType != "" {
		update.SetRelayType(req.RelayType)
	}
	if strings.TrimSpace(req.ServiceType) != "" {
		update.SetServiceType(serviceType)
	}
	if req.AdminAPIKey != "" {
		encryptedKey, err := encryptAESGCM(req.AdminAPIKey, h.encryptionKey)
		if err != nil {
			pkg.Error(c, http.StatusInternalServerError, "failed to encrypt API key")
			return
		}
		update.SetAdminAPIKey(encryptedKey)
	}
	if req.DefaultModel != "" {
		update.SetDefaultModel(req.DefaultModel)
	}
	if req.IsPrimary != nil {
		update.SetIsPrimary(*req.IsPrimary)
	}
	if req.Enabled != nil {
		update.SetEnabled(*req.Enabled)
	}

	p, err := update.Save(ctx)
	if err != nil {
		pkg.Error(c, http.StatusInternalServerError, "failed to update provider")
		return
	}
	h.invalidateProvider(ctx, p.ID, p.ConfigurationVersion)
	pkg.Success(c, toAdminProviderResponse(p))
}

// Delete handles DELETE /api/v1/admin/providers/:id
func (h *ProviderHandler) Delete(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	if err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid provider id")
		return
	}

	ctx := c.Request.Context()
	provider, err := h.entClient.RelayProvider.Get(ctx, id)
	if err != nil {
		if ent.IsNotFound(err) {
			pkg.Error(c, http.StatusNotFound, "provider not found")
			return
		}
		pkg.Error(c, http.StatusInternalServerError, "failed to get provider")
		return
	}
	if err := h.entClient.RelayProvider.DeleteOneID(id).Exec(ctx); err != nil {
		pkg.Error(c, http.StatusInternalServerError, "failed to delete provider")
		return
	}
	h.invalidateProvider(ctx, id, provider.ConfigurationVersion+1)
	pkg.Success(c, gin.H{"message": "deleted"})
}

// Test handles POST /api/v1/user/providers/:id/test.
func (h *ProviderHandler) Test(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	if err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid provider id")
		return
	}

	ctx := c.Request.Context()
	uc := authpkg.GetUserContext(c)
	if uc == nil {
		pkg.Error(c, http.StatusUnauthorized, "unauthorized")
		return
	}

	user, err := h.entClient.User.Get(ctx, uc.UserID)
	if err != nil {
		pkg.Error(c, http.StatusInternalServerError, "failed to get user")
		return
	}
	if user.RelayDisabledAt != nil {
		pkg.Success(c, gin.H{"success": false, "message": "current account is disabled for Relay"})
		return
	}
	if user.RelayUserID == nil || *user.RelayUserID <= 0 {
		pkg.Success(c, gin.H{
			"success": false,
			"message": "current account is not linked to a relay user",
		})
		return
	}

	provider, err := h.entClient.RelayProvider.Get(ctx, id)
	if err != nil {
		if ent.IsNotFound(err) {
			pkg.Error(c, http.StatusNotFound, "provider not found")
			return
		}
		pkg.Error(c, http.StatusInternalServerError, "failed to get provider")
		return
	}
	if !provider.Enabled {
		pkg.Success(c, gin.H{"success": false, "message": "provider is disabled"})
		return
	}

	var req userProviderTestRequest
	if c.Request.Body != nil {
		reqBody, err := io.ReadAll(c.Request.Body)
		if err != nil {
			pkg.Error(c, http.StatusBadRequest, "invalid request")
			return
		}
		if len(bytes.TrimSpace(reqBody)) > 0 {
			if err := json.Unmarshal(reqBody, &req); err != nil {
				pkg.Error(c, http.StatusBadRequest, "invalid request")
				return
			}
		}
	}

	platform := strings.TrimSpace(req.Platform)
	if platform == "" {
		pkg.Error(c, http.StatusBadRequest, "platform is required")
		return
	}
	groupID := strings.TrimSpace(req.GroupID)
	if groupID == "" {
		pkg.Error(c, http.StatusBadRequest, "group_id is required")
		return
	}
	model := strings.TrimSpace(req.Model)
	if model == "" {
		pkg.Error(c, http.StatusBadRequest, "model is required")
		return
	}

	rp, err := h.getOrCreateRelayProvider(provider)
	if err != nil {
		pkg.Error(c, http.StatusInternalServerError, "failed to resolve provider")
		return
	}
	relayUserID := int64(*user.RelayUserID)
	allowedGroups, err := h.runtime.ListAllowedGroupsForInference(ctx, provider.ID, provider.ConfigurationVersion, relayUserID)
	if err != nil {
		pkg.Success(c, gin.H{"success": false, "message": fmt.Sprintf("list current allowed groups: %v", err)})
		return
	}
	selectedGroup := findAllowedGroup(allowedGroups, groupID, platform)
	if selectedGroup == nil {
		pkg.Success(c, gin.H{"success": false, "message": fmt.Sprintf("group %s is not currently allowed for platform %s", groupID, platform)})
		return
	}
	groupReader, ok := rp.(relay.GroupReader)
	if !ok {
		pkg.Success(c, gin.H{"success": false, "message": "relay provider does not support current group validation"})
		return
	}
	currentGroup, err := groupReader.GetGroup(ctx, selectedGroup.ID)
	if err != nil || currentGroup == nil || currentGroup.ID != selectedGroup.ID ||
		!strings.EqualFold(strings.TrimSpace(currentGroup.Platform), platform) {
		pkg.Success(c, gin.H{"success": false, "message": "could not verify current Relay group"})
		return
	}
	status := strings.TrimSpace(currentGroup.Status)
	if status == "" {
		status = strings.TrimSpace(selectedGroup.Status)
	}
	if status != "" && !strings.EqualFold(status, "active") {
		pkg.Success(c, gin.H{"success": false, "message": "access group is not open yet"})
		return
	}
	capabilities := relay.StableProtocolCapabilities(*currentGroup)
	if capabilities.Recommended == "" || len(capabilities.Supported) == 0 {
		pkg.Error(c, http.StatusBadRequest, fmt.Sprintf("group %s does not expose a stable test protocol", groupID))
		return
	}
	protocol := strings.TrimSpace(req.Protocol)
	if protocol == "" {
		protocol = capabilities.Recommended
	}
	if protocol != "" && !containsString(capabilities.Supported, protocol) {
		pkg.Error(c, http.StatusBadRequest, fmt.Sprintf("protocol %s is not supported for group %s", protocol, groupID))
		return
	}
	keys, err := rp.ListUserAPIKeys(ctx, relayUserID)
	if err != nil {
		pkg.Success(c, gin.H{
			"success": false,
			"message": fmt.Sprintf("list user api keys: %v", err),
		})
		return
	}

	now := time.Now()
	keys = slices.DeleteFunc(keys, func(key relay.APIKey) bool {
		return !eligiblePersonalProbeKey(key, relayUserID, currentGroup.ID, now)
	})
	name := preferredRelayTestKeyName(strings.TrimSpace(user.Username), strings.TrimSpace(user.Email))
	selected := pickRelayTestKey(filterRelayTestKeys(keys, platform, groupID, name))
	if selected == nil {
		selected = pickRelayTestKey(filterRelayTestKeys(keys, platform, groupID, ""))
	}
	if selected == nil {
		pkg.Success(c, gin.H{
			"success": false,
			"message": fmt.Sprintf("no active API key found for group %s and platform %s", groupID, platform),
		})
		return
	}

	// Remote group and Key reads take time. Recheck the local revocable facts
	// before the model call instead of sending from a stale provider or user.
	confirmedUser, userErr := h.entClient.User.Get(ctx, user.ID)
	confirmedProvider, providerErr := h.entClient.RelayProvider.Get(ctx, provider.ID)
	if userErr != nil || providerErr != nil {
		pkg.Success(c, gin.H{"success": false, "message": "could not verify current Relay authorization"})
		return
	}
	if confirmedUser.RelayDisabledAt != nil || confirmedUser.RelayUserID == nil ||
		int64(*confirmedUser.RelayUserID) != relayUserID || !confirmedProvider.Enabled ||
		confirmedProvider.ConfigurationVersion != provider.ConfigurationVersion ||
		confirmedProvider.BaseURL != provider.BaseURL || confirmedProvider.ServiceType != provider.ServiceType ||
		(selected.ExpiresAt != nil && !selected.ExpiresAt.After(time.Now())) {
		pkg.Success(c, gin.H{"success": false, "message": "Relay authorization changed before the connection test"})
		return
	}

	maxTokens := 64
	testProvider, err := h.runtime.NewUserScopedProvider(confirmedProvider, selected.Key, model)
	if err != nil {
		pkg.Success(c, gin.H{"success": false, "message": err.Error()})
		return
	}
	testReq := relay.ChatCompletionRequest{
		Model: model,
		Messages: []relay.ChatMessage{
			{Role: "user", Content: userProviderTestPrompt},
		},
		MaxTokens: &maxTokens,
	}
	protocolCompleter, ok := testProvider.(relay.ProtocolCompleter)
	if !ok {
		pkg.Success(c, gin.H{
			"success": false,
			"message": "relay provider does not support protocol compatibility probes",
		})
		return
	}
	resp, err := protocolCompleter.CompletionForProtocol(ctx, platform, protocol, testReq)
	data := gin.H{"success": false}
	if correlation := relay.CompletionClientRequestID(resp, err); correlation != "" {
		data["relay_client_request_id"] = correlation
	}
	switch {
	case err != nil:
		data["message"] = err.Error()
	case resp == nil || strings.TrimSpace(resp.Content) == "":
		data["message"] = fmt.Sprintf("relay: %s returned empty assistant text", protocol)
	default:
		data["success"] = true
		data["message"] = "Connection successful"
		data["response"] = strings.TrimSpace(resp.Content)
	}
	pkg.Success(c, data)
}

func eligiblePersonalProbeKey(key relay.APIKey, relayUserID, groupID int64, now time.Time) bool {
	return key.ID > 0 && key.UserID == relayUserID && (key.GroupID == 0 || key.GroupID == groupID) &&
		(key.ExpiresAt == nil || key.ExpiresAt.After(now)) &&
		key.Key != "" && !strings.ContainsFunc(key.Key, func(r rune) bool { return r < '!' || r > '~' })
}

// Models handles GET /api/v1/user/providers/:id/groups/:group_id/models.
func (h *ProviderHandler) Models(c *gin.Context) {
	id, err := strconv.Atoi(c.Param("id"))
	if err != nil {
		pkg.Error(c, http.StatusBadRequest, "invalid provider id")
		return
	}

	ctx := c.Request.Context()
	uc := authpkg.GetUserContext(c)
	if uc == nil {
		pkg.Error(c, http.StatusUnauthorized, "unauthorized")
		return
	}

	platform := strings.TrimSpace(c.Query("platform"))
	if platform == "" {
		pkg.Error(c, http.StatusBadRequest, "platform is required")
		return
	}
	groupID := strings.TrimSpace(c.Param("group_id"))
	if groupID == "" {
		pkg.Error(c, http.StatusBadRequest, "group_id is required")
		return
	}

	user, err := h.entClient.User.Get(ctx, uc.UserID)
	if err != nil {
		pkg.Error(c, http.StatusInternalServerError, "failed to get user")
		return
	}
	if user.RelayUserID == nil {
		pkg.Success(c, gin.H{
			"models":  []relay.ModelOption{},
			"message": "current account is not linked to a relay user",
		})
		return
	}

	provider, err := h.entClient.RelayProvider.Get(ctx, id)
	if err != nil {
		if ent.IsNotFound(err) {
			pkg.Error(c, http.StatusNotFound, "provider not found")
			return
		}
		pkg.Error(c, http.StatusInternalServerError, "failed to get provider")
		return
	}

	rp, err := h.getOrCreateRelayProvider(provider)
	if err != nil {
		pkg.Error(c, http.StatusInternalServerError, "failed to resolve provider")
		return
	}
	allowedGroups, err := h.runtime.ListAllowedGroupsForUser(ctx, provider.ID, provider.ConfigurationVersion, int64(*user.RelayUserID))
	if err != nil {
		pkg.Success(c, gin.H{"models": []relay.ModelOption{}, "message": fmt.Sprintf("list current allowed groups: %v", err)})
		return
	}
	if !containsAllowedGroup(allowedGroups, groupID, platform) {
		pkg.Success(c, gin.H{"models": []relay.ModelOption{}, "message": fmt.Sprintf("group %s is not currently allowed for platform %s", groupID, platform)})
		return
	}
	keys, err := rp.ListUserAPIKeys(ctx, int64(*user.RelayUserID))
	if err != nil {
		pkg.Success(c, gin.H{
			"models":  []relay.ModelOption{},
			"message": fmt.Sprintf("list user api keys: %v", err),
		})
		return
	}

	name := preferredRelayTestKeyName(strings.TrimSpace(user.Username), strings.TrimSpace(user.Email))
	selected := pickRelayTestKey(filterRelayTestKeys(keys, platform, groupID, name))
	if selected == nil {
		selected = pickRelayTestKey(filterRelayTestKeys(keys, platform, groupID, ""))
	}
	if selected == nil || strings.TrimSpace(selected.Key) == "" {
		pkg.Success(c, gin.H{
			"models":  []relay.ModelOption{},
			"message": fmt.Sprintf("no active API key found for group %s and platform %s", groupID, platform),
		})
		return
	}

	userScopedProvider, err := h.runtime.NewUserScopedProvider(provider, selected.Key, "")
	if err != nil {
		pkg.Success(c, gin.H{"models": []relay.ModelOption{}, "message": err.Error()})
		return
	}
	lister, ok := userScopedProvider.(relay.PlatformModelLister)
	if !ok {
		pkg.Success(c, gin.H{
			"models":  []relay.ModelOption{},
			"message": "relay provider does not support model listing",
		})
		return
	}
	models, err := h.runtime.Models(ctx, provider, platform, groupID, func(loadCtx context.Context) ([]relay.ModelOption, error) {
		return lister.ListModelsForPlatform(loadCtx, platform)
	})
	if err != nil {
		pkg.Success(c, gin.H{
			"models":  []relay.ModelOption{},
			"message": err.Error(),
		})
		return
	}

	pkg.Success(c, gin.H{"models": models})
}

func containsAllowedGroup(groups []relay.Group, groupID, platform string) bool {
	return findAllowedGroup(groups, groupID, platform) != nil
}

func findAllowedGroup(groups []relay.Group, groupID, platform string) *relay.Group {
	for _, group := range groups {
		if strconv.FormatInt(group.ID, 10) == strings.TrimSpace(groupID) && strings.EqualFold(strings.TrimSpace(group.Platform), strings.TrimSpace(platform)) {
			matched := group
			return &matched
		}
	}
	return nil
}

func containsString(values []string, value string) bool {
	for _, candidate := range values {
		if candidate == value {
			return true
		}
	}
	return false
}

func encryptAESGCM(plaintext, keyHex string) (string, error) {
	key, err := hex.DecodeString(keyHex)
	if err != nil {
		return "", err
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return "", err
	}
	gcm, err := cipher.NewGCM(block)
	if err != nil {
		return "", err
	}
	nonce := make([]byte, gcm.NonceSize())
	if _, err := io.ReadFull(rand.Reader, nonce); err != nil {
		return "", err
	}
	ciphertext := gcm.Seal(nonce, nonce, []byte(plaintext), nil)
	return hex.EncodeToString(ciphertext), nil
}

func decryptAESGCM(ciphertextHex, keyHex string) (string, error) {
	key, err := hex.DecodeString(keyHex)
	if err != nil {
		return "", err
	}
	ciphertext, err := hex.DecodeString(ciphertextHex)
	if err != nil {
		return "", err
	}
	block, err := aes.NewCipher(key)
	if err != nil {
		return "", err
	}
	gcm, err := cipher.NewGCM(block)
	if err != nil {
		return "", err
	}
	nonceSize := gcm.NonceSize()
	if len(ciphertext) < nonceSize {
		return "", fmt.Errorf("ciphertext too short")
	}
	nonce, ciphertext := ciphertext[:nonceSize], ciphertext[nonceSize:]
	plaintext, err := gcm.Open(nil, nonce, ciphertext, nil)
	if err != nil {
		return "", err
	}
	return string(plaintext), nil
}

func preferredRelayTestKeyName(username, email string) string {
	username = strings.TrimSpace(username)
	email = strings.TrimSpace(email)
	if username != "" {
		if strings.Contains(username, "@") && (email == "" || strings.EqualFold(username, email)) {
			username = ""
		}
	}
	if username != "" {
		return username
	}
	if at := strings.Index(email, "@"); at > 0 {
		return email[:at]
	}
	return email
}

func filterRelayTestKeys(keys []relay.APIKey, platform, groupID, name string) []relay.APIKey {
	filtered := make([]relay.APIKey, 0, len(keys))
	for _, key := range keys {
		if !strings.EqualFold(strings.TrimSpace(key.Status), "active") {
			continue
		}
		if key.Group == nil || !strings.EqualFold(strings.TrimSpace(key.Group.Platform), strings.TrimSpace(platform)) {
			continue
		}
		if strconv.FormatInt(key.Group.ID, 10) != strings.TrimSpace(groupID) {
			continue
		}
		if strings.TrimSpace(name) != "" && key.Name != name {
			continue
		}
		if strings.TrimSpace(key.Key) == "" {
			continue
		}
		filtered = append(filtered, key)
	}
	return filtered
}

func pickRelayTestKey(keys []relay.APIKey) *relay.APIKey {
	if len(keys) == 0 {
		return nil
	}
	best := keys[0]
	for _, candidate := range keys[1:] {
		switch {
		case candidate.LastUsedAt != nil && best.LastUsedAt == nil:
			best = candidate
		case candidate.LastUsedAt == nil && best.LastUsedAt != nil:
		case candidate.LastUsedAt != nil && best.LastUsedAt != nil:
			if candidate.LastUsedAt.After(*best.LastUsedAt) {
				best = candidate
				continue
			}
			if best.LastUsedAt.After(*candidate.LastUsedAt) {
				continue
			}
			fallthrough
		default:
			if candidate.CreatedAt.After(best.CreatedAt) {
				best = candidate
			}
		}
	}
	return &best
}
