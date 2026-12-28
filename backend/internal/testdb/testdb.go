package testdb

import (
	"context"
	"database/sql"
	"fmt"
	"net/url"
	"os"
	"strings"
	"sync"
	"testing"

	"github.com/ai-efficiency/backend/ent"
	_ "github.com/ai-efficiency/backend/ent/runtime"
	"github.com/google/uuid"
	_ "github.com/lib/pq"
)

var defaultAdminDSNs = []string{
	"postgres://postgres:postgres@127.0.0.1:15432/postgres?sslmode=disable",
	"postgres://postgres:postgres@127.0.0.1:5432/postgres?sslmode=disable",
}

var schemaInitMu sync.Mutex

func Open(t *testing.T) *ent.Client {
	t.Helper()
	client, _ := OpenWithDSN(t)
	return client
}

func OpenWithDSN(t *testing.T) (*ent.Client, string) {
	t.Helper()

	adminDSN := strings.TrimSpace(os.Getenv("AE_TEST_POSTGRES_DSN"))
	schemaName := "test_" + strings.ReplaceAll(uuid.NewString(), "-", "")
	adminDB, adminDSN, err := openAdminDB(t, adminDSN)
	if err != nil {
		t.Fatalf("open postgres admin db: %v", err)
	}

	t.Cleanup(func() {
		adminDB.Close()
	})

	ctx := context.Background()
	if _, err := adminDB.ExecContext(ctx, fmt.Sprintf(`CREATE SCHEMA "%s"`, schemaName)); err != nil {
		t.Fatalf("create schema %s: %v", schemaName, err)
	}
	t.Cleanup(func() {
		if _, err := adminDB.ExecContext(context.Background(), fmt.Sprintf(`DROP SCHEMA IF EXISTS "%s" CASCADE`, schemaName)); err != nil {
			t.Errorf("drop schema %s: %v", schemaName, err)
		}
	})

	dsn := withSearchPath(t, adminDSN, schemaName)
	schemaInitMu.Lock()
	client, err := ent.Open("postgres", dsn)
	if err != nil {
		schemaInitMu.Unlock()
		t.Fatalf("open ent client: %v", err)
	}
	if err := client.Schema.Create(ctx); err != nil {
		schemaInitMu.Unlock()
		t.Fatalf("migrate schema: %v", err)
	}
	schemaInitMu.Unlock()
	t.Cleanup(func() {
		client.Close()
	})

	return client, dsn
}

func openAdminDB(t *testing.T, envDSN string) (*sql.DB, string, error) {
	t.Helper()

	candidates := defaultAdminDSNs
	if envDSN != "" {
		candidates = []string{envDSN}
	}

	var attempts []string
	for _, dsn := range candidates {
		dsn = hostedPostgresFixtureDSN(dsn)
		adminDB, err := sql.Open("postgres", dsn)
		if err != nil {
			attempts = append(attempts, fmt.Sprintf("%s: open failed: %v", dsn, err))
			continue
		}

		if err := adminDB.PingContext(context.Background()); err != nil {
			adminDB.Close()
			attempts = append(attempts, fmt.Sprintf("%s: ping failed: %v", dsn, err))
			continue
		}

		return adminDB, dsn, nil
	}

	return nil, "", fmt.Errorf("all postgres admin DSN candidates failed (%s)", strings.Join(attempts, "; "))
}

func hostedPostgresFixtureDSN(dsn string) string {
	if os.Getenv("GITHUB_ACTIONS") != "true" {
		return dsn
	}
	u, err := url.Parse(dsn)
	if err != nil || u.Scheme != "postgres" || u.Host != "127.0.0.1:5432" || u.Path != "/postgres" {
		return dsn
	}
	params := u.Query()
	if params.Get("sslmode") != "disable" || params.Has("synchronous_commit") {
		return dsn
	}
	// The hosted PostgreSQL service is disposable. Preserve transaction ordering
	// and visibility without waiting for a runner disk flush on every commit.
	params.Set("synchronous_commit", "off")
	u.RawQuery = params.Encode()
	return u.String()
}

func withSearchPath(t *testing.T, dsn, schema string) string {
	t.Helper()

	out, err := withSearchPathValue(dsn, schema)
	if err != nil {
		t.Fatalf("build postgres dsn with search_path: %v", err)
	}
	return out
}

func withSearchPathValue(dsn, schema string) (string, error) {
	if !strings.Contains(dsn, "://") {
		return "", fmt.Errorf("AE_TEST_POSTGRES_DSN must be URL-form PostgreSQL DSN, got %q", dsn)
	}

	u, err := url.Parse(dsn)
	if err != nil {
		return "", err
	}
	if u.Scheme == "" || u.Host == "" {
		return "", fmt.Errorf("AE_TEST_POSTGRES_DSN must include scheme and host, got %q", dsn)
	}
	scheme := strings.ToLower(u.Scheme)
	if scheme != "postgres" && scheme != "postgresql" {
		return "", fmt.Errorf("AE_TEST_POSTGRES_DSN must use postgres scheme, got %q", u.Scheme)
	}
	q := u.Query()
	q.Set("search_path", schema)
	u.RawQuery = q.Encode()
	return u.String(), nil
}
