package ent

import (
	"context"

	entsql "entgo.io/ent/dialect/sql"
	"github.com/lib/pq"
)

// LockRelayMembers serializes planning admissions on the existing AE user
// primary keys. Call on the client of an open transaction.
func (c *Client) LockRelayMembers(ctx context.Context, ids ...int) error {
	var rows entsql.Rows
	if err := c.driver.Query(ctx, "SELECT id FROM users WHERE id = ANY($1) ORDER BY id FOR UPDATE", []any{pq.Array(ids)}, &rows); err != nil {
		return err
	}
	defer rows.Close()
	for rows.Next() {
	}
	return rows.Err()
}
