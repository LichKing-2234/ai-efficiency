package directoryfacts

import (
	"fmt"
	"strings"
	"sync"
	"unicode"
)

// Generate the mapping from the same Go Unicode tables as NormalizeEmail.
// PostgreSQL LOWER and its default trim depend on a narrower character policy.
var tiboEmailExpression = sync.OnceValue(func() string {
	var asciiSpace, space, from, to []rune
	for r := rune(1); r <= unicode.MaxRune; r++ {
		if unicode.IsSpace(r) {
			space = append(space, r)
			if r < 128 {
				asciiSpace = append(asciiSpace, r)
			}
		}
		if lower := unicode.ToLower(r); lower != r {
			from = append(from, r)
			to = append(to, lower)
		}
	}
	return "(CASE WHEN pg_catalog.octet_length(%s) = pg_catalog.char_length(%s)" +
		" THEN pg_catalog.lower(pg_catalog.btrim(%s, " + unicodeSQLLiteral(asciiSpace) + ") COLLATE \"C\")" +
		" ELSE pg_catalog.translate(pg_catalog.btrim(%s, " + unicodeSQLLiteral(space) + "), " +
		unicodeSQLLiteral(from) + ", " + unicodeSQLLiteral(to) + ") END) COLLATE \"C\""
})

func tiboEmailKeySQL(emailColumn string) string {
	column := "(" + emailColumn + ") COLLATE \"C\""
	return fmt.Sprintf(tiboEmailExpression(), column, column, column, column)
}

func unicodeSQLLiteral(chars []rune) string {
	const chunk = 12
	blocks := make([]string, 0, (len(chars)+chunk-1)/chunk)
	for start := 0; start < len(chars); start += chunk {
		var b strings.Builder
		b.WriteString("U&'")
		for _, r := range chars[start:min(start+chunk, len(chars))] {
			if r <= 0xffff {
				fmt.Fprintf(&b, "\\%04X", r)
			} else {
				fmt.Fprintf(&b, "\\+%06X", r)
			}
		}
		b.WriteByte('\'')
		blocks = append(blocks, b.String())
	}
	return strings.Join(blocks, " ||\n       ")
}
