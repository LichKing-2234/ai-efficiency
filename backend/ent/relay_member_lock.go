package ent

import (
	"context"

	entsql "entgo.io/ent/dialect/sql"
	"github.com/lib/pq"
)

// LockRelayMembers serializes planning admissions on the existing AE user
// primary keys. Call on the client of an open transaction.
func (c *Client) LockRelayMembers(ctx context.Context, ids ...int) error {
	return c.lockRelayRows(ctx, "SELECT id FROM users WHERE id = ANY($1) ORDER BY id FOR UPDATE", ids)
}

// LockRelayMappings protects reviewed versions through ownership admission.
func (c *Client) LockRelayMappings(ctx context.Context, ids ...int) error {
	return c.lockRelayRows(ctx, "SELECT id FROM relay_group_mappings WHERE id = ANY($1) ORDER BY id FOR UPDATE", ids)
}

func (c *Client) LockRelayProviderVersion(ctx context.Context, id int) error {
	return c.lockRelayRows(ctx, "SELECT id FROM relay_providers WHERE id = ANY($1) FOR SHARE", []int{id})
}

// LockRelayMembershipFacts protects the published Directory view and the
// uniqueness of the local identity through the short first-join transaction.
// NOWAIT avoids deadlock with Directory apply and account writers, which may
// already hold a fact-table lock while updating a user later in their transaction.
func (c *Client) LockRelayMembershipFacts(ctx context.Context) error {
	return c.driver.Exec(ctx, "LOCK TABLE directory_sources, directory_sync_runs, directory_departments, directory_members, directory_member_departments, users IN SHARE MODE NOWAIT", []any{}, nil)
}

func (c *Client) lockRelayRows(ctx context.Context, query string, ids []int) error {
	var rows entsql.Rows
	if err := c.driver.Query(ctx, query, []any{pq.Array(ids)}, &rows); err != nil {
		return err
	}
	defer rows.Close()
	for rows.Next() {
	}
	return rows.Err()
}
