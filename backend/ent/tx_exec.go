package ent

import (
	"context"
	"database/sql"
)

// ExecContext executes a parameterized statement on this transaction's
// connection. Use it for database operations with no Ent builder, such as
// taking a transaction-scoped PostgreSQL lock.
func (tx *Tx) ExecContext(ctx context.Context, query string, args ...any) (sql.Result, error) {
	var result sql.Result
	err := tx.config.driver.Exec(ctx, query, args, &result)
	return result, err
}
