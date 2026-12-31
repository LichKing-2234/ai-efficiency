# Relay User Access Contract

This contract describes how current users receive Relay provider, Access
Group, credential, model, protocol, Connection Test, and administrator
subscription capabilities. Read it before changing Relay provider management,
user onboarding, personal API-key writes, group capability metadata, protocol
probes, or administrator subscription jobs.

Authentication, local identity reconciliation, JWTs, and OAuth grants are
defined in [`auth-and-oauth.md`](./auth-and-oauth.md).

## AutoWonder Task Inference

Setting `autowonder.enabled` registers the integration. Its deployment policy
selects one reviewed Relay origin, provider, group, platform, protocol and
model. It configures a conservative ceiling for any permitted request and a
maximum employee grant amount. Amounts use millionths of Relay's billing
unit. The ceiling must cover the model, group rates, supported request
features and upstream routing. The operation claim is owned by AE and shared
through its PostgreSQL database. Relay uses its ordinary text inference API
and native request-correlation response header, with no AutoWonder-specific
admission extension.

An employee authenticates to AE and explicitly confirms
`POST /api/v1/autowonder/task-grants` with the signed `intent`,
`confirmed: true`, `budget_micros` and `expires_at`. The trusted AutoWonder
server signs the integration, root dispatch and expected company OIDC issuer
and subject. AE compares both OIDC values to the authenticated employee and
resolves their current group, eligible personal Key and billing source. The
grant keeps the exact AE employee, Relay user, provider version, origin,
group, Key, model, protocol and wallet or subscription ID. A root dispatch has
one immutable payer binding. Revocation through
`DELETE /api/v1/autowonder/task-grants/:id` belongs to that AE employee. The
maximum grant lifetime is 24 hours. The existing direct approval endpoint
remains supported.

The browser review flow uses the same authenticated employee session. Send
`intent`, `budget_micros` and RFC3339 `expires_at` in the body of
`POST /api/v1/autowonder/task-grants/preview`. AE reads current eligibility and
returns a no-store response with the root dispatch, provider, group and Key IDs,
the billing bucket and subscription ID (null for a wallet), model, protocol,
budget, per-operation maximum and grant expiry. Preview creates no grant and
sends no inference.

The response also returns an opaque `preview_binding` and
`preview_expires_at`. Its validity is at most two minutes and ends no later
than the intent or requested grant. The signing key is derived from AE's
server-only auth secret, independently from the shared AutoWonder assertion
key. Send the same intent, budget and expiry with `confirmed: true` and the
`preview_binding` to
`POST /api/v1/autowonder/task-grants/approve-preview`. AE revalidates the
current billing identity and grant terms before writing. A missing, expired
or changed preview returns `409 TASK_GRANT_PREVIEW_CHANGED` when the intent
and employee are otherwise eligible. The reviewed endpoint returns the same
grant and receipt fields as direct approval. While the same review and grant
are active, a repeated confirmation returns the original grant.

### Browser handoff

The trusted AutoWonder server posts `{"intent":"…"}` to
`POST /api/v1/autowonder/task-reviews/start`. AE verifies the signed consent
intent and returns `201` with a random `review_code` and `expires_at`. The
43-character base64url review code is the only handoff value the browser
needs. Each code expires after at most ten minutes. AE uses the shared
Redis auth-state store to keep the integration, root dispatch, employee
OIDC identity and review deadline under a digest of the code. The signed
intent and employee Key are absent from the browser handoff and Redis
review state.

The employee uses their authenticated AE session for these endpoints:

- `POST /api/v1/autowonder/task-reviews/resolve` takes `review_code` and
  returns `root_dispatch`, `review_expires_at`, `operation_maximum_micros`
  and `grant_maximum_micros`. AE checks the current employee's OIDC issuer
  and subject before showing task details.
- `POST /api/v1/autowonder/task-reviews/preview` takes `review_code`,
  `budget_micros` and RFC3339 `expires_at` and returns the same billing
  terms and proof as direct grant preview. Its proof also expires by the
  review code deadline. The requested grant can outlive the review.
- `POST /api/v1/autowonder/task-reviews/approve` takes those exact inputs
  with `confirmed: true` and `preview_binding`. It rechecks the employee
  and Relay eligibility and returns `{"status":"approved"}` only after
  the reviewed grant commits. The browser response carries no receipt.

The trusted AutoWonder server posts `intent` and `review_code` to
`POST /api/v1/autowonder/task-reviews/result`. The intent must be valid
and cover the same integration, root dispatch and employee. Before
PostgreSQL commits the exact confirmed terms, the result is
`{"status":"pending"}`. After commit, AE returns `status: "approved"`
with a fresh `binding_receipt`. A new code can recover an active, previously
approved grant for the same integration, root and current OIDC employee
after a lost response. If the new code already has confirmation terms, they
must match that grant. The result endpoint reads the committed grant and
signs its current receipt.
These APIs return no-store responses. Expired or mismatched codes return
404, and changed preview terms return 409.

AE returns a `binding_receipt` only in its authenticated, `no-store` approval
response. AutoWonder verifies the receipt before binding the approved grant to
its persisted root dispatch. The receipt uses HS256 and the integration
signing key, with issuer set to that integration ID, audience
`autowonder:ae-task-grant`, the decimal root dispatch in `sub`, and
`kind=grant`. Its remaining claims are the verified `employee_issuer` and
`employee_subject`, canonical UUIDv4 `grant_id`, `model`, `protocol`,
`budget_micros`, and the integer epoch seconds `grant_expires_at`, `iat`,
and `exp`. The receipt expires within five minutes and expires no later
than the grant. An exact, still-active approval replay returns the same
immutable grant and signs a fresh receipt. The receipt does not grant
inference access or contain Relay credentials.

The AutoWonder server calls `POST /api/v1/autowonder/inference` with a
dedicated signed Bearer assertion and the verbatim model JSON. Assertions use
HS256, a configured integration issuer, the exact audience
`ai-efficiency:autowonder-task`, root dispatch in `sub`, `iat`, `exp`, and at
most five minutes of validity. A consent assertion has `kind=consent`,
`employee_issuer` and `employee_subject`. An inference assertion has
`kind=execute`, the grant UUIDv4 in `grant_id`, a stable UUIDv4 in
`operation_key`, and `request_sha256` for the exact request body.
AutoWonder's server keeps the assertion signing secret and execution
identity mapping. AE keeps the employee's Relay Key.

Before sending, AE rechecks the employee, provider version, Key, group,
model and billing source. PostgreSQL reserves the configured ceiling and
records one UUIDv7 for the logical operation in the same transaction. Only
the claimant that commits the new operation sends a single HTTP POST. AE uses
the canonical Relay text paths, disables redirects and does not retransmit
an admitted operation. Its stored UUIDv7 is also sent as `X-Request-ID` for
best-effort tracing, as an ingress proxy can rewrite this header. AE stores
the native Relay-generated UUIDv4 `X-Client-Request-ID` before returning JSON
or streaming events. The existing AE-to-AutoWonder operation and replay
headers remain compatible. A repeated operation returns the original Relay
request ID when known, or an outcome requiring reconciliation otherwise;
the reservation remains held. The Relay usage ledger supplies the final
charge and billing source. Lack of a response or usage row does not establish
that the operation never executed. AE prevents multiple submissions of the
same logical operation across replicas and restarts; Relay may manage its own
upstream attempts internally. Revocation prevents subsequent admissions.
Requests admitted before revocation can complete.

## Provider Authority and Runtime

DB-backed Relay Provider rows are the normal source for user-facing provider
selection and administrator multi-provider management. Each row carries its
display identity, base URL, encrypted admin key, default model, enabled/primary
flags, and a monotonically increasing configuration version.

Each row also carries a `service_type` (default `sub2api`):

| service_type | Role |
| --- | --- |
| `sub2api` | Full Relay provider: SSO, API key delivery, client configuration, and usage origin reads. |
| `kiro2cc` | Usage-only source for Kiro credits. It is never primary and never participates in SSO, API key delivery, client configuration, group/model listing, or Connection Tests. |

Only `sub2api` rows resolve as Relay runtime delegates; the runtime rejects any
other service type instead of sending Relay calls to it. The `kiro2cc` entry is
read through its own read-only admin API adapter and surfaces only in the usage
credits presentation.

Runtime configuration may seed the primary provider at startup. The legacy LLM
settings endpoints remain an admin-only compatibility surface for the
bootstrapped primary runtime: Relay URL is read-only there, while admin key and
model can be persisted and hot-reloaded. The main Settings provider surface
manages DB-backed Relay Provider rows.

The shared Relay runtime:

- Resolves process clients by provider ID and configuration version.
- Rejects a provider row older than the latest observed version.
- Bounds a process client to at most five minutes and evicts it after a provider
  mutation.
- Publishes only provider ID and configuration version for cross-replica
  invalidation; secrets and display fields are excluded.
- Uses shared metadata only for reconstructible group/model display facts.
  Current membership, personal keys, subscriptions, quota, and mutations remain
  fresh Relay reads.
- Creates an uncached user-scoped provider for model listing and Connection
  Tests so the selected personal key is never replaced with the admin key.

All Relay integration stays behind the Relay Provider HTTP adapter. AI
Efficiency does not read the Relay database directly and does not require a
source-code change in the Relay service.

## Access Group Projection

The user setup surface lists enabled providers with primary first. A local user
without a Relay binding receives an empty provider list and an explanatory
message rather than invented access.

For each enabled provider, AI Efficiency reads the current Relay user's API
keys and allowed Access Groups. Every returned key must declare the requested
Relay user as its owner. A missing or different owner fails the entire key
read, including when it appears on a later page. A group is exposed only when
it has a stable ID and platform. Each group summary contains:

- Stable ID, display name, and platform.
- Current supported protocols and one recommended protocol.
- An availability state derived from the upstream Group status.
- A credential state derived from an active group-scoped managed key.

An allowed group without a managed key remains visible with credential state
`missing`. Existing personal keys are matched by group, active status, and the
managed username/email-derived key name. The response may expose a key value
when Relay returns it, but callers must treat key material as a secret and must
not log it.

### Group Availability

Group subscriptions and Group lifecycle are independent upstream facts. An
operator can switch a Group to inactive while every user's subscription to that
Group stays active. In that state the Group accepts no API-Key writes and serves
no traffic, but the user is still entitled to it and must be able to see why it
is unusable. Availability therefore is projected on the summary, not inferred
from credential state:

| Availability | Source | Surface behaviour |
| --- | --- | --- |
| `active` | Upstream Group status `active`, or a payload without a status | Selectable; key create and regenerate are offered. |
| `inactive` | Any other upstream Group status | Listed with a paused badge; the group cannot be selected for key creation: creation and regeneration are refused before reaching Relay, and the surface states that the group opens later. |

The refusal is enforced server-side, not only in the browser. Creating a key
for an inactive Group returns `409` with `access group is not open yet`; the
Relay itself would accept the write and hand back a key that every request then
rejects with `GROUP_DISABLED`. Regeneration is refused before the existing key
is revoked, so a closed Group never leaves the user without a key. A key that
already exists keeps being returned so the user can still inspect it.

The projection must not drop an inactive Group, and must not report it as
usable. A Relay payload that carries no Group status is treated as `active` so an
older Relay never turns every Group read-only. When several Groups are
available, the workflow selects the first usable Group; when all of a provider's
Groups are inactive it still selects one, so the paused explanation is shown
instead of an empty state.

The legacy provider-delivery endpoint remains a compatibility path and may
ensure one key for the first group. The `/user` workflow uses explicit
group-scoped list, create, and regenerate operations instead.

## Relay Identity for User Writes

Personal key creation and regeneration require Relay user credentials because
the upstream key-write endpoint does not accept a provider admin key as a user
JWT substitute.

Before a write, AI Efficiency verifies the stored Relay binding. A missing or
upstream-missing binding is resolved by exact email, canonical username, then
legacy username; if none exists, AI Efficiency provisions a Relay user with a
generated password and stores both the binding and encrypted password.

For a valid binding, AI Efficiency uses an available encrypted Relay password.
If none is usable, or if a credentialed write fails, it rotates the Relay user
password through the admin API, stores the generated replacement encrypted,
and retries the user-scoped write once. The LDAP password is never used for
this repair.

These repairs are mutation prerequisites. Relay SSO itself still authenticates
existing Relay users only. LDAP and OIDC sign-in may separately bind or
provision a local user's Relay identity as login behavior; that is defined in
[`auth-and-oauth.md`](./auth-and-oauth.md).

## Personal Credential Lifecycle

Create is idempotent within one backend process for a local user, provider, and
Access Group:

1. Acquire the keyed process-local create lock.
2. Ensure the current Relay binding and write credential.
3. Reread current personal keys while holding the lock.
4. Return the existing active managed key for the group when present.
5. Otherwise create one group-scoped key with the current Relay user JWT.

Regenerate verifies the same binding and credentials, marks matching managed
keys inactive, then creates a new group-scoped key. Create and regenerate may
rotate the generated Relay password and retry once when the first user-scoped
write fails.

The frontend suppresses duplicate in-flight clicks, but the backend lock owns
same-process idempotency. There is no claim of cross-process global
serialization.

## Onboarding Workflow

The browser treats an Access Group as the first-class selection. Provider and
group changes reset every visible state that depends on that selection before
new requests start.

The provider list reads up to two independent Relay providers concurrently.
Each provider still reads the current user's keys before checking their allowed
groups. The response keeps the primary provider first and retains the configured
order. A failed provider read cancels the remaining reads and returns an error
without a partial credential list.

The workflow separates business facts from the visible step:

- Opening the page or changing provider/group shows the Access Group step even
  when a key already exists.
- A missing key offers an explicit create-and-continue action.
- A key makes model loading, Connection Test, and configuration methods
  reachable.
- Connection Test is the recommended next action, not a gate for manual or
  CC Switch configuration.
- Success stays on the test step until the user explicitly advances. Failure
  keeps the selected group/key and offers retry.
- Key regeneration invalidates the prior Connection Test result.
- The compact progress row identifies the current step independently of the
  completed steps. A skipped or failed test stays distinct from a passed test.
  The current provider and group stay visible while testing and configuring.
- A dialog identifies the selected group before revealing, copying or
  regenerating a key, copying a secret-bearing file, or opening CC Switch.
  Only the open review exposes the import link. Manual previews mask secrets.
- File copy progress is local to the page. A successful clipboard write or a
  requested import does not verify the local client. Only the user can mark
  it checked. A change of source, group, key, protocol, model, client, or
  configuration method clears this reminder and any pending confirmation.

Provider, credential, model, and Connection Test requests use independent
monotonic generations. A response from an older provider/group/key/model/
protocol selection cannot update loading, results, or navigation for the
current selection. Model discovery starts as soon as the selected group
has a key. A provider refresh, a new selection, a replacement key or page
exit cancels the previous model read. Moving between onboarding steps
keeps that read running. Credential writes and Connection Tests retain
their own lifetimes.

The workflow owner holds selection, credential, Current Step, model/protocol,
Connection Test, configuration-method, and stale-response state. Transport,
deterministic configuration generation, and view rendering remain separate
owners. The page has one shared path for users; it does not branch its primary
state model by developer/non-developer identity.

## Models and Protocol Capabilities

Models are listed only after the backend revalidates current group membership
and selects an active personal key for that provider/group/platform. Missing
binding, membership, key, or provider capability yields an empty model list
with an explanatory message rather than an admin-key request.

Stable Connection Test capabilities are centralized in the backend:

| Group platform | Recommended | Supported protocols |
| --- | --- | --- |
| OpenAI | Responses | Responses, Chat Completions, and Messages only when message dispatch is enabled |
| DeepSeek | Responses | Responses, Chat Completions, and Messages only when message dispatch is enabled |
| Anthropic or Claude | Messages | Messages, Responses, Chat Completions |
| Gemini | GenerateContent | GenerateContent, Chat Completions |
| Antigravity | Messages | Messages, Antigravity GenerateContent |
| Grok | Responses | Responses, Chat Completions, Messages |
| Composite | Chat Completions | Chat Completions, Responses, Messages, GenerateContent |

Capability metadata flows from Relay group facts through the shared metadata
envelope to user setup. A schema version that predates a required capability
field is a cache miss, not an implicit false value. The frontend renders the
backend matrix and does not duplicate it.

DeepSeek groups are served through the Relay's OpenAI gateway, so they share the
OpenAI protocol set and the OpenAI tool-configuration path.

## Configuration Methods

The configuration step is client-first: every ordinary access group with a
supported client shows the same client selector, including single-client
groups. The selector is derived from the central client catalog rather than
from per-platform UI branches. Manual snippets and, when the selected client
maps to one, a CC Switch provider-import method are filtered by the selected
client:

| Group platform | Client selector | CC Switch import |
| --- | --- | --- |
| OpenAI or DeepSeek | Codex | Codex |
| Anthropic or Claude | Claude Code, Kiro CLI | Claude Code |
| Gemini | Gemini CLI | Gemini |
| Composite | Codex, Claude Code, DSH, Qoder | Codex and Claude Code |
| Antigravity or Grok | No client configuration yet | None |
| `Agent`-prefixed access groups | Hermes Agent, OpenClaw, Custom Agent (Agent branch) | Hermes and OpenClaw |

Kiro CLI is intentionally not offered to Composite/China groups.

Qoder has no config file to own: its snippet is numbered UI steps only, and it
does not participate in CC Switch import. The steps target the new Qoder desktop
app's custom `OpenAI Compatible` provider; its built-in "validate and add model"
check is not a connectivity proof, so the steps require an actual chat message.

Cursor is intentionally not offered. Its bring-your-own-key surface is a paid
individual-plan feature (Premium and above); a Free or Plus account renders no
OpenAI API key field at all, so every Cursor instruction would end at a paywall
before touching Relay. Verified on a clean install with a Free account.

### Qoder is Composite-only

Qoder speaks OpenAI Chat Completions, but protocol capability is not the gate. Non-composite groups lock their upstream accounts to the official client:

| Group family | Probe | Result |
| --- | --- | --- |
| Composite (China) | `deepseek-v4-pro` on `/v1/chat/completions` | `200` |
| OpenAI team group | `gpt-5.5` on `/v1/chat/completions` | `403 This account only allows Codex official clients` |
| Anthropic (Claude) | `claude-haiku-4-5` on `/v1/chat/completions` | `403 This group is restricted to Claude Code clients (/v1/messages only)` |
| Anthropic (Claude) | native `/v1/messages` | `503 No available accounts: this group only allows Claude Code clients` |

Re-probed 2026-11-12 with live group keys. Offering Qoder snippets for those
groups would hand users instructions that cannot succeed, so the client selector
stays scoped to non-Agent `composite` groups (today: the China group).
Enabling other groups requires a Relay-side allowance for non-official clients
first; this surface must not anticipate it.

This mapping is tool configuration only. It does not change Connection Test
capability, the probe protocol, or the generated configuration ownership
described in the CLI tool-configuration contract.

## Connection Test Proof

A Connection Test result is bound to exactly this identity:

```text
provider + Access Group + current personal key + model + protocol
```

Before sending the test, the backend checks the local employee's Relay status
and the provider's enabled state. It checks the current Relay identity,
membership, and selected group's status and protocol capabilities through
the upstream reads. The provider's admin credential must be able to read the
selected Group by ID. It skips disabled, expired, malformed, or wrong-group
personal keys. Older responses can omit lifecycle status or a Key's top-level
group ID. A missing Key owner or contradictory group evidence is rejected.
Local account and provider authorization are checked again immediately
before building the user-scoped client. Relay still enforces changes after
these reads, including credential revocation, quota, and network policy at
request admission. Omitting protocol selects the current recommendation.
An explicitly unsupported protocol is rejected. The test sends one small
non-streaming `Reply with OK` request using the selected protocol with no
retry and no fallback.

Success requires all of these facts:

| Protocol | Required terminal evidence |
| --- | --- |
| Responses | Completed status and non-empty output text |
| Chat Completions | Non-empty first-choice finish reason and assistant text |
| Messages | Non-empty stop reason and text content |
| GenerateContent | Candidate finish reason and candidate text |
| Antigravity GenerateContent | Candidate finish reason and candidate text on the dedicated route |

HTTP success without valid terminal evidence or assistant text is failure.
The Relay adapter owns protocol endpoint selection, payload/headers, terminal
parsing, and a bounded upstream error body. AI Efficiency performs no protocol
retry or automatic fallback. The connection probe also refuses HTTP redirects
so a personal key is sent only to the configured Relay endpoint.

The Connection Test API and page show the optional `relay_client_request_id`
when the configured Relay returns one canonical UUIDv4 in the
`X-Client-Request-ID` response header. It is omitted on redirects. The field
remains available on other HTTP errors and failures to read or
validate the response body. It carries only the server's correlation value.
Relay operators can use it to locate the corresponding request and check
settlement separately. If the connection ends before Relay provides this
identifier, settlement can remain unknown and must be reconciled before
replaying the same work. The Connection Test continues to use one fixed probe
with the selected personal key.

Claude/Anthropic Messages and OpenAI Responses probes may carry the exact
official-client-compatible identity profile currently required by Relay
policy. Those profiles are confined to their corresponding Connection Test
request. They do not alter other protocols, ordinary Relay requests, generated
client configuration, or local client state.

The result exists only in the current page instance. Changing provider, group,
key, model, or protocol clears it and invalidates in-flight work. A successful
result proves that AI Efficiency reached Relay with the selected personal
credential/model/protocol and received a valid completion. It does not prove
that a local Codex, Claude, Gemini, or other client is installed or configured.

The displayed error may include up to the bounded raw body AI Efficiency
received from Relay/upstream. AI Efficiency adds no second redaction layer, so
this contract depends on the upstream error response excluding secrets.

## Administrator Subscription Jobs

`GET /admin/users/subscription-options` defaults to assignable subscription
groups. Only the Relay account management view requests `scope=relay-accounts`
to include active standard groups in its platform picker, membership labels and
filters. Subscription assignment and job validation always use the narrower
subscription set.

The current administrator UI uses persisted subscription jobs rather than one
long browser request. A job snapshots its local target set and each target's
current Relay binding before execution. Later list filters, pagination, or
binding changes do not alter that job.

Supported scopes are:

- Selected local users, deduplicated in first-seen order. Missing positive IDs
  remain explicit failed results.
- Every user matching the current Admin Users filter across pages.
- All local users with a positive Relay binding.

Supported operations are add, extend, remove, and reset quota. Add requires a
positive validity period; extend requires positive days; reset quota clears
the selected subscription's daily, weekly, and monthly upstream windows.

The provider must be enabled and expose the selected assignable subscription
group. Invalid provider/group/scope/operation input rejects job creation. More
than 500 targets is rejected before mutation.

Before submitting, the admin UI sends the same scope, filters or selected
IDs, operation, provider, group and days to
`POST /api/v1/admin/users/subscription-jobs/preview`. This admin-only read
uses the job target resolver, including the 500-user cap. It returns
`targets` (user ID, username, email, Relay binding and missing flag) and an
opaque `revision`. It neither inserts a job nor executes a subscription
operation. The review identifies unmapped and missing users separately.
The renewal review flags shared bindings across all roster pages. Each
local target still runs separately. Remove and reset require explicit
acknowledgement in the dialog.

The UI sends `reviewed_revision` on job creation. The server rechecks access
and group availability and resolves the targets again. If the reviewed
operation, scope, provider, group, duration, filters, ordered identities or
bindings differ, the server rejects the change with HTTP 409 before creating
a job. The UI discards the acknowledgement and offers a fresh review. A
changed scope that exceeds the cap still returns 422. Existing clients that
omit the revision retain their prior behavior. A revision is a comparison
value. It grants no authority and does not reserve the roster.

Unmapped targets become skipped results except in all-mapped scope, which
excludes them before execution. Each mapped target has its own bounded Relay
deadline; a target failure becomes a failed row and does not stop later
targets. The whole-job deadline scales with target count. A queued or running
job with no progress for more than one hour is marked abandoned during latest
job recovery.

Only unambiguous already-existing subscription responses, or a follow-up read
proving the exact active group, are idempotent add success. Semantic conflicts
remain visible failures. Subscription jobs mutate Relay subscription state;
they do not edit local user identity.

The synchronous batch and single-user add routes remain compatibility
surfaces. The frontend looks up the latest job on entry. A failed lookup
shows a warning and a manual latest-job retry. A successful empty response
clears that warning. Neither outcome submits a job or changes the review
requirements. The user list and filters remain usable. A running job
keeps its own progress while the user changes list filters. The page owns
the in-flight submission and its receipt even if navigating between list
filters closes the review dialog. A failed poll can
be retried by job ID. A lost submission response offers a latest-job check
without resubmitting. A latest-job lookup may refer to an earlier operation.
The UI retains the uncertainty notice until the administrator has checked
the lookup and explicitly returns to editing. Returning to editing does
not submit a request. The result list includes every returned row, prioritizes
failures, and preserves filters, search and page while a detail drawer is open.

## Security and Failure Boundaries

- Provider admin keys remain backend-only and are returned masked on admin
  reads. Personal key/model/probe paths use the current personal key.
- Relay credentials and API keys are excluded from shared metadata and
  invalidation payloads.
- Provider mutation advances configuration version and invalidates process and
  cross-replica runtime state without publishing secrets.
- Provider, membership, credential, model, and protocol failures remain
  distinct user-visible outcomes; absence is not silently converted to another
  group, key, model, or protocol.
- Browser Connection Test and configuration state is ephemeral. The backend
  does not persist a successful test as account health.
- AI Efficiency does not modify Relay source code or couple to its database.

These boundaries describe current behavior. New provider protocols, key
lifecycle rules, subscription operations, or onboarding state require a
current GitHub spec/ticket before implementation.
