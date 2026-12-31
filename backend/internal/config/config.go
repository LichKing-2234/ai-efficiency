package config

import (
	"fmt"
	"net"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/spf13/viper"
)

type Config struct {
	Server         ServerConfig         `mapstructure:"server"`
	Metrics        MetricsConfig        `mapstructure:"metrics"`
	HTTPClient     HTTPClientConfig     `mapstructure:"http_client"`
	DB             DBConfig             `mapstructure:"db"`
	Redis          RedisConfig          `mapstructure:"redis"`
	Prewarmer      PrewarmerConfig      `mapstructure:"prewarmer"`
	Auth           AuthConfig           `mapstructure:"auth"`
	Encryption     EncryptionConfig     `mapstructure:"encryption"`
	Relay          RelayConfig          `mapstructure:"relay"`
	Attribution    AttributionConfig    `mapstructure:"attribution"`
	VersionCheck   VersionCheckConfig   `mapstructure:"version_check"`
	Guides         GuidesConfig         `mapstructure:"guides"`
	Directory      DirectoryConfig      `mapstructure:"directory"`
	AutoWonder     AutoWonderTaskConfig `mapstructure:"autowonder"`
	TiboIdentity   TiboIdentityConfig   `mapstructure:"tibo_identity"`
	AgoraConnector AgoraConnectorConfig `mapstructure:"agora_connector"`
}

type AgoraConnectorConfig struct {
	Enabled           bool  `mapstructure:"enabled"`
	DirectorySourceID int   `mapstructure:"directory_source_id"`
	PilotUserIDs      []int `mapstructure:"pilot_user_ids"`
}

type TiboIdentityConfig struct {
	Enabled               bool   `mapstructure:"enabled"`
	ListenAddress         string `mapstructure:"listen_address"`
	TLSCertFile           string `mapstructure:"tls_cert_file"`
	TLSKeyFile            string `mapstructure:"tls_key_file"`
	ClientCertFile        string `mapstructure:"client_cert_file"`
	Tenant                string `mapstructure:"tenant"`
	BotID                 string `mapstructure:"bot_id"`
	Issuer                string `mapstructure:"issuer"`
	BearerFile            string `mapstructure:"bearer_file"`
	JWKSFile              string `mapstructure:"jwks_file"`
	JWKSValidUntil        string `mapstructure:"jwks_valid_until"`
	DirectorySourceID     int    `mapstructure:"directory_source_id"`
	SnapshotMaxAgeSeconds int    `mapstructure:"snapshot_max_age_seconds"`
	UsageTimezone         string `mapstructure:"usage_timezone"`
	ProbeOrigin           string `mapstructure:"probe_origin"`
	ProbeBearerFile       string `mapstructure:"probe_bearer_file"`
	ProbeRelayBaseURL     string `mapstructure:"probe_relay_base_url"`
}

// AutoWonderTaskConfig binds one reviewed Relay billing policy to a trusted
// AutoWonder deployment. Cost figures use millionths of the Relay billing unit.
type AutoWonderTaskConfig struct {
	Enabled                bool   `mapstructure:"enabled"`
	IntegrationID          string `mapstructure:"integration_id"`
	SigningSecret          string `mapstructure:"signing_secret"`
	ProviderID             int    `mapstructure:"provider_id"`
	ProviderOrigin         string `mapstructure:"provider_origin"`
	GroupID                int64  `mapstructure:"group_id"`
	Platform               string `mapstructure:"platform"`
	Protocol               string `mapstructure:"protocol"`
	Model                  string `mapstructure:"model"`
	OperationMaximumMicros int64  `mapstructure:"operation_maximum_micros"`
	GrantMaximumMicros     int64  `mapstructure:"grant_maximum_micros"`
}

// DirectoryConfig controls organization-directory sync behavior.
type DirectoryConfig struct {
	AutoDisable AutoDisableConfig `mapstructure:"auto_disable"`
}

// AutoDisableConfig gates the automatic directory-absence sweep. It is off by
// default: sync still maintains directory_absent_since but never disables.
type AutoDisableConfig struct {
	Enabled bool `mapstructure:"enabled"`
}

// GuideLinkConfig is one externally maintained walkthrough: a label plus the
// URL it opens. Empty values hide the link, so deployments that do not run an
// intro page never render a dead entry.
type GuideLinkConfig struct {
	Label string `mapstructure:"label"`
	URL   string `mapstructure:"url"`
}

// GuidesConfig points the UI at externally maintained walkthroughs and download
// pages. Every link the UI ships is configurable here so this repository — which
// is public — never has to carry an internal hostname, and operators can repoint
// a guide without rebuilding the binary.
type GuidesConfig struct {
	// CCSwitch is the walkthrough shown beside the CC Switch import flow.
	CCSwitch GuideLinkConfig `mapstructure:"ccswitch"`
	// DSH is the illustrated DSH onboarding page.
	DSH GuideLinkConfig `mapstructure:"dsh"`
	// Qoder is the Qoder desktop download page.
	Qoder GuideLinkConfig `mapstructure:"qoder"`
	// CCSwitchDownload is the CC Switch application download page.
	CCSwitchDownload GuideLinkConfig `mapstructure:"ccswitch_download"`
}

type MetricsConfig struct {
	ListenAddress string `mapstructure:"listen_address"`
}

type ServerConfig struct {
	Port                     int    `mapstructure:"port"`
	Mode                     string `mapstructure:"mode"` // debug / release
	FrontendURL              string `mapstructure:"frontend_url"`
	PublicURL                string `mapstructure:"public_url"`
	ReadHeaderTimeoutSeconds int    `mapstructure:"read_header_timeout_seconds"`
	IdleTimeoutSeconds       int    `mapstructure:"idle_timeout_seconds"`
	ReadinessTimeoutSeconds  int    `mapstructure:"readiness_timeout_seconds"`
	RequestTimeoutSeconds    int    `mapstructure:"request_timeout_seconds"`
}

type HTTPClientConfig struct {
	ConnectTimeoutSeconds        int `mapstructure:"connect_timeout_seconds"`
	TLSHandshakeTimeoutSeconds   int `mapstructure:"tls_handshake_timeout_seconds"`
	ResponseHeaderTimeoutSeconds int `mapstructure:"response_header_timeout_seconds"`
	OverallTimeoutSeconds        int `mapstructure:"overall_timeout_seconds"`
	IdleConnTimeoutSeconds       int `mapstructure:"idle_conn_timeout_seconds"`
	MaxIdleConns                 int `mapstructure:"max_idle_conns"`
	MaxIdleConnsPerHost          int `mapstructure:"max_idle_conns_per_host"`
	MaxConnsPerHost              int `mapstructure:"max_conns_per_host"`
}

type RelayConfig struct {
	Provider                         string `mapstructure:"provider"`
	URL                              string `mapstructure:"url"`
	AdminAPIKey                      string `mapstructure:"admin_api_key"`
	Model                            string `mapstructure:"model"`
	DefaultGroupID                   string `mapstructure:"default_group_id"`
	RepresentativeAccountWritersFile string `mapstructure:"representative_account_writers_file"`
	// OwnerAccountMutationsEnabled gates owner-initiated upstream writes
	// (reset-credit and invitation). It is off unless an operator opts in.
	OwnerAccountMutationsEnabled bool `mapstructure:"owner_account_mutations_enabled"`
	// OwnerAccountImpersonationEnabled allows an administrator to mint a
	// short-lived session for another local user so the owner page can be
	// exercised in staging. It is off unless an operator opts in.
	OwnerAccountImpersonationEnabled bool `mapstructure:"owner_account_impersonation_enabled"`
}

type AttributionConfig struct {
	LedgerEpoch        string `mapstructure:"ledger_epoch"`
	V1WritePolicy      string `mapstructure:"v1_write_policy"`
	MinimumCLIVersion  string `mapstructure:"minimum_cli_version"`
	CutoverAt          string `mapstructure:"cutover_at"`
	SetupAvailable     bool   `mapstructure:"setup_available"`
	ReadinessAvailable bool   `mapstructure:"readiness_available"`
}

type DBConfig struct {
	DSN             string `mapstructure:"dsn"`
	MaxOpenConns    int    `mapstructure:"max_open_conns"`
	MaxIdleConns    int    `mapstructure:"max_idle_conns"`
	ConnMaxLifetime int    `mapstructure:"conn_max_lifetime"` // seconds
}

type RedisConfig struct {
	Addr      string `mapstructure:"addr"`
	Password  string `mapstructure:"password"`
	DB        int    `mapstructure:"db"`
	Namespace string `mapstructure:"namespace"`
}

type PrewarmerConfig struct {
	Timezones []string `mapstructure:"timezones"`
}

var redisNamespaceRE = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$`)

func ValidateRedisNamespace(namespace string) error {
	if !redisNamespaceRE.MatchString(namespace) {
		return fmt.Errorf("redis namespace must match [A-Za-z0-9][A-Za-z0-9._-]{0,62}")
	}
	return nil
}

type AuthConfig struct {
	JWTSecret       string     `mapstructure:"jwt_secret"`
	AccessTokenTTL  int        `mapstructure:"access_token_ttl"`  // seconds, default 7200 (2h)
	RefreshTokenTTL int        `mapstructure:"refresh_token_ttl"` // seconds, default 604800 (7d)
	LDAP            LDAPConfig `mapstructure:"ldap"`
	OIDC            OIDCConfig `mapstructure:"oidc"`
}

type OIDCConfig struct {
	Enabled        bool     `mapstructure:"enabled"`
	Issuer         string   `mapstructure:"issuer"`
	ClientID       string   `mapstructure:"client_id"`
	ClientSecret   string   `mapstructure:"client_secret"`
	RedirectURL    string   `mapstructure:"redirect_url"`
	RedirectURLs   []string `mapstructure:"redirect_urls"`
	AllowEmailLink bool     `mapstructure:"allow_email_link"`
	Scopes         []string `mapstructure:"scopes"`
}

type LDAPConfig struct {
	URL          string `mapstructure:"url"`
	BaseDN       string `mapstructure:"base_dn"`
	BindDN       string `mapstructure:"bind_dn"`
	BindPassword string `mapstructure:"bind_password"`
	UserFilter   string `mapstructure:"user_filter"` // e.g. (uid=%s)
	TLS          bool   `mapstructure:"tls"`
}

type EncryptionConfig struct {
	Key string `mapstructure:"key"` // 32-byte hex-encoded AES-256 key
}

type VersionCheckConfig struct {
	Enabled       bool   `mapstructure:"enabled"`
	ReleaseAPIURL string `mapstructure:"release_api_url"`
}

func Load(path string) (*Config, error) {
	v := viper.New()

	// Defaults
	v.SetDefault("server.port", 8081)
	v.SetDefault("server.mode", "debug")
	v.SetDefault("server.frontend_url", "http://localhost:5173")
	v.SetDefault("server.public_url", "")
	v.SetDefault("server.read_header_timeout_seconds", 5)
	v.SetDefault("server.idle_timeout_seconds", 120)
	v.SetDefault("server.readiness_timeout_seconds", 2)
	v.SetDefault("server.request_timeout_seconds", 35)
	v.SetDefault("metrics.listen_address", "127.0.0.1:9090")
	v.SetDefault("http_client.connect_timeout_seconds", 5)
	v.SetDefault("http_client.tls_handshake_timeout_seconds", 5)
	v.SetDefault("http_client.response_header_timeout_seconds", 15)
	v.SetDefault("http_client.overall_timeout_seconds", 30)
	v.SetDefault("http_client.idle_conn_timeout_seconds", 90)
	v.SetDefault("http_client.max_idle_conns", 100)
	v.SetDefault("http_client.max_idle_conns_per_host", 20)
	v.SetDefault("http_client.max_conns_per_host", 50)
	v.SetDefault("db.max_open_conns", 25)
	v.SetDefault("db.max_idle_conns", 5)
	v.SetDefault("db.conn_max_lifetime", 300)
	v.SetDefault("redis.addr", "redis:6379")
	v.SetDefault("redis.db", 0)
	v.SetDefault("redis.namespace", "ai-efficiency")
	v.SetDefault("prewarmer.timezones", []string{"UTC", "Asia/Shanghai", "America/Los_Angeles", "Europe/Berlin"})
	v.SetDefault("relay.provider", "sub2api")
	v.SetDefault("relay.model", "claude-sonnet-4-20250514")
	v.SetDefault("relay.default_group_id", "")
	v.SetDefault("relay.owner_account_mutations_enabled", false)
	v.SetDefault("relay.representative_account_writers_file", "")
	v.SetDefault("autowonder.enabled", false)
	v.SetDefault("autowonder.integration_id", "")
	v.SetDefault("autowonder.signing_secret", "")
	v.SetDefault("autowonder.provider_id", 0)
	v.SetDefault("autowonder.provider_origin", "")
	v.SetDefault("autowonder.group_id", 0)
	v.SetDefault("autowonder.platform", "")
	v.SetDefault("autowonder.protocol", "")
	v.SetDefault("autowonder.model", "")
	v.SetDefault("autowonder.operation_maximum_micros", 0)
	v.SetDefault("autowonder.grant_maximum_micros", 0)
	v.SetDefault("directory.auto_disable.enabled", false)
	v.SetDefault("agora_connector.enabled", false)
	v.SetDefault("relay.owner_account_impersonation_enabled", false)
	v.SetDefault("attribution.ledger_epoch", "shadow_v2")
	v.SetDefault("attribution.v1_write_policy", "accept")
	v.SetDefault("attribution.minimum_cli_version", "")
	v.SetDefault("attribution.cutover_at", "")
	v.SetDefault("attribution.setup_available", false)
	v.SetDefault("attribution.readiness_available", false)
	v.SetDefault("auth.access_token_ttl", 7200)
	v.SetDefault("auth.refresh_token_ttl", 604800)
	v.SetDefault("auth.ldap.user_filter", "(uid=%s)")
	v.SetDefault("auth.oidc.enabled", false)
	v.SetDefault("auth.oidc.allow_email_link", false)
	v.SetDefault("auth.oidc.scopes", []string{"openid", "profile", "email"})
	v.SetDefault("guides.ccswitch.label", "")
	v.SetDefault("guides.ccswitch.url", "")
	v.SetDefault("guides.dsh.label", "")
	v.SetDefault("guides.dsh.url", "")
	v.SetDefault("guides.qoder.label", "")
	v.SetDefault("guides.qoder.url", "")
	v.SetDefault("guides.ccswitch_download.label", "")
	v.SetDefault("guides.ccswitch_download.url", "")
	v.SetDefault("version_check.enabled", true)
	v.SetDefault("version_check.release_api_url", "https://api.github.com/repos/LichKing-2234/ai-efficiency/releases/latest")
	// Config file
	if path != "" {
		v.SetConfigFile(path)
	} else {
		v.SetConfigName("config")
		v.SetConfigType("yaml")
		v.AddConfigPath(".")
		v.AddConfigPath("./deploy")
	}

	// Environment variables with AE_ prefix
	v.SetEnvPrefix("AE")
	v.SetEnvKeyReplacer(strings.NewReplacer(".", "_"))
	for _, key := range []string{
		"server.port",
		"server.mode",
		"server.frontend_url",
		"server.public_url",
		"server.read_header_timeout_seconds",
		"server.idle_timeout_seconds",
		"server.readiness_timeout_seconds",
		"server.request_timeout_seconds",
		"metrics.listen_address",
		"agora_connector.enabled",
		"agora_connector.directory_source_id",
		"agora_connector.pilot_user_ids",
		"tibo_identity.enabled",
		"tibo_identity.listen_address",
		"tibo_identity.tls_cert_file",
		"tibo_identity.tls_key_file",
		"tibo_identity.client_cert_file",
		"tibo_identity.tenant",
		"tibo_identity.bot_id",
		"tibo_identity.issuer",
		"tibo_identity.bearer_file",
		"tibo_identity.jwks_file",
		"tibo_identity.jwks_valid_until",
		"tibo_identity.directory_source_id",
		"tibo_identity.snapshot_max_age_seconds",
		"tibo_identity.usage_timezone",
		"tibo_identity.probe_origin",
		"tibo_identity.probe_bearer_file",
		"tibo_identity.probe_relay_base_url",
		"http_client.connect_timeout_seconds",
		"http_client.tls_handshake_timeout_seconds",
		"http_client.response_header_timeout_seconds",
		"http_client.overall_timeout_seconds",
		"http_client.idle_conn_timeout_seconds",
		"http_client.max_idle_conns",
		"http_client.max_idle_conns_per_host",
		"http_client.max_conns_per_host",
		"db.dsn",
		"db.max_open_conns",
		"db.max_idle_conns",
		"db.conn_max_lifetime",
		"relay.provider",
		"relay.url",
		"relay.admin_api_key",
		"relay.model",
		"relay.default_group_id",
		"relay.owner_account_mutations_enabled",
		"relay.representative_account_writers_file",
		"directory.auto_disable.enabled",
		"relay.owner_account_impersonation_enabled",
		"attribution.ledger_epoch",
		"attribution.v1_write_policy",
		"attribution.minimum_cli_version",
		"attribution.cutover_at",
		"attribution.setup_available",
		"attribution.readiness_available",
		"auth.jwt_secret",
		"auth.access_token_ttl",
		"auth.refresh_token_ttl",
		"auth.ldap.url",
		"auth.ldap.base_dn",
		"auth.ldap.bind_dn",
		"auth.ldap.bind_password",
		"auth.ldap.user_filter",
		"auth.ldap.tls",
		"auth.oidc.enabled",
		"auth.oidc.issuer",
		"auth.oidc.client_id",
		"auth.oidc.client_secret",
		"auth.oidc.redirect_url",
		"auth.oidc.redirect_urls",
		"auth.oidc.allow_email_link",
		"auth.oidc.scopes",
		"encryption.key",
		"redis.addr",
		"redis.password",
		"redis.db",
		"redis.namespace",
		"prewarmer.timezones",
		"guides.ccswitch.label",
		"guides.ccswitch.url",
		"guides.dsh.label",
		"guides.dsh.url",
		"guides.qoder.label",
		"guides.qoder.url",
		"guides.ccswitch_download.label",
		"guides.ccswitch_download.url",
		"version_check.enabled",
		"version_check.release_api_url",
	} {
		if err := v.BindEnv(key); err != nil {
			return nil, err
		}
	}
	v.AutomaticEnv()

	if err := v.ReadInConfig(); err != nil {
		if _, ok := err.(viper.ConfigFileNotFoundError); !ok || path != "" {
			return nil, err
		}
	}

	var cfg Config
	if err := v.Unmarshal(&cfg); err != nil {
		return nil, err
	}
	if cfg.AgoraConnector.Enabled && cfg.AgoraConnector.DirectorySourceID <= 0 {
		return nil, fmt.Errorf("agora_connector.directory_source_id is required when enabled")
	}
	for _, id := range cfg.AgoraConnector.PilotUserIDs {
		if id <= 0 {
			return nil, fmt.Errorf("agora_connector.pilot_user_ids must be positive")
		}
	}
	if _, err := AttributionCutoverTime(cfg.Attribution); err != nil {
		return nil, err
	}
	if err := ValidateRedisNamespace(cfg.Redis.Namespace); err != nil {
		return nil, fmt.Errorf("invalid redis namespace %q: %w", cfg.Redis.Namespace, err)
	}
	if err := validateMetricsConfig(cfg.Metrics); err != nil {
		return nil, err
	}
	if err := validateHTTPRuntime(cfg); err != nil {
		return nil, err
	}

	return &cfg, nil
}

// AttributionCutoverTime returns the frozen formal-v2 boundary. Shadow epochs
// must not carry a boundary, and formal_v2 accepts only an explicit UTC value.
func AttributionCutoverTime(cfg AttributionConfig) (time.Time, error) {
	raw := strings.TrimSpace(cfg.CutoverAt)
	if strings.TrimSpace(cfg.LedgerEpoch) != "formal_v2" {
		if raw != "" {
			return time.Time{}, fmt.Errorf("attribution.cutover_at must be empty outside formal_v2")
		}
		return time.Time{}, nil
	}
	if raw == "" {
		return time.Time{}, fmt.Errorf("attribution.cutover_at is required for formal_v2")
	}
	if !strings.HasSuffix(raw, "Z") {
		return time.Time{}, fmt.Errorf("attribution.cutover_at must be an RFC3339 UTC timestamp ending in Z")
	}
	cutoverAt, err := time.Parse(time.RFC3339Nano, raw)
	if err != nil {
		return time.Time{}, fmt.Errorf("attribution.cutover_at must be an RFC3339 UTC timestamp: %w", err)
	}
	return cutoverAt.UTC(), nil
}

func validateMetricsConfig(cfg MetricsConfig) error {
	address := strings.TrimSpace(cfg.ListenAddress)
	_, portText, err := net.SplitHostPort(address)
	if err != nil {
		return fmt.Errorf("invalid metrics.listen_address %q: expected host:port", cfg.ListenAddress)
	}
	port, err := strconv.Atoi(portText)
	if err != nil || port < 1 || port > 65535 {
		return fmt.Errorf("invalid metrics.listen_address %q: port must be between 1 and 65535", cfg.ListenAddress)
	}
	return nil
}

const (
	// BrowserRequestTimeoutSeconds is the fixed first-party browser deadline.
	BrowserRequestTimeoutSeconds = 45
	// VersionCheckTimeoutSeconds is the fixed release-check client deadline.
	VersionCheckTimeoutSeconds = 10
	// QuotaNotificationWebhookTimeoutSeconds is the fixed quota webhook deadline.
	QuotaNotificationWebhookTimeoutSeconds = 5

	maxReadHeaderTimeoutSeconds = 60
	maxIdleTimeoutSeconds       = 3600
	maxReadinessTimeoutSeconds  = 30
	maxRequestTimeoutSeconds    = BrowserRequestTimeoutSeconds - 1

	maxConnectTimeoutSeconds        = 30
	maxTLSHandshakeTimeoutSeconds   = 30
	maxResponseHeaderTimeoutSeconds = 60
	maxOverallTimeoutSeconds        = maxRequestTimeoutSeconds - 1
	maxIdleConnTimeoutSeconds       = 3600
	maxHTTPClientPoolSize           = 10000
)

func validateHTTPRuntime(cfg Config) error {
	durationFields := []struct {
		name  string
		value int
		max   int
	}{
		{name: "server.read_header_timeout_seconds", value: cfg.Server.ReadHeaderTimeoutSeconds, max: maxReadHeaderTimeoutSeconds},
		{name: "server.idle_timeout_seconds", value: cfg.Server.IdleTimeoutSeconds, max: maxIdleTimeoutSeconds},
		{name: "server.readiness_timeout_seconds", value: cfg.Server.ReadinessTimeoutSeconds, max: maxReadinessTimeoutSeconds},
		{name: "server.request_timeout_seconds", value: cfg.Server.RequestTimeoutSeconds, max: maxRequestTimeoutSeconds},
		{name: "http_client.connect_timeout_seconds", value: cfg.HTTPClient.ConnectTimeoutSeconds, max: maxConnectTimeoutSeconds},
		{name: "http_client.tls_handshake_timeout_seconds", value: cfg.HTTPClient.TLSHandshakeTimeoutSeconds, max: maxTLSHandshakeTimeoutSeconds},
		{name: "http_client.response_header_timeout_seconds", value: cfg.HTTPClient.ResponseHeaderTimeoutSeconds, max: maxResponseHeaderTimeoutSeconds},
		{name: "http_client.overall_timeout_seconds", value: cfg.HTTPClient.OverallTimeoutSeconds, max: maxOverallTimeoutSeconds},
		{name: "http_client.idle_conn_timeout_seconds", value: cfg.HTTPClient.IdleConnTimeoutSeconds, max: maxIdleConnTimeoutSeconds},
	}
	for _, field := range durationFields {
		if err := validatePositiveBound(field.name, field.value, field.max); err != nil {
			return err
		}
	}

	poolFields := []struct {
		name  string
		value int
	}{
		{name: "http_client.max_idle_conns", value: cfg.HTTPClient.MaxIdleConns},
		{name: "http_client.max_idle_conns_per_host", value: cfg.HTTPClient.MaxIdleConnsPerHost},
		{name: "http_client.max_conns_per_host", value: cfg.HTTPClient.MaxConnsPerHost},
	}
	for _, field := range poolFields {
		if err := validatePositiveBound(field.name, field.value, maxHTTPClientPoolSize); err != nil {
			return err
		}
	}

	if cfg.HTTPClient.OverallTimeoutSeconds <= VersionCheckTimeoutSeconds {
		return fmt.Errorf("http_client.overall_timeout_seconds must be greater than the fixed %d-second version check timeout", VersionCheckTimeoutSeconds)
	}

	if cfg.HTTPClient.ConnectTimeoutSeconds >= cfg.HTTPClient.OverallTimeoutSeconds {
		return fmt.Errorf("http_client.connect_timeout_seconds must be less than http_client.overall_timeout_seconds")
	}
	if cfg.HTTPClient.TLSHandshakeTimeoutSeconds >= cfg.HTTPClient.OverallTimeoutSeconds {
		return fmt.Errorf("http_client.tls_handshake_timeout_seconds must be less than http_client.overall_timeout_seconds")
	}
	if cfg.HTTPClient.ResponseHeaderTimeoutSeconds >= cfg.HTTPClient.OverallTimeoutSeconds {
		return fmt.Errorf("http_client.response_header_timeout_seconds must be less than http_client.overall_timeout_seconds")
	}
	if cfg.HTTPClient.OverallTimeoutSeconds >= cfg.Server.RequestTimeoutSeconds {
		return fmt.Errorf("http_client.overall_timeout_seconds must be less than server.request_timeout_seconds")
	}
	if cfg.Server.ReadinessTimeoutSeconds >= cfg.Server.RequestTimeoutSeconds {
		return fmt.Errorf("server.readiness_timeout_seconds must be less than server.request_timeout_seconds")
	}
	return nil
}

func validatePositiveBound(name string, value, max int) error {
	if value <= 0 {
		return fmt.Errorf("%s must be greater than zero", name)
	}
	if value > max {
		return fmt.Errorf("%s must be at most %d", name, max)
	}
	return nil
}
