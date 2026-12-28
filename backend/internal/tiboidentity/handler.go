package tiboidentity

import (
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/subtle"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"net/http"
	"regexp"
	"strings"
	"time"

	"github.com/ai-efficiency/backend/internal/authstate"
	"github.com/ai-efficiency/backend/internal/directoryfacts"
	"golang.org/x/time/rate"
)

const (
	LookupConcurrency = 2
	lookupRate        = 4
	Path              = "/api/v1/identity/wecom/resolve"
	maxRequestBytes   = 8192
	maxAssertionAge   = time.Minute
	// Cover the issuer's last permitted reissue, the verifier's maximum
	// assertion lifetime, and the deployment clock-skew budget.
	replayRetention = time.Minute + maxAssertionAge + 5*time.Second
)

var opaqueID = regexp.MustCompile(`^[A-Za-z0-9_.:@-]{1,256}$`)
var bearerPattern = regexp.MustCompile(`^[A-Za-z0-9_-]{32,128}$`)

type Config struct {
	Enabled         bool
	Tenant          string
	BotID           string
	Issuer          string
	BearerFile      string
	JWKSFile        string
	KeyTrustUntil   time.Time
	DirectorySource int
	SnapshotMaxAge  time.Duration
	UsageLocation   *time.Location
	Probe           *ProbeReader
	ProbeAccountIDs func(context.Context, int, string) ([]int64, error)
	lookupLimiter   *rate.Limiter
}

type endpoint struct {
	config    Config
	directory *directoryfacts.Store
	replay    *authstate.RedisStore
	slots     chan struct{}
	limiter   *rate.Limiter
}

// Register mounts one route on a dedicated private TLS listener's mux.
// Production must establish the managed mounts, replay store and network
// boundary before supplying that listener. The public AE router never calls it.
func Register(private *http.ServeMux, cfg Config, directory *directoryfacts.Store, replay *authstate.RedisStore) error {
	if !cfg.Enabled {
		return nil
	}
	now := time.Now()
	if private == nil || directory == nil || replay == nil ||
		!opaqueID.MatchString(cfg.Tenant) || !opaqueID.MatchString(cfg.BotID) ||
		strings.TrimSpace(cfg.Issuer) == "" || cfg.BearerFile == "" || cfg.JWKSFile == "" ||
		!cfg.KeyTrustUntil.After(now) || cfg.DirectorySource <= 0 || cfg.SnapshotMaxAge <= 0 {
		return errors.New("incomplete Tibo identity configuration")
	}
	if _, err := cfg.bearerCredential(); err != nil {
		return err
	}
	if _, err := cfg.publicKeys(now); err != nil {
		return err
	}
	limiter := cfg.lookupLimiter
	if limiter == nil {
		limiter = rate.NewLimiter(lookupRate, LookupConcurrency)
	}
	h := &endpoint{config: cfg, directory: directory, replay: replay, slots: make(chan struct{}, LookupConcurrency), limiter: limiter}
	private.HandleFunc("POST "+Path, h.resolve)
	return nil
}

type request struct {
	tenant, userid, assertion string
	includeUsage              bool
	includeProbe              bool
}

func parseRequest(w http.ResponseWriter, r *http.Request) (request, bool) {
	mediaType, _, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if err != nil || mediaType != "application/json" || r.URL.RawQuery != "" {
		return request{}, false
	}
	body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxRequestBytes))
	if err != nil {
		return request{}, false
	}
	fields, ok := jsonObject(body)
	if !ok || (len(fields) != 3 && len(fields) != 4) {
		return request{}, false
	}
	var req request
	if len(fields) == 4 {
		switch {
		case string(fields["include_usage"]) == "true":
			req.includeUsage = true
		case string(fields["include_usage"]) == "false":
		case string(fields["include_probe"]) == "true":
			req.includeProbe = true
		default:
			return request{}, false
		}
	}
	if json.Unmarshal(fields["tenant"], &req.tenant) != nil ||
		json.Unmarshal(fields["userid"], &req.userid) != nil ||
		json.Unmarshal(fields["identity_assertion"], &req.assertion) != nil {
		return request{}, false
	}
	return req, opaqueID.MatchString(req.tenant) && opaqueID.MatchString(req.userid) && req.assertion != ""
}

func jsonObject(data []byte) (map[string]json.RawMessage, bool) {
	decoder := json.NewDecoder(bytes.NewReader(data))
	start, err := decoder.Token()
	if err != nil || start != json.Delim('{') {
		return nil, false
	}
	fields := make(map[string]json.RawMessage)
	for decoder.More() {
		key, err := decoder.Token()
		name, ok := key.(string)
		if err != nil || !ok || fields[name] != nil {
			return nil, false
		}
		var value json.RawMessage
		if decoder.Decode(&value) != nil {
			return nil, false
		}
		fields[name] = value
	}
	end, err := decoder.Token()
	if err != nil || end != json.Delim('}') || decoder.Decode(new(json.RawMessage)) != io.EOF {
		return nil, false
	}
	return fields, true
}

func (h *endpoint) resolve(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Content-Type", "application/json")
	token, ok := bearerToken(r)
	if !ok || r.TLS == nil {
		unauthorized(w)
		return
	}
	expected, err := h.config.bearerCredential()
	if err != nil {
		writeStatus(w, http.StatusServiceUnavailable, "unavailable")
		return
	}
	if subtle.ConstantTimeCompare([]byte(token), expected) != 1 {
		unauthorized(w)
		return
	}

	req, ok := parseRequest(w, r)
	if !ok {
		writeStatus(w, http.StatusBadRequest, "invalid_request")
		return
	}
	if req.tenant != h.config.Tenant {
		writeStatus(w, http.StatusForbidden, "unauthorized")
		return
	}
	proof, err := h.config.verifyAssertion(req, time.Now())
	if errors.Is(err, errTrustUnavailable) {
		writeStatus(w, http.StatusServiceUnavailable, "unavailable")
		return
	}
	if err != nil {
		writeStatus(w, http.StatusForbidden, "unauthorized")
		return
	}
	if req.includeProbe && (h.config.Probe == nil || h.config.ProbeAccountIDs == nil) {
		writeStatus(w, http.StatusServiceUnavailable, "unavailable")
		return
	}

	select {
	case h.slots <- struct{}{}:
		defer func() { <-h.slots }()
	default:
		writeStatus(w, http.StatusServiceUnavailable, "unavailable")
		return
	}
	if !h.limiter.Allow() {
		writeStatus(w, http.StatusServiceUnavailable, "unavailable")
		return
	}

	timeout := 2 * time.Second
	if req.includeProbe {
		timeout = 5 * time.Second
	}
	ctx, cancel := context.WithTimeout(r.Context(), timeout)
	defer cancel()
	key := sha256.Sum256([]byte(proof.Tenant + "\x00" + proof.BotID + "\x00" + proof.CallbackRef))
	first, err := h.replay.SetIfAbsent(ctx, "tibo-wecom-callback:"+hex.EncodeToString(key[:]), []byte{1}, replayRetention)
	if err != nil {
		writeStatus(w, http.StatusServiceUnavailable, "unavailable")
		return
	}
	if !first {
		writeStatus(w, http.StatusConflict, "conflict")
		return
	}

	account, err := h.directory.ResolveTiboAccount(ctx, h.config.DirectorySource, h.config.SnapshotMaxAge, proof.Email)
	now := time.Now()
	switch {
	case !h.config.KeyTrustUntil.After(now):
		writeStatus(w, http.StatusServiceUnavailable, "unavailable")
	case !proof.ExpiresAt.After(now):
		writeStatus(w, http.StatusForbidden, "unauthorized")
	case errors.Is(err, directoryfacts.ErrTiboMissing):
		writeStatus(w, http.StatusNotFound, "missing")
	case errors.Is(err, directoryfacts.ErrTiboInactive):
		writeStatus(w, http.StatusForbidden, "inactive")
	case errors.Is(err, directoryfacts.ErrTiboConflict):
		writeStatus(w, http.StatusConflict, "conflict")
	case err != nil:
		writeStatus(w, http.StatusServiceUnavailable, "unavailable")
	default:
		response := map[string]any{
			"status": "verified", "tenant": proof.Tenant, "userid": proof.UserID,
			"source_id": account.Snapshot.SourceID, "run_id": account.Snapshot.RunID,
			"active": true, "ae_user_id": account.UserID, "email": proof.Email,
		}
		if req.includeUsage {
			response["usage"] = h.config.unavailableUsage(now)
		}
		if req.includeProbe {
			ids, err := h.config.ProbeAccountIDs(ctx, account.UserID, proof.Email)
			if err != nil {
				writeStatus(w, http.StatusServiceUnavailable, "unavailable")
				return
			}
			result, err := h.config.Probe.Read(ctx, ids)
			if err != nil || !proof.ExpiresAt.After(time.Now()) || !h.config.KeyTrustUntil.After(time.Now()) {
				writeStatus(w, http.StatusServiceUnavailable, "unavailable")
				return
			}
			response["probe"] = result
		}
		_ = json.NewEncoder(w).Encode(response)
	}
}

type todaySummary struct {
	Status   string `json:"status"`
	Date     string `json:"date,omitempty"`
	Timezone string `json:"timezone,omitempty"`
}

func (cfg Config) unavailableUsage(now time.Time) todaySummary {
	result := todaySummary{Status: "unavailable"}
	if cfg.UsageLocation != nil {
		result.Date = now.In(cfg.UsageLocation).Format(time.DateOnly)
		result.Timezone = cfg.UsageLocation.String()
	}
	return result
}

func (cfg Config) bearerCredential() ([]byte, error) {
	credential, err := readBounded(cfg.BearerFile, 256)
	credential = bytes.TrimSpace(credential)
	if err != nil || !bearerPattern.Match(credential) {
		return nil, errors.New("Tibo identity service credential unavailable")
	}
	return credential, nil
}

func bearerToken(r *http.Request) (string, bool) {
	values := r.Header.Values("Authorization")
	if len(values) != 1 {
		return "", false
	}
	scheme, token, ok := strings.Cut(values[0], " ")
	return token, ok && strings.EqualFold(scheme, "Bearer") && bearerPattern.MatchString(token)
}

func unauthorized(w http.ResponseWriter) {
	w.Header().Set("WWW-Authenticate", "Bearer")
	writeStatus(w, http.StatusUnauthorized, "unauthorized")
}

func writeStatus(w http.ResponseWriter, code int, status string) {
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(map[string]string{"status": status})
}
