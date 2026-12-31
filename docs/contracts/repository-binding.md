# Repository Binding Contract

This contract describes repository identity, deterministic Code Platform
binding, read-only hook eligibility, and post-bind repair. Read it before
changing repo discovery, SCM provider matching, hook eligibility, webhook
registration, or SCM-dependent operation gates.

## Repository Identity and Binding

A repository can exist before it is bound to a Code Platform. Its durable
identity is derived from the remote URL into a stable repo key, full name,
clone URL, and default branch. Identity creation is not proof that an SCM
provider is configured.

Binding points to one configured SCM provider, never directly to one
credential. SCM API access remains behind the unified SCM Provider interface.
An explicit administrator-supplied provider wins and is never replaced by
automatic matching.

Active and webhook-failed repos are hook-eligible whether bound or unbound.
SCM-dependent operations still require a binding and return the stable
`repo_unbound` error when it is missing.

## Mutation and Read-Only Entry Points

| Entry point | May create identity | May auto-bind | Purpose |
| --- | --- | --- | --- |
| Normal authenticated remote ensure | Yes | Newly created repos only | Establish durable repo identity for normal CLI use. |
| Reporter-authenticated remote ensure | Yes | No | Establish minimum identity for attribution reporting. |
| Remote eligibility resolve | No | No | Read current eligibility and binding state. |
| Batch hook eligibility | No | No | Classify only the requested repos for hook installation/refresh. |
| Direct admin create without provider | Yes | Yes | Create a visible unbound repo, then attempt deterministic binding. |
| Admin auto-bind repair | No | Yes | Repair existing unbound active or webhook-failed repos. |

Editing the repository URL in the administrator add dialog clears the previous
derived identity before parsing the new value. An incomplete or unrecognized
URL cannot submit a previous repository. An automatic provider match belongs
to the current URL. With no match the server receives provider ID zero and
applies its normal matching rules. An explicit selection survives URL edits.
An earlier submission cannot close or set errors on a reopened add dialog.
Each dialog accepts one create at a time. After leaving repository administration, a delayed list response or
failed detail lookup cannot navigate away from the new page or rewrite its URL.

Changing the provider, binding filter, scope or URL page withdraws rows
from the old selection. A failed lookup presents a retry for the new selection. Inventory
and list reads have independent generations. A mutation that completes after
leaving the workbench cannot refresh the new list from its previous scope.

Opening details and returning to inventory preserves the binding filter,
provider, scope, page and page size. A failed detail read offers retry for
that repository without exposing operations or discarding the list context.
The repair prompt appears only for a bound, active or webhook-failed
repository with a missing webhook ID or a recorded registration failure.
An existing ID alone does not verify webhook delivery.
On the detail page a failed webhook registration remains a failure even
when the HTTP response succeeds. A confirmed repair requires registration
and a matching webhook ID on the active bound repository after readback.
If verification fails, retry reads the repository without replaying the write.
Changing the saved binding retires the previous provider's repair feedback
and force-replacement choice, even when the stored webhook ID is unchanged.

Both PR sync reads expose the exact UTC `updated_at` and the server's
`stale` flag. A queued or running job with no completion timestamp is stale
only when its last update is more than one hour old. Creation and start
times do not determine staleness. A read never changes a job.

An ordinary `POST /api/v1/repos/:id/sync-prs` reuses an active job even if
it is stale. After rechecking the latest job, an administrator can confirm
`POST /api/v1/repos/:id/pr-sync-job/restart` with `job_id`, the unmodified
`expected_updated_at` from readback and `confirm` set to true. The server
serializes starts for this repository. It requires the reviewed job to be
the only active job and the latest job. Abandonment matches the repository,
job ID, active status, missing completion time and exact update time at
write time. A mismatch returns 409 with `pr_sync_job_changed`.

Abandonment and queueing a replacement commit together. Only after commit
does the server dispatch the new job and return its `job_id`,
`repo_config_id`, queued status and phase, and `reused` set to false.
A queued or running worker must still own the job when it writes PR
records, labels, or usage snapshots. These local writes check the original
repository binding and active job under locks held through the same
database commit. Upstream reads happen outside those locks. Restart may
leave an already-issued upstream read in progress. Once replacement
commits, the retired job cannot apply those results or change either job's
status or counts. Other entry points, including webhook processing and
manual usage refresh, retain their own existing write rules.

On the detail page, PR sync and webhook readback preserve a pending provider
selection. Saving sends the selected provider. Starting a sync supersedes
initial job recovery. Leaving the page stops polling and prevents late results
from scheduling more polls.
The detail view polls only queued or running jobs. It stops on a terminal
status or an explicit server stale flag. An ordinary active response from
an older server continues to be polled without inferring expiry locally.
A malformed, mismatched or failed read offers a read-only retry. A terminal
job allows a new explicit start for a bound repository.

For an identified stale job the page warns that work may still be running.
An administrator must recheck the repository's latest job. The same
repository, job ID, active status, server stale flag and exact UTC update
stamp must match before confirmation. A cancelled review cannot be reused.
A binding or identity change retires the review. Only an explicit confirmation
sends a restart with the original ID and unmodified timestamp. A conflict
or unsupported restart cannot fall back to an ordinary start.

Neither write is replayed after an authentication failure. A lost or invalid
receipt leaves the request unconfirmed in the current view. An explicit
latest lookup shows a separate observation, including when no task is visible.
It never attaches that task to the request or polls or restarts on its behalf.

Both `GET /api/v1/repos/:id/pr-sync-job/latest` and
`GET /api/v1/pr-sync-jobs/:id` report recorded PR write, labeling and usage
refresh failures as `upsert_failed_prs`, `label_failed_prs` and
`usage_failed_prs`. A completed job may still have failures. Counts are
displayed separately because a PR may fail at more than one stage. Zero
means no recorded failures at that stage. An omitted count in an older
response is unknown. The detail page shows a warning for a positive count
and reserves success for three explicit zeros.

Running progress updates are best effort. The worker writes its final
per-stage counts together with completion, even if an earlier progress
update failed. Completion without a final snapshot preserves the recorded
stage counts. A rejected completion write returns an error to the worker
without another status write. Both read endpoints continue to show the
last committed state and never repair historical counts.

Finding an existing repo during normal ensure may refresh identity metadata but
does not overwrite its binding or auto-bind an existing unbound row. Existing
unbound rows are repaired only by the explicit administrator batch action or
manual binding.

## Deterministic Provider Matching

The repo host comes from the parsed clone URL when possible, then the repo-key
host. Matching lowercases hosts, removes a trailing dot, and removes default
ports when represented explicitly.

Each active Code Platform contributes its API host and any explicit SSH host
alias. GitHub SaaS maps `api.github.com` to the clone host `github.com`.
Enterprise and Bitbucket deployments use their configured API host plus an
explicit SSH alias when API and clone hosts differ.

The result is deterministic:

- Exactly one active host match binds the repo.
- No match or an invalid repo host leaves it unbound.
- More than one match is ambiguous and leaves it unbound.
- Inactive providers do not participate.
- Repo names alone never select a provider.

The API and structured log expose the result reason (`matched`,
`already_bound`, `no_match`, `ambiguous`, `invalid_repo_host`, or
`provider_error`) without logging credentials or webhook secrets.

## Binding Transaction and Post-Bind Work

Once exactly one provider matches, AI Efficiency persists the provider binding
as an inventory mutation before calling the SCM API. Post-bind work then:

1. Verifies the repository through the selected SCM provider.
2. Refreshes canonical repository metadata when verification succeeds.
3. Registers pull-request and push webhooks with a generated secret.

Provider verification, credential resolution, metadata persistence, or webhook
registration can fail after the deterministic binding. That failure does not
guess another provider or remove the binding. The result becomes
`provider_error`; webhook registration failure also records
`webhook_failed`. A later explicit webhook-repair workflow owns an already-bound
webhook failure.

## Administrator Repair

The admin repair action scans only unbound repos whose status is active or
webhook-failed. It applies the same host matcher and post-bind behavior to each
repo, returns aggregate counts plus per-repo reasons, and continues after a
per-repo failure when the batch itself remains usable.

No-match and ambiguous repos remain visible and manually bindable. There is no
scheduled background binder and no ordinary-user binding mutation.

## Safety Boundaries

- Remote resolve and hook eligibility remain read-only and never call SCM APIs.
- Attribution-reporter ensure never binds or registers webhooks.
- Existing bindings are not overwritten by discovery or repair.
- Binding is preserved across post-bind operational failure.
- Logs and responses explain matching without secret-bearing URLs, tokens,
  credentials, or webhook secrets.
- A new match source, background binder, or ordinary-user binding path requires
  a current GitHub spec/ticket before implementation.
