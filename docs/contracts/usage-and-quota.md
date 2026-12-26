# Usage and Quota Contract

This contract describes personal AI Usage, the shared usage-window preference,
representative scope, Team Usage/member views, quota presentation, OAuth pool
projection, and delegated rate-multiplier control. Read it before changing
usage range semantics, representative authorization, quota display, or member
multiplier writes.

Performance caches and prewarm generation are separate contracts. They may
accelerate these responses but cannot change authorization or business
semantics.

Sub2API's admin usage lookup for a specific API key maps both `total_cost`
and `actual_cost` into the relay usage row. Values come from their respective
upstream fields. A missing or `null` `actual_cost` retains the numeric zero
used by the existing usage row contract.

## Shared AI Usage Window

Personal, Team, and selected-member AI Usage share one browser-profile
preference with exactly three values: `today`, `7d`, and `30d`. Missing,
invalid, or unreadable storage falls back to `30d`.

The preference is restored synchronously before the first request is built.
Initialization and fallback do not write storage; only an explicit user
selection writes. A storage write failure does not block the visible selection
or request, and a request failure does not roll back expressed preference.

The preference belongs to browser origin/profile, not an authenticated user. It
survives logout, does not synchronize across tabs/devices, and contains no
identity or usage data.

Personal AI Usage adds one personal-only selection that is never persisted: a
custom `start_date`/`end_date` pair picked from the date range control on the
dashboard toolbar. It is not a preference value, so restoring a browser profile
always yields one of the three stored windows, Team Usage never sees it, and an
explicit custom selection never rewrites the stored preference. Both endpoints
are inclusive dates; a single-day pick uses hourly granularity and any longer
pick uses daily granularity. Future dates are not selectable. The two date
controls always mirror the effective range, so selecting 今天/7 天/30 天 fills
them with the corresponding start and end dates, and editing either date moves
the selection to the custom range. Both AI Usage and Team Overview share one
range control component. The quota card's subscription-window line follows the
same span rule as the backend, so a one-day pick shows the daily quota, up to
seven days shows the weekly quota, and longer picks show the monthly quota.

## Personal Usage

Personal AI Usage resolves the current local user and enabled primary Relay
provider. A missing encrypted Relay credential produces an unconfigured view;
a valid binding/credential reads the current user's usage through the Relay
user-origin capability.

Usage, group quota, and OAuth pool are independent sections:

- Usage returns range stats, trend, models, and explicit freshness.
- Group quota is a fresh request branch with `ok`, `empty`, or `unavailable`
  state. Quota failure does not erase usage.
- OAuth pool usage is optional and privacy-safe. Failure or missing snapshots
  hides/degrades only that pool section.

The combined dashboard remains a compatibility response; dedicated quota and
pool endpoints own those sections for independent browser loading.

Usage uses a two-window read model: a fresh window of 24-27 seconds and a hard
stale deadline of 96-108 seconds, both with 10-20 percent jitter. After the
fresh window the cache performs one collapsed authoritative refresh. A previous
generation is returned as stale only while the request is still before that
generation's hard stale deadline.

Stale-if-error applies to usage only: it covers transient Relay failures —
including Relay login/usage-origin deadline and transport failures — and the
bounded internal refresh-flight deadline. It never covers caller cancellation,
invalid Relay credentials, Relay identity-mismatch or binding-integrity
failures, configuration failures raised before the cache, a cold miss, or a
generation whose hard stale deadline has passed. A stale response remains a
successful HTTP response with `usage_freshness.cache_status=stale` and
`usage_freshness.source_status=error`; it never claims the generation is fresh.
The refresh-flight deadline stays strictly longer than the bounded Relay
user-origin deadline, so the flight timer cannot preempt the origin failure that
stale-if-error classifies. Quota and subscription facts are never copied from a
stale usage generation.

## Personal Quota Presentation

Each visible quota row is based on an active personal key and its Access Group.
An explicit API-key quota wins. Otherwise a subscription group uses the
selected subscription window; a non-subscription group may expose its group
limit without inventing used values.

When merging a subscription with its progress response, an omitted or null
usage field leaves the corresponding base window unchanged. An explicit zero
replaces the prior amount. The [reset picker](./quota-reset.md#request-creation)
also preserves unknown usage when no amount was reported.

The dashboard range maps to subscription enforcement windows:

| AI Usage selection | Subscription window |
| --- | --- |
| `today` or hourly range | Daily |
| `7d` | Weekly |
| `30d` | Monthly |
| custom range of one day | Daily |
| custom range of up to seven days | Weekly |
| custom range longer than seven days | Monthly |

Custom ranges are the only selections whose enforcement window is not fixed by
a preset; the span rule above keeps the quota card consistent with the backend
derivation instead of relying on a pin parameter.

The quota card separates two facts rather than conflating them:

- **Selected range usage** is the group-filtered actual cost for the selected
  start/end dates. One `/api/v1/admin/dashboard/groups` read uses the current
  Relay user ID, inclusive dates and timezone of the usage trend. The adapter
  keeps only active key groups and reads `actual_cost`. A complete array omits
  groups with no traffic, so those groups have zero usage. A row missing its
  actual cost stays unknown. If the array is absent, ambiguous or unavailable,
  the card marks range usage unavailable and still shows quota window facts.
  This read shares the origin deadline.
- **Quota window used** is the subscription's current daily/weekly/monthly
  accumulation, together with the window start. The window start is always
  shown for subscription rows, including unlimited quotas, so the accumulation
  is not mistaken for the selected range's total. Weekly and monthly windows
  advance by whole periods from their persisted anchor; the daily window resets
  at the configured calendar-day start.

A subscription reset timestamp appears only when the matching window returns a
valid reset. API-key quota rows and subscriptions without that timestamp retain
their Used/Quota presentation but do not claim a reset.

Quota reset request eligibility is evaluated separately from the selected Usage
window: an active subscription group may request a reset when any one of its
daily, weekly, or monthly limits is positive. API-key limits and OAuth account
pool utilization never make a subscription group eligible for reset.
The [request dialog](./quota-reset.md#request-creation) on both personal usage
and Reset Requests reads its own current subscription facts for all three
windows. Groups without positive limits remain visible for owner guidance.

Quota and used values stay in Relay/subscription enforcement units. Missing
limits are shown as unlimited or unconfigured according to the source facts;
the frontend does not manufacture a limit.

## OAuth Account-Pool Projection

The pool endpoint uses only the current user's effective Access Groups and
active OAuth accounts, then selects valid seven-day snapshots. It returns an
average utilization, valid/active coverage, latest snapshot time, and nearest
future reset without exposing account identity or credentials.

Pool utilization is not the current user's Used/Quota and is not defined as
`sum(used) / sum(quota)`. Accounts without valid snapshots are omitted. Member
usage never calls this personal pool endpoint.

## OAuth Pool Detail

A Group the user can reach may be owned by a Relay Group Mapping. For those
managed pools only, the pool item also carries:

- `accounts[]` — the pool's OAuth accounts as `id`, `name`, and `plan_type`,
  listed by Account ID. Non-OAuth account types are excluded because the pool
  metric counts OAuth accounts only. No per-Account priority is reported: a
  managed Account relationship is reviewed and stored at priority 1, so a
  per-Account sequence would not describe a real preference.
- `members[]` — the emails the Relay reports as subscribed to that Group, sorted
  and de-duplicated. This is observed membership, so it includes a user the
  Mappings do not manage.

Every other Access Group — the platform Groups with no Mapping row — keeps both
arrays empty, so the personal page never lists a several-hundred-person platform
Group. The directory behind them is a provider-wide read, cached for five
minutes per Provider and Provider version; a user whose pools are all unmanaged
never triggers it. Enrichment is best effort, and a directory failure leaves the
pool metrics intact.

## Representative Scope

Representative authorization is derived from the current Directory facts
snapshot, not Relay group ownership and not administrator role.

The actor's representative roots are the union of department and member
representative metadata. Scope includes the largest represented roots, their
effective subtrees, current multi-department memberships, matched local users,
and directory-only members. Every authoritative scope is bound to actor ID and
role plus the current Directory source/run; a concurrent role or run change is
rechecked before scope is returned.

No current snapshot or no representative roots yields no delegated scope.
Redis or another optimization failure falls back to PostgreSQL; an
authoritative error fails closed.

Directory-only rows remain visible in Team Overview with stable directory
identity and `selectable=false`. They may resolve exact-email Relay usage for
read-only overview aggregation, but member detail and mutation require a
positive scoped local user and Relay binding.

## Team and Member Views

Personal `/usage` is current-user-only. Representatives use Team Overview for
their subtree and a dedicated selected-member route for one authorized local
member.

Team Overview:

- Uses the shared Today/7 Days/30 Days range for summary, ranking, trend,
  members, and organization branches.
- Ranks by selected-window tokens; billed usage is auxiliary and must not be
  labeled as direct financial cost.
- Includes the complete authorized Directory roster, including unmatched or
  no-usage members as non-selectable rows.
- Deduplicates canonical members for team/subtree totals while allowing one
  multi-membership member to appear in each direct department branch.
- Shows team/member/department usage and availability states, but never quota
  cards, subscription rows, or multiplier controls.

Selected-member detail revalidates the target against current scope and reads
usage through Relay admin aggregate capabilities rather than impersonating the
member. It exposes active subscription rows and delegated multiplier controls
only when the target is manageable.

Administrator role alone does not widen normal Team Usage routes. Admin-wide
audit remains a separate administrator surface.

The team usage refresh and the organization account list refresh are separate
controls. Team refresh keeps the current absolute dates and the current ranking
cursor. Summary, trend and members each show the server's own data time and can
be refreshed separately. A same-window transient failure leaves the last
successful section visible with a warning. Credits and organization failures
also have independent retries. The mobile shortcut returns to these statuses
or refreshes the same window. A scope denial still clears all team usage.

## Delegated Rate Multiplier

A user-specific group rate multiplier changes how quickly future requests
consume that member's existing subscription limits. It does not edit the group
limit, assign/remove a subscription, modify an API key, or reprice historical
used values.

Displayed daily/weekly/monthly Used/Quota remains the raw Relay enforcement
basis. The effective multiplier is selected in this order: user-specific,
group default, system default. Reset clears the user-specific value and returns
to inheritance; it does not write the inherited value explicitly.

A set value must be finite, positive, at most two decimal places, and no greater
than the server maximum (default `10`). Draft edits remain browser-only and do
not change Used/Quota or create an audit row before confirmation.

Authorization rules fail closed:

- Self edits are forbidden.
- The target must be a current scoped local member with Relay mapping and an
  active subscription for the selected group.
- A target who is also a representative is manageable only when every target
  representative root is a strict descendant of one actor root. Peers cannot
  manage each other.

Every attempted write creates local audit evidence. Inside a provider/group
lock, AI Efficiency rereads the subscription and complete group rate entries,
preserves every non-target rate/RPM value, applies only the target rate change,
replaces the full upstream list, and reads it back. A no-op writes no Relay
mutation and records `changed=false`. A mismatched readback is partial failure,
not success.

## Kiro Credits

Kiro CLI traffic does not pass through the Relay: the native gateway forwards it
to kiro2cc, which records credits per API key. A user's credits are read from the
enabled `kiro2cc` service entry and matched by the gateway-provisioned key name
`sub2api-<relay user id>-<identity>` (the legacy `sub2api-user-<id>` spelling is
accepted). Keys owned by other clients are never attributed.

- Credits are real Kiro upstream metering; kiro2cc tokens are cl100k estimates.
  Credits are a separate unit: never added to Relay token totals and never
  converted to USD.
- There is no dedicated credits page. Credits surface only as the pair format
  below and as the unit switch on the model panel and the team member table.
  Range totals come from kiro2cc: day-granularity reads in the CST dashboard use
  `GET /api/admin/api-keys/{id}/usage/range` (daily store aggregation, one
  request); hourly views, other timezones and kiro2cc builds without that route
  fall back to per-key usage records, which kiro2cc does not filter by date, so
  AI Efficiency aggregates those pages itself (see "Read model and cost").
- Day buckets use the dashboard timezone.
- A missing source, unlinked user, missing key, or unreachable kiro2cc renders an
  explanatory empty state; the rest of the dashboard is unaffected.
- The adapter issues read-only GET requests and never creates, renames, resets,
  or deletes kiro2cc keys.

### Read model and cost

- Reads go through a Redis read model keyed by provider, provider version, relay
  user, and the requested window/dimension. Entries are fresh for 5 minutes and
  servable as stale for 30 more; a refresh is single-flight per key and
  stale-if-error, so a kiro2cc hiccup costs freshness, not availability.
- A truncated walk never replaces a complete value: when the fresh aggregate is
  only a lower bound (`missing_credits`) and the cached one was complete, the
  complete value survives.
- The range endpoint returns totals plus per-day and per-model buckets, so the
  cache stores the same shape either way. Its credits already fall back to the
  per-model estimate, so an answer from it is complete rather than a lower bound.
- Request budgets: 6s for a window of a week or less, 30s for a longer window
  (the default dashboard window is 30 days, which needs an order of magnitude
  more pages); 2.5s per kiro2cc call. A user whose walk hits the budget is
  returned as a lower bound instead of failing the batch.
- A background warmer pre-generates today and the trailing 7 days every 4
  minutes and the trailing 30 days every 20 minutes, one warming pass at a time
  across replicas (Redis lease), with 20s per page and 180s/600s budgets. It
  publishes flagged lower bounds too; refusing them left heavy keys uncached and
  every visit timing out.
- Measured cost: one heavy key with 50k records needs 101 pages at ~2s each
  (about 140s) for 30 days, while the range endpoint answers in ~0.5s with the
  same totals. On a kiro2cc build without the endpoint the value is served from
  the warmer or as a flagged lower bound instead of timing out.

### Presentation: pairs and table units

- Outside tables every token metric renders as a Token/Credits pair, for
  example `3.49B/0.06`: the label carries both units and the value joins the
  token count and the credit count with `/`. The two units are never summed or
  converted. A credit value that could not be read renders its reason in angle
  brackets (localized `<读取超时>` / `<读取失败>` / `<未接入 Kiro>`), never a bare
  placeholder that reads as zero.
- The team member table has two rankings instead of a metric toggle: the Token
  ranking shows a single `Token/Credits` usage column (one pair per member) and
  the Credits ranking sorts the same members by credits with credits and Kiro
  request columns. The organization tree stays on pairs.
- The personal model panel carries a Token/Credits switch. Because the Relay
  model set and the kiro2cc model set are different row populations, the switch
  swaps the data source: tokens switch to the Relay models, credits switch to
  the kiro2cc models with their estimated tokens. The distribution chart
  switches with the table so chart and rows never disagree.
- The personal usage trend and the team top-member trend carry the same switch.
  Credits mode replaces the series with daily (hourly for today) credits plus
  request counts; it never overlays credits on token lines. Department/team
  total trends remain token-only because kiro2cc has no department attribution.
- The team overview reads credits from `GET /user/team-usage/credits` (per
  member, per department, per day) inside the caller's representative scope;
  member pages read the same data through
  `GET /user/team-usage/subjects/:user_id/usage/credits`. Both endpoints are
  read-only and fail soft: missing wiring, missing keys or an unreachable
  kiro2cc render per-member reasons without failing the page, and a batch that
  could not count every member is surfaced as a coverage note instead of a
  silently smaller team total.


## Personal usage dashboard sections

The personal usage page initially requests the range snapshot, recent
response stats, group quotas and OAuth pool usage independently. Each has
its own request, cache and section state.

- `GET /user/usage/dashboard` returns the range snapshot and never requires the
  all-time stats. A failing section is named in `section_errors` while the rest
  of the snapshot renders.
- `GET /user/usage/recent-stats` is the personal default. It reads the bound
  user's `/api/v1/usage` using the user's authenticated session. The adapter
  filters the UTC dates to the exact five minutes ending at `as_of`, inclusive.
  Only the aggregate reaches AE's cache and browser. `requests` counts all
  matching rows. `average_duration_ms` averages non-null durations, including
  real zeros. With no duration samples the value is null. The UI distinguishes
  no requests from requests with no timings. RPM is request count divided by
  five. TPM divides input plus output tokens by five, excluding cache tokens.
  Both rates truncate to whole numbers as in Relay.
- The adapter starts with the latest 100 rows. If those rows cover more
  than a minute but less than the window, it tries 500 rows. If needed it
  requests up to 1,000 rows. Each read replaces the previous prefix. The
  timestamps only guide the choice of page size. The result requires full
  coverage of the fixed window and never combines overlapping reads.
  Incomplete coverage returns `available: false` with `error: "incomplete"`.
  There is no implicit historical query. The selected date range has no
  effect on the rolling window.
- Selecting all time uses `GET /user/usage/stats` for Relay's all-time average.
  Its RPM and TPM still cover five minutes. Successful reads are fresh for
  five minutes from completion and eligible for fallback for another hour.
  AE always uses Relay's complete personal average. It never estimates the
  all-time result from the rolling window or from daily averages.
- The first all-time check sets `prefer_previous=true`. On a cache miss, once
  Relay confirms the current identity, the server can immediately return
  `pending: true`, `available: false`, `stats: null` and an optional `previous`
  containing only `average_duration_ms` and the original `as_of`. Pending
  checks can repeat that preview. The card identifies it as a previous
  result, shows its time and omits RPM and TPM until the current read
  completes. The final reply replaces the preview. Errors, access loss and
  switching scopes clear it. There is no preview on a first-ever read.
- Both reads recheck the current user and provider. Only the all-time
  endpoint waits up to six seconds per check. A longer read returns `available: false, pending: true`
  without an error. The page keeps the rest usable and rechecks only stats
  after two seconds, for up to 25 requests within 200 seconds. Switching
  scopes, unmount and access loss cancel that loop. Changing chart dates
  keeps the current stats read and does not start another one.
- A failed read without an eligible previous result returns `available: false`
  with `timeout` or `unavailable`. It requires an explicit retry. Invalid Relay
  credentials and permission denials clear personal data, including when the
  denial arrives after a pending reply.
  An unavailable message describes only response statistics. The Token and
  Credits pair may wrap at its separator on narrow cards.

The personal view shows separate data times and refresh actions for the
selected range (trend and models) and the chosen response statistics. The
response card can render before trend and model results. Changing the stats
scope clears the previous value and timestamp and ignores late replies. Each uses
the server's `as_of` when present. A local refresh of either does not request
the other, group quotas, pool or Credits. A refresh within the same window
retains earlier measurements and identifies a stale or failed read. Changing
dates or timezone discards range measurements. A rejected authorization or
invalid credential invalidates pending reads and clears personal data.

### Pool tooltip group health

The managed OAuth pool tooltip shows the pool group's Sub2API ops overview
subset. Health is group-scoped upstream, so the tooltip shows the same
`health_score` the admin Ops Monitoring surface shows rather than a derived
per-account score.

The Relay adapter calls `/admin/ops/dashboard/overview?group_id=...` over the
last hour per pooled group and keeps only the display subset: `health_score`,
`upstream_error_rate`, `error_rate`, `sla`, `request_count_sla`, and
`ttft_p99_ms`. Every value is copied verbatim; a field the upstream omitted stays
absent rather than becoming a zero.

The read is best-effort and bounded (5s total, 2s per group, 4 concurrent): a
failed group simply has no `group_ops` and the rest of the pool snapshot still
renders. Because the score includes the whole group's TTFT and infrastructure,
the tooltip states that it is not an account-level metric.

Two live concurrency figures are attached to the pool response, both copied
verbatim and read on every request (never cached — a cached load figure would
mislead):

- `user_concurrency` on the response — the caller's own Sub2API user
  concurrency, keyed by `users.relay_user_id`. This is the limit that actually
  throttles the caller. Absent for a user with no Relay binding or no activity;
  `user_concurrency_unavailable` distinguishes a failed read from no activity.
  Because it is one figure for the whole response, the page renders it in the
  "Group 用量与配额" section header rather than inside a single pool's tooltip.
- `concurrency` on each pooled account — read from `/admin/ops/concurrency`. A
  shared pool account counts every member's in-flight requests, so it is a
  different quantity from the caller's own limit.

Each figure carries `current_in_use`, `max_capacity`, `load_percentage`, and
`waiting_in_queue`. The reads are bounded to 3 seconds and never block the pool
section.

## Failure Boundaries

- Usage authorization, current Directory scope, and current group membership
  are never inferred from cached presentation data.
- One section's transient failure does not silently replace another section's
  current facts.
- A stale request generation cannot overwrite a newer browser range or
  selection.
- Team Overview returns explicit unavailable reasons rather than ranking a
  truncated scope as complete.
- Provider capability absence disables the affected read/write without
  broadening scope or falling back to another user/provider.
- New windows, representative rules, quota bases, or multiplier policy require
  a current GitHub spec/ticket.
