# Owner Account Console

The Owner Account Console is the user-facing 「我的账号」 surface at
`/usage/accounts`. It lets an **Account Custodian** read the facts of the OpenAI
OAuth accounts they own and use two account-scoped upstream mutations that
would otherwise require Sub2API admin access.

Read this contract before changing owner-account ownership matching, the
owner-account service, the operation worker, the `/user/owner-accounts` or
`/admin/owner-operations` routes, or the console view.

## Ownership

Ownership is **derived on every request; it is never stored**:

- Normalize with trim and lower-case.
- The caller's `users.email` must equal the account's `credentials.email`
  **or** the account's `name` when the name is email-shaped (exactly one `@`
  with non-empty local and domain parts). Either field matching is sufficient;
  there is no precedence between the fields.
- Exclude accounts that are not `platform=openai`, not `type=oauth`, are shadow
  accounts (they carry a parent-account relation), or belong to a non-primary
  Relay provider.
- A non-matching account returns `404 account-not-found`; a locally disabled or
  offboarded user returns `403 owner-inactive` and sees no accounts. The
  canonical disabled predicate covers local Relay disablement and a succeeded
  offboarding action. `users.token_valid_after` is a token freshness floor, not
  a disable marker: OIDC back-channel logout advances it on ordinary logout, so
  it must never hide the console.
- Because the account name is admin-editable, renaming an account to another
  person's email grants that person access. Operators keep account names equal
  to the owner's email. If the two fields match different local users, both
  users see the account.

There is no alias table, no plus-address normalization, no co-custody, and no
self-service claim.

## Reset guidance for group subscribers

The [reset options](./quota-reset.md#request-creation) read supplies the
requester's unlimited OpenAI group IDs to the owner service in one batch.
The service matches active, non-shadow OpenAI OAuth accounts by group ID.
It uses explicit account-group relations first, then flat group IDs, then
embedded groups. A missing group name does not remove the relationship.
The console still omits unnamed group labels. Both owner email sources are
matched against enabled local users after trimming whitespace and folding case.
The response contains
one entry per matched owner in each group, with the local username (local
part only for email-shaped usernames), `self` and `credits`. It never publishes
account identifiers, email addresses, balances or expiry details to subscribers.

A positive reset-credit count and an unexpired credit on any matching
account yield `available`. An explicit zero takes precedence over leftover
expiry details. Without a verified live credit, a missing snapshot, missing
or negative count, or incomplete or invalid expiry details for a positive
count yield `unknown`. The owner can check the account in that case.
Known empty or fully expired snapshots yield `none`. Unverified credits
cannot be spent. Codex credit balances play no part in that check.
The guide also reports whether mutations are enabled. An empty owner list
means no eligible local owner matched. A directory or lookup error yields
`unavailable` with no owners. These display facts grant no owner permissions
and cannot satisfy the mutation gates below.

## Routes

The optional private Tibo integration derives the same owner account IDs after
verifying the active AE user and directory email. It reads the current primary
provider directory and does not use the console listing or its operation sweep.
Only those owner IDs are used to read stored Probe history.

All routes use the standard `/api/v1` envelope and session auth.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/user/owner-accounts/scope` | `{account_count, mutations_enabled, impersonation_enabled}` for tab visibility |
| GET | `/user/owner-accounts?page&page_size` | Paginated list, exact total, `mutations_enabled`, `impersonation_enabled` |
| POST | `/user/owner-accounts/usage` | Batch usage for up to 100 account ids (chunks upstream at 20) |
| POST | `/user/owner-accounts/health` | Batch current upstream error rate and health for up to 100 account ids |
| POST | `/user/owner-accounts/:id/usage/refresh` | Operator-triggered usage refresh |
| POST | `/user/owner-accounts/:id/quota/refresh` | Fresh quota observation |
| POST | `/user/owner-accounts/:id/referral/refresh` | Fresh referral observation |
| POST | `/user/owner-accounts/:id/reset-credit` | `202` async reset-credit operation |
| POST | `/user/owner-accounts/:id/invitations` | `202` async invitation operation |
| GET | `/user/owner-accounts/operations/:operation_id` | Poll one operation |
| GET | `/user/owner-accounts/:id/operations` | Paginated operation history |
| GET | `/admin/owner-operations` | Read-only admin operation list (status/action/account filters) |
| POST | `/admin/owner-operations/impersonate` | Staging-only admin sign-in-as-owner session; disabled unless the deployment flag is on |

Page size is 20, 50, or 100. Account rows expose identity, group names,
expiry-clamped reset credits, Codex credits, referral eligibility, scheduler and
rate-limit health, `blocked_actions`, and `refresh_cooldown_until`. The list and
scope responses also report `impersonation_enabled`, which is true only when
`relay.owner_account_impersonation_enabled` is on.

## Page actions and observations

The console distinguishes a list reload from explicitly querying upstream
observations. Its review and update filters operate on the current page.
Accounts with known unresolved outcomes take priority in the review filter.
Other rows need an update when observations are missing, a read failed,
the credit count is unknown, or the quota or referral observation is older
than the applicable 15- or 10-minute gate.

An update captures the filtered page at the time of the click. It processes
one account at a time using the existing usage, quota and referral reads,
skips cooling or busy accounts, and keeps section failures visible. Stop lets
the current reads finish. A page change or unmount cancels remaining work and
invalidates late responses. After any queries, the console reloads the list
once, reconciles newer observations, fetches usage for new rows and refreshes
health. Neither an individual query nor a page update submits a reset or
invitation. The operation history stays available while querying.
When owner mutations are disabled, updates and history remain available.
The action panel shows observation times. A missing usage snapshot timestamp
is an unknown observation time even when the upstream usage read supplied
five-hour and seven-day percentages.
Cards and table rows name the sections whose reads failed, independently of
any previously reported times. During cooldown the row shows the remaining
wait and suppresses instructions to update immediately.

A server-reported `unknown` result blocks that action until the server lifts
the block. The open page continues to flag the prior outcome for review even
after a new observation. The action dialog reminds the owner to check history.
A successful read cannot establish the outcome of the earlier operation.

## Current account health

Health is **group-scoped in Sub2API**: the only upstream health score is the
composite group score the admin Ops Monitoring surface shows. The owner surface
therefore displays that same number instead of deriving a second, per-account
score. Two accounts in one group legitimately show the same score.

`POST /user/owner-accounts/health` accepts `{account_ids: []}` for at most 100
ids. It resolves the same email-derived ownership as the usage batch: an id that
is not one of the caller's accounts returns `account-not-found` in `errors` and
is never distinguished from a missing account. For each owned account it takes
the account's **primary group** (the first group in upstream priority order) and
reads that group's overview over the **last hour**:

- `/admin/ops/dashboard/overview?group_id=...` — the same call Ops Monitoring
  makes, so the two surfaces cannot disagree.

Each item is `{account_id, group_id, group_ops}` where `group_ops` carries the
display subset copied verbatim from the upstream payload: `health_score`,
`upstream_error_rate`, `error_rate`, `sla`, `request_count_sla`, and `ttft_p99_ms`.
A field the upstream omitted stays absent rather than becoming a zero.
`group_ops` is omitted when the group read failed or timed out; the page then
renders an unavailable state rather than a fabricated score.

The read is best-effort and bounded to a 5-second budget, 2 seconds per group,
and four concurrent groups; one group's failure does not fail the batch. Because
the score is group-scoped, the page labels it as the group health score and says
it includes the whole group's TTFT and infrastructure.

The same subset is attached to each managed pool row in
`/user/usage/group-pool-usage` as `group_ops`. The OAuth pool tooltip displays
the group's upstream error rate and TTFT p99 and omits the health score.

## Staging owner impersonation

`POST /admin/owner-operations/impersonate` is an administrator-only, staging-only
capability that mints a normal local session for another user's email so the
owner page can be exercised. It is disabled by default and requires both
`relay.owner_account_impersonation_enabled`
(`AE_RELAY_OWNER_ACCOUNT_IMPERSONATION_ENABLED`) and the admin route gate.

The target must be an existing local user with a non-admin role and no
`relay_disabled_at`; an unknown email returns `owner-not-found`, an admin target
returns `owner-impersonation-admin-forbidden`, and a disabled target returns
`owner-inactive`. The endpoint logs the operator and target user ids, never
their tokens. The browser stores the operator's access/refresh token in the
existing impersonation side slot before replacing the session; the shared banner
restores it. This is a testing session, not a preview mode: the impersonated
session has the target user's ordinary permissions. Do not enable the flag in
production.

The quota display includes `reset_credits_unknown` for missing or
incomplete expiry details. The console counts proven live expiries, displays
an unknown value when none can be verified from incomplete facts, and retires
expired entries while the page stays open. This flag carries no authorization
and does not enter the stored mutation evidence.

## Mutation gates

Both mutations are disabled by default by
`relay.owner_account_mutations_enabled` (`AE_RELAY_OWNER_ACCOUNT_MUTATIONS_ENABLED`).
The switch is read when the backend process starts; changing it requires a
restart. When enabled, the following are enforced server-side, in this order:

1. Actor is the matched owner and the confirm/consent acknowledgement is present.
2. Reset requires a **persisted successful quota observation** newer than the
   last non-rejected reset attempt, no older than 15 minutes, reporting at least
   one unexpired reset credit. Invitation requires the analogous referral
   observation, no older than 10 minutes, with remaining send capacity and the
   `program_id` taken from that observation.
3. Rolling 24-hour per-account caps: five reset attempts and ten invitation
   attempts. Rejections before an attempt do not count; attempts that reached
   the upstream (including failures and unknown outcomes) do.
4. At most one running mutation per account across both actions; a conflict
   returns `409 mutation-in-flight` with the existing operation id.
5. Gates read only persisted observation rows and operation rows. They never
   read the Relay directory cache or Redis, so a stale cache cannot admit or
   reject a spend.

The request inserts a `running` row and returns `202` with an operation id. A
detached worker (65-second bound, database-time heartbeat every 5 seconds, one
upstream call, no retry) writes the terminal state. A panic, an ambiguous
invite response, a timeout, or a heartbeat older than 30 seconds becomes
`unknown`. `unknown` blocks the same action until an observation newer than that
operation exists; there is no administrator override. Startup and the next
mutation for the account also sweep stale `running` rows to `unknown`.

`usage refresh` does not start the 30-second refresh cooldown; quota and
referral refresh rows do.

## Reset dialog observation refresh

Opening the reset dialog on an observation that is missing or older than the
15-minute gate issues one `POST /user/owner-accounts/:id/quota/refresh` in the
background. The dialog still opens immediately on the existing observation, the
confirm action stays disabled while the query runs, and a success replaces the
observation in place. The query is subject to the same 30-second cooldown as the
row-level query: opening during a cooldown skips the automatic query and shows
the remaining seconds instead.

The dialog re-evaluates its deadline on a one-second tick, so an observation
that ages out while the dialog stays open disables the confirm action within a
second. Aging out never starts another automatic query; the banner offers an
explicit 「query again」 action instead. A failed refresh falls back to the
existing observation and keeps the stale banner — a failure must never present
as a fresh observation.

## Failure identifiers

Errors put a stable identifier in top-level `details.error_code` (kebab-case)
and never forward upstream error text:

`account-not-found`, `operation-not-found`, `owner-inactive`,
`actions-disabled`, `consent-required`, `invalid-email`,
`reset-freshness-required`, `invite-freshness-required`, `credits-expired`,
`mutation-in-flight`, `busy`, `program-changed`, `referral-unavailable`,
`refresh-cooldown`, `mutation-rate-limited`, `upstream-unavailable`,
`capability-unsupported`, `compliance-ack-required`, `usage-unavailable`,
`usage-batch-too-large`, `invalid-pagination`, `invalid-filter`,
`invalid-request`, `internal-error`.

`429 mutation-rate-limited` is used only for daily caps; refresh cooldown uses
`refresh-cooldown` plus `retry_after_seconds` / `cooldown_until`.

## Privacy and observability

The console may disclose a custodian's own account identity, account-level cost
figures (A $ = upstream `cost`, U $ = `user_cost`, `standard_cost` in a tooltip
only), and group names. It never discloses parent-account identity, notes,
proxies, credentials other than the matching email, fingerprint seed material,
or arbitrary `extra` keys; only five allow-listed `extra` snapshots are read.
Invite email is stored on the operation row for accountability and is never
logged.

Telemetry emits `ai_efficiency_owner_account_operations_total{action,outcome,release}`
and a duration histogram without per-user labels; `unknown` is a first-class
outcome and is alertable.

## Known v1 limits

- `program_name` is always null; the owner-safe directory projection has no
  program name.
- `health.reauth_required`, `banned`, and `forbidden` are not available from the
  directory projection; usage-derived health facts appear only on the usage
  surface.
- Client-side freshness checks, including the reset dialog's automatic
  observation refresh, are UX defense only; server gates are authoritative.
- A poll timeout or transport error is shown as "poll interrupted / still
  running"; only a server `unknown` state blocks the action.
