package directoryfacts

import (
	"context"
	"database/sql"
	"testing"
	"unicode"

	"github.com/ai-efficiency/backend/internal/testdb"
	"github.com/lib/pq"
)

func TestTiboEmailSQLKeyMatchesDirectoryNormalization(t *testing.T) {
	_, dsn := testdb.OpenWithDSN(t)
	db, err := sql.Open("postgres", dsn)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	ctx := context.Background()
	emails := []string{"  Alice@Example.Test  ", "\tİ@example.test\n", "\u00a0K@Example.Test\u00a0", "ΟΣ@example.test", "ẞ@example.test", "email+tag@example.test"}
	for r := rune(1); r <= unicode.MaxRune; r++ {
		if unicode.IsSpace(r) || unicode.ToLower(r) != r {
			emails = append(emails, string(r)+"Case@example.test"+string(r))
		}
	}
	collations := []string{`input COLLATE "C"`, `input COLLATE "default"`}
	var hasICU bool
	if err := db.QueryRowContext(ctx, `SELECT EXISTS (SELECT 1 FROM pg_collation WHERE collname='tr-x-icu' AND collprovider='i')`).Scan(&hasICU); err != nil {
		t.Fatal(err)
	}
	if hasICU {
		collations = append(collations, `input COLLATE "tr-x-icu"`)
	}
	for _, input := range collations {
		rows, err := db.QueryContext(ctx, `SELECT input, `+tiboEmailKeySQL(input)+` FROM unnest($1::text[]) AS input`, pq.Array(emails))
		if err != nil {
			t.Fatal(err)
		}
		n := 0
		for rows.Next() {
			var original, key string
			if err := rows.Scan(&original, &key); err != nil {
				t.Fatal(err)
			}
			if want := NormalizeEmail(original); key != want {
				t.Fatalf("%s normalization for %q = %q, want %q", input, original, key, want)
			}
			n++
		}
		if err := rows.Err(); err != nil {
			t.Fatal(err)
		}
		rows.Close()
		if n != len(emails) {
			t.Fatalf("read %d keys, expected %d", n, len(emails))
		}
	}
}
