package testdb

import (
	"context"
	"net/url"
	"testing"
)

func TestDefaultAdminDSNUsesStandardPostgresPort(t *testing.T) {
	want := []string{
		"postgres://postgres:postgres@127.0.0.1:15432/postgres?sslmode=disable",
		"postgres://postgres:postgres@127.0.0.1:5432/postgres?sslmode=disable",
	}
	if len(defaultAdminDSNs) != len(want) {
		t.Fatalf("defaultAdminDSNs length = %d, want %d", len(defaultAdminDSNs), len(want))
	}
	for index, dsn := range want {
		if defaultAdminDSNs[index] != dsn {
			t.Fatalf("defaultAdminDSNs[%d] = %q, want %q", index, defaultAdminDSNs[index], dsn)
		}
	}
}

func TestOpenWithDSNProvidesIsolatedSchemas(t *testing.T) {
	client1, dsn1 := OpenWithDSN(t)
	client2, dsn2 := OpenWithDSN(t)

	if dsn1 == dsn2 {
		t.Fatalf("expected unique DSNs, got identical value %q", dsn1)
	}

	ctx := context.Background()
	client1.User.Create().
		SetUsername("alice").
		SetEmail("alice@example.com").
		SetAuthSource("ldap").
		SetRole("admin").
		SaveX(ctx)

	if count := client1.User.Query().CountX(ctx); count != 1 {
		t.Fatalf("client1 user count = %d, want 1", count)
	}
	if count := client2.User.Query().CountX(ctx); count != 0 {
		t.Fatalf("client2 user count = %d, want 0", count)
	}
}

func TestWithSearchPathValueRejectsKeywordDSN(t *testing.T) {
	_, err := withSearchPathValue("host=127.0.0.1 user=postgres", "test_schema")
	if err == nil {
		t.Fatal("expected error for non-URL DSN")
	}
}

func TestWithSearchPathValueRejectsNonPostgresScheme(t *testing.T) {
	_, err := withSearchPathValue("https://db.example.com/postgres", "test_schema")
	if err == nil {
		t.Fatal("expected error for non-Postgres URL scheme")
	}
}

func TestHostedPostgresFixtureKeepsAsyncCommitInItsTestSession(t *testing.T) {
	const dsn = "postgres://fixture@127.0.0.1:5432/postgres?sslmode=disable"
	t.Setenv("GITHUB_ACTIONS", "false")
	if got := hostedPostgresFixtureDSN(dsn); got != dsn {
		t.Fatal("local test DSN changed")
	}

	t.Setenv("GITHUB_ACTIONS", "true")
	got, err := withSearchPathValue(hostedPostgresFixtureDSN(dsn), "test_fixture")
	if err != nil {
		t.Fatal(err)
	}
	parsed, err := url.Parse(got)
	if err != nil {
		t.Fatal(err)
	}
	params := parsed.Query()
	if params.Get("synchronous_commit") != "off" || params.Get("search_path") != "test_fixture" || params.Get("sslmode") != "disable" {
		t.Fatal("test session did not retain isolation and fixture options")
	}
	for _, other := range []string{
		"postgres://fixture@db.example.test:5432/postgres?sslmode=disable",
		"postgres://fixture@127.0.0.1:15432/postgres?sslmode=disable",
		dsn + "&synchronous_commit=on",
	} {
		if got := hostedPostgresFixtureDSN(other); got != other {
			t.Fatal("non-fixture or explicitly configured connection changed")
		}
	}
}
