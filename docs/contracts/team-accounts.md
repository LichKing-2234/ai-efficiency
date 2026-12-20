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

Organization accounts are stored in `team_accounts` as the canonical record. An
SSO sign-in as the account creates a hidden local user (`auth_source=relay_sso`)
that only binds browser sessions; it is excluded from the administrator user
list, people pickers, and directory offboarding candidates, so it is never
treated as a person or a leaver.

`Transfer` replaces the owner atomically and removes the previous owner's
manager row in the same transaction, so a completed handover immediately
revokes the old owner's access.

## Provisioning

Creating an account for a department:

1. Requires an administrator, or a representative of that department. A
   representative may not create an account for a department they do not
   represent, and the department is never accepted from an untrusted source.
2. Derives the Relay identity deterministically from the department id:
   username `team-<normalized-department-id>`, mailbox
   `<username>@invalid.account`. The domain is the organization-account domain
   so every synthetic identity stays out of the corporate namespace.
4. Generates the Relay password server-side and stores only its ciphertext in
   `team_accounts.relay_auth_password`. The plaintext exists only inside the
   provisioning call and the explicit credential-reveal response.
5. Creates the Relay user exactly like a personal account: no allow-list is
   pinned and the Relay assigns its default subscriptions. Optional additional
   groups are granted on top; a non-administrative caller may only grant groups
   they are subscribed to themselves.
6. Grants Relay user concurrency 5, matching sub2api's registration default;
   the admin create API would otherwise default to 0 (unlimited).

The two surfaces are separate code paths, not one path behind a flag:

- `CreateForRepresentative` (`POST /user/team-accounts`) accepts only a
  department. The account name is generated from the department, the owner is
  the caller, concurrency is 20 and only the Agent group is kept (every other
  default subscription is revoked). There is no member group picker.
- `CreateForAdmin` (`POST /admin/team-accounts`) accepts name, department,
  owner and any groups; it is the only surface with group choice.
7. Records the account, the owner row, and an `account_created` event in one
   local transaction. If any step fails, the Relay user is disabled so no orphan
   identity can authenticate.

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

Owner, manager, and administrator may retrieve the Relay username and decrypted
password. Every reveal appends `credentials_revealed` to the audit trail. The
password is decrypted in place and never cached.

## Usage

Usage is read from Relay and aggregated for the account itself, by day and by
key. It is attributed to the team account's Relay user, so it never appears in
any person's personal usage.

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

## Groups

Administrators reconcile an account's subscriptions from the console
(`PUT /api/v1/admin/team-accounts/:id/groups`): checked groups are assigned,
unchecked groups are revoked, and the change is recorded as a `groups_updated`
event. Representative-created accounts start from the Agent group only. Group
selection and group editing exist only in the administrator surface.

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
separate organization-account navigation); the account card shows ownership, credentials, and managers only. API keys,
access groups, usage, and the audit record are not rendered in the card (for
either role); keys are created by signing in as the account, and usage is read
from the AI usage center member details. The administrator console keeps
suspension, transfer, and manager management. The admin console page follows the
directory offboarding interaction: search, card list, typed confirmation for
transfer and suspend, and an audit drawer.

## Boundaries

- One team account per department.
- No automatic ownership transfer from directory sync.
- No parent-department read-only view; access is granted by adding a manager.
- No per-department spending cap; Relay group limits still apply per
  subscription.
