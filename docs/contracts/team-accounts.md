# Department Team Account Contract

This contract describes department team accounts: Relay users owned by a
directory department instead of a natural person. Read it before changing team
account provisioning, ownership transfer, key issuance, credential reveal, or
the administrator console.

Directory department facts come from
[`directory-sync.md`](./directory-sync.md). Representative identity comes from
`representativescope`; Relay access rules come from
[`relay-user-access.md`](./relay-user-access.md).

## Ownership Model

A team account is owned by a department, identified by the directory stable
department id. People never own the account: they are recorded in
`team_account_managers` with `role=owner|manager`.

- Exactly one row per account is `owner`.
- The owner may add and remove managers, transfer ownership, and manage keys.
- Managers may manage keys and reveal credentials, but may not change owners or
  the manager list.
- Any individual user may be granted the manager role by the account owner,
  without a department or representative-scope restriction. Candidate search
  for manager grants follows the same rule. Organization accounts, including
  their SSO-only local identities, remain ineligible. Ownership transfer by a
  non-administrator still requires a member of the account's department.
- Administrators may perform every operation, including taking over a handover
  the previous owner never completed.
- Handover is manual. Directory sync never mutates ownership; a representative
  who left without transferring leaves the account usable and claimable by an
  administrator.

The canonical team account is stored in `team_accounts`. Provisioning also
creates a hidden local user (`auth_source=relay_sso`) for usage and browser
sessions. The administrator user list, people pickers and offboarding
candidates exclude this identity.

`Transfer` replaces the owner atomically and removes the previous owner's
manager row in the same transaction, so a completed handover immediately
revokes the old owner's access.

## Provisioning

1. A representative creates an account for a department they represent via
   `POST /user/team-accounts`. The caller becomes owner, the department
   supplies the account name, concurrency is 20 and only the designated
   representative subscription is kept. An administrator uses
   `POST /admin/team-accounts` to choose the name, department, owner and
   optional additional groups. Concurrency is 5 for this path.
2. Derive the login alias `team-<normalized-department-id>` and mailbox
   `<alias>@invalid.account`. Store them in `team_accounts.relay_username`
   and `relay_email`. The local shadow user and credential reveal use the
   same alias. Relay SSO resolves the alias by mailbox and checks the bound
   Relay user ID before reconciling local users.
3. Create the Relay user with its current department path and alias as the
   visible username, for example `Platform / Tools (team-123)`. If the path
   is unavailable, use the account name. Long labels retain the end of the
   path and the full alias within 100 UTF-8 bytes. The generated password
   is stored encrypted in `team_accounts.relay_auth_password`.
4. Apply subscriptions through Relay. Record the account, its owner and the
   `account_created` event in one local transaction. Provisioning failures
   before commit trigger a compensating Relay disable when possible.

At most one **active** account may exist per department. Suspending an account
releases the creation slot: a replacement account may be created for the same
department, receives the next free Relay identity (`team-<dept>`,
`team-<dept>-2`, ...), and the suspended account keeps its own identity and
history. Creating while another account is active is rejected, and restoring a
suspended account while a replacement is active is rejected with a conflict.
There is no delete operation: suspended accounts still occupy their Relay
identity and audit history.

A suspended account is an administrator-only surface: representatives and
managers no longer see it in account lists, member details, usage trends, or by
id, while the administrator console can still inspect, transfer, and restore it.

## Existing Relay names

The owner of an active account or a platform administrator can confirm
`POST /api/v1/{user,admin}/team-accounts/:id/sync-relay-name` in account
details. This action requires a current department path, the expected alias
and synthetic mailbox, and a matching Relay user ID, mailbox, role and
provisioning marker. It updates only the Relay username when the current
name still equals the generated login alias. An already matching label is a
no-op. A different name is preserved and returns a conflict.

The service reads back the Relay identity and label after the update, including
when the write response was lost. A confirmed change records
`relay_name_synced`. The login alias, mailbox, user ID, password, keys and
subscriptions stay unchanged. Opening account details and syncing the
directory never rename a Relay user.

## Groups

Administrators reconcile an account's subscriptions from the console
(`PUT /api/v1/admin/team-accounts/:id/groups`): checked groups are assigned,
unchecked groups are revoked, and the change is recorded as a `groups_updated`
event. Representative-created accounts start from the Agent group only. Group
selection and group editing exist only in the administrator surface.

## Keys

Relay offers no administrator endpoint for minting another user's API key, so
the platform authenticates as the team account with its stored password and
calls the user-scoped key endpoint. A key is always bound to a group the account
holds an active subscription for, and the plaintext secret is returned exactly
once.

Revocation calls the Relay revoke endpoint and marks the local row. Only a
`secret_preview` is persisted; the console never receives a stored full secret.

## Credentials

Owners, managers and administrators may retrieve the stable login alias,
mailbox and decrypted password. Every reveal appends `credentials_revealed`
to the audit trail. The password is decrypted in place and never cached.

## Usage

Usage is read from Relay and aggregated for the account itself, by day and by
key. It is attributed to the team account's Relay user, so it never appears in
any person's personal usage.

Both `GET /api/v1/user/team-accounts/:id/usage` and the corresponding admin
route follow the [abandoned read rules](platform-loading.md#observability-and-privacy).
If the caller disconnects and the read fails solely because of that
cancellation, the handler records an empty 499. A Relay failure, timeout,
or independent upstream cancellation still returns 502.

Inside the AI usage center the organization account appears in the department
member details as a `team_account` subject: it carries the account name, the
department path, and the Relay usage, participates in the usage trend totals,
and can be opened like a member dashboard. Each account gets a hidden local
identity (`auth_source=relay_sso`) at creation so the dashboard has a stable
user id; that identity is excluded from the administrator user list, people
pickers, and offboarding candidates. A manager who is not a representative sees
the team tab as soon as they manage at least one active account. The AI usage
center lists only accounts the caller owns or manages, administrators included;
the administrator console uses a separate unrestricted list. It is not a directory member and is
never included in member counts of the directory itself.

## Audit

`team_account_events` is append-only. Payloads never contain plaintext
credentials or full key secrets. Owners and managers read events for their own
accounts; administrators read every account.

## Keys and suspension

Keys minted while signed in as the organization account are normal Relay user
keys. Suspending the account disables its Relay identity, so those keys stop
working until the account is restored; registered `team_account_keys` (if any)
are revoked permanently on suspension.

## Administration

`/api/v1/admin/team-accounts` exposes listing, creation, status changes,
credential operations, and transfer. The administrator user console no longer
creates SSO-only organization accounts; organization accounts are created from
the team-account console. The representative opens accounts inside the AI usage center (there is no
separate organization-account navigation); account details include ownership, credentials, manager controls and the Relay name action. API keys,
access groups, usage, and the audit record are not rendered in the card (for
either role); keys are created by signing in as the account, and usage is read
from the AI usage center member details. Opening or refreshing the account
dialog on either surface skips the per-key usage query. The administrator console keeps
suspension, transfer, and manager management. The admin console page follows the
directory offboarding interaction: search, card list, typed confirmation for
transfer and suspend, and an audit drawer.

### Session changes in the usage center

Department access, account cards, key counts and open dialogs belong to the
current browser session. A replacement clears the previous view and repeats
access discovery. Logout or expiry clears it without loading a new list.
A local token rotation keeps the same session. When another tab changes the
stored credentials, the team route reloads through the identity guard.
The overview and its children share the identity check. A storage event,
window focus, an action or a response can expose a mismatch. The first such
check invalidates the team view. A closed or invalidated dialog dismisses
only its own confirmation. An abandoned write is never replayed. Its late
result cannot display a message or trigger further reads.

The usage center owns the current representative scope. Direct entry
as a manager reuses its initial authorized list once. Returning to the team
route from a sibling page rechecks the current scope before mounting the
account section. A pending or failed lookup does not redirect the user.
Both the team and owner-account visibility reads belong to the active
usage-center session. An explicit representative rejection on the overview,
credits or representative creation endpoint removes overview and creation controls,
including an open creation dialog. It does not revoke account membership.
An unknown scope or transient error cannot prove that access is absent.
A confirmed non-representative without any remaining accounts returns to
Pool Overview. Direct re-entry checks for a fresh grant.

Membership belongs to the account even when its dialog has closed or a newer
list is pending. A denied detail read, explicit membership rejection
(`403 you do not manage this team account`), or unavailable account
(`404 team account not found`) removes that card and its actions unless
superseded by newer authorization. An action-specific rejection or missing
key does not withdraw the account. A successful transfer by the current owner
to someone else removes the former owner's card before the list refresh.
The mounted section accepts that receipt for the submitting session even
if an ownership change closed the dialog and membership verification failed.
A later read confirming the former owner as a manager under a different
owner can restore membership. Ownership order is independent of the
viewer. Each change invalidates in-flight lists and details showing the
previous owner, including background counts. They cannot restore that
owner or count after further changes or a failed membership check.
A member list or detail requested after that observation can confirm
a transfer back. The earlier receipt cannot revoke that new ownership.
Without an intervening change, an original-owner snapshot taken before
the transfer result cannot override success, even if a delayed list
started its count read after submission. A closed dialog cannot show a
success message or trigger a follow-up refresh.

The transfer endpoint's explicit 409 `account ownership changed, reload and retry`
retires the old owner actions and triggers a fresh membership check. It
does not prove a successful transfer or loss of all membership. Other
conflicts and transient failures leave the current dialog available for retry.
Self-transfer and transfers on another owner's behalf require a fresh list.
A transient refresh failure keeps only still-authorized cards. An explicit
owner-only rejection closes the old ownership controls and refreshes the
card without removing manager access. This rejection invalidates pending
reads of the former owner immediately, including when it comes from a
user search and the next owner is still unknown.
Only active accounts belong on the member page, including when the viewer
is an administrator. Administrator
console access to inactive details is unchanged. An active detail proves
membership when the viewer matches the owner or a listed manager. Otherwise
the member page checks the complete member list, regardless of the cached
profile role or session renewal. Success on a separate action does not
establish membership.
A missing manager profile alone does not revoke it. While the identity
lookup is pending or unavailable, a background count can fill the exact
row authorized by the list without granting access or filling a dialog.
Opening details without a known identity requires member verification.
An explicit change of owner immediately retires the former owner's
controls and confirmations, even if the membership check then fails.

A successful member check covers the complete active account list. It
reconciles all cards, including omissions, against newer per-account facts.
Concurrent details may share a check started after them. Verification does
not recursively trigger count reads. A temporary failure is not an empty
list.

Lists, background counts and open details share per-account request order.
A denial withdraws the card immediately at the denying request's position
in that order. A later successful list may restore membership, even when
already in flight. A failed list cannot restore it. A newer active detail
that proves membership can also restore a withdrawn card and its count
without reopening the old dialog. Navigation waits for these still-relevant
reads or a submitted creation before concluding that the last account is
gone. Creation requires representative access at dispatch.
A successful creation establishes ownership for the initiating session
even if representative access has since ended. The initial owner returned
by creation enters the same ordering as owners from lists and details.
Creation cannot reopen dismissed controls or override newer membership
evidence for the same account.
An earlier list cannot remove the new card, replace newer ownership or
reinstate lost access. Closing a detail dialog only stops dialog updates.
Its current response can still update the card owner and key count,
including when a reopened dialog has already reported a transient error.
A change of owner or status invalidates affected dialogs. A later explicit
detail failure remains visible until a newer successful read. Background
count failures cannot mask usable details. Transient failures do not count as
authorization evidence.

## Boundaries

- One team account per department.
- No automatic ownership transfer from directory sync.
- No parent-department read-only view; access is granted by adding a manager.
- No per-department spending cap; Relay group limits still apply per
  subscription.
