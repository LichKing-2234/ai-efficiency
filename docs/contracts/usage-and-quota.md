# Usage and Quota Contract

This contract describes personal AI Usage, the shared usage-window preference,
pool and representative scopes, Team Usage/member views, quota presentation, OAuth pool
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

Personal, pool, department, and selected-member AI Usage share one browser-profile
preference with exactly three values: `today`, `7d`, and `30d`. Missing,
invalid, or unreadable storage falls back to `30d`.

The preference is restored synchronously before the first request is built.
Initialization and fallback do not write storage; only an explicit user
selection writes. A storage write failure does not block the visible selection
or request, and a request failure does not roll back expressed preference.

The preference belongs to browser origin/profile, not an authenticated user. It
survives logout, does not synchronize across tabs/devices, and contains no
identity or usage data.

Personal AI Usage, Pool Overview and Department Management also support a custom selection. The
custom dates apply only to the current view. They never rewrite the saved
preset or transfer to another view. The dates are inclusive. Single-day
picks use hourly granularity and longer ranges use daily granularity. Future dates are not selectable. The two date
controls always mirror the effective range, so selecting 今天/7 天/30 天 fills
them with the corresponding start and end dates, and editing either date moves
the selection to the custom range. The views share one
range control component. The quota card's subscription-window line follows the
same span rule as the backend, so a one-day pick shows the daily quota, up to
seven days shows the weekly quota, and longer picks show the monthly quota.

## Personal Usage

Personal AI Usage resolves the current local user and enabled primary Relay
provider. A missing encrypted Relay credential produces an unconfigured view;
a valid binding/credential reads the current user's usage through the Relay
user-origin capability.

The protected page session owns the personal dashboard, its quota cards and
the application dialog. A session replacement withdraws the previous content.
Only after verifying the new actor does the application remount the dashboard
and load that actor's usage, quotas and scope. A late reply from the previous
mount cannot update the replacement.

Usage, group quota, and OAuth pool are independent sections:

- Usage returns range trends, models, and explicit freshness. The browser
  computes selected-window totals from trend points. The response card defaults to the last five minutes. Users can select
  the all-time average separately.
- Group quota has its own request, freshness and `ok`, `empty`, or `unavailable`
  state. A pending or transiently failing usage read leaves quota cards usable.
  An access denial or invalid credentials clear previously displayed data.
- OAuth pool usage is optional and privacy-safe. Failure or missing snapshots
  hides/degrades only that pool section.

Below the desktop breakpoint, the personal dashboard places the available
current-range request count and the recent five-minute response summary
immediately after the range controls. The two rows reserve space from the
first render so either reply can complete without displacing the quota and
pool controls below. The rows use the existing independent reads. Only an
active read shows an updating label. Stale or failed results show no
current value in the summary and keep their original section status.
An empty successful trend displays “No requests” in the compact summary;
returned trend points with a zero total display 0. When the recent retry
row reports the failure, the compact summary points to that row. The
retry and any specific error explanation stay in their existing locations.
The all-time average remains with its controls.
Quota and pool cards remain reachable below the range controls, including
when either usage read is unavailable. Member dashboards keep their
selected-window statistics and do not load the personal recent read.

The combined dashboard remains a compatibility response; dedicated quota and
pool endpoints own those sections for independent browser loading.

Usage uses a two-window read model: a fresh window of 24-27 seconds and a hard
stale deadline of 96-108 seconds, both with 10-20 percent jitter. After the
fresh window the cache performs one collapsed authoritative refresh. A previous
generation is returned as stale only while the request is still before that
generation's hard stale deadline.

For the dashboard snapshot, stale-if-error covers transient Relay failures —
including Relay login/usage-origin deadline and transport failures — and the
bounded internal refresh-flight deadline. It never covers caller cancellation,
invalid Relay credentials, required extra verification, an access denial,
Relay identity-mismatch or binding-integrity
failures, configuration failures raised before the cache, a cold miss, or a
generation whose hard stale deadline has passed. A stale response remains a
successful HTTP response with `usage_freshness.cache_status=stale` and
`usage_freshness.source_status=error`; it never claims the generation is fresh.
The refresh-flight deadline stays strictly longer than the bounded Relay
user-origin deadline, so the flight timer cannot preempt the origin failure that
stale-if-error classifies. Quota and subscription facts are never copied from a
stale usage generation. Standalone quota, pool and stats reads use their own
freshness windows in the [platform loading contract](./platform-loading.md).

Overlapping personal trend/model, subscription progress and response stats
reads on the same provider instance with identical credentials share only
their in-flight Relay login and identity lookup. Each caller retains its own
deadline and identity checks. The adapter discards the result after the
flight and never persists a session token. Login rate limits return HTTP
429 when no eligible snapshot is available. Denied reads return 403 and
invalid credentials return 409. The browser does not automatically retry
these responses or describe every 5xx as a timeout.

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

The default combined response remains compatible. `view=snapshot` serves
only aggregate fields on a cache hit. The browser requests `view=live`
when `pool_usage_freshness.live_pending` is true. A cold snapshot also
reads caller concurrency. `details_deferred` keeps the provider directory,
account load and member list out of both initial paths. `view=details`
rechecks effective groups and filters out revoked groups before enriching
the result. Only the aggregate enters the personal cache. An unrecognized
view returns HTTP 400.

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

Directory-only rows remain visible in Department Management with stable directory
identity and `selectable=false`. They may resolve exact-email Relay usage for
read-only overview aggregation, but member detail and mutation require a
positive scoped local user and Relay binding.

## Team and Member Views

Personal `/usage` is current-user-only. Pool Overview (号池概览) at
`/usage/pools` is open to signed-in users. Department Management (部门管理)
at `/usage/team` preserves representative functionality and organization
account management. A bookmark to that page redirects to Pool Overview for a
member who has neither role. Department sharing through the two former
peer endpoints has been removed.

### Pool Overview

- `GET /user/pool-usage/pools` lists active primary-provider Relay groups
  owned by active group mappings that match the platform and the actor's
  valid subscription. Department and administrator roles do not expand
  this scope. A member can switch between their eligible pools.
- `GET /user/pool-usage/ranking` requires `group_id`. Both this request and
  the trend request use inclusive `start_date` and `end_date`, `timezone`
  and `granularity`. The limit is 30 calendar days, with hourly data for
  a single day. Relay labels buckets in its database time zone. Relay
  includes 24 hours from midnight on the final date. The browser highlights
  that difference when daylight saving time changes on the last day.
- Both reads check the current primary provider, the requesting identity,
  active pool subscriptions and the current Directory before querying
  usage. The service checks the scope again before returning results.
  The roster includes active, matched personal AE accounts in this pool
  whose Relay ID and normalized email agree. Offboarded users and disabled
  bindings are excluded. When Relay omits nested subscription identities,
  the fallback identity directory may be cached for up to one minute.
  Subscription authorization is never served from a stale directory.
  More than 500 verified members returns 422.
- The ranking lists local ID, display name, a self marker, Token total
  and actual charges in USD. Complete empty results count as zero.
  No Relay identity, email, key, quota or request details are returned.
  The primary source is Relay `/admin/dashboard/user-breakdown` filtered
  by group. AE can read two disjoint halves of a 16–30 day ranking in
  parallel when the cut preserves the exact interval. Shorter rankings
  and all trends start with a single window. A direct request for either
  half can reuse its measurement. At the 200-row upstream limit, a
  separate pool series supplies the full denominator and at most three
  workers fill missing authorized rows from per-user series. A failed
  completion cannot yield a partial ranking with invented zeros.
- `GET /user/pool-usage/trend` requires `group_id`. Omitting `user_id`
  gives the pool series. A positive AE user ID must resolve inside the
  current pool. Relay `/admin/dashboard/trend` receives the group and,
  for an individual, that person's Relay user ID. Unfiltered per-user
  trends and provider-wide prewarming cannot provide pool totals.
- Trends show Token counts and actual charges by hour or day. Users can
  compare up to five members and toggle the pool total. The chart requests
  the total when selected, when the ranking fails without a scope rejection,
  or when no members are selected after ranking. The ranking can still
  require a pool total to complete a full breakdown page. For long
  ranges that support a split, AE staggers cold ranking and full-pool
  trend reads for the same pool as described in
  [platform loading](platform-loading.md).
- When a whole measurement times out, AE can read two disjoint parts of
  the same window. A timed-out ranking half retries just that half once.
  Every split must preserve the exact interval under the final-day rule
  above. A single day or an unsafe boundary keeps the original window.
  Each part applies the 200-row completion and identity checks separately
  before AE adds its pool totals and corresponding member amounts.
  Matching database-day labels across the boundary add their Token and USD
  amounts. A failed part invalidates the result for the entire window.
- The ranking shows each member's Token and cost shares for the selected
  range. Both denominators include all pool usage, including former members.
  Search, pagination and chart selection leave these totals unchanged.
  A zero denominator has no percentage. Ranking ties share rank.

### Representative overview

Representatives retain their existing subtree and a dedicated selected-member
route for one authorized local member. Their Department Management page offers the following features.

- Uses the shared Today/7 Days/30 Days range for summary, ranking, trend,
  members, and organization branches.
- Ranks by selected-window tokens; billed usage is auxiliary and must not be
  labeled as direct financial cost.
- Includes the complete authorized Directory roster, including unmatched or
  no-usage members as non-selectable rows.
- Clears summary, trend, members and Credits on a window or timezone change
  before publishing independent responses for the new selection.
- Deduplicates canonical members for team/subtree totals while allowing one
  multi-membership member to appear in each direct department branch.
- Shows team/member/department usage and availability states, but never quota
  cards, subscription rows, or multiplier controls.
- On a prewarm miss, a shared read starts the authorized statistics batches
  and trend in parallel. The default 10-second trend deadline fits inside
  the 16-second shared read and 29-second snapshot refresh. A trend timeout
  preserves known usage and marks the trend unavailable. Each section may
  serve an eligible stale snapshot. Partial results never replace a healthy
  snapshot or populate the shared cache. An authorization failure, canceled
  request or missing primary statistics cannot be treated as a trend outage.

Leaving the page can cancel several Team Usage reads at once. Each handler
checks its own request and error before recording a
[client cancellation](platform-loading.md#observability-and-privacy).
The multiplier update retains its normal write error handling.

The representative view groups simultaneous request failures into one
retryable warning. Retry preserves the requested dates and member cursor
and reloads affected reads. An unavailable selected range in a successful
HTTP response is also retryable. The authorized organization account panel
and independently available Credits remain usable. An authorization denial
clears usage and invalidates pending responses.

The team usage refresh and the organization account list refresh are separate
controls. Team refresh keeps the current absolute dates and the current ranking
cursor. Summary, trend and members each show the server's own data time and can
be refreshed separately. A same-window transient failure leaves the last
successful section visible with a warning. Credits and organization failures
also have independent retries. The mobile shortcut returns to these statuses
or refreshes the same window. A scope denial still clears all team usage.

When a range cost cannot be established, the member or department carries
`range_cost_unavailable: true`. The numeric field remains compatible with
older clients, while the UI shows a placeholder in place of a false zero.
An unbound member does not invalidate the aggregate of connected members.

Selected-member detail revalidates the target against current scope and reads
usage through Relay admin aggregate capabilities rather than impersonating the
member. It exposes active subscription rows and delegated multiplier controls
only when the target is manageable. Changing the member ID resets all
member state. A member response of 404 (unavailable or out of scope) also
clears previously rendered usage on a same-window refresh. A pending member
Credits read does not hold back Token charts. Changing the dates or
timezone withdraws the previous member snapshot and quota amounts before
displaying the new window. The dashboard and subsequent Credits request use
the same dates, granularity, timezone and member. A new selection, refresh
or page exit cancels the previous reads. Only the current member’s Credits
row can populate the charts. Member quota cards use active subscriptions.
They omit the personal key hint and the caller's concurrency indicator.
The member dashboard has no live user concurrency measurement. The
subscription list labels its usage and limit as monthly regardless of the
chart window. During a same-member reload, the previous monthly rows stay
visible with an updating indicator and editing disabled. A failed member
read, changed subject or access denial removes those rows.

Administrator role alone does not widen normal Team Usage routes. Admin-wide
audit remains a separate administrator surface.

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

After a confirmed multiplier change, only the still-mounted member view
that submitted it refreshes the dashboard. Leaving the view or changing
the session does not cancel or repeat the write. A late receipt cannot
trigger a read in a replacement view, even for the same member.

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
- The representative member table has two rankings instead of a metric toggle: the Token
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
- The representative overview reads credits from `GET /user/team-usage/credits` (per
  member, per department, per day) inside the caller's representative scope;
  member pages read the same data through
  `GET /user/team-usage/subjects/:user_id/usage/credits`. A 401 or 403 from
  the current member Credits read withdraws the member identity, usage,
  quotas and subscription controls. The dashboard skips this directory-only
  read for a `team_account` subject. Both endpoints are read-only.
  Missing wiring, missing keys or an unreachable
  kiro2cc render per-member reasons without failing the page, and a batch that
  could not count every member is surfaced as a coverage note instead of a
  silently smaller team total.


## Personal usage dashboard sections

The personal usage page initially requests the range snapshot, recent
response stats, group quotas and OAuth pool usage independently. Each has
its own request, cache and section state.

- `GET /user/usage/dashboard` returns the range snapshot and never requires the
  all-time stats. A failing section is named in `section_errors` while the rest
  of the snapshot renders. A missing trend makes range totals unavailable.
  A missing model breakdown leaves a complete trend usable. The UI distinguishes
  unavailable sections from valid empty arrays. A partial result is returned
  only to current callers and does not replace a complete cached generation.
  If both sections fail, normal snapshot error and stale fallback rules apply.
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
  The selected date range has no effect on the rolling window.
- The personal page adds `prepare_history=true` to the recent request.
  After a successful read AE can start a limited background aggregation
  for the authenticated user. The recent response never waits for it.
  Requests without this hint and unsuccessful recent reads start no
  preparation. The default card continues to show the last five minutes.
- Selecting all time first requests `GET /user/usage/stats?snapshot=true`.
  A verified recent read and a saved exact average return `available: true`,
  `cache_status: "snapshot"`, `stats: null` and a terminal `snapshot`.
  Its `average_duration_ms` and `as_of` come from the last successful full
  calculation. Its `rpm`, `tpm` and `rates_as_of` come from the separate
  five-minute window. Only the average and completion time can survive
  for seven days. A missing snapshot uses the regular exact read, joining
  any pending work. AE never estimates the all-time average from windows.
- An active personal page checks hourly. Hidden tabs defer a due check
  until visible. The [background limits](platform-loading.md#personal-usage-side-reads)
  apply across tabs and replicas. Manual refresh sends the displayed
  `as_of` unchanged in `refresh_after` on every check instead of `snapshot=true`.
  This refresh bypasses a matching five-minute cache entry and skips the
  one-hour fallback. A newer generation satisfies the request. The card
  retains the last average and time on transient failure and offers retry.
  A conflicting mode or invalid RFC 3339 timestamp returns 400.
- The initial exact check sets `prefer_previous=true`. On a cache miss, once
  Relay confirms the current identity, the server can immediately return
  `pending: true`, `available: false`, `stats: null` and an optional `previous`
  containing only `average_duration_ms` and the original `as_of`. Pending
  checks can repeat that preview. A different AE replica can show the
  same preview after confirming that the active refresh verified this
  binding. The card identifies it as a previous
  result, shows its time and omits RPM and TPM until the current read
  completes. Success replaces the preview. Loss of access and switching
  scopes clear it. There is no preview on a first-ever read.
- Both reads recheck the current user and provider. The exact all-time
  job waits up to six seconds per check after any initial fresh-only
  recent check. A longer read returns `available: false, pending: true`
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

### Pool tooltip group metrics

The managed OAuth pool tooltip shows the group's upstream error rate and
TTFT p99 for the last hour. It omits the health score even when the response
contains `health_score`. The owner account and Ops Monitoring pages retain
their group health scores.

The Relay adapter calls `/admin/ops/dashboard/overview?group_id=...` over the
last hour per pooled group and keeps only the display subset: `health_score`,
`upstream_error_rate`, `error_rate`, `sla`, `request_count_sla`, and
`ttft_p99_ms`. Every value is copied verbatim; a field the upstream omitted stays
absent rather than becoming a zero.

The read is best-effort and bounded (5s total, 2s per group, 4 concurrent): a
failed group simply has no `group_ops` and the rest of the pool snapshot still
renders.

Two concurrency figures are copied from live reads. They are never cached.
The combined response requests both. The staged view requests caller load
with the live summary and account load when the user opens the details.

- `user_concurrency` on the response — the caller's own Sub2API user
  concurrency, keyed by `users.relay_user_id`. This is the limit that actually
  throttles the caller. Absent for a user with no Relay binding or no activity;
  `user_concurrency_unavailable` distinguishes a failed read from no activity.
  Because it is one figure for the whole response, the page renders it in the
  "Group 用量与配额" section header. When there are no quota rows, an
  available caller measurement still appears on its own, including an
  explicit zero. No quota amounts or reset action are inferred from it.
- `concurrency` on each pooled account — read from `/admin/ops/concurrency`. A
  shared pool account counts every member's in-flight requests, so it is a
  different quantity from the caller's own limit. `concurrency_unavailable`
  marks accounts whose read failed or returned an unreadable row. An account
  omitted by a successful read is shown as having no concurrency activity.

Each figure carries `current_in_use`, `max_capacity`, `load_percentage`, and
`waiting_in_queue` when provided. Missing counts or limits display as a dash
and explicit zeroes display as zero. The two live reads each have a three-second
budget. Failure or disabled monitoring on one read leaves the other figure and
the pool metrics usable. The combined response overlaps the caller read with directory and account
enrichment. Each response owns its enriched rows. An absent or pending
response is distinct from an idle user.
For a cold pool read, at most four groups fetch active OAuth accounts at
once before the deduplicated batch usage read.

## Failure Boundaries

- Usage authorization, current Directory scope, and current group membership
  are never inferred from cached presentation data.
- One section's transient failure does not silently replace another section's
  current facts.
- A stale request generation cannot overwrite a newer browser range or
  selection.
- Department Management returns explicit unavailable reasons rather than ranking a
  truncated scope as complete.
- Provider capability absence disables the affected read/write without
  broadening scope or falling back to another user/provider.
- New windows, representative rules, quota bases, or multiplier policy require
  a current GitHub spec/ticket.
