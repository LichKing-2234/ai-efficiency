# Quota Reset Contract

This contract describes the current user-requested subscription quota reset,
department-derived multi-stage approval workflow, Relay reset execution, audit
events, notifications, Work Items counts, and compatibility with historical
single-stage requests. Read it before changing quota-reset routing, decisions,
state transitions, notifications, or reset execution.

Quota reset clears accumulated daily, weekly, and monthly usage for one active
subscription group. It does not change group limits, subscriptions, API keys,
or delegated rate multipliers.

## Request Creation

An authenticated user selects one active subscription group from the enabled
primary Relay provider and supplies a non-empty reason. The selected group must
include complete Relay group metadata and have at least one positive daily,
weekly, or monthly limit. A group whose limits are all missing, zero, or
negative is not eligible. The requester must have a current Relay binding. One
active request may exist for the same requester, provider and group.
The database enforces this constraint during concurrent creation.

If no enabled primary Relay exists, both the options lookup and creation of
a valid request by a bound user return HTTP 422 (`provider_unsupported`) before
contacting Relay or writing a request.

The personal quota card and `/usage/quota-reset` open the same request dialog.
Dismissing the dialog without submitting returns focus to the available launch button on
the same page and session when focus would otherwise return to the document.
Opening it fetches `GET /api/v1/user/quota-reset/options`. The response includes
active subscriptions for the bound Relay user with a positive group ID and a
matching group record, including groups without limits. The picker shows used
and maximum amounts for each limited period. The selection shows all three
windows and their remaining amounts. A missing or null Relay usage value stays
null in the options response. The dialog shows a dash for that window's usage
and remaining balance. An explicit zero still means unused. The dialog suggests
waiting only when every limited window has known usage strictly below 80%,
including for fractional amounts. The suggestion never blocks creation.
The quota request action imports its dialog with the page so an already
loaded action stays usable across an asset rotation. Opening the dialog
reads the current group options. Only an options read failure shows the
options error. The page sends a request only on explicit submission.

The application dialog on both entry points belongs to the identity that
loaded its options. A changed identity discards the draft. Submission checks
ownership even before a storage event arrives. Creation, cancellation, approval,
rejection and retry check browser session ownership again at HTTP dispatch.
The personal card distinguishes a failed profile check from a failed options
request. A queue selected while the profile is loading survives verification
of the same session.

Users can type a reason before choosing a group. It belongs to their first
selection if that group has a limit and is discarded if it is unlimited.
Each limited group keeps a separate in-memory draft until the dialog closes.
Switching to an unlimited group hides the editor without losing saved drafts.
Returning to a group restores its own text. The submit button names the
selected group, and only its reason is sent.

Unlimited groups remain selectable for guidance. They have no reason field
and cannot be submitted. Request creation verifies the Relay user, group
metadata and positive limit again. If the selected group has lost its limit,
the dialog closes and the next open loads fresh options. Missing or mismatched
group metadata fails closed. An empty list offers no submission.

For unlimited OpenAI groups, `owner_reset` can identify the active local
custodians of associated subscription accounts. The
[owner console](./owner-account-console.md#reset-guidance-for-group-subscribers)
supplies display names, a self flag and reset-credit availability. Only the
owner can follow the action to `/usage/accounts`. Other subscribers see whom
to contact. A known lack of credits, disabled mutations or unavailable
ownership prevents that action. An unknown credit status directs the owner
to check the account. Reading options never probes a live quota, creates an
owner operation or spends a credit.

New requests use workflow version 2. Approval routing is resolved from one
repeatable-read view of the current Directory snapshot and is stored on the
request. Later Directory or approver-config changes do not rewrite an in-flight
workflow.

The request, bounded workflow document, initial events, active approver IDs,
path evidence, and Work Items revision commit atomically. Notification runs
after commit and cannot roll back request creation.

## Department-Derived Workflow

The selected subscription group identifies only what will be reset. It has no
effect on approval routing.

The first step merges all exact current requester departments:

1. A department with enabled configuration uses its active configured local
   users who still belong to that department.
2. A department without configuration falls back to active synced
   representatives of that exact department.
3. The requester, inactive Directory members, and locally disabled users are
   excluded.
4. If configuration exists but yields no usable user, the step remains as
   admin fallback.

Later steps walk immediate parents one round at a time. Departments reached in
the same round are deduplicated and merged. Only configured approvers apply in
parent rounds; there is no representative fallback after the exact step. A
configured but unusable round remains admin fallback; an unconfigured round is
skipped. If no normal step exists, one admin-fallback step is created.

One candidate decision completes the active merged step. A person who approved
an earlier step automatically satisfies every later step containing that
person, with durable skip evidence and no duplicate notification.

The workflow is bounded to 21 steps and 100 unique approvers. Unknown versions,
invalid stored workflow shape, or an invalid cursor fail authorization closed.

## Decision Rules

- Every manual approval and rejection requires a non-empty trimmed comment.
  The dialog marks the field as required and explains whitespace-only input
  while keeping submission disabled.
- The assigned-approval route requires a stored candidate for the active step
  and forbids deciding one's own request, including for administrators. The
  admin route can decide the active step even without a matching candidate.
- An administrator's approval through either route is final. The active step
  records the decision. Every remaining step, including admin fallback, is
  marked `satisfied_by_prior_approval` with a reference to that decision.
  Those steps receive no separate decision, activation, Work Item or notification.
  The winning transaction clears active approvers and starts the usual Relay
  reset after commit. Other approvers continue through the configured sequence.
- Rejection terminates immediately.
- Only the final winning approval starts Relay reset.
- Historical version-1 requests remain operable through their single-stage
  compatibility path.

Each version-2 decision compares stored status and workflow revision. The
workflow, next active approvers, revision, decision/events, terminal status,
and any Work Items revision change commit in one transaction. A concurrent
loser receives invalid status and performs no Relay mutation.

## Request and Reset State

New version-2 requests use an internal workflow-pending status that is exposed
publicly as pending. Pending requests may be cancelled by their requester,
approved/rejected by the active step, or decided by admin fallback.

The reset lifecycle is:

```text
workflow pending -> approved/resetting -> reset succeeded
                                  `-----> reset failed -> retry -> approved/resetting
workflow pending -> rejected
workflow pending -> cancelled
```

Approval/retry leaves the actionable set in a committed local transaction
before Relay is called. Reset execution runs synchronously under a service-owned
30-second context derived without caller cancellation. It uses the snapshotted
provider, requester Relay user, and subscription group through the optional
Relay quota-reset capability.

Success and failure each finalize under a fresh independent five-second
context. Status and the required event are atomic. Failure re-enters the
actionable set and advances the Work Items revision in the same transaction;
success is already outside the actionable set and does not advance it again.
If local success finalization fails after Relay succeeded, the request remains
resetting for explicit reconciliation and Relay is not replayed automatically.

Only a reset-failed request may retry. The assigned queue offers retry to a
resolved approver for version 1 and to the final approver for version 2,
excluding the requester. Administrators can retry through the admin queue.
Retry uses the same request and records the actor plus retry/reset-started events.

## Approver Configuration

Approver configuration is local administrator state tied to the current
Directory source. It is not overwritten by Directory apply.

Configured users must be active Directory-matched local users in the selected
department. A department may have multiple approvers; one user may appear in
multiple departments. Missing/stale departments remain visible for cleanup but
do not resolve new requests.

In Organization & Login settings, the department picker stays disabled without
a `current_directory_source_id` from the approver configuration. It requires a
specific department. Opening an empty picker reads just the first 20 options
from `GET /api/v1/admin/users/department-options`. Further pages load on demand.
Search matches department names and external IDs only, with a 300 ms debounce.
The [shared picker](./collection-navigation.md#administrator-department-picker)
keeps the selected `display_path` across pages and resolves an uncached external
ID through `selected_id` independently of the visible results.

Department option pages omit their source. Settings read
`GET /api/v1/admin/quota-reset/approver-configs` to check
`current_directory_source_id` before accepting a page, requesting candidates
or submitting a replacement. A source change stops the current action, clears
the draft and cached department labels, and shows the new source's rows for
review. A failed check or unavailable source invalidates pending requests and
the picker cache and blocks editing and saving. Retry reads the configuration
again. A confirmed same-source read preserves local edits and completed
selections. It never repeats a pending save.

Closing the picker allows a pending `selected_id` lookup to restore its label.
A newer search, page request or department choice supersedes that lookup and
its source check. Starting a save also invalidates pending picker reads. Only
the save's own source check and PUT response can update the configuration
during that save. Late picker responses cannot change the cache, block the
save or discard its readback.

Choosing a department reads `GET /api/v1/admin/quota-reset/approver-candidates`
with the configuration's current source as `source_id` and the chosen
`department_external_id`. Each choice clears the previous approver and starts
a new request generation. Only that generation for the same source and
department may update eligible members, unmatched representative diagnostics
or loading state, even when the administrator returns to the first department.
A failed candidate request triggers a source check and has its own error
state. Only a successful empty response can report no matched members.

Browsing and selection are read-only. The settings API supports replacing
selected departments or the complete current-source configuration. Only the
explicit Save approvers action submits `replace_all` after a configuration edit
or selection of an eligible approver. The payload retains existing rows and
includes the new approver's department external ID and full display path.
Removing the last row explicitly allows an empty replacement. Successful
readback replaces the rows, clears the draft and pending candidates, and
disables saving until another edit or approver selection.

The PUT body contains only `items` and `mode`. The server resolves its current
source independently. A source switch between the final client check and that
resolution can still affect which source receives the replacement.

## Workbench and Work Items

The quota-reset workbench has independent requester, assigned-approval, and
administrator queues. The workbench waits for the user profile before selecting
a queue. Entry and history navigation honor `queue` and `request_id` for the
current role, defaulting to requester history. The Work Items approval card
opens the queue behind its count, `approvals` for assigned approvers and
`admin` for administrators. Hidden queues load on first
selection. A notification targeting an absent request rechecks the queue
instead of reusing incomplete history. Initial entry uses the guarded profile
read even if it settled before the component mounted. A failed profile read
remains visible until Refresh retries identity loading before fetching history.
Each queue owns its request/error generation, and an authoritative read
failure clears stale history for that queue.

A change of user or role clears queued results, the selected request and open
dialogs. The workbench rechecks session ownership on storage changes and
window focus. Locally rotating the same session or refreshing the same user and
role preserves the selection and decision draft. Leaving the page stops further
pagination. Only one action per queue can be in flight, and its result belongs
to the initiating identity. While a cancellation, decision or retry is pending,
the request ID remains locked across Back and Forward. Completion notifies the
current workbench of the same session, even when the original view has left.
It refreshes affected visible history and Work Items once, invalidates hidden
overlapping queues, and does not replay the mutation. A failed operation releases
its lock without fabricating a decision. A different login inherits neither the
lock nor the completion.

Creating a request from any queue switches to unfiltered requester history
and reloads it. The admin queue is invalidated for administrators. Both entry
points refresh Work Items counts on success, including after leaving the
page while the same requester remains signed in. A failed submission or
changed requester cannot trigger that refresh.

The approve and reject dialogs identify the selected requester, access group
and request reason before the reviewer submits a comment.
When later steps are queued, the administrator's approval dialog explains
that approval skips those steps and starts the reset immediately. The timeline
shows satisfied steps without an outstanding admin fallback prompt.

Mutations refresh the source queue, invalidate other affected queues, and force
a fresh shared Work Items count. Approval/admin badges count only actionable
pending or reset-failed work; requester history is not an actionable badge.
Admin totals use the admin fallback count without double-counting a separate
assigned-approver count.

Work Items revision changes atomically with every transition entering or
leaving the actionable set. Redis is a reconstructible count optimization and
is not required for a decision or reset mutation.

## Notifications and Audit

Request events are append-only audit facts covering creation, workflow
resolution, step activation/decision/satisfaction, rejection, cancellation,
reset start/success/failure/retry, and notification result. They contain no
Relay passwords, API keys, webhook tokens, or signatures.

Notification settings explicitly choose generic webhook or WeCom group robot.
Bearer auth references an encrypted secret-text credential and is never
returned in plaintext. WeCom mentions use only the snapshotted allowlisted
`wecom_userid`; email, local ID, and member external ID are never guessed as a
WeCom identity.

The settings page reads the saved webhook independently of the directory
source. Editing, saving and sending a test require a complete read for the
current session. A failed or incomplete read offers a webhook-only retry.
An explicitly disabled configuration, including the server's response before
the first save, remains editable. While a save is pending, the submitted
webhook fields and test action stay disabled. A failed save keeps the draft.

Notifications are short-timeout, non-retrying side effects after authoritative
state commits. Failure writes a sanitized event and does not change request
status. Automatically satisfied steps send no activation notification.

## Safety Boundaries

- User lists show only own requests; approver lists use current or historical
  stored workflow participation; admins use separate fallback routes.
- Current active subscription membership is revalidated before request/reset.
- Reset request eligibility is revalidated against complete current group
  metadata and requires at least one positive subscription limit; API-key
  limits and OAuth pool utilization do not qualify a group.
- Directory and Relay capability absence fails closed without changing another
  subscription or provider.
- Reset state transitions and required events use status/revision predicates;
  concurrent decisions cannot trigger two resets.
- User-entered comments are stored/rendered as plain text and remain bounded.
- Quota reset never changes limits, membership, API keys, multiplier state, or
  Relay source code.
- New routing inputs, approval tables/routes, or automatic replay require a
  current GitHub spec/ticket.
