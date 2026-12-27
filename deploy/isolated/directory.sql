-- Included between the empty-database guard and the statement audit trigger.
INSERT INTO directory_sources (name, dsl, enabled, schedule_enabled, created_at, updated_at)
VALUES ('Primary __KEY__', '{}', false, false, now(), now()),
       ('Secondary __KEY__', '{}', false, false, now(), now());
INSERT INTO directory_sync_runs
    (source_id, mode, status, phase, completed_at, department_count, member_count, created_at, updated_at)
SELECT id, 'apply', 'completed', 'completed',
       now() - CASE WHEN name='Primary __KEY__' THEN interval '2 seconds' ELSE interval '3 seconds' END,
       CASE WHEN name='Primary __KEY__' THEN 1000 ELSE 2 END,
       CASE WHEN name='Primary __KEY__' THEN 4 ELSE 1 END, now(), now()
FROM directory_sources;
UPDATE directory_sources s SET last_successful_run_id = r.id, last_run_id = r.id
FROM directory_sync_runs r WHERE r.source_id = s.id;

WITH ranked AS (
    SELECT n, lpad(n::text,4,'0') AS code,
           CASE WHEN n>2 THEN 'dept-__KEY__' || (CASE WHEN n%2=1 THEN '0001' ELSE '0002' END) END AS parent,
           CASE WHEN n IN (3,101,999) THEN 'a' WHEN n=4 THEN 'b' WHEN n=5 THEN 'missing' END AS rep
    FROM generate_series(1,1000) n
)
INSERT INTO directory_departments (source_id,external_id,name,parent_external_id,
    effective_parent_external_id,path,metadata,last_seen_run_id,created_at,updated_at)
SELECT s.id,'dept-__KEY__'||code,'Department __KEY__'||(CASE WHEN n=4 THEN '0003' ELSE code END),
       parent,parent,'raw-__KEY__'||code,
       CASE WHEN rep IS NOT NULL THEN jsonb_build_object('representative_external_ids',
             jsonb_build_array('member-__KEY__'||rep)) END, s.last_successful_run_id,now(),now()
FROM directory_sources s CROSS JOIN ranked WHERE s.name='Primary __KEY__' ORDER BY n DESC;

INSERT INTO directory_departments (source_id,external_id,name,parent_external_id,
    effective_parent_external_id,path,metadata,last_seen_run_id,created_at,updated_at)
SELECT s.id,'dept-__KEY__'||code,'Alternate __KEY__'||code,parent,parent,'raw-__KEY__'||code,
       CASE WHEN parent IS NOT NULL THEN '{"representative_external_ids":["member-__KEY__other"]}'::jsonb END,
       s.last_successful_run_id,now(),now()
FROM directory_sources s CROSS JOIN (VALUES ('0001',NULL), ('0999','dept-__KEY__0001')) d(code,parent)
WHERE s.name='Secondary __KEY__' ORDER BY code;

INSERT INTO users (username,email,auth_source,role,created_at,updated_at)
SELECT 'user-__KEY__'||tag, 'user-__KEY__'||tag||'@example.com','relay_sso','user',now(),now()
FROM (VALUES ('a'),('b'),('peer'),('other')) u(tag) ORDER BY tag;
INSERT INTO directory_members (source_id,external_id,email_normalized,display_name,department_external_id,
                                matched_user_id,last_seen_run_id,created_at,updated_at)
SELECT s.id,'member-__KEY__'||tag,'user-__KEY__'||tag||'@example.com','Person __KEY__'||tag,
       'dept-__KEY__'||code,u.id,s.last_successful_run_id,now(),now()
FROM (VALUES ('a','0003'),('peer','0003'),('b','0004'),('missing','0005'),('other','0999')) m(tag,code)
JOIN directory_sources s ON s.name=CASE WHEN tag='other' THEN 'Secondary __KEY__' ELSE 'Primary __KEY__' END
LEFT JOIN users u ON u.username='user-__KEY__'||tag;
INSERT INTO directory_member_departments (source_id,directory_member_id,member_external_id,
        member_email_normalized,department_external_id,last_seen_run_id,created_at,updated_at)
SELECT m.source_id,m.id,m.external_id,m.email_normalized,d.external_id,m.last_seen_run_id,now(),now()
FROM directory_members m JOIN directory_departments d ON m.source_id=d.source_id AND
    (m.department_external_id=d.external_id OR
     (m.external_id='member-__KEY__a' AND d.external_id IN ('dept-__KEY__0101','dept-__KEY__0999')));
INSERT INTO quota_reset_approver_configs (directory_source_id,department_external_id,department_display_path,
                                         approver_user_id,enabled,created_at,updated_at)
SELECT d.source_id,d.external_id,p.name||' / '||d.name,m.matched_user_id,m.external_id<>'member-__KEY__b',now(),now()
FROM directory_members m JOIN directory_departments d
  ON d.source_id=m.source_id AND m.department_external_id=d.external_id
JOIN directory_departments p ON p.source_id=d.source_id AND p.external_id=d.parent_external_id
WHERE m.external_id IN ('member-__KEY__a','member-__KEY__b','member-__KEY__other')
ORDER BY d.external_id;

-- Raw stamps and source times stay in the evidence. Only deterministic material is shared across new databases.
CREATE VIEW ae_directory_read AS
WITH runs AS (
    SELECT s.id,s.name,r.completed_at,s.name='Secondary __KEY__' AS secondary
    FROM directory_sources s JOIN directory_sync_runs r ON s.last_successful_run_id=r.id AND r.source_id=s.id
    WHERE NOT s.deleted AND s.scope='full_company' AND r.mode='apply' AND r.status='completed'
), current_run AS (SELECT id FROM runs ORDER BY completed_at DESC LIMIT 1),
members AS (
    SELECT m.source_id,m.external_id,t.department_external_id,m.matched_user_id,m.email_normalized
    FROM directory_members m JOIN runs s ON s.id=m.source_id
    JOIN directory_member_departments t ON t.directory_member_id=m.id AND t.source_id=s.id
      AND m.external_id=t.member_external_id AND m.email_normalized=t.member_email_normalized
    LEFT JOIN users u ON u.id=m.matched_user_id
    WHERE m.status='active' AND (m.matched_user_id IS NULL OR u.email=m.email_normalized)
), settings AS (
    SELECT id, directory_source_id AS src, department_external_id AS dept, department_display_path AS path,
           approver_user_id AS person, enabled, xmin::text AS revision
    FROM quota_reset_approver_configs
)
SELECT json_build_object(
    'clock', (SELECT json_agg((extract(epoch FROM completed_at)*1000000)::bigint ORDER BY secondary) FROM runs),
    'stamp', (SELECT json_build_array(count(*),md5(string_agg(id::text||'/'||revision,',' ORDER BY id))) FROM settings),
    'sources', (SELECT json_agg(id ORDER BY secondary) FROM runs),
    'source', (SELECT id FROM current_run),
    'people', (SELECT json_agg(u.id ORDER BY i) FROM
        (VALUES ('user-__KEY__a',1,'user'), ('user-__KEY__peer',2,'user'), ('user-__KEY__b',3,'user'),
                ('user-__KEY__other',4,'user'), ('admin-__KEY__owner',5,'admin')) v(login,i,role_name)
        JOIN users u ON u.username=login AND u.email=login||'@example.com' AND u.role=role_name),
    'rows', (SELECT json_agg(json_build_array(dept,path,person,enabled) ORDER BY dept,person)
             FROM settings WHERE src=(SELECT id FROM current_run)),
    'all', (SELECT json_agg(json_build_array(src,dept,path,person,enabled) ORDER BY s.secondary,dept,person)
            FROM settings JOIN runs s ON s.id=src),
    'members', (SELECT json_agg(json_build_array(source_id,external_id,department_external_id,
                    matched_user_id,email_normalized) ORDER BY s.secondary,external_id,department_external_id)
                FROM members JOIN runs s ON s.id=source_id),
    'inventory', (SELECT 'sha256:'||encode(sha256(convert_to(string_agg(
          d.external_id ||'|'|| d.name ||'|'|| coalesce(d.parent_external_id,'') ||'|'|| d.path ||'|'||
          coalesce(d.metadata->'representative_external_ids'->>0,''), E'\n' ORDER BY s.secondary,d.id),'UTF8')),'hex')
          FROM directory_departments d JOIN runs s ON s.id=d.source_id
          WHERE d.parent_external_id IS NOT DISTINCT FROM d.effective_parent_external_id
            AND coalesce(jsonb_array_length(d.metadata->'representative_external_ids'),0)<=1),
    'disabled', (NOT EXISTS (SELECT FROM quota_reset_notification_settings WHERE enabled)
                 AND NOT EXISTS (SELECT FROM directory_sources WHERE enabled OR schedule_enabled))
) AS sample;
