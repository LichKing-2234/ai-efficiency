package ent

import (
	"context"

	entsql "entgo.io/ent/dialect/sql"
)

// LockRelayMember serializes planning admissions on the existing AE user
// primary key. Call on the client of an open transaction.
func (c *Client) LockRelayMember(ctx context.Context, id int) error {
	var rows entsql.Rows
	if err := c.driver.Query(ctx, "SELECT id FROM users WHERE id = $1 FOR UPDATE", []any{id}, &rows); err != nil {
		return err
	}
	defer rows.Close()
	for rows.Next() {
	}
	return rows.Err()
}
