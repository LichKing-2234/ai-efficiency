package tiboidentity

import (
	"bytes"
	"context"
	"crypto/rand"
	"crypto/rsa"
	"database/sql"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"

	"github.com/ai-efficiency/backend/ent"
	"github.com/ai-efficiency/backend/ent/directoryoffboardingaction"
	"github.com/ai-efficiency/backend/ent/directorysource"
	"github.com/ai-efficiency/backend/ent/user"
	"github.com/ai-efficiency/backend/internal/authstate"
	"github.com/ai-efficiency/backend/internal/directoryfacts"
	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/alicebob/miniredis/v2"
	jose "github.com/go-jose/go-jose/v4"
	"github.com/golang-jwt/jwt/v5"
	"github.com/redis/go-redis/v9"
	"golang.org/x/time/rate"
)

const (
	fixtureEmail  = "alice@example.com"
	fixtureUser   = "ExactUser"
	fixtureBearer = "synthetic-quota-token-for-local-test"
)

type fixture struct {
	t      *testing.T
	cfg    Config
	db     *ent.Client
	dsn    string
	store  *authstate.RedisStore
	redis  *miniredis.Miniredis
	key    *rsa.PrivateKey
	user   *ent.User
	run    *ent.DirectorySyncRun
	member *ent.DirectoryMember
}

func newFixture(t *testing.T) *fixture {
	t.Helper()
	ctx := context.Background()
	db, dsn := testdb.OpenWithDSN(t)
	dir := t.TempDir()
	cfg := Config{
		Enabled: true, Tenant: "test-tenant", BotID: "test-bot", Issuer: "urn:example:staticspaces:synthetic",
		BearerFile: filepath.Join(dir, "quota-token"), JWKSFile: filepath.Join(dir, "issuer.jwks"),
		KeyTrustUntil: time.Now().Add(time.Hour), SnapshotMaxAge: time.Hour,
		lookupLimiter: rate.NewLimiter(rate.Inf, 0),
	}
	if err := os.WriteFile(cfg.BearerFile, []byte(fixtureBearer), 0o600); err != nil {
		t.Fatal(err)
	}
	server := miniredis.RunT(t)
	f := &fixture{t: t, cfg: cfg, db: db, dsn: dsn, redis: server, key: fixtureKey(t)}
	f.store = f.replayStore(t)
	f.setKeys(jwk("old", f.key))
	source := db.DirectorySource.Create().SetName("Synthetic Company").SetEnabled(true).SetDsl("{}").SaveX(ctx)
	f.cfg.DirectorySource = source.ID
	f.run = db.DirectorySyncRun.Create().SetSourceID(source.ID).SetMode("apply").SetStatus("completed").
		SetPhase("completed").SetCompletedAt(time.Now().Add(-time.Minute)).SaveX(ctx)
	db.DirectorySource.UpdateOneID(source.ID).SetLastSuccessfulRunID(f.run.ID).ExecX(ctx)
	f.user = db.User.Create().SetUsername("alice").SetEmail(fixtureEmail).SetAuthSource(user.AuthSourceOidc).SaveX(ctx)
	f.member = db.DirectoryMember.Create().SetSourceID(source.ID).SetLastSeenRunID(f.run.ID).
		SetEmailNormalized(fixtureEmail).SetStatus("active").SetMatchedUserID(f.user.ID).SaveX(ctx)
	return f
}

func (f *fixture) replayStore(t *testing.T) *authstate.RedisStore {
	client := redis.NewClient(&redis.Options{Addr: f.redis.Addr(), MaxRetries: -1})
	t.Cleanup(func() { _ = client.Close() })
	return authstate.NewRedisStore(client, "tibo-fixture")
}

func fixtureKey(t *testing.T) *rsa.PrivateKey {
	t.Helper()
	key, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	return key
}

func jwk(id string, key *rsa.PrivateKey) jose.JSONWebKey {
	return jose.JSONWebKey{Key: &key.PublicKey, KeyID: id, Algorithm: assertionAlgorithm, Use: "sig"}
}

func (f *fixture) setKeys(keys ...jose.JSONWebKey) {
	f.t.Helper()
	data, err := json.Marshal(jose.JSONWebKeySet{Keys: keys})
	if err != nil {
		f.t.Fatal(err)
	}
	path := f.cfg.JWKSFile + ".next"
	if err := os.WriteFile(path, data, 0o600); err != nil {
		f.t.Fatal(err)
	}
	if err := os.Rename(path, f.cfg.JWKSFile); err != nil {
		f.t.Fatal(err)
	}
}

func (f *fixture) mux(t *testing.T, cfg Config, store *authstate.RedisStore) *http.ServeMux {
	t.Helper()
	mux := http.NewServeMux()
	if err := Register(mux, cfg, directoryfacts.New(f.db), store); err != nil {
		t.Fatal(err)
	}
	return mux
}

func (f *fixture) claims(ref string) jwt.MapClaims {
	now := time.Now().Unix()
	return jwt.MapClaims{
		"iss": f.cfg.Issuer, "aud": assertionAudience, "iat": now, "exp": now + 45, "jti": "jti-" + ref,
		"tenant": f.cfg.Tenant, "bot_id": f.cfg.BotID, "userid": fixtureUser, "email": fixtureEmail,
		"callback_ref": ref,
	}
}

func sign(t *testing.T, claims jwt.MapClaims, typ, kid string, method jwt.SigningMethod, key any) string {
	t.Helper()
	token := jwt.NewWithClaims(method, claims)
	token.Header["typ"] = typ
	token.Header["kid"] = kid
	raw, err := token.SignedString(key)
	if err != nil {
		t.Fatal(err)
	}
	return raw
}

func requestBody(tenant, userid, assertion string) []byte {
	data, _ := json.Marshal(map[string]string{"tenant": tenant, "userid": userid, "identity_assertion": assertion})
	return data
}

func issue(t *testing.T, h http.Handler, bearer string, body []byte, status int, want string) map[string]any {
	t.Helper()
	req := httptest.NewRequest(http.MethodPost, "https://ae.example.test"+Path, bytes.NewReader(body))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+bearer)
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	if rec.Code != status || rec.Header().Get("Cache-Control") != "no-store" {
		t.Fatalf("unexpected status or cache headers: %d", rec.Code)
	}
	var got map[string]any
	if json.Unmarshal(rec.Body.Bytes(), &got) != nil || got["status"] != want ||
		(status != http.StatusOK && len(got) != 1) {
		t.Fatal("unexpected response fields")
	}
	return got
}

func TestIdentityContractAndRotation(t *testing.T) {
	f := newFixture(t)
	mux := f.mux(t, f.cfg, f.store)
	server := httptest.NewTLSServer(mux)
	t.Cleanup(server.Close)
	signed := sign(t, f.claims("tls-callback"), assertionType, "old", jwt.SigningMethodRS256, f.key)
	req, err := http.NewRequest(http.MethodPost, server.URL+Path, bytes.NewReader(requestBody(f.cfg.Tenant, fixtureUser, signed)))
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Authorization", "Bearer "+fixtureBearer)
	resp, err := server.Client().Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	var got map[string]any
	if err := json.NewDecoder(resp.Body).Decode(&got); err != nil {
		t.Fatal(err)
	}
	if resp.StatusCode != 200 || resp.Header.Get("Cache-Control") != "no-store" || len(got) != 8 ||
		got["status"] != "verified" || got["active"] != true || got["email"] != fixtureEmail ||
		got["tenant"] != f.cfg.Tenant || got["userid"] != fixtureUser || got["ae_user_id"] != float64(f.user.ID) ||
		got["source_id"] != float64(f.cfg.DirectorySource) || got["run_id"] != float64(f.run.ID) ||
		resp.Header.Get("Set-Cookie") != "" {
		t.Fatal("identity response differs from Quota success contract")
	}

	call := func(ref, kid string, key *rsa.PrivateKey, status int, want string) {
		t.Helper()
		raw := sign(t, f.claims(ref), assertionType, kid, jwt.SigningMethodRS256, key)
		issue(t, mux, fixtureBearer, requestBody(f.cfg.Tenant, fixtureUser, raw), status, want)
	}
	next := fixtureKey(t)
	f.setKeys(jwk("old", f.key), jwk("new", next))
	call("overlap-old", "old", f.key, 200, "verified")
	call("overlap-new", "new", next, 200, "verified")
	f.setKeys(jwk("new", next))
	call("revoked-key", "old", f.key, 403, "unauthorized")
	call("rotated-key", "new", next, 200, "verified")
	f.setKeys(jwk("new", next), jwk("new", f.key))
	call("duplicate-kid", "new", next, 503, "unavailable")
	if err := os.Remove(f.cfg.JWKSFile); err != nil {
		t.Fatal(err)
	}
	call("no-keys", "new", next, 503, "unavailable")

	f.setKeys(jwk("new", next))
	if _, err := f.cfg.publicKey("new", f.cfg.KeyTrustUntil); err != errTrustUnavailable {
		t.Fatal("expired trust projection was accepted")
	}
	rotatedBearer := "new-synthetic-quota-token-for-local-test"
	if err := os.WriteFile(f.cfg.BearerFile+".next", []byte(rotatedBearer), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Rename(f.cfg.BearerFile+".next", f.cfg.BearerFile); err != nil {
		t.Fatal(err)
	}
	raw := sign(t, f.claims("rotated-bearer"), assertionType, "new", jwt.SigningMethodRS256, next)
	body := requestBody(f.cfg.Tenant, fixtureUser, raw)
	issue(t, mux, fixtureBearer, body, 401, "unauthorized")
	issue(t, mux, rotatedBearer, body, 200, "verified")
	disabled := f.cfg
	disabled.Enabled = false
	for _, cfg := range []Config{disabled, {Enabled: true}} {
		mux := http.NewServeMux()
		err := Register(mux, cfg, nil, nil)
		if (err != nil) != cfg.Enabled {
			t.Fatal("incorrect registration outcome")
		}
		rec := httptest.NewRecorder()
		mux.ServeHTTP(rec, httptest.NewRequest(http.MethodPost, Path, nil))
		if rec.Code != 404 {
			t.Fatal("disabled or incomplete endpoint is reachable")
		}
	}
}

func TestIdentityRejectsUntrustedRequests(t *testing.T) {
	f := newFixture(t)
	mux := f.mux(t, f.cfg, f.store)
	for _, test := range []struct {
		name, requestTenant, requestUser, bearer, typ, kid string
		change                                             func(jwt.MapClaims)
		status                                             int
	}{
		{name: "wrong service bearer", bearer: "synthetic-wrong-service-credential", status: 401},
		{name: "AE session bearer", bearer: "a.jwt.session", status: 401},
		{name: "cross tenant request", requestTenant: "other-tenant", status: 403},
		{name: "cross tenant proof", change: func(c jwt.MapClaims) { c["tenant"] = "other-tenant" }, status: 403},
		{name: "wrong bot", change: func(c jwt.MapClaims) { c["bot_id"] = "other-bot" }, status: 403},
		{name: "wrong issuer", change: func(c jwt.MapClaims) { c["iss"] = "urn:example:other" }, status: 403},
		{name: "additional audience", change: func(c jwt.MapClaims) { c["aud"] = []string{assertionAudience, "other-audience"} }, status: 403},
		{name: "wrong sender case", requestUser: "exactuser", status: 403},
		{name: "expired", change: func(c jwt.MapClaims) { c["iat"] = time.Now().Unix() - 60; c["exp"] = time.Now().Unix() - 1 }, status: 403},
		{name: "future iat", change: func(c jwt.MapClaims) { c["iat"] = time.Now().Unix() + 10 }, status: 403},
		{name: "over sixty seconds", change: func(c jwt.MapClaims) { c["exp"] = c["iat"].(int64) + 61 }, status: 403},
		{name: "missing callback ref", change: func(c jwt.MapClaims) { delete(c, "callback_ref") }, status: 403},
		{name: "missing jti", change: func(c jwt.MapClaims) { delete(c, "jti") }, status: 403},
		{name: "upstream email uncertain", change: func(c jwt.MapClaims) { c["email"] = "" }, status: 403},
		{name: "proof from different profile", typ: "JWT", status: 403},
		{name: "unknown key", kid: "unknown", status: 403},
	} {
		t.Run(test.name, func(t *testing.T) {
			tenant, userid, bearer, typ, kid := f.cfg.Tenant, fixtureUser, fixtureBearer, assertionType, "old"
			if test.requestTenant != "" {
				tenant = test.requestTenant
			}
			if test.requestUser != "" {
				userid = test.requestUser
			}
			if test.bearer != "" {
				bearer = test.bearer
			}
			if test.typ != "" {
				typ = test.typ
			}
			if test.kid != "" {
				kid = test.kid
			}
			claims := f.claims("reject")
			if test.change != nil {
				test.change(claims)
			}
			raw := sign(t, claims, typ, kid, jwt.SigningMethodRS256, f.key)
			issue(t, mux, bearer, requestBody(tenant, userid, raw), test.status, "unauthorized")
		})
	}

	raw := sign(t, f.claims("wrong-alg"), assertionType, "old", jwt.SigningMethodHS256, []byte("synthetic-wrong-algorithm-key"))
	issue(t, mux, fixtureBearer, requestBody(f.cfg.Tenant, fixtureUser, raw), 403, "unauthorized")
	for _, body := range []string{
		`{"tenant":"test-tenant","userid":"ExactUser","identity_assertion":"x","email":"alice@example.com"}`,
		`{"tenant":"test-tenant","userid":"ExactUser","identity_assertion":"x","tenant":"test-tenant"}`,
		`{"tenant":"test-tenant","userid":"ExactUser","identity_assertion":"x"} {}`,
		`{"tenant":"test-tenant","userid":["ExactUser"],"identity_assertion":"x"}`,
	} {
		issue(t, mux, fixtureBearer, []byte(body), 400, "invalid_request")
	}
	if len(f.redis.Keys()) != 0 {
		t.Fatal("invalid requests consumed callback state")
	}
	req := httptest.NewRequest(http.MethodPost, "http://ae.example.test"+Path, nil)
	req.Header.Set("Authorization", "Bearer "+fixtureBearer)
	rec := httptest.NewRecorder()
	mux.ServeHTTP(rec, req)
	if rec.Code != 401 {
		t.Fatal("plaintext listener accepted service authentication")
	}
}

func TestIdentityReplayAcrossReplicas(t *testing.T) {
	f := newFixture(t)
	muxes := []*http.ServeMux{f.mux(t, f.cfg, f.store), f.mux(t, f.cfg, f.replayStore(t))}
	call := func(mux *http.ServeMux, raw string) int {
		req := httptest.NewRequest(http.MethodPost, "https://ae.example.test"+Path,
			bytes.NewReader(requestBody(f.cfg.Tenant, fixtureUser, raw)))
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Authorization", "Bearer "+fixtureBearer)
		rec := httptest.NewRecorder()
		mux.ServeHTTP(rec, req)
		return rec.Code
	}
	claims := f.claims("shared-ref")
	first := sign(t, claims, assertionType, "old", jwt.SigningMethodRS256, f.key)
	claims["jti"] = "distinct-jti"
	second := sign(t, claims, assertionType, "old", jwt.SigningMethodRS256, f.key)
	status := make(chan int, 2)
	var wg sync.WaitGroup
	for i, raw := range []string{first, second} {
		wg.Add(1)
		go func() {
			defer wg.Done()
			status <- call(muxes[i], raw)
		}()
	}
	wg.Wait()
	close(status)
	count := map[int]int{}
	for code := range status {
		count[code]++
	}
	if count[200] != 1 || count[409] != 1 {
		t.Fatalf("replicas failed to consume exactly once: %v", count)
	}
	keys := f.redis.Keys()
	if len(keys) != 1 || f.redis.TTL(keys[0]) != 125*time.Second {
		t.Fatal("incorrect replay retention")
	}
	// Simulate store time beyond the first assertion's lifetime. Quota
	// presents a freshly signed late reissue with the same callback ref.
	f.redis.FastForward(119 * time.Second)
	late := f.claims("shared-ref")
	late["jti"] = "late-reissue"
	late["iat"] = time.Now().Unix() - 56
	late["exp"] = late["iat"].(int64) + 60
	raw := sign(t, late, assertionType, "old", jwt.SigningMethodRS256, f.key)
	if call(muxes[1], raw) != 409 {
		t.Fatal("late reissue reused the callback")
	}
	f.redis.FastForward(5 * time.Second)
	if call(muxes[0], raw) != 409 || f.redis.TTL(keys[0]) != time.Second {
		t.Fatal("clock-skew budget did not retain the marker")
	}
	f.redis.FastForward(time.Second)
	if f.redis.Exists(keys[0]) {
		t.Fatal("callback marker remained beyond its configured retention")
	}

	f.redis.Close()
	ready := sign(t, f.claims("store-unavailable"), assertionType, "old", jwt.SigningMethodRS256, f.key)
	if call(muxes[1], ready) != 503 {
		t.Fatal("unavailable shared store was bypassed")
	}
}

func TestIdentityReconcilesCurrentAccount(t *testing.T) {
	f := newFixture(t)
	ctx := context.Background()
	mux := f.mux(t, f.cfg, f.store)
	call := func(ref string, status int, want string) {
		t.Helper()
		raw := sign(t, f.claims(ref), assertionType, "old", jwt.SigningMethodRS256, f.key)
		issue(t, mux, fixtureBearer, requestBody(f.cfg.Tenant, fixtureUser, raw), status, want)
	}
	call("before-local-changes", 200, "verified")
	f.db.User.UpdateOneID(f.user.ID).SetTokenValidAfter(time.Now()).ExecX(ctx)
	call("independent-session-logout", 200, "verified")
	f.db.User.UpdateOneID(f.user.ID).SetRelayDisabledAt(time.Now()).ExecX(ctx)
	call("disabled-account", 403, "inactive")
	f.db.User.UpdateOneID(f.user.ID).ClearRelayDisabledAt().SetLoginPolicy(user.LoginPolicySSOOnly).ExecX(ctx)
	call("sso-only-account", 403, "inactive")
	f.db.User.UpdateOneID(f.user.ID).SetLoginPolicy(user.LoginPolicyDefault).ExecX(ctx)
	action := f.db.DirectoryOffboardingAction.Create().SetSourceID(f.cfg.DirectorySource).SetDirectoryRunID(f.run.ID).
		SetUserID(f.user.ID).SetRelayUserID(42).SetPerformedByUserID(5).SetReason("synthetic").
		SetAction(directoryoffboardingaction.ActionDisableRelayUser).SetStatus(directoryoffboardingaction.StatusPartialFailed).SaveX(ctx)
	call("uncertain-offboarding", 503, "unavailable")
	f.db.DirectoryOffboardingAction.UpdateOneID(action.ID).SetStatus(directoryoffboardingaction.StatusSucceeded).ExecX(ctx)
	call("revoked-account", 403, "inactive")
	f.db.DirectoryOffboardingAction.UpdateOneID(action.ID).SetStatus(directoryoffboardingaction.StatusSuperseded).ExecX(ctx)

	f.db.DirectoryMember.UpdateOneID(f.member.ID).SetStatus("inactive").ExecX(ctx)
	call("inactive-directory-member", 403, "inactive")
	f.db.DirectoryMember.UpdateOneID(f.member.ID).SetStatus("active").SetMatchedUserID(f.user.ID + 10).ExecX(ctx)
	call("conflicting-directory-binding", 409, "conflict")
	f.db.DirectoryMember.UpdateOneID(f.member.ID).SetMatchedUserID(f.user.ID).ExecX(ctx)
	// A new case variant can appear after Directory Sync recorded an exact match.
	variant := f.db.User.Create().SetUsername("alice-variant").SetEmail("Alice@example.com").SetAuthSource(user.AuthSourceOidc).SaveX(ctx)
	call("duplicate-with-still-exact-snapshot-pointer", 409, "conflict")
	f.db.DirectoryMember.UpdateOneID(f.member.ID).ClearMatchedUserID().ExecX(ctx)
	call("duplicate-directory-account", 409, "conflict")
	f.db.User.DeleteOneID(variant.ID).ExecX(ctx)
	f.db.DirectoryMember.UpdateOneID(f.member.ID).SetMatchedUserID(f.user.ID).ExecX(ctx)
	f.db.User.UpdateOneID(f.user.ID).SetEmail("Alice@example.com").ExecX(ctx)
	call("normalized-email-is-not-an-exact-match", 409, "conflict")
	f.db.User.UpdateOneID(f.user.ID).SetEmail(fixtureEmail).ExecX(ctx)
	call("unique-exact-email-restored", 200, "verified")
	padded := f.db.User.Create().SetUsername("alice-padded").SetEmail(" Alice@example.com ").SetAuthSource(user.AuthSourceOidc).SaveX(ctx)
	call("duplicate-with-normalized-space-and-case", 409, "conflict")
	f.db.User.DeleteOneID(padded.ID).ExecX(ctx)
	for index, alias := range []string{"\tAlice@example.com\t", "\u00a0Alice@example.com\u00a0", "\u2003Alice@example.com\u202f"} {
		padded = f.db.User.Create().SetUsername("alice-unicode-space").SetEmail(alias).SetAuthSource(user.AuthSourceOidc).SaveX(ctx)
		call(fmt.Sprintf("duplicate-unicode-whitespace-%d", index), 409, "conflict")
		f.db.User.DeleteOneID(padded.ID).ExecX(ctx)
	}
	otherSource := f.db.DirectorySource.Create().SetName("other synthetic source").
		SetScope(directorysource.ScopeFullCompany).SetEnabled(true).SetDsl("{}").SaveX(ctx)
	f.db.DirectorySource.UpdateOneID(otherSource.ID).SetLastSuccessfulRunID(f.run.ID).ExecX(ctx)
	call("same-snapshot-claimed-by-two-sources", 409, "conflict")
	otherRun := f.db.DirectorySyncRun.Create().SetSourceID(otherSource.ID).SetMode("apply").
		SetStatus("completed").SetCompletedAt(time.Now()).SaveX(ctx)
	f.db.DirectorySource.UpdateOneID(otherSource.ID).SetLastSuccessfulRunID(otherRun.ID).ExecX(ctx)
	call("new-current-source-conflicts-with-fixed-source", 409, "conflict")
	f.db.DirectorySource.UpdateOneID(otherSource.ID).SetDeleted(true).ExecX(ctx)
	f.db.DirectoryMember.UpdateOneID(f.member.ID).SetEmailNormalized("bob@example.org").ExecX(ctx)
	call("missing-member", 404, "missing")
	f.db.DirectoryMember.UpdateOneID(f.member.ID).SetEmailNormalized(fixtureEmail).ExecX(ctx)

	f.db.DirectorySyncRun.UpdateOneID(f.run.ID).SetCompletedAt(time.Now().Add(-2 * time.Hour)).ExecX(ctx)
	call("expired-snapshot", 503, "unavailable")
	f.db.DirectorySyncRun.UpdateOneID(f.run.ID).SetCompletedAt(time.Now().Add(-time.Minute)).SetWarningCount(1).ExecX(ctx)
	call("warning-snapshot", 503, "unavailable")
	f.db.DirectorySyncRun.UpdateOneID(f.run.ID).SetWarningCount(0).ExecX(ctx)
	f.db.DirectorySource.UpdateOneID(f.cfg.DirectorySource).SetEnabled(false).ExecX(ctx)
	call("source-revoked", 503, "unavailable")
	f.db.DirectorySource.UpdateOneID(f.cfg.DirectorySource).SetEnabled(true).ExecX(ctx)
	f.db.DirectorySyncRun.Create().SetSourceID(f.cfg.DirectorySource).SetMode("apply").SetStatus("failed").SaveX(ctx)
	call("newer-failed-apply", 503, "unavailable")
}

func TestPrivateLookupRejectsQueueAndBoundsBlockedReads(t *testing.T) {
	f := newFixture(t)
	mux := f.mux(t, f.cfg, f.store)
	control, err := sql.Open("postgres", f.dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer control.Close()
	lock, err := control.BeginTx(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	defer lock.Rollback()
	if _, err := lock.ExecContext(context.Background(), `LOCK TABLE users IN ACCESS EXCLUSIVE MODE`); err != nil {
		t.Fatal(err)
	}

	request := func(ref string) *http.Request {
		raw := sign(t, f.claims(ref), assertionType, "old", jwt.SigningMethodRS256, f.key)
		r := httptest.NewRequest(http.MethodPost, "https://ae.example.test"+Path, bytes.NewReader(requestBody(f.cfg.Tenant, fixtureUser, raw)))
		r.Header.Set("Authorization", "Bearer "+fixtureBearer)
		r.Header.Set("Content-Type", "application/json")
		return r
	}
	slowA, slowB, excess := request("slow-a"), request("slow-b"), request("excess")
	type result struct {
		code    int
		elapsed time.Duration
	}
	done := make(chan result, LookupConcurrency)
	for _, r := range []*http.Request{slowA, slowB} {
		go func(r *http.Request) {
			start := time.Now()
			w := httptest.NewRecorder()
			mux.ServeHTTP(w, r)
			done <- result{w.Code, time.Since(start)}
		}(r)
	}

	// Wait until both lookups are blocked on the Users relation.
	deadline := time.Now().Add(180 * time.Millisecond)
	for {
		var waiting int
		err := control.QueryRow(`SELECT count(*) FROM pg_stat_activity WHERE datname=current_database()
   AND wait_event_type='Lock' AND query LIKE '%CASE WHEN pg_catalog.octet_length%'`).Scan(&waiting)
		if err != nil {
			t.Fatal(err)
		}
		if waiting == LookupConcurrency {
			break
		}
		if time.Now().After(deadline) {
			t.Fatalf("expected blocked lookups, saw %d", waiting)
		}
		time.Sleep(2 * time.Millisecond)
	}
	w := httptest.NewRecorder()
	start := time.Now()
	mux.ServeHTTP(w, excess)
	if w.Code != http.StatusServiceUnavailable || time.Since(start) >= 120*time.Millisecond {
		t.Fatalf("overload was not rejected without queuing: %d in %v", w.Code, time.Since(start))
	}
	var available int
	if err := control.QueryRow(`SELECT id FROM directory_sources WHERE id=$1`, f.cfg.DirectorySource).Scan(&available); err != nil || available != f.cfg.DirectorySource {
		t.Fatalf("unrelated query failed with both private slots blocked: %d %v", available, err)
	}
	for range LookupConcurrency {
		select {
		case got := <-done:
			if got.code != http.StatusServiceUnavailable || got.elapsed < 200*time.Millisecond || got.elapsed >= 650*time.Millisecond {
				t.Fatalf("blocked request did not fail in its SQL/transaction budget: %+v", got)
			}
		case <-time.After(time.Second):
			t.Fatal("blocked request did not return")
		}
	}
	if err := lock.Rollback(); err != nil {
		t.Fatal(err)
	}
	// An overload rejection does not reserve the callback. A subsequent retry is safe.
	w = httptest.NewRecorder()
	mux.ServeHTTP(w, request("excess"))
	if w.Code != http.StatusOK {
		t.Fatalf("lookup did not recover after releasing both slots: %d", w.Code)
	}
}

func TestPrivateLookupRateLimitIsSeparateFromConcurrency(t *testing.T) {
	f := newFixture(t)
	cfg := f.cfg
	cfg.lookupLimiter = rate.NewLimiter(0, 1)
	limited := f.mux(t, cfg, f.store)
	open := f.mux(t, f.cfg, f.store)
	proof := func(ref string) []byte {
		return requestBody(cfg.Tenant, fixtureUser, sign(t, f.claims(ref), assertionType, "old", jwt.SigningMethodRS256, f.key))
	}
	issue(t, limited, fixtureBearer, proof("first-rate"), 200, "verified")
	retry := proof("throttled-rate")
	issue(t, limited, fixtureBearer, retry, 503, "unavailable")
	issue(t, open, fixtureBearer, retry, 200, "verified")
}
