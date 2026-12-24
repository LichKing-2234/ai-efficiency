-- Only via the newly created, ownership-checked PostgreSQL container. No reset or upsert.
BEGIN;
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM directory_sources) OR EXISTS (SELECT 1 FROM users)
       OR EXISTS (SELECT 1 FROM quota_reset_approver_configs)
       OR EXISTS (SELECT 1 FROM directory_departments)
       OR EXISTS (SELECT 1 FROM directory_members)
       OR EXISTS (SELECT 1 FROM directory_member_departments)
       OR EXISTS (SELECT 1 FROM directory_sync_runs) THEN
        RAISE EXCEPTION 'fixture requires empty application data';
    END IF;
END $$;

INSERT INTO directory_sources (name, dsl, enabled, created_at, updated_at)
VALUES ('Synthetic Directory', '{}', true, now(), now());
INSERT INTO directory_sync_runs
    (source_id, mode, status, phase, completed_at, department_count, member_count, created_at, updated_at)
SELECT id, 'apply', 'completed', 'completed', now(), 1000, 1, now(), now() FROM directory_sources;
UPDATE directory_sources SET last_successful_run_id = r.id, last_run_id = r.id
FROM directory_sync_runs r WHERE r.source_id = directory_sources.id;

INSERT INTO directory_departments (source_id, external_id, name, path, last_seen_run_id, created_at, updated_at)
SELECT source_id, 'root-__KEY__' || n, 'Area __KEY__' || n, 'Area __KEY__' || n, id, now(), now()
FROM directory_sync_runs CROSS JOIN generate_series(1, 2) n;
WITH leaves AS (
    SELECT 'dept-__KEY__' || lpad(n::text, 4, '0') AS external_id,
           'Department __KEY__' || lpad((CASE WHEN n = 102 THEN 101 ELSE n END)::text, 4, '0') AS name,
           CASE WHEN n = 102 THEN '2' ELSE '1' END AS parent,
           CASE WHEN n = 102 THEN '{"representative_external_ids":["unmatched-__KEY__b"]}'::jsonb
                WHEN n = 101 THEN '{"representative_external_ids":["member-__KEY__a"]}'::jsonb
           END AS metadata
    FROM generate_series(1, 998) n
)
INSERT INTO directory_departments (source_id, external_id, name, parent_external_id,
    effective_parent_external_id, path, metadata, last_seen_run_id, created_at, updated_at)
SELECT r.source_id, l.external_id, l.name, 'root-__KEY__' || parent, 'root-__KEY__' || parent,
       'Area __KEY__' || parent || ' / ' || l.name, l.metadata, r.id, now(), now()
FROM leaves l CROSS JOIN directory_sync_runs r;

INSERT INTO users (username, email, auth_source, created_at, updated_at)
VALUES ('person-__KEY__a', 'person-__KEY__a@example.org', 'relay_sso', now(), now());
INSERT INTO directory_members (source_id, external_id, email_normalized, display_name,
    department_external_id, matched_user_id, last_seen_run_id, created_at, updated_at)
SELECT r.source_id, 'member-__KEY__a', u.email, 'Synthetic __KEY__A', 'dept-__KEY__0101', u.id, r.id, now(), now()
FROM users u CROSS JOIN directory_sync_runs r;
INSERT INTO directory_member_departments (source_id, directory_member_id, member_external_id,
    member_email_normalized, department_external_id, last_seen_run_id, created_at, updated_at)
SELECT source_id, id, external_id, email_normalized, dept, last_seen_run_id, now(), now()
FROM directory_members CROSS JOIN (VALUES ('dept-__KEY__0001'), ('dept-__KEY__0101')) d(dept);
INSERT INTO quota_reset_approver_configs (directory_source_id, department_external_id,
    department_display_path, approver_user_id, created_at, updated_at)
SELECT source_id, 'dept-__KEY__0001', 'Area __KEY__1 / Department __KEY__0001', matched_user_id, now(), now()
FROM directory_members;
-- A second, inactive synthetic snapshot. Only the dedicated source probe selects it.
INSERT INTO directory_sources (name, dsl, created_at, updated_at)
VALUES ('Synthetic Alternate', '{}', now(), now());
INSERT INTO directory_sync_runs
    (source_id, mode, status, phase, completed_at, department_count, created_at, updated_at)
SELECT id, 'apply', 'completed', 'completed', now(), 1, now(), now()
FROM directory_sources WHERE name = 'Synthetic Alternate';
INSERT INTO directory_departments (source_id, external_id, name, path, last_seen_run_id, created_at, updated_at)
SELECT r.source_id, 'dept-__KEY__0101', 'Alternate __KEY__Unit', 'Alternate __KEY__Unit', r.id, now(), now()
FROM directory_sync_runs r JOIN directory_sources s ON s.id = r.source_id
WHERE s.name = 'Synthetic Alternate';

-- Synthetic database only. A committed write followed by an undo must remain visible.
CREATE TABLE ae_isolated_writes (
    id bigserial PRIMARY KEY, xid bigint NOT NULL, operation text NOT NULL
);
CREATE FUNCTION ae_isolated_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO ae_isolated_writes (xid, operation) VALUES (txid_current(), TG_OP);
    RETURN NULL;
END $$;
CREATE TRIGGER ae_isolated_record AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE
ON quota_reset_approver_configs FOR EACH STATEMENT EXECUTE FUNCTION ae_isolated_record();
COMMIT;
SELECT count(*) FROM directory_departments d JOIN directory_sources s ON d.source_id = s.id
WHERE s.last_successful_run_id = d.last_seen_run_id;
