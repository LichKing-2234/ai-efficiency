# Platform Loading Contract

This contract describes the current authoritative-source, reconstructible-read-
model, request deadline, readiness, frontend loading, embedded serving, and
performance-observability boundaries. Read it before changing backend caches,
request middleware, health probes, embedded frontend delivery, page-loading
orchestration, or performance telemetry.

Team Usage has additional [prewarm](./team-usage-prewarm.md) rules. Collection
state and navigation follow the [collection navigation](./collection-navigation.md)
contract. Usage authorization and business semantics remain in the
[usage and quota](./usage-and-quota.md) contract.

## Runtime and Authority

The platform is a modular monolith and one platform release unit. The frontend
is built into the backend binary, and the backend process serves both API and
SPA traffic. Redis and the optional prewarm worker accelerate reads without
creating another business authority or release line.

PostgreSQL remains authoritative for local state and persisted revisions.
Relay, SCM, and Directory facts remain authoritative behind their existing
module/provider boundaries. Authentication, current role, token revocation,
credentials, authorization scope, fresh quota facts, and mutation decisions
are resolved from their authoritative sources.

Redis values are bounded, reconstructible read models. Redis unavailability,
malformed values, or lease failure selects the bounded authoritative path for
that read. It cannot authorize a subject, validate a token, supply a secret,
approve a mutation, or make a failed write appear successful.

## Shared Read-Model Rules

Each read model owns its answer dimensions, freshness, fallback, serialization,
and invalidation policy inside the domain module. Shared `readcache` primitives
provide Redis values, token-protected leases, cancellation-aware sleep, and a
waiter-aware process-local flight; they do not define business freshness.

Every Redis key is versioned and deployment-namespaced, and includes every
dimension that can change the answer. Depending on the model, those dimensions
include provider/configuration version, actor or subject, effective role,
Directory source/run or scope version, range, timezone, parent, sort position,
and normalized page input. Raw queries, cursors, emails, secrets, credentials,
tokens, or serialized values are absent from key names.

Refresh behavior preserves these invariants:

- Identical work in one process shares one bounded flight. One caller leaving
  does not cancel work needed by remaining waiters; the load is canceled when
  no waiter remains or its shared timeout expires. A pending personal stats
  job or an admitted preparation remains a waiter until completion or its own deadline.
- Cross-replica refresh ownership uses a random-token Redis lease. Publication
  and release verify the token, so a late owner cannot overwrite or release a
  newer owner's work.
- A lease winner double-checks current cache state before loading. Waiters are
  bounded by their request context and then read the winner's result or use the
  authoritative fallback.
- Redis command failure bypasses distributed coordination. Origin errors are
  not cached as successful values.
- Values are size- and schema-validated before use. A version or authority-guard
  change selects another key or rejects the old value.

### Personal usage side reads

The personal usage page requests the range snapshot, recent stats, group
quotas and OAuth pool usage separately. Each has its own read model and
section state. The response card does not wait for the range snapshot.
Group quotas (`/user/usage/group-quotas`) and OAuth pool
usage (`/user/usage/group-pool-usage`) have a shared auxiliary read model
(`personal_group_quotas`, `personal_group_pool_usage`) keyed by provider and
configuration version, actor, relay user, binding version, and (for quotas) the
requested window. Entries are fresh for 60 seconds and servable as stale for 15
minutes after the fresh window. All-time stats are fresh for five minutes and
eligible for fallback for another hour. These reads collapse identical
in-flight loads within a process and never cache an origin failure as a
value. Pool usage and all-time stats are current state, so their keys omit
the window. Both continue across browser date changes when still pending.
The dashboard cache validates the range trend and models independently of
the optional all-time stats. A missing or failed section cannot replace a
complete generation.

The personal pool panel requests `view=snapshot`. A usable aggregate returns
immediately with `live_pending`. The panel labels an older snapshot and
requests `view=live` in the background to refresh the aggregate if needed and
read the caller's concurrency. A cold snapshot already includes this live
read. Both responses mark `details_deferred`. Hover, keyboard focus or tap
loads `view=details` once for the current panel. A failed detail request
leaves utilization visible and can be retried by reopening. A pending live
read finishes before a queued detail read. Session changes, denied reads
and teardown invalidate pending responses.

Recent stats (`/user/usage/recent-stats`) use a separate fresh-only
`personal_recent_stats` cache for 30 seconds from completion, keyed by the
same provider and binding dimensions as all-time stats. The cached `as_of`
marks the end of the measured window, including on a cache hit. Concurrent
misses share a load in process. The load has a ten-second budget including
login and at most three ordered reads. The adapter decodes one usage row at
a time, discarding nested associations. The 100, 500 and 1,000 row prefixes
have decompressed body limits of 4, 8 and 16 MiB respectively. An over-limit
response cannot populate the cache. For expanded reads and decode failures
the adapter logs only the requested page size, bytes read, whether the byte
limit was exceeded and decode success. The browser issues one recent
request without polling. Raw usage rows are never cached.

The personal page sends `prepare_history=true` on that request. A successful
recent result can start an exact all-time read in the background, including
on a recent cache hit. A one-second admission check runs off the request
path. With healthy Redis, at most one preparation runs per deployment
namespace. Each binding can start one preparation per hour, including
unsuccessful attempts. A fresh result, an existing refresh or a busy
slot skips the hint. The visible personal page checks hourly. A timer that
has elapsed remains due even if the device clock moves backwards. Hidden
tabs coalesce missed checks when visible again. No server timer, queue or directory
scan retains user credentials. A snapshot check can also request preparation
after a successful recent read under the same limits.

All-time reads use the current provider ID and version, actor, Relay user
and binding version for the Redis entry and the in-process refresh. Manual
reads bypass the preparation limits and join an existing job. A Redis
lease coordinates replicas. The owner checks the cache again and only
the current owner can publish the result and compact average. After
identity confirmation, an owner with a valid previous average can mark
its lease ID for previews. Other replicas read the result, lease ID and
marker together every 250 ms. They can show the previous average only
when the live lease ID matches the marker and the average is still valid.
The marker contains no user data and grants nothing after ownership
changes. When Redis coordination fails, preparation is skipped and manual
refreshes can still read the origin without publishing an unowned result.

The last caller leaving before a pending reply cancels a foreground-only
refresh. The service owns a bounded refresh after a pending reply or
when preparing history. At most
eight origin reads run per process. The dedicated stats client allows three
minutes for the all-time read, including a login limited to 30 seconds.
The cache flight has a three-second margin and the job has a further three
seconds to collect the result. A completed pending result can be collected
for up to 20 seconds, including when Redis is unavailable. Successful values
use the ordinary freshness contract. Errors are never written to Redis.

A successful all-time refresh also stores only the average duration and its
completion time for seven days under the same identity and version key with
an `:average` suffix. Cache hits, previews and failed refreshes never renew
that lifetime. Existing shorter-lived entries expire on their original
schedule. A `snapshot=true` check reuses the authenticated, fresh-only
five-minute read for this exact binding. It can return the stored average
as a completed snapshot alongside current rates, even while another
replica is computing a replacement. The page can check once after 195
seconds to pick up a background result if the snapshot was at least
five minutes old. There is no continuous polling of a saved value.

A manual `refresh_after` request only bypasses the displayed generation.
All lease and flight checks accept a newer result, so retries and peer
waiters share the replacement. A failed manual refresh reports failure
without extending the stored lifetime or returning stale data as a success.
During an authenticated refresh the service can reuse the
average in an eligible full entry, including entries from before the upgrade,
or read the compact entry. It rejects expired or future previews. Neither
the preview nor its lifetime changes the five-minute fresh window or the
one-hour error fallback. The first `prefer_previous=true` check can return
as soon as a preview is ready. Later checks wait for the same job with the
usual six-second bound. Login failures and mismatched Relay IDs cannot
publish a preview.

A cache may be fresh-only or may define a soft and hard freshness window. A
stale value is returned only when its owning contract permits stale-if-error,
the authoritative refresh fails with an eligible transient error, and the hard
deadline has not passed. For a read model whose owning contract permits
stale-if-error, an expiring internal refresh-flight deadline is an eligible
transient refresh failure, while caller cancellation is never stale-eligible.
Authorization, credentials, current provider version, invalid input, mutation
conflicts, and quota decisions are never stale-eligible.

Platform-owned writes advance the relevant persisted version or revision in the
same transaction as the mutation. Best-effort cache eviction or notification
after commit reduces convergence time; correctness comes from the persisted
version and bounded cache/client lifetime when that notification is missed.

### Work Items badge

`GET /api/v1/work-items/counts?defer_ai_access=true` checks the existing
complete actor, role and revision cache without waiting on a full calculation.
A miss returns local queues and `ai_access_pending` when access needs a
separate check. A single shared follow-up without the flag replaces all
counts. The UI retains previously confirmed access while waiting and never
shows an empty state on an incomplete result. `ai_access_unavailable` allows
local approvals to remain actionable and offers a retry. Only complete
counts are eligible for the 20-second browser freshness window. Session and
invalidation checks apply at both responses.

### Reset request options

Both request buttons load the dialog and current subscription options on
click. The optional owner lookup for unlimited OpenAI subscriptions has a
two-second total budget. It shares the five-minute owner directory cache and
in-flight load within the same directory generation. After invalidation,
new readers cannot join an earlier load or reuse its late result. An expired
directory cannot supply subscriber guidance after a failed reload. The
ordinary owner console retains its own fallback. A
guidance failure leaves quota facts and limited-group applications usable.

## Request and Dependency Budgets

The first-party browser default is 45 seconds. The server request default is 35
seconds, and the shared downstream HTTP-client overall default is 30 seconds.
Configuration validation preserves the ordering from outer caller to inner
dependency. The server also sets a 5-second read-header timeout and 120-second
idle timeout; downstream transports set bounded connect, TLS handshake,
response-header, overall, and idle-connection limits.

Request cancellation propagates through handlers, domain services, database
queries, Redis waits, and downstream HTTP calls. Request-owned work cannot
outlive its enclosing request budget. The personal stats refresh described
above can continue under its own deadline after a pending response.

Production router construction is explicit and error-returning. Required
caches, revision stores, Directory services, HTTP clients, telemetry,
readiness, release metadata, request timeout, and Team Usage cursor/prewarm
dependencies must be supplied rather than silently replaced by a production
uncached test path.

## Liveness and Readiness

Liveness reports the process and build version and never probes an external
dependency.

Readiness probes PostgreSQL, Redis, and Relay concurrently under one short
deadline, two seconds by default. The response always reports each check:

- PostgreSQL down produces `not_ready` and HTTP 503.
- PostgreSQL up with Redis or Relay down/not configured produces `degraded` and
  HTTP 200.
- All configured checks up produces `ready` and HTTP 200.

Redis is non-critical because normal cache-backed reads have authoritative
fallbacks. The optional Team Usage worker is not a readiness dependency.

## Team Overview cold reads

On a prewarm miss, the shared authorized Relay fallback starts the batch
statistics and range trend reads concurrently. It retains the trend limit
of 10 seconds. The shared origin has a 16-second refresh deadline and the
outer snapshot 29 seconds, allowing time for mapping, prewarm lookup and
Redis operations within the default 35-second HTTP request. A caller can
cancel its wait independently. The authorized roster and source keys
remain unchanged.

A transient trend error does not replace a good summary, member,
organization or trend snapshot with missing totals. When there is no usable
same-scope, same-window snapshot, available partial data can be returned
without caching it as a successful refresh. A retry can recover immediately.

## Frontend Loading

API calls remain in `frontend/src/api`; stores and domain composables own shared
request state, deduplication, and freshness. Views compose those owners and keep
independent data branches independent.

Relay Planning opens renewal review immediately and cancels superseded
preview reads. First previews can share concurrent reads per provider and
reuse tree facts with a known cache age of at most 15 seconds. `observed_at`
reports the older observation. Explicit live reads, confirmation, post-write
reconciliation and subscription repair bypass that reuse. Groups,
relationships and required repair account bindings load independently.
The relationship directory reads page one, then at most two pages at once
in order. Invalid pages, duplicate identities and inconsistent pagination
metadata fail the whole read. Callers must never infer missing subscriptions
from a failed directory read.

Page loading follows these rules:

- Required identity gates protected content, while independent route chunks and
  allowed data branches start concurrently.
- A slower optional section does not hold back usable sibling content. Personal
  usage/quota and Team Usage summary/trend/members/organization retain separate
  loading, success, empty, stale, and error states.
- Each replaceable request branch has cancellation or a generation guard so an
  older response cannot overwrite a newer range, filter, route, or subject.
- Pool Overview starts pool discovery only when opened and does not wait
  for representative discovery. Ranking selects up to three initial member
  trends. Users can request the full-pool series even while ranking loads.
  The chart also requests it if ranking fails or the selection is empty
  after ranking. Hiding a series cancels its pending read and clears its
  error. Switching between Token and cost or retrying reuses successful
  series. Pool and date changes cancel previous requests. A scope
  rejection removes the entire result.
- The backend coalesces concurrent pool lookups. It caches successful
  measurements for one minute by provider/version, group, date window,
  granularity, timezone and subject. The cache does not grant access.
  It limits simultaneous origin measurement requests to six per process.
  A ranking longer than 15 days can use two balanced calendar windows.
  Each has its own measurement key and slot. The two share one 20-second
  budget. For these ranges, a process staggers cold ranking reads and
  full-pool trend reads for the same provider and pool. The next read
  can start when the previous one finishes or after 600 ms, whichever
  comes first. Cache hits, member trends, short ranges and unsafe cuts
  skip this delay. All trends, short rankings and unsafe cuts keep a
  single initial measurement. A timeout with a live caller permits one
  recovery attempt within the existing budget and slot. Whole-window
  reads can use two safe parts sequentially or retry the original window
  once. A failed half retries that half once. Concurrent timeouts allow
  outstanding reads to drain, and retries for the same provider and
  pool run one at a time. If that budget expires
  or recovery times out, a one-minute hint for this exact key lets a retry
  start with the recovery strategy. It contains no measurements or errors.
  Cancellations, invalid responses, access failures and mixed errors do
  not trigger recovery. See the [pool aggregation rules](usage-and-quota.md#pool-overview).
- Department Management waits for role discovery before requesting
  representative data. The overview and organization account section use
  the same scope. Changing the date window or timezone, losing access, or
  leaving the overview aborts its summary, trend, member, Credits and
  organization requests, including expanded branches. A section retry
  for the same dates leaves other reads and the account list alone.
  A manager opening the team route directly reuses the
  visibility check's list on that entry only. See the [session and account
  refresh rules](team-accounts.md#session-changes-in-the-usage-center).
  Concurrent cold reads of the same Relay directory
  share a bounded fetch. A canceled caller can stop waiting independently.
- The personal usage dashboard imports only the organization account list for
  the team account visibility check. Team account actions, including Relay name
  sync, load with the account UI.
- Chart and other heavy modules load behind async boundaries when their data is
  usable. Hidden Settings sections and unopened queues do not issue requests.
- Credential selectors reuse the five-minute settings list. A confirmed code
  platform or notification credential binding change invalidates its usage
  counts for the same session. Advanced Credentials refreshes those counts
  when visible or on next entry. A read started before the change cannot
  satisfy that refresh, and retrying a failed read does not repeat a write.
- When a directory source save finishes after leaving Organization & Login,
  the same session refreshes the source list on the next visit or immediately
  if the section has reopened. The form keeps locally edited fields and
  updates the others without restarting run tracking. A failed read keeps
  the draft and offers a read-only retry before saving again.
  After a first creation, an untouched form opens the source identified by
  the receipt. An edited new draft stays separate. The administrator can
  review its changes against that source or continue as new before saving.
  Viewing another source retains this draft only for the current visit.
- Work Items shows cards or an empty state after the current session has a
  confirmed profile and a successful local or complete count response. The sidebar count also
  waits for the profile. A profile failure offers a profile retry and a count
  failure offers a count retry. Previously loaded cards in the current session
  remain visible after a failed count refresh. A session replacement clears
  them. An old count response or queued refresh cannot publish after a
  different tab replaces the stored session, even before the page processes
  the storage notification. A token rotation within the same session
  preserves its pending count read.
- Responsive layouts render one record subtree from one loaded collection.
  Desktop and mobile presentations share data and request state instead of
  mounting duplicate hidden trees.

## Embedded Frontend Serving

The embedded server resolves the requested regular file or the actual
`index.html` SPA fallback before applying representation metadata. It memoizes
raw bytes and lazily builds one gzip representation for HTML, JavaScript, CSS,
JSON, and SVG.

- Gzip negotiation preserves existing `Vary` values and adds
  `Accept-Encoding`.
- Missing files under `assets/` return HTTP 404 with `Cache-Control: no-store`
  and an empty body for GET and HEAD. Browser routes retain the SPA fallback.
- Hashed files under `assets/` use
  `public, max-age=31536000, immutable`.
- HTML, SPA fallbacks, OAuth SPA entry responses, and non-hashed files use
  `no-cache`.
- GET and HEAD share content type, content length, encoding, cache policy, and
  fallback behavior.
- Static policy never applies to API or OAuth protocol responses.

The current embedded handler deliberately removes fabricated `Last-Modified`
metadata and does not implement Brotli or ETag validation. Adding another
representation or validator requires matching negotiation, cache, HEAD, and
decompression tests.

## Observability and Privacy

Personal usage, Pool Overview, team account usage (both user and admin routes), Team Usage
(including scope and Credits), and Work Items counts GET handlers recognize
an abandoned read only when the incoming request is canceled and the read
fails with `context.Canceled`, possibly wrapped as a single cause. They record HTTP 499
with an empty body, `status_class=4xx` and `error_class=canceled` on the
`http_request` event. The check runs before request timeout cleanup.
A canceled dependency with an active caller, a deadline, mixed failures and
writes keep their existing error responses. A remaining waiter can still
finish a shared read.

For Pool Overview ranking and trend reads returning 503 or taking at least
five seconds to succeed, `pool_usage_read` records the request ID,
`read_kind` (`ranking`, `pool_trend` or `member_trend`) and `window_days`
(1–30). The matching `http_request` event provides duration and status.
The extra event contains no dates, group or member IDs, or error text.

Each request accepts a bounded valid `X-Request-ID` or generates one, returns it
to the caller, and propagates it to instrumented dependency requests. Request
telemetry records normalized route, method, status class, duration, response
bytes, in-flight work, and release. Dependency telemetry records bounded
dependency/operation, method, status/error class, duration, and release. Relay
dashboards used by Planning also log an allowlisted route name. The operation
label, metric dimensions, and privacy boundary apply as before.

Metrics separately expose database-pool, Redis-pool, application-cache, request,
dependency, and browser behavior. Cache metrics use a stable cache name and a
closed outcome vocabulary. Browser telemetry accepts only bounded LCP, INP,
CLS, and TTFB samples with normalized route and navigation type. A sampled
page starts with its current access token and only adopts rotations it
observes within that login. It skips samples within 15 seconds of expiry
or later, and stops reporting on logout, a different login, an unobserved
token change, or unavailable browser storage. Optional samples never
trigger a refresh or retry. The backend remains the authorization boundary.

Relay repair, recovery, renewal and account adoption confirmations may
refresh credentials before dispatch. They never replay a write after HTTP
401. An ambiguous response prompts reconciliation without a second write.

Metric labels and structured events exclude request IDs as labels, raw paths or
queries, request/response bodies, SQL parameters, user identity, email, cache
keys or values, Relay IDs, credentials, tokens, and unredacted downstream
errors. The metrics endpoint remains inside an authenticated or internal
network boundary.

Performance claims identify the exact release, route, cache state, request and
transfer counts, browser/network conditions, backend/dependency timing, and
fallback state. Route budgets require representative production samples;
missing evidence is reported as insufficient data.
