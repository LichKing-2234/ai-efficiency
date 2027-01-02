# Relay Group Mapping Contract

This contract describes the current administrator-owned department x Platform
Relay Group Mapping, reviewed Preview, Replan Baseline, Account relationships,
member migration, confirmation, persistence, and retry behavior. Read it before
changing Relay Planning Preview/Execute, Replan, mapping maintenance, Group or
Account reconciliation, Managed Mapping Member moves/removals, or mapping
renewal.

Relay identity and Provider access follow
[relay user access](./relay-user-access.md). Department facts follow
[directory sync](./directory-sync.md). Usage/ranking presentation follows
[usage and quota](./usage-and-quota.md), and valid Team Usage prewarm may supply
the request-scoped usage source under
[team usage prewarm](./team-usage-prewarm.md).

## Terms and Authority

| Term | Meaning |
| --- | --- |
| Template Group | Same-Platform Group copied for new Target configuration; it is not the member migration source. |
| Migration Source Group | Optional same-Platform Group whose reviewed members may lose the source subscription and have eligible API Keys moved. |
| Target Group | Stable Relay Group managed by one mapping. Its ID is authoritative; its name is a display snapshot/reviewed mutation. |
| Account relationship | Ordered Account-to-Target binding, including Relay priority. Relay owns it: the Accounts Relay binds to a Target are that Target's plan Accounts. |
| Managed Mapping Member | Local user explicitly assigned to a Target Group by one mapping. The persisted assignment remains authoritative in Replan when the current Relay identity is unavailable. |
| Replan Baseline | Member-to-Target assignment saved by the last confirmed mapping operation and used as the comparison point for Replan. |
| Replan Roster | Managed Mapping Members assigned to one Target Group by the Replan Baseline; it excludes newly eligible candidates and retains members whose current Relay identity is unavailable. |
| Unavailable Replan Target | Target Group ID saved by the Replan Baseline but absent from current Relay Group facts. |
| Relay-only unmanaged member | User observed in a managed Target but lacking a usable local mapping; visible for capacity and explicit adoption only. |

A mapping is unique by Provider, Directory department external ID, and Platform.
Persisted Target Group IDs, `member_assignments`, member sources, and operation
state are its authority. Account relationships are the exception: Relay owns
them, and the saved desired Account pool is aligned to the Relay bindings
instead of overriding them (see Account Relationships). Names and current Relay
member relationships are snapshots used for display, drift detection, and
execution validation.

Template Group, optional Migration Source Group, and every existing Target are
independent IDs. Each must exist on the selected Provider and Platform. Template
and Migration Source are never implicitly interchangeable.

## Tree workbench

The administrator page opens the tree workbench by default. `?view=list`
selects the list. The old `safe` parameter has no effect. Editing and copying
change only the browser draft. Apply requests a full review. Only the final
confirmation submits the batch. Server authorization, fingerprints and
relationship checks remain mandatory. The independent account panel also
requires explicit confirmation before adopting an unmanaged account pool.

The page starts with no selected mapping. A disclosure arrow only toggles a
group. Selecting its title opens the group and loads the department and
platform mapping into the left inspector. The member trays belong to this
mapping. They list unassigned members, pending removals and unmanaged members.
The More menu includes current account bindings or first-time adoption.

The right tree uses page scrolling. Its toolbar places Refresh at the right
edge of the Move, Copy and Undo row. Refresh preserves selection and search.
Search matches names, email and local user IDs from
the displayed rosters, including drafts and unopened mappings. Missing names
can be supplemented from the scoped user search. Selecting a result expands
and highlights every occurrence of that ID and scrolls to the first, without
changing the active plan. The operator can jump to each occurrence.

Pending cross-mapping member changes are previewed on each destination before
confirmation. The dialog shows the destination's subscription and Key changes.
Before submitting, the tree checks the latest polled baselines and locks of
each transfer destination, each actual move source and each edited Account
mapping. A copy leaves the original mapping untouched. Polling an unrelated
operation does not invalidate the reviewed transfers.
After an earlier write in the same batch, a changed relationship fingerprint
requires an identical reviewed effect set to continue. A changed effect set
stops the remaining writes and requires review again. An interrupted result,
including HTTP 200 with skipped Mapping writes, stops the batch and prompts
the operator to check the Mapping before resuming.

Leaving the page aborts in-flight workbench Preview, Replan, and tree
prefetch requests. When the plan review invalidates a foreground preview it
also aborts that request. Prefetches for other mappings can still finish
while the workbench is open. Draft edits wait for the selected mapping to
load, and a failed selection returns to the current draft. A confirmed
batch proceeds with its reviewed writes and required preflight reads even
when the operator selects another mapping or leaves the page. A queued
selection uses the refreshed mapping after the batch. If the post-write
mapping read fails, the workbench keeps the draft locked and offers a refresh
from the latest baseline before edits can resume. A confirmed tree batch
closes the independent account panel when it affects that mapping. The panel
shows Relay bindings in read-only form after Account management starts,
including during member drift. An uninitialized mapping offers only
`Adopt Current` against an unlocked, unchanged baseline. The final button stays busy through
server-side execution and verified readback for the entire reviewed batch.
On confirmed success the dialog closes immediately. The tree stays mounted
while the inspector's Apply button acknowledges the batch and indicates the
refresh. The workbench suppresses success toasts and per-group success and
skipped rows. The list keeps the execution details. Until the full mapping
read and plan reopen succeed, edits stay locked and the old change count is
hidden. A pending or uncertain result never shows success. The tree can retry interrupted read requests twice,
including preview POSTs. An interrupted Execute response has an unknown
outcome. The workbench never automatically replays that write. If no new
baseline can be established, keep the draft and offer a read-only refresh
or explicit discard. If the server reports an ongoing operation, poll until
it settles and then reopen the plan. An interrupted or externally blocked
operation can still own a mapping, but its lifecycle takes precedence over
the operating alignment for the tree badge and polling. Recovery stays
explicit. Reconnecting retries pending reads only.

The tree requests `GET /admin/relay-planning/mappings?summary=true` for the
local index. The summary starts a background warm-up of provider facts.
The tree keeps the same all-Provider scope across summaries, retries and
refreshes. The Provider selected in a form does not filter the tree. If the
detail collection is unavailable, the local index stays visible with a retry.
An incomplete collection of Account pools cannot establish the total count.

The tree header and inspector show one Account count, **方案账号**. Plan
Accounts are the latest observed same-Platform Relay bindings of the Target,
including unschedulable Accounts; while a plan is open the count also reflects
the operator's unconfirmed Account edits. A saved desired pool never feeds the
count. The inspector sums the Targets, so a shared Account counts once for each
binding. New Targets count the Accounts the plan proposes. Missing facts show a
pending or unavailable state. A verified empty pool has a count of zero. Expanding an inactive Target shows
its upstream list. Opening the plan shows a loading message until the plan's
list is available. A pending transfer is labeled separately.

The tree uses the existing Account Quota response for advisory metrics.
For reset credits it compares the directory usage timestamp with the last
successful sweep time, using the directory on a tie. Only unexpired credits
count. Counts are limited to verifiable live expiries. Unverifiable positive
readings and partial group totals stay unknown.
Usage percentages disappear at the window reset, or after one window from
observation when the reset time is absent. These display updates start no
sweep and spend no credit. Group remaining percentages show the lowest
member account reading for the window. Capacity is a snapshot, and missing
components do not contribute zero. A newer shared account reading takes
precedence regardless of response order. The one-hour health score requires
a successful matching provider/window and a completed refresh.

The tree inspector counts the displayed draft rows after pending moves and
copies. Seven-day spend covers all platforms on that provider and disappears
at UTC midnight. Conflicting Relay user keys and IDs never attribute spend to
another user. Thirty-day planning spend covers the selected platform and
includes unmanaged members. The tree withholds it for an incomplete scoped
actual cost or when the displayed roster differs from the assignment.

Only the first visible active OpenAI mapping warms a plan on initial load.
A 180 ms hover can request another plan, with at most two background reads
in flight. Direct selection does not wait for the hover timer. It reuses a
matching in-flight prefetch and validates the mapping before installing the
result. A changed mapping cannot supersede the active draft in this way.
Manual refresh discards speculative results, including when Relay changed
without advancing the local baseline revision. A newer saved revision reloads
an untouched open plan. When that revision conflicts with local edits,
the workbench preserves the draft and blocks application until the operator
explicitly discards the local edits and reloads. A canceled discard leaves the
draft intact. Confirmed writes keep their own post-write reconciliation.

Dragging a member inside a mapping that is not open reads that mapping's plan
without installing it. Picking up the member starts the read, and hovering a
group of the same mapping starts it if needed. The reads reuse the prefetch
slots, abort rules and initial Global Rank omission. The pending drop target
shows an animated loading indicator. While the read runs, or
after it fails, the drop frame stays red and says so, including the failure
reason. Hovering again or dropping on a failed frame retries the read. The
frame turns green only after the plan is ready, and only a drop on a green
frame installs the plan and moves the member through the normal checks. A drop
on a red frame changes nothing and explains why. If the mapping's baseline
changed after the read, the drop is refused. Opening another mapping while the
open plan has local edits stays blocked. Any tree edit refused while a mapping
opens, a batch applies or the baseline is outdated reports the reason instead
of being dropped silently.

The confirmation compares against the latest mapping detail read. A group
whose Relay bindings were not read shows them as loading or unavailable. Its
Accounts are neither counted as added nor as removed. While the detail
collection loads or after it fails, confirmation is disabled and the dialog
states the reason.

The admin-only `GET /admin/relay-planning/week-usage` keeps its existing
Relay-ID keys for callers that omit `key_by`. The tree opts into
`key_by=user_id` and requires the response to echo that value. The service
joins the observations to local user IDs and reports only the range cost
for the seven UTC dates ending today. A missing range stays unknown. An
observed zero is displayed as zero. The tree only displays a group sum
when every displayed member has an observation. These advisory amounts
stay outside reviewed mutation requests.

The page shares an in-flight weekly read and reuses a successful nonempty
response for up to ten seconds from request start, within one Provider and
UTC date. Explicit refresh bypasses reuse. Health, quota and capacity reads
start independently when a plan opens. At most three group capacity reads
run concurrently. Changing plans or leaving the page cancels superseded
monitoring reads. Incomplete observations never establish a group total.

## Initial Preview

An initial Preview selects Provider, department, Platform, Template Group,
optional Migration Source Group, and per-Target planning cost. It is read-only.
Group duplication/rename/activation, Account writes, subscription changes,
API-Key moves, member adoption, and mapping persistence begin only after final
Confirm.

Provider, department, and Platform also identify the unique managed mapping.
When that relationship already exists, the browser opens its Replan Baseline
instead of requesting a new allocation. A stale browser mapping list may still
reach the initial Preview endpoint; the backend then returns categorized HTTP
409 `existing_mapping` with the existing Mapping ID, after which the browser
refreshes the mapping list and opens that Replan. Initial Execute performs the
same fresh collision check before any Relay or mapping write, so a stale client
or direct API caller cannot replace the saved Target IDs or Replan Baseline.

The tree creation wizard keeps the migration choice separate from the
selected source ID. Migration requires an explicit source on the selected
Provider and Platform before Preview or Confirm. Changing the scope clears
the old source. Switching to department-based addition clears the migration
source and invalidates the previous review. Closing the wizard cancels a
pending preview without executing it.

Candidate behavior depends on the reviewed source:

- With a Migration Source, source members with valid local Relay mappings may
  start recommended; other candidates require explicit administrator addition.
- Without a Migration Source, mapped department users may be recommended, but
  every selected member remains target-only until an explicit same-Platform
  source is reviewed.
- User search spans all local users and is server-paginated. Search and Preview
  revalidate local-to-Relay identity against the selected Provider.
- A stale, missing, or cross-Provider Relay identity cannot become executable
  through a client-supplied ID.

Candidate department warnings use only the latest successful Directory apply
snapshot and a candidate-bounded read of its effective hierarchy. One unique
membership in the selected department or its subtree produces no warning. One
unique membership outside that subtree is reported as outside the selected
department. Only two or more unique effective memberships are reported as
multiple departments; duplicate representations of the same membership do not
create a conflict. Preview fails when these current facts cannot be read rather
than silently omitting a department warning.

The initial Preview recommends a Target count, then treats reviewed assignments
as authoritative. The administrator may add empty proposed Targets or remove
uncreated Targets while retaining at least one. Removing a proposed Target
leaves its members unassigned; adding one inherits Template Account defaults.
Indexes are normalized before the next Preview.

New Target names are suggested from the current department leaf, normalized
Platform, and a stable sequence. Suggestions preserve the Platform/sequence
suffix under the Relay length limit and avoid existing Provider Group names.
Every name remains editable. Empty, over-length, duplicate, control-character,
or Provider-conflicting reviewed names fail validation before the first write.

Each proposed Target exposes one reviewed Account order. A new Target defaults
to the Template Group's same-Platform Account IDs and existing priorities.
Account search covers all same-Platform Account types. Status/schedulability and
reuse/multiple-Account conditions are warnings, not hidden filters.

Plan-scoped user and Account searches debounce text changes, paginate
immediately, and ignore superseded responses. An older Preview/search/Execute
response cannot replace state created by a newer request or explicit edit.

## Planning Usage Scope and Advisory Metrics

Candidate cost, Token totals, and burst intensity are planning hints, not
Relay relationship authority.

- Each candidate's 30-day cost and Token totals are scoped to Provider Groups
  whose Platform equals the planning Platform: the backend sums the Provider's
  per-Group usage for that user over exactly those Group IDs. Usage booked under
  another Platform never counts toward the plan, and usage from a Group the
  Provider no longer returns cannot be attributed. Composite-platform Groups are
  not included, so traffic routed through a composite Group is excluded from the
  scoped totals.
- The same scoped rule applies to Relay-only unmanaged members of managed
  Targets, because their observed cost contributes to remaining Target capacity.
- A successful scoped read that matches no Groups is known zero usage. A failed
  scoped read marks the candidate's usage unknown and keeps the existing
  underestimated-capacity warning, so a read failure is never reported as zero.
  A Provider without the optional Group-usage capability keeps the provider-wide
  fallback.
- The global Token rank stays provider-wide: it ranks candidates against all
  Provider users over the same 30-day window and is not Platform-scoped.
  Candidates remain ordered by 30-day cost descending, now using the
  Platform-scoped cost.
- Request volume is advisory as well. `range_requests` sums the Platform-scoped
  Groups' request counts over the same 30-day window and under the same scoping
  and unknown rules as cost and Tokens, so it is meaningful only when the
  candidate's usage is known. `peak_hour_requests` and `rpm_peak` describe the
  busiest completed UTC clock hour within the trailing seven UTC days: the hourly
  request count and its per-minute average. They are read from the Provider's
  per-user hourly usage trend, are provider-wide rather than Platform-scoped, and
  are omitted when the Provider cannot supply hourly points, the read fails, or
  no clock hour has completed. The current partial hour and hours outside the
  window are excluded.
- Each planned Assignment also carries `peak_rpm_sum`, the sum of its members'
  advisory `rpm_peak`, so an administrator can compare a Target's request
  pressure with the account's request-rate limit without adding up rows by hand.
  Members without peak data contribute nothing, and member peaks may not
  coincide, so the sum is an upper-bound reference rather than a measured
  concurrency.
- The Provider exposes hourly buckets only, so peak RPM is an average inside one
  hour. It cannot represent second-level QPS, bursts inside the hour, or
  in-flight concurrency; sizing against an account's request-rate limit needs the
  Target-level aggregate and Provider-side throttling facts, not this per-user
  value alone.
- Each candidate also exposes, for display only, its current Directory
  department (external ID, name, and effective display path). It follows the
  admin-users selection rule: the primary department when it is among the current
  memberships, otherwise the first current membership ordered by department
  external ID; several directory member rows for one user are unioned and
  deduplicated by department external ID. Department warnings keep their existing
  subtree/multiple semantics and their effective-hierarchy read, including the
  warning for a membership whose department is no longer in the hierarchy; the
  display projection adds one candidate-bounded read per Preview and no
  per-user query.
- Candidates are presented in collapsible department sections. Sections are
  ordered by each department's total Platform-scoped 30-day cost descending,
  with the not-matched-to-directory section last regardless of cost. Rows keep
  the backend's cost-descending order inside each section, and each section
  header shows its member count, its scoped 30-day cost total (suffixed `+` when
  any member's usage is unknown, so the total is not understated), and how many
  of its members are selected. Each row shows a single identity cell: the
  username when present, otherwise the email, with the email as a secondary
  line only when it differs from that identity. The grouping is browser-local
  presentation only: it does not reorder allocation, change the relationship
  fingerprint, or make an existing Confirm stale.

These values are advisory and display-only. They never enter the relationship
fingerprint, and a refresh that changes only cost, Tokens, rank, peak TPM, or
department display does not invalidate a reviewed Confirm.

## Reviewed-Plan Ownership

The Relay Planning workflow composable owns the active Preview/Replan and every
reviewed member, source, removal, cross-mapping action, unmanaged adoption,
Target name, Account order, relationship fingerprint, operation key, stale
replacement, retry restoration, and canonical request projection.

The route view owns planning inputs, mapping-list navigation including
existing-Mapping Preview routing and stale-list recovery, renewal, Rebind,
saved Account administration, rendering, and explicit administrator intent.
HTTP transport remains in the Relay Planning API module. A searched-user source
or cross-mapping intent enters reviewed state only after the latest Preview
succeeds, so hidden request builders cannot drift from the visible plan.

A categorized stale response closes the old confirmation and may replace the
visible plan with a refreshed read-only plan. It never replays the rejected
execution or silently reapplies prior Confirm intent. A `needs_retry` mapping
status takes precedence over relationship warnings, and member readback errors
remain visible in the execution result.

## Stable Mapping and Replan

Adding a searched user keeps the current Replan department in the new
preview, final review and execution request. Only the saved department
can use its stored display name when the department is absent. A different
destination must resolve by external ID during preview and fresh execution
preflight. Losing it invalidates the review before any operation or write.
Renaming the same department does not change its identity.

Replan keeps every existing Target's stable ID and original order. It may
change the reviewed member matrix and selected Target names/Accounts, and it may
append empty proposed Targets without Relay Group IDs. It does not remove,
replace, deactivate, or automatically reshuffle existing Target Groups.

When the selected Replan department already has a Mapping for the same
Provider and Platform, the confirmed operation merges the source Mapping into
that destination Mapping. Target Group IDs, reviewed member assignments,
Account intent, operation state, and source-department history are combined;
duplicate Groups and members are retained once. Released Relationship Operation
ownership records are rehomed to the destination before the source Mapping is
removed, so historical recovery evidence remains addressable.

For a department change, Preview and Confirm show both external IDs.
When merging, they include the destination Mapping ID, revision, retained
Groups and member assignments, and the combined roster. The reviewed
fingerprint binds both saved scopes, including the absence of a destination.
A different destination, a changed Mapping, unavailable department or Target,
active ownership, unverified or drifted membership, or shared assignments
blocks the change before any Operation or Relay write. This also applies to
department-only changes. It does not require the former department to remain
in the Directory. Rebind revalidates the requested department even when its
ID is unchanged. Editing a saved Mapping never substitutes a same-name ID.

A Replan with Relay effects acquires both existing Mappings before dispatch.
Promotion advances the surviving destination revision, releases the current
Operation and transfers history in the same transaction. Resume rechecks
the destination and uses the same merge. A legacy cross-department Operation
without reviewed destination evidence cannot Resume into a guessed target.
Restore remains available when all reviewed steps support reversal.

Verify the combined roster against the union of source and destination
Groups with fresh Relay facts before promotion, before Resume Preview or
replay, and after resumed steps. Only the exact reviewed subscription
pairs may be in transition before replay. The identity and subscription
collection for each affected member must still be present in the batch.
Before creating a retry attempt, and before dispatching a member write,
verify that the affected member's live batch and personal subscription
reads agree in the reviewed scope. A missing row, omitted or null collection,
or inconsistent membership cannot authorize a grant, Key move or removal.
A migration may have both subscriptions during the move, but must not lose
both. Unrelated groups remain outside this comparison.
The final check includes the original and surviving rosters and every
reviewed removal. Absence from the resulting roster is not evidence
that the old subscription is gone. A removed user still needs a complete
batch row. The batch and personal read must agree on all managed Groups
and any reviewed return Group after the last mutation. The original Target
must be absent even if a residual subscription is inactive. If a suspended
or expired record is already visible in the batch or personal read,
Resume Preview and Confirm report the member and group before starting an
attempt. Recovery never deletes that inactive record automatically. A reviewed
return subscription must be active even if it was already present and
required no grant. A Target-only removal can leave the user with no
subscriptions. A merge can leave the Mapping with no members.

After the final subscription write, the reviewed Key IDs must still belong
to the reviewed destination. A Target-only removal records their IDs on
the member step solely to check that they stayed on the original Target.
Verify these retained bindings during Resume Preview and Confirm, before a
new attempt, and again before deleting the subscription. A changed or
unverifiable binding stops the deletion. Unrelated or newly observed Keys
do not enter the reviewed set. An old member step with no recorded Key
IDs does not infer any from the current group.
No Key move is inferred. Resume checks completed target receipts before
retrying. A new conflicting subscription or a reversed Key binding after
verified completion stops promotion and cannot authorize another write.
Interrupted operations keep both owners and can be rechecked after correction.
A merge removal binds the reviewed subscription ID to the effects fingerprint
and immutable Operation. The adapter deletes that ID only. If the remaining
deletion cannot be matched to the same record, including a legacy operation
with no ID evidence, the operator must inspect it manually. A provably
completed deletion does not require another delete. Keep receiving
subscription and Key readback evidence even if a later source removal fails.

A reviewed last Account removal may deactivate
its empty Target. Changes in unrelated Groups do not block the merge. A change or an unavailable read prevents promotion. A dispatched
operation remains interrupted with both baselines held. Retry converges
verified effects without repeating successful writes. Restore does not
require a valid destination. A successful merge or Resume identifies the
surviving Mapping, retires the deleted source review, and focuses the
destination notice. Confirm separates the source-side count from the
combined count.

The selected count follows the checked roster, including retained members.
Source warnings identify the affected selected or unselected candidates.
A department selection without a matching Preview cannot be confirmed.

Opening Replan reconstructs the last confirmed `member_assignments` as the
zero-change Replan Baseline:

- Every Managed Mapping Member in the Replan Baseline starts selected in its
  assigned Target Group.
- Managed Mapping Members outside the current department remain in the baseline.
- Other eligible candidates remain visible with existing usage/ranking fields
  but start unselected, unassigned, and not recommended.
- Remaining Target capacity never selects or places another candidate.
- Relay-only unmanaged members start unselected; adoption remains explicit.

A saved Managed Mapping Member is evaluated against the expected Target before
new-candidate Migration Source eligibility. When the expected Target
subscription is active, leaving the Source is the healthy result of the prior
migration and produces neither the per-member Source warning nor the generic
no-eligible-member warning. This exception applies only to the saved roster;
newly reviewed migrations and removals that restore a saved Source still
require their reviewed Source relationship.

Replan also compares saved members with request-bound managed relationship
facts when that member has no unresolved legacy operation. A missing expected
Target subscription is managed relationship drift.
When legacy operation state identifies an exact API Key whose completed move
established the saved Target, that Key being absent from the expected Target is
also managed relationship drift. Replan keeps the saved member visible and
selected, reports the categorized drift, and blocks Confirm before any Relay
write. It does not infer ownership of unrelated API Keys when no exact reviewed
Key identity is available.

An unresolved legacy member operation remains under the existing retry
contract instead of being reclassified as static baseline drift. Phase 1 still
removes the inapplicable Source-candidate warning for that saved member; exact
directional retry containment is handled separately from baseline health.

Only explicit add, move, remove, target-only/source selection, or unmanaged
adoption changes the executable roster. Initial-mapping auto-placement does not
carry into Replan.

`Add group` appends a read-only proposed Target to Replan using the Template
Group's reviewed Account defaults and the same deterministic naming and
validation rules as initial Preview. Removing that unconfirmed proposed Target
deletes only the draft. Confirm duplicates the proposed Target inactive,
renames it, reconciles reviewed Accounts, activates it, applies explicitly
reviewed members, and appends the returned stable Group ID to the Mapping.
Creation state retains that ID across rename, Account, or activation failure so
retry never duplicates another Group. Existing Target retirement remains
outside this behavior.

If a Managed Mapping Member in the Replan Baseline has no current local-to-Relay
identity, the member remains visible in its Replan Roster with a safe warning.
The complete plan is non-executable, including otherwise valid edits. Explicit
removal cannot hide that blocker or silently delete the saved relationship while
identity remains unavailable.

When a Target Group in the Replan Baseline is absent from current Relay Group
facts, it is an Unavailable Replan Target. Replan preserves its stable ID,
original order, and Replan Roster. It supplies no replacement, relocation,
removal, resize, deactivation, or synthetic name. Rename controls are disabled
for that Target, and the complete plan is non-executable. When the Target
reappears, the Group relationship fingerprint changes and a fresh Preview is
required before normal Confirm.

Replan presents current and department-based names for every available managed
Target. Existing Target rename is opt-in per Target or through explicit Apply
All. Template and Migration Source Groups are outside the rename set. Rename-
only work uses the same Preview/fingerprint/Confirm/retry gate as member changes.

## Rebind

Rebind changes only the persisted mapping relationship. It requires explicit
confirmation and revalidates the department plus Template, Migration Source,
and Target IDs against the selected Platform before persistence. It performs no
background member move or Relay relationship rewrite. An active mapping
requires at least one Target. Rebind must keep every Target referenced by
a saved assignment, including when changing status. Restoring omitted
Target IDs is possible when live subscriptions match the assignments.

Rebind and Adopt Current check live member relationships and same-Provider,
same-Platform shared assignments before saving. Rebind checks both the old
and requested Target scope. Unknown or drifted membership, shared members,
a concurrently changed row or active Operation ownership prevents the
maintenance update. Sharing a Target ID alone does not imply shared members.
Expanding the Target scope also requires complete subscription collections
for unassigned identities, which might belong to the additional groups.

If a saved department is absent from the current Directory snapshot, mapping
reads preserve the relationship, mark it unavailable, and offer same-Platform
departments as explicit Rebind choices. A department already used by another
Mapping remains selectable for Replan merge when it is the intended destination.

## Account Relationships

Relay owns the Account relationships. Opening or reloading a plan for an
existing Target, initialized or not, takes the Target's plan Accounts from the
current same-Platform Relay bindings, including unschedulable Accounts, listed
in Relay priority order. Mapping reads (list, detail, adopt, save-desired, and
the Execute result) present an initialized mapping's desired Account pool as
those same bindings, so a saved pool never diverges from Relay and Account
membership never produces a drift difference or a counted change. The saved
row itself is realigned the next time a Confirm persists the mapping; reads do
not write it.

A saved desired pool that names other Accounts than Relay binds no longer takes
effect. An absent saved pool produces no warning. The pool read reports a
conflicting saved pool as `saved_desired_ignored`, and the read-only
Account panel states once that those saved Accounts no longer apply instead of
dropping them silently. `PUT /admin/relay-planning/mappings/:id/accounts`
remains for API compatibility: it still validates and stores the pool, but that
stored pool affects neither plan opening, change counts, drift, nor the
execution plan. Account edits are made in the plan (dragging, adding, or
removing Accounts in the group tree), and Confirm writes only those edits.

An existing mapping with uninitialized Account management displays current
same-Platform relationships without treating missing desired state as a removal
instruction. Explicit `Adopt Current` persists the current Account IDs as
desired local state at the reviewed priority and performs no Relay write.

`Account.PlanType` is the one field the relationship read takes out of the
credential blob; every other credential and provider-private field stays
unrepresented on that path. It is a plan-tier label for display only and never
infers compatibility, capability, or schedulability.

### Administrator account comparison and copy

The 「账号配置」 tab of `/admin/relay-accounts` reads the safe Account fields,
membership, `credentials.model_mapping` and thirteen allow-listed `extra` keys
from the same paged Relay account response. `credentials.plan_type` remains a
display field. [ADR 0004](../adr/0004-allow-listed-account-configuration.md)
defines the read and write boundaries.

Ordinary Platforms use the native account filter. Composite is a Group
platform. The server resolves current active Composite Group IDs and scans the
provider's account pages without a native platform filter. It returns each
account bound to one or more of those IDs once, retaining its native platform
and full ordered memberships. The group filter narrows the target list only.
Accounts on other native platforms remain visible in Composite but cannot be
compared or selected against the baseline. Apply rechecks the baseline and
every target in the requested scope and on the same native platform before
writing. This rule is local to account configuration. Planning, usage and
quota sweep scopes are unchanged.

The same read also carries each account's cached reset-credit count for the copy
page to display and filter by. That count is projected on its own field, clamped
to the credits that have not expired, and stays outside the allow-list: it is
never compared against the baseline, never written to an account, and never
stored. The display-only `reset_credit_expiries` list lets an open page
update the count and its filter when a credit expires. If expiry removes a
selected target from the filter, the page deselects that target and closes
confirmation. Clearing the filter cannot restore the old selection. A missing snapshot
or a positive count without any verifiable expiry stays unknown.

Comparison reads a key at the provider's own default as equal whether an account
stores it or omits it. Six allow-listed keys carry such a default: the
auto-reset quintet, which Sub2API persists only for OAuth accounts and reads as
disabled with 0/1 thresholds and a ten-minute expiry lead when absent, and
`openai_compact_mode`, which defaults to `auto`, which Sub2API's own form deletes
rather than stores, and which its bulk update materialises on OAuth accounts even
when the applied configuration never sent it. The 5h threshold defaults to 0,
which disables that window, and the expiry auto-use switch is independent of the
threshold switch. Comparing raw presence would report a copy that did converge as
deviating from its baseline, and would report as missing configuration that no
copy could ever converge.

The two window thresholds have no effect while `auto_reset_credit_enabled` is
off, and Sub2API reads that one switch for both windows. Comparison therefore
reports a window threshold only when both the baseline and the target store the
switch as enabled; while either side has it off, the stored thresholds are inert
and neither missing, differing, nor additional. The switch itself is still
compared, so a target that has it on remains a reported difference. A copy from a
baseline whose switch is off writes the provider threshold defaults (5h 0, 7d 1)
rather than the baseline's stored values, so the copy does not materialise a
threshold nothing reads — in particular the legacy 100% 5h value that predates the
0 default. The baseline's stored shape is never rewritten; the normalization
applies to the copied payload only.

An administrator may also exclude any allow-listed
key from one comparison-and-copy run; excluded keys are neither reported as
deviating nor written, and the exclusion is per-run input rather than persisted
state.

Group copying is off by default. The administrator may select 「复制分组关系」
alongside settings or use 「仅复制分组」 to exclude all settings at once.
A baseline with no settings still offers the group checkbox. Toggling it
leaves the individual setting selections unchanged. The page disables copying
when neither settings nor groups are selected.
The comparison and apply endpoints take the same `copy_groups` and
`groups_only` flags. With groups selected, a membership or priority-order
difference appears as `group_ids` even when settings match. Groups-only
comparison ignores all settings. Excluding every baseline setting while
copying groups has the same effect.

Confirmation shows the ordered destination and the additions and removals for
each selected account. It warns when an ungrouped baseline would clear all
memberships. Apply takes up to 100 unique targets. For a group copy,
`expected_group_ids` must echo the ordered IDs for the baseline and each target.
Missing or changed memberships reject the batch before mutation with HTTP 409
and require a fresh review. A baseline that has left Composite also returns
HTTP 409 on list or apply when group copying is off. The page clears that
baseline and loads the remaining accounts without retrying the write.
Other validation errors (HTTP 422) keep the current baseline. A failed
comparison or submission closes confirmation and clears the target selection.
After a submission error the page reads the accounts again because the
upstream write may have completed before verification failed. It never
resubmits the copy, including after an HTTP 401. Reloading retains the chosen copy mode and excluded
settings even while the list is empty. The server derives the
destination from the fresh baseline. The single Relay bulk update omits
`group_ids` for settings-only
copies, sends the complete ordered list for a replacement, and sends an
explicit empty list to clear groups. A groups-only write omits both
`credentials` and `extra`. Each target's result follows a fresh read of the
selected fields and group order. A partial update can leave applied changes in
place. The provider does not lock the period between review and write, so
the read-back is essential. No automatic rollback or retry runs.

The copy page accepts comparison results, errors, and loading completion only
from the current comparison attempt. Changing provider, Platform, baseline,
excluded keys, or group copy mode invalidates the old comparison, selected
targets, and pending confirmation, including resets that start no new read.
Target selection and copy
confirmation wait for the current comparison to finish. A submitted copy keeps
its original context: if that context is replaced or the page is left, its late
result or failure cannot overwrite the new view or trigger a refresh there. This
UI invalidation does not cancel, retry, or reverse the upstream copy.

### Account edits in a plan

Account edits in a plan are applied only through Confirm. Preview edits are
reviewed intent, not an immediate Relay or local write. Confirm compares the
reviewed pool with the bindings Relay holds at execution and writes only the
Accounts whose membership differs; an Account bound on both sides is left with
the priority and other bindings Relay already holds. Reconciliation changes
only the selected Target relationship and preserves every unrelated
Account-to-Group binding. It re-reads current Account
relationships before mutation so the same Account may be safely reused by
multiple Targets.

Accounts sharing a Target carry no scheduling preference over each other, so
every managed Account relationship is reviewed and stored at priority 1. An
administrator edit changes Target membership, not an ordering; AI Efficiency no
longer emits or compares a per-Account sequence, and a reviewed pool of several
Accounts needs the same single position for each of them. An explicit empty
Account list removes that Target's remaining Account bindings and makes it
inactive, but only when the reviewed plan leaves that Target without members.
A Target-local Account failure is kept as retry state while other Targets may
continue after the complete preflight has passed.

A Target that still has members after the reviewed plan, whether they stay or
move in, must keep at least one Account. Count active Relay subscriptions,
including secondary memberships and Relay-only subscribers, once per Relay user
and Target. Subtract only reviewed cancellations and include new assignments.
When an Account-reviewed Replan leaves
such a Target with no Account, Preview adds the Target to
`account_pool_blockers` (Target index and ID, member count, reason) and a
matching warning. Replan Confirm rejects the plan with `409` and
`error_code: account_pool_blocked` before any Relay write: no Relationship
Operation is created, no Account is unbound, and no Group is deactivated. The
browser shows the reason in the confirmation dialog and disables Confirm,
including when a pending cross-Mapping member or Account change is what empties
the pool. Emptying a pool stays allowed when the same reviewed plan moves or
removes every member of that Target, in which case Confirm unbinds its Accounts
and deactivates it. A Mapping that has not reviewed Accounts is not checked. A Target that Relay
already holds without any Account and that the operator did not edit is left
unchanged: Confirm writes no Group status for it. The informational
`no_accounts` status on an empty Group does not interrupt unrelated writes.

If the directory omits a subscription collection or returns null, Preview
and fresh Confirm block removing the final Account even when no member is
visible. A zero known count with a blocker means membership is unverified.
An explicit empty collection remains a valid observation. An unchanged
empty pool and changes that leave an Account bound do not require this proof.

After an interrupted removal of a last Account, Resume verifies deactivation.
Recovery Preview and Resume check the current directory before retrying a
status change. Incomplete subscription collections and missing identities
for any reviewed Target assignment or member step prevent the retry.
A status retry requires an originally active, still active Group with no
bindings or subscribers. It reads the status back before completing. Missing
baseline status or conflicting facts require manual review. Restore does not
automatically reactivate an inactive Group.

Relay priorities are one positional ordering across every Group bound to an
Account, so the Target Group's position is decided together with the Account's
other Groups rather than by a per-Target number. A write therefore binds the
relationship at the first position and leaves unrelated bindings behind it in
order. A removal passes no reviewed priority and drops the binding. Only an added
binding is written at that first position: the reviewed priority 1 recorded on
each managed Account step describes the added binding and is never applied to
an Account the operator left bound.

Durable Account steps record the same membership semantics. An `add` step
expects priority 1 and a `remove` step expects priority 0 on the target side,
with the observed baseline priority kept for Restore and audit. Convergence of
`add` and `remove` steps, at the closing readback of Confirm and in Resume and
Restore, compares membership only: an Account that already is, or is not, bound
to the Target is left unwritten, so a removal is never bound back and an
existing Account is never reordered. Resume reads the target side of a `remove`
step as 0 whatever an older Operation stored, so an interrupted removal recorded
before this rule does not bind the Account back. Steps with any other action keep
the exact priority comparison.

Group-configuration compatibility is shown only when the Provider exposes a
privacy-safe fact. AI Efficiency does not infer compatibility from credentials,
private Account configuration, status, or schedulability.

## Warning and Alignment Display References

Mapping reads, Preview, and maintenance responses name every referenced Group,
Account, local user, Relay user, and Department as
`<authoritative ID> (<display label>)` whenever the same read that produced the
message supplied a label:

- Group: the Relay Group name;
- Account: the Relay Account name;
- local user: the local user email, otherwise the local user name;
- Relay user: the Relay user email, otherwise the Relay user name;
- Department: the Mapping's stored department name.

The ID remains authoritative. The label is a display snapshot resolved from the
same request: it never enters identity comparison, Mapping Alignment, Confirm
validation, or the relationship fingerprint. When no label is available — for
example a target Group the Provider no longer returns — the message keeps the
bare ID, and an unrecognized message is displayed verbatim instead of hidden.

Account relationships produce no Mapping Alignment difference: Relay owns them,
so the observed bindings are the plan Accounts. Account advisories (a Target
holding multiple Accounts, one Account reused across Targets) describe the Relay
bindings and stay warnings. Callers that already hold the current Account
relationships — mapping list, mapping read, execute, adopt, and save-desired —
emit the same advisories, so maintenance responses do not depend on a later
list refresh. Member relationship drift is unchanged.

## Member Relationship Operations

A source-backed addition ensures the Target subscription, moves eligible
AI Efficiency-managed API Keys from the reviewed Source to the Target, and
removes the Source subscription. A target-only addition ensures only the Target
subscription. Every new subscription assigned by this workflow uses 365 days.
Once an API-Key ID enters the frozen reviewed movement set, execution uses that
exact set even if a Key becomes inactive. Initial Confirm reads every reviewed
Key after binding and verifies its actual Target Group before removing the
Source subscription or promoting the Mapping baseline. A missing Key, failed
readback, or Key still outside the reviewed Target interrupts the Relationship
Operation and leaves the prior baseline authoritative.

Replan Preview exposes one relationship disposition for every local candidate:
`retained` means the saved Target and observed active Target agree;
`target_only` means a selected new candidate will receive only the Target
subscription; `migration` means the selected candidate has a reviewed Source;
`available` means the candidate remains unassigned but can be selected; and
`excluded` means the candidate cannot currently be assigned. A retained member
is not presented as a new Source or Target operation, even when it no longer
belongs to its historical Migration Source. The accompanying `can_retain` fact
is authoritative across browser edits: it is true only when the saved Target is
observed and neither relationship unavailability nor member retry state blocks
retention. Because retention performs no Source or API Key migration, retained
members omit Source-membership and missing-migratable-Key warnings; those
warnings remain available for reviewed migration candidates. A historically
reviewed API Key that is currently inactive no longer
blocks retention. A reviewed Key that is still active but moved away from the
saved Target, or whose current relationship cannot be found, remains fail-closed
managed relationship drift. Relationship fingerprints include the current Key
status so an active/inactive transition invalidates an older Preview.

An explicit Managed Mapping Member removal deletes the desired assignment
immediately in reviewed state:

- With a saved Source, execution reuses an already-active Source subscription
  or restores it, moves eligible Keys still bound to the reviewed Target back
  to the Source, and removes the Target subscription.
- With an explicitly reviewed Target-only destination, execution removes only
  the Target subscription and invents no Source or Key move.
- A legacy Managed Mapping Member with no saved per-member Source provenance
  remains non-executable until the administrator selects a same-Platform Source
  or explicitly selects Target only. Template and managed Target Groups are not
  valid removal Sources.
- Unrelated subscriptions, API Keys, Groups, Accounts, and members remain
  unchanged.

The reviewed removal destination travels through Preview, fingerprint,
Confirm, execution, readback, and retry. Missing provenance never silently
defaults to Target only; only an explicit zero value means Target only. A
pending removal retry locks its reviewed destination. Changing Source or
switching to Target only requires a new removal operation after that retry is
resolved. A provenance-free legacy retry may show its removal intent in a
read-only plan, but cannot invent subscription/Key effects or execute before
destination review.

Only eligible Keys that are active at review time enter a removal operation.
Their IDs remain part of retry fingerprint/readback even if a later Relay
change moves or deactivates them. Keys already inactive when reviewed stay
outside the operation and are never moved.

After removal writes, one fresh provider-wide subscription snapshot plus
affected-user API-Key readback must prove: saved Source active when applicable,
Target subscription absent, and each reviewed eligible Key on its expected
Group. Missing or mismatched readback keeps the removal `needs_retry`; it does
not restore the deleted desired assignment or repeat a step already proven
successful.

`Move Here` transfers a member from one explicit same-Provider,
same-Platform mapping. `Add Additionally` preserves the old mapping,
subscription, and API-Key bindings and adds only the new Target subscription.
Department drift never triggers either action automatically.

### Reviewed member Source decides every Relay write

A member joining or moving Target is migrated only from the Source group the
administrator reviewed for that member in `member_sources`. A positive Source
cancels that Source subscription and moves the reviewed active Keys bound to it.
`0` means join only: the Target subscription is ensured, the Source
subscription stays active, no Key is moved, and no Source or Key step is
recorded. Relay's current subscription state never promotes a join-only member
to a migration, and the Mapping's default Source group is not a fallback for a
member whose reviewed Source is `0`. Execution derives each member's migration
source from the same plan the reviewer confirmed, so Preview, durable steps,
Relay writes, and readback describe one effect set.

Every subscription addition, subscription cancellation, and Key move in that
effect set is a durable Operation step (`subscription` and `api_keys`
relationship types, with the frozen reviewed Key IDs), so readback, retry, and
Restore cover them.

Persisting a Replan updates `member_sources` only for members the plan newly
places or moves. A member who stays on the same Target keeps the Source already
recorded for them, even after Relay no longer lists that Source subscription;
a member outside the plan loses nothing it did not touch. Opening a Mapping with
no change stays a zero-change Replan under the same rule.

In the tree workbench, a member dragged from the unassigned tray into a Group
is labeled in Confirm as migrating from its Source group (naming the
subscription cancellation and Key count) or as join only, and the reviewer can
switch between the two when the member has that Source subscription. A new
preview must succeed before the reviewer can confirm a changed choice.

Relay-only unmanaged members contribute observed usage to Target capacity but
are absent from renewal and Replan Rosters. Explicit adoption ensures only the
Target subscription (without renewing an existing one), creates the persisted Managed Mapping Member relationship,
and never removes a source subscription or moves an API Key.

A member added by search from another managed Mapping during creation can
join additionally only. The source Mapping and Keys stay in place. Moving
between managed Mappings requires a Replan on an existing destination so both
Mappings can be locked and updated together.

## Relationship-Bound Confirm

Every Preview returns an opaque versioned SHA-256 relationship fingerprint.
The current fingerprint carries separate canonical hashes for:

- the reviewed durable steps, including Source choices and frozen Key IDs;
- Group identity, Platform, and reviewed names;
- current/saved Account IDs and priorities;
- mapping and persisted retry state;
- local-to-Relay user identity;
- subscription Group/status relationships;
- active executable API-Key ID/Group bindings, plus current status and Group
  facts for historically reviewed Keys.

Credentials, API-Key values, private Account configuration, and raw Provider
payloads are excluded. Usage, rank, cost, request volume, candidate department
display, and freshness are advisory and also excluded; refreshing only
advisory values does not invalidate Confirm.

Confirm must send the fingerprint from the exact plan under review. Before the
first Relay or mapping write, the backend rebuilds the complete relationship
snapshot and revalidates Provider, Platform, Groups, Targets, members, Accounts,
subscriptions, API Keys, names, and unavailable blockers.

Every Preview also returns `effects_fingerprint`, a hash of every durable step
the plan will write to Relay (member, subscription, API Key, Account, and Group
steps with their Source and Target Groups and reviewed Key IDs). Confirm sends
it as `expected_effects_fingerprint`. When the plan rebuilt for execution makes
a different set of writes than the preview the administrator reviewed, execution
returns HTTP 409 `stale_relay_plan` with the refreshed plan before any Relay,
mapping, or Operation write. A request without the field keeps relying on the
relationship fingerprint, which also binds the reviewed steps.

The tree and list Confirm dialogs list every write: subscription additions,
subscription cancellations, and API-Key moves. When there are no cancellations
or Key moves they say so explicitly.

A missing fingerprint is rejected. Any changed/invalid relationship returns
HTTP 409 `stale_relay_plan` with safe difference categories and, when possible,
a refreshed plan. This path performs no Relay, mapping, or retry-state write.
The administrator must review and explicitly Confirm again.

## Execution, Persistence, and Retry

After a complete preflight passes, execution may record per-Target/member
upstream failures as `needs_retry`; those failures are not relabeled as stale.

A new Target from either initial Preview or Replan is duplicated inactive from
the Template, renamed, reconciled to the reviewed Account pool, activated, and
only then receives members. Creation state records the stable new Group ID so
retry cannot duplicate another Group.
A rename/activation failure blocks later work for that new Target. Existing-
Target rename failure is an independent retryable step and does not suppress
reviewed Account/member steps.

Each mapping stores bounded `operation_state` for the operation key and
Target/member/adopted-user steps, including status, source/previous Target, and
safe error text. Replan restores unfinished explicit removal/move intent and the
actual previous Target needed for API-Key retry. Successful steps are not
submitted again; unresolved steps use a fresh Preview fingerprint and explicit
Confirm.

While a legacy operation is unresolved, its versioned intent binds the Mapping,
Provider and Platform, Target identity and reviewed name, Account IDs and
priorities, member action, local and Relay identities, Source and Target IDs,
the frozen reviewed API-Key ID set, and the expected relationship result. The
API-Key set is frozen before dispatch and preserves an explicit empty set, so a
retry never discovers and mutates a newly created Key. A retry may continue
only when that complete reviewed direction matches. Reverse or edited intent is
rejected as non-retryable `legacy_operation_conflict` before any Relay write;
older `needs_retry` state without complete identity is likewise blocked for
manual intervention rather than guessed.

Each completed member step also stores its exact identity. Reuse requires both
that identity and fresh request-bound Relay readback proving the expected Target
subscription, Source removal, and reviewed API-Key bindings. State that merely
says `succeeded` cannot override contradictory readback. A reviewed Key that is
missing or observed on neither the reviewed Source nor Target stops recovery as
`readback_mismatch` before another write. Adopt Accounts, saved
Account edits, Rebind, and Mapping Renewal Confirm remain blocked while the
legacy operation is unresolved. This is Phase 1 containment only: it does not
provide Restore, an event history, or the durable Relationship Operation model.

The current UI presents unresolved legacy state as either `Continue exact
operation` when complete intent and step identities exist, or `Manual
intervention required` when they do not. Exact continuation opens the saved
review read-only: member, Account, rename, Rebind, renewal, and search/edit
controls are disabled while explicit Confirm remains available for the unchanged
direction. Manual-intervention state exposes no Confirm path. Neither state
renders a Restore command or claims the Phase 2 lifecycle model.

The PostgreSQL schema now provides independent `relationship_operations`,
affected-Mapping ownership, immutable directional steps, and attempt records.
Each Mapping also has a monotonic `baseline_revision`, defaulting existing and
new rows to revision 1. Active ownership is partial-unique by Mapping, so the
storage layer can represent at most one non-terminal owner while retaining
released historical ownership. Snapshots, fingerprints, directional identity,
reviewed resources, supported directions, and attempt direction are stored
independently from legacy `operation_state`.

Confirm now creates the Operation, every affected-Mapping ownership row, the
complete immutable step graph, and the initial attempt in one local transaction
before resolving the Relay provider or issuing a Relay write. An ordinary
Confirm cannot acquire any Mapping already owned by a non-terminal Operation;
other Mappings remain independently available. A successful execution promotes
all affected Mapping baselines with revision compare-and-swap and releases
ownership atomically with the terminal Operation and attempt evidence.

After dispatch, incomplete execution retains active ownership and records an
interrupted Operation without changing captured Mapping fields or revisions.
Steps whose effects have request-bound proof retain `readback_verified` evidence;
other dispatched steps remain unknown rather than being guessed or replayed by
another ordinary Confirm.

Initial Confirm converges every immutable Step through the same resource-level
readback used by recovery before it may promote a Mapping baseline. Group,
Account relationship, subscription, and API-Key Steps store evidence specific
to the reviewed resource; the Managed Mapping Member Step stores its exact
directional identity while its external effects are proven by the corresponding
subscription and API-Key Steps. Terminal completion rejects any remaining
planned, dispatched, or failed Step instead of relabeling it as verified.
Baseline promotion, terminal Operation and attempt evidence, and ownership
release commit in one PostgreSQL transaction. Any readback or terminal-write
failure leaves the prior baseline authoritative and the Operation recoverable.

The recovery service now creates an independent Resume or Restore attempt and
converges each immutable effect through fresh Relay readback. Before any recovery
mutation it verifies every referenced Group, Account, and frozen reviewed API Key;
an exact missing resource transitions the Operation, attempt, and affected step to
`blocked_external` without another write or replacement. Transient provider errors
leave the Operation interrupted. Existing Target rename, reviewed Account
add/remove/priority, member subscription, and frozen API-Key movements support
both directions. New Group creation remains Resume-only. Reviewed API-Key IDs are
stored as a sorted immutable set, including an explicit empty set, and unrelated
subscriptions, API Keys, and Account bindings are never selected for mutation.

Only complete target readback promotes every affected Mapping revision and closes
Resume as `applied`; promotion, terminal attempt evidence, and ownership release
commit in one local transaction. Complete baseline readback closes Restore as
`restored` while leaving every Mapping baseline and revision unchanged.

Affected Mapping ownership is acquired in ascending Mapping ID order. Concurrent
Operations therefore either own their complete affected set or fail before a
Relay mutation; unrelated Mappings remain writable. Promotion updates every
owned Mapping in one PostgreSQL transaction. On restart, if every owned Mapping
is still at its captured revision, recovery performs the normal promotion. If
every owned Mapping is exactly at captured revision plus one and its persisted
relationships exactly equal the reviewed Target, recovery closes only the
missing terminal attempt and ownership evidence. Mixed revisions, later
revisions, or mismatched persisted relationships fail closed instead of applying
a second promotion or accepting ambiguous state.

Mapping list reads expose Alignment as `aligned`, `drifted`, `operating` or
`unknown`. The additive `alignment_issues` field includes kind, affected
group IDs, an optional local member ID and an explanation. An extra
subscription marks only the additional group. A missing subscription marks
its expected group. A misplaced subscription marks both involved groups as
one difference. Mapping-wide problems stay at department level. The original
`alignment_differences` strings remain available for list clients.

Full and summary mapping lists include optional `shared_member_ids` in
ascending order. These are local users assigned to multiple mappings on
the same provider and platform. Each mapping still compares subscriptions
with its own target groups. Sharing by itself does not contribute an
alignment issue. The tree shows the saved locations under 多方案成员.
Locating a member expands their rows without changing the selected plan.
A real difference shows 关系漂移 and a separate 修复 button. A blocked-only
repair review explains the blockers without selection controls or a submission action.

For a managed identity whose batch row omits `subscriptions` or returns
null, the list identifies the member in `unknown_subscription_member_ids`
and marks the saved group as 订阅未知. This is not a missing subscription.
Alignment is unknown in the absence of another difference or Operation.
Known differences on other rows remain visible. Repair blocks the unknown
member. An explicit empty array still contributes a missing Target and
repair checks personal facts before authorizing an addition. Renewal keeps
its independent personal lookup. The list uses the batch only. The raw
relationship cache distinguishes unavailable and empty collections.

Shared assignments retain the existing transfer, account adoption and
department rebinding restrictions. Renewal and repair still check ownership
independently before writing. The renewal preview lists subscriptions
outside the expected target as other subscriptions, since some can belong
to a different plan or platform.

Fact interpretation assigns advisory versus difference before rendering the
message; changing explanatory wording does not change Alignment. Existing
emitted unavailable-read differences remain safe, and active Operation ownership
takes precedence as `operating`. These list reads remain read-only; individual
Mapping reads retain their existing separate projection. The Operation read surface exposes only lifecycle,
supported directions, affected Mapping IDs, attempt count, immutable step
summaries, reviewed resource IDs, and a safe external blocker. Recovery Preview
performs fresh Relay readback without mutation and binds the reviewed direction,
every affected baseline revision, safe observed facts, and blocker state into a
relationship fingerprint. Recovery Confirm requires that exact Operation,
direction, revision map, and fingerprint; changed facts return categorized HTTP
409 with the current Preview before any write.

The Relay Planning UI displays Alignment separately from Operation Lifecycle.
Operation polling can replace the facts under an open review. A stale or
locked Rebind keeps its inputs and explains why Confirm is unavailable.
Replan, repair and recovery check current ownership before submitting.
After a page closes or the browser session owner changes, a late response
cannot display a notification, refresh the next session's data, or redirect
its user. Token rotation for the same session preserves the pending action.
Renewal excludes newly shared members from retry and cannot submit while
a newly shared member is selected.
Operating Mappings remain locked. An unowned drifted Mapping can open a separate
subscription repair review. Ordinary Replan remains a local draft. A known
member or group issue still allows renewal review for unaffected members.
An unknown baseline or a mapping-wide issue disables the renewal command.
Account adoption and rebinding stay locked on drift. Active Operations provide distinct `Continue
to Target` and `Restore Baseline` review commands only when supported. Resume-only
effects are disclosed. `blocked_external` shows the exact safe resource type and
ID with no recovery or generic retry command. Legacy compatibility state remains
explicitly labeled and retains its Phase 1 exact-continuation behavior.

The admin-only legacy migration audit reports safe Mapping IDs and counts for
aligned, reconstructible-candidate, ambiguous, and already-owned rows without
writing local or Relay state. Apply requires the authenticated administrator and
reuses the current read-only Replan reconstruction, full legacy intent hash,
per-member step identity, frozen reviewed API-Key set, and fresh Relay readback.
Only an exact member-only retry becomes an interrupted Resume-only Relationship
Operation. Its reconstructed baseline follows the proven Source/Target direction,
and its immutable steps retain exact reviewed resources. Aligned rows remain at
baseline revision 1 with no synthetic Operation history.

Missing or mismatched intent/step identity, missing frozen resources, malformed
state, unsupported Group/Account/adoption effects, and cross-Mapping/additional
ownership are never guessed. Apply creates a `blocked_external` manual-review
owner with a safe category and no supported recovery direction. Migration never
changes the Mapping's legacy `operation_state`, never copies raw provider errors
or credentials into its report, and performs no Relay mutation. New recovery
attempts use the durable model rather than merging into legacy JSON. Deterministic
cross-restart delivery tests cover every managed write boundary, dropped-response
readback, direction-isolated attempts, stable cross-Mapping ownership, and atomic
multi-Mapping promotion.

Destination and source mapping changes commit in one local transaction. A local
persistence failure rolls back every affected mapping and returns structured
`failed`, `rolled_back`, and `skipped` results rather than a half-saved transfer.
`operation_state` is current retry state, not an audit event stream.

## Repairing managed subscriptions

The admin tree reads `POST /mappings/:id/repair/preview` under the Relay
Planning API. The server reads the saved mapping, current groups, bindings,
active subscriptions and relevant Key IDs. The response identifies additions,
extra subscriptions, wrong groups and blockers. Unmanaged users and unrelated
groups never become repair targets. No item starts selected. Starting a repair
opens the final review. Closing it writes nothing and leaves local edits intact.

A group action scopes selectable rows to that source or a missing target.
It preserves the server's whole-mapping fingerprint and identifies blockers
even when identity checks failed before a source was determined. Opening
this action leaves the current plan selection unchanged. Failed preview
reads identify the collection that failed and offer a read-only retry.
An uncertain execution requires reconciliation before another action.

Only explicit confirmation calls `POST /mappings/:id/repair/execute` with
the reviewed fingerprint, nonempty item IDs and an operation key. The server
recomputes the items without consulting a client target. Stale reviews return
409 before dispatch. Disabled or ambiguous identities, shared groups,
non-active subscriptions, conflicting assignments and an empty managed target
account pool cannot be repaired automatically. Service-side checks also run
when resuming. A change after dispatch can interrupt a partial repair.

One durable operation owns the mapping. Only a missing target receives a
365-day subscription. An existing target is preserved without renewal.
Selected source Keys move by exact ID after the target is verified. Source
removal uses the reviewed subscription ID after Key readback. An unselected
extra subscription is left alone. The operation never rewrites the saved
assignments, sources, baseline revision or account bindings. Resume uses the
original selection, observed target and immutable steps. Deletion cannot
restore an original subscription ID or its usage history, so repair is
resume-only. Changed dependencies require a new review or manual inspection.

After confirmation the tree reloads server facts. The mapping may still
have differences if the operator selected only some items. Failure to read
the current state keeps a visible message and a read-only refresh action.

## Mapping Renewal

`Renew Subscriptions` is an explicit read-only Preview plus final Confirm. It
preselects only eligible managed members. Relay-only members remain outside
scope until adopted. The term defaults to 365 days, is
editable for the current operation, and is not persisted as mapping
configuration.

The batch directory can omit expired or suspended subscriptions. For each
verified member whose target is absent, AE checks the personal subscription
listing with up to four concurrent reads. A failed lookup blocks that member
as unknown. An expired status with a future expiry also blocks renewal.
AE never turns a read failure into a missing subscription.

An active subscription extends from its expiry. An expired subscription
restarts at execution time. A missing target requires a separate repair.
Suspension, conflicting ownership, duplicate subscriptions, an additional
active subscription in the mapping, an unavailable group or an unverifiable
identity or expiry blocks the affected member. Preview exposes a
`blocked_reason` and the UI excludes that member from selection. Renewal
never creates, removes or moves a subscription or Key.

Confirm obtains fresh relationships, verifies the fingerprint and reviewed
IDs, then rechecks mapping revision and ownership before dispatch. The
service rejects overlapping confirmations for the same mapping within a
process. Writes run with bounded concurrency and keep deterministic result
order. A fresh readback follows the writes. An explicit retry reuses the
per-member operation keys and sends only failed members whose Relay user,
subscription and target group still match the original receipt. The server
checks each supplied ID. Older requests can omit these additional IDs.
A missing or ambiguous receipt permits only readback in the current drawer.

Renewal is synchronous and returns per-member `succeeded`, `skipped`, or
`failed`. It creates no background job or renewal-history entity. Closing the
result view ends that operation; a later renewal starts from a new Preview.

## Read and Privacy Boundaries

Preview/Replan use one request-scoped provider-wide identity/subscription
snapshot for candidate validation, Managed Mapping Member and Relay-only
unmanaged membership, effects, retry, and fingerprint construction. Group and
Account collections load once; each relevant user's API Keys load at most once.
Directory facts are resolved once per mapping-list request. Provider Group,
relationship, and Account facts are reconstructible upstream snapshots and may
be served from a cross-request read cache (5 minutes for Groups, 2 minutes for
relationships and Accounts). An explicit `refresh=true` mapping-list request
invalidates those facts before reading. The mapping list and Preview/Replan may use that
cache; confirmation and execution force fresh upstream reads, validate the
relationship fingerprint, and invalidate the cached facts after writes. Cached
facts never authorize a write.

The full mapping list begins Provider Group, relationship, Account, and Directory
reads concurrently; upstream read count scales with Relay pagination and
Provider/Platform count, not managed-mapping count. Provider-wide usage that
feeds only the global Token rank remains advisory and may use a valid Team Usage
prewarm full hit. When the Provider exposes per-user Group usage, Preview reads
global usage concurrently with bounded candidate workers. Each candidate may
start its Group usage and hourly trend reads once its own relationships and the
global usage are ready. All candidates use the UTC instant captured after the
global read and ranking for those windows. Providers without Group usage use
global usage for candidate costs and load it before building candidates.
Full execution loads global usage before reading candidate relationships live.
The tree requests the optional `omit_global_rank` projection on Replan,
including the review, cross-mapping transfers and execution. For an active Mapping without an active Relationship Operation and with
per-user Group usage, Replan skips the provider-wide stats and trend used only
for the list's Token rank, and marks the response `global_rank_omitted`. It
captures one UTC time after selecting the candidates and before building their
relationships or usage. All scoped costs, including unmanaged members, use its
30-day date window and hourly peaks apply its completed-hour cutoff. A resolved
prefetch is reusable only while its mapping revision and eligibility match.
The tree always requests a fresh review before confirmation. Execution also
requires explicit assignments and both the reviewed relationship and effect
fingerprints to omit the rank. List views, retries, active operations and
uncertain ownership keep the full path. Providers without per-user Group
usage retain the aggregate usage read needed for candidate costs.

ExecuteReplan uses one live Group collection and one live Account collection
for both the Mapping details and the preflight. The collections belong to the
same Provider and Platform as the Mapping. Every Confirm still checks fresh
relationships, active API Keys, and the reviewed effects before it writes.
Independent pre-write binding checks and post-write verification remain in
place.

Per-candidate Platform-scoped cost, Token totals, request
counts, and the peak-hour request rate use the Provider's per-user Group usage
and hourly trend reads, add one bounded read per candidate inside the existing
candidate worker fan-out, and never change relationship authority or the
fingerprint.

All Relay reads/writes remain behind `relay.Provider` capabilities and HTTP.
There is no direct sub2api database coupling. Fingerprints, persisted state,
logs, errors, and UI exclude credentials, API-Key values, private Account
configuration, and raw upstream payloads.

Current callers retain their implemented Provider capability grouping and
fallback ownership. `relay.Provider` remains capability-level rather than a
workflow-level facade.

## Representative group planning

The authenticated `/relay-planning` page opens the directly represented
groups from the AE account's current Directory grants. The selected group
shows its saved planned roster and its observed account pool separately.
The roster includes only the assigned user ID and username for that target.
The administrator workbench and its routes retain administrator access.

A representative can review and confirm a new name for one active Relay group
in their scope. The reviewed fingerprint binds the actor, provider version,
Mapping revision, exact group, current name, and proposed name. AE rechecks
the scope and the current group after acquiring Mapping operation ownership.
Confirmation sends only a name update using the existing Relay connection
and reads back the result. An interrupted confirmation holds its Mapping
until administrator recovery. That recovery checks the original Provider
configuration, the reviewed group and both names. It leaves every account,
assignment, subscription and API Key in place.

When `relay.representative_first_join_enabled` is on, the group plan accepts
an exact AE employee email or local user ID in
`/user/relay-accounts/groups/:group_id/plan/first-join/preview`. The
representative may confirm an eligible employee in the directly represented
target. A positive saved member assignment in any AE mapping counts, across
providers, platforms and departments. A pending member operation also blocks
admission, including a failed historical member effect recorded only on a
Mapping. An applied Resume with released ownership and verified evidence for
the same historical operation and member intent supersedes its failed marker
for eligibility. It preserves the original evidence. Lookup gives one
unavailable response for missing, already assigned,
pending or ambiguously linked identities. Representative and administrator
planning admissions acquire transaction locks on affected AE users in ID order.
The retry actions and source provenance of a settled step are excluded from
ordinary Replan preview and execution. The historical record remains readable.
A completed first join with a current assignment blocks ordinary additions
even if the administrator chose a Relay source group. Reviewed moves from
an AE Mapping and explicit additional joins remain available once pending work
settles. The administrator must refresh a review if the source or target
Mapping version, provider configuration or member identity changed before
durable admission.

The first-join confirmation supports reuse of a unique active subscription
matching the verified Relay user and target group. It checks its identity and
effective term again before persisting the AE assignment and explicit zero
source. Admission and save lock the relevant users and the published Directory
facts before rechecking authority. An earlier committed grant change is
visible to the recheck. Concurrent Directory publication can defer a join.
The action performs no Relay writes. A missing, inactive or incompletely
read subscription cannot be confirmed through this route. The missing case
requires a Relay create-only operation with durable lookup by the original
operation key before the representative flow can issue the existing 365-day term.

The operation receipt only returns the initiating actor's result for the
original actor, provider, group and operation key while the actor still has
direct access to the group. AE reads that grant and the operation in one
read-only snapshot. A later settlement cannot be returned with authorization
observed before its revocation. For an eligible preview, the server issues a
single operation key and authenticates it with the reviewed facts, the local
employee identity and the scope. An authenticated preview may be confirmed
only in that scope. All write-capable instances use the same AE encryption key
to authenticate these previews. A repeated confirmation
with the same reviewed fingerprint can finish a pending operation by reading
Relay again and saving the original local intent. A changed grant, target or
definitively different subscription rejects that intent. First joins have no
generic Resume or Restore direction. An administrator can use
`POST /admin/relay-planning/operations/:operation_id/first-join/cancel` to
reject an abandoned reuse-only operation and release its ownership without
writing to Relay. The UI displays completed only after the verified
relationship and saved roster have a committed receipt. A missing receipt
allows explicit reconciliation using the original reviewed intent and key.
For a previously authenticated preview, if confirmation is refused before admission,
AE locks and checks the current group authorization and reads the exact original
intent's receipt. AE returns `not_admitted` only after a terminal refusal owns
the same unique operation key as an admission would. This receipt has no
Mapping ownership or Relay effect. If another confirmation owns the key, AE
uses that confirmation's exact receipt when available. The interface releases
the form on a confirmed refusal and retains the key when the outcome is unknown.

The switch defaults off. Before enabling it, the operator must confirm that
all instances capable of member writes implement the shared admission guard,
and that all requests accepted by older versions have drained. For rollback,
disable the switch first, drain confirmations and reconcile or cancel pending
reuse operations. Keep the guard on every instance that can write member
assignments while completed first joins remain in use. A rollback to a writer
without the guard requires disabling that writer's affected operations or
backporting the guard first.

The page also saves account pool drafts for administrator review. The current
Relay account-binding interface updates the account's full group ordering,
so this page does not confirm pool drafts directly. Department changes,
membership migrations and administrator recovery stay in the administrator
workbench.

## Representative account drafts

The authenticated `/relay-accounts` page uses `/api/v1/user/relay-accounts`.
Its options contain only active Mapping targets on enabled Sub2API providers
for departments named in the caller's current direct representative grants.
Membership, subtree access, template and migration-source groups, and historical
source departments confer no access. A group claimed by multiple Mappings is
unavailable. Reads confirm the group's platform against Relay and check the
caller's grants again after loading the provider facts.

The account picker shows accounts currently attached to an authorized group
on the same provider and platform. It shows whether each account is attached
to the selected group and included in that group's draft. Shared accounts can
appear, with only the selected group's membership and draft flags. The
response contains neither other group bindings nor provider credentials. An
account detail reads the existing allow-listed configuration and cached reset
credit count while the account remains attached to the selected group. An
out-of-scope group or account receives a uniform access error. Provider
diagnostics stay out of responses.

Representatives can save the same desired Account pool that administrators
review in Relay Planning. Each save replaces one group's desired Account list
and verifies the full selection before persisting. On first use it initializes
other targets of the same Mapping from their currently observed pools, at the
existing reviewed priority of 1. Later edits preserve all other saved pools.
An active Relationship Operation, a stale draft revision, an unavailable mapped
target or an inaccessible account in the saved selection prevents an edit.
Successful saves log the actor, provider, group and selected account IDs and
reload through the scoped read. Relay Planning administrator Confirm still
owns the actual Relay write.


### Direct creation with a restricted Relay key

A representative can create an API-key account on OpenAI, Anthropic or Gemini
in the selected concrete group when the server has a configured scoped Relay
creation key for that group. The request sends a name and upstream API key.
AE derives the platform and sole destination group from the active mapping
and verifies current direct grants and the actual Relay group. The outbound
command supplies one explicit group, concurrency 1, and priority 50. The
restricted Relay creation path authorizes the fields, disables default-group
assignment, and commits the new account and its binding in one transaction.

Operators provision a dedicated **restricted** Relay admin key, with no global
permissions, full access, or ungrouped access. The key's single rule grants
`accounts.create`, `accounts.credentials` and `accounts.schedule` for the
listed concrete platform and group IDs, with account type `apikey`.
Relay treats the initial concurrency and priority as schedule fields.
Use a key per group if the groups have different representative grants.
Changing a key policy requires a new enrollment and revocation of the old key.

Mount a server-only JSON array whose entries contain `provider_id`, `origin`,
`platform`, `group_ids`, and `create_key`, then point
`AE_RELAY_REPRESENTATIVE_ACCOUNT_WRITERS_FILE` at the mounted file. The
HTTPS origin must match the AE Provider's configured origin. A provider/group
pair can appear only once. AE enables creation only for a representative with
current grants to all groups of the configured key. The existing general admin
key remains the credential for pre-existing read surfaces and administrator
operations. The creation route sends only the dedicated key, stops on
redirects, and uses the regular scoped account pool to verify the result.
An uncertain outcome calls for a pool refresh before another attempt.

Batch creation uses `POST /api/v1/user/relay-accounts/groups/:group_id/accounts/batch`
with up to ten API-key accounts for the same selected group. AE validates the
entire request before dispatch, rechecks direct grants, the Provider and the
actual Group before each Relay create, and sends each row through the same
scoped transaction as single creation. A rejection, unverified response, or
change of the write scope stops dispatching subsequent rows. The result follows
input order and reports created, rejected, unverified, or not submitted for each
account. Only accounts verified through a fresh scoped pool read return IDs.
Prior successful transactions remain committed. Review unverified rows against
the refreshed pool before attempting another create.

Representative creation relies on the upstream restricted transaction and
standard group-based scheduling. The deployed Relay profile is verified during
enrollment. Use an independently provisioned group in a standard-mode Relay
instance. The key file and provisioning checks are server-side deployment
inputs. The browser receives only the availability flag and a verified new
account ID.
