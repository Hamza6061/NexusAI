# Private registration and invitation controls (milestones 60A–60B)

All modes retain the existing private owner authentication boundary and HTTPS
origin checks. They do not implement public signup, remove the owner gate, or
change the current deployment configuration. Do not distribute the shared owner
credential to public users. The invitation-only experience is exercised with a
synthetic email sender until a real delivery adapter is reviewed.

## Registration policy

The new immutable `Settings.registration_mode` setting
(`NEXUSAI_REGISTRATION_MODE`) selects:

| Mode | Behavior |
| --- | --- |
| `owner` (default) | Existing private owner-gated registration; mailbox proof required if email lifecycle is enabled. |
| `closed` | Reject both legacy and email registration, including outstanding registration proof redemption. Existing login, sessions and eligible password recovery remain available. |
| `invitation` | Require an active, mailbox-bound invitation at verification-code request and completion. Legacy registration cannot bypass proof. |

Closed mode requires production private accounts. Invitation mode additionally
requires the email lifecycle (including explicit sender injection), isolated
tenant workspaces, administration and usage controls. Setting changes require
restarting with a validated configuration, not a browser button. Closing
registration is a pause, not deletion of all outstanding enrollment proofs;
unexpired otherwise valid proofs may become usable when enrollment reopens.
Switching to invitation mode rejects unbound owner-mode codes. A revoked,
expired or consumed invitation cannot authorize its previously bound code,
even when the mode changes or a new invitation for the mailbox is issued.

The browser validates both capability fields before it displays account forms.
Closed mode hides account creation but leaves sign-in and, if enabled, recovery.
Invitation mode requests the invitation code with the email address. Only the
mailbox verification code and password are submitted at completion. The
invitation input is masked, is sent only in the JSON POST body and is cleared
on submission, navigation and cancellation. Resend requires re-entering the
invitation. No code is included in a URL, browser storage or logs.

## Operator API

Existing owner authentication, active admin session, workspace binding and
same-origin mutation checks apply. New routes, relative to
`/api/v1/admin/invitations`:

| Method/path | Contract |
| --- | --- |
| GET / | Current registration mode and unexpired invitations (ID, email, creation and expiry timestamps). |
| POST / | JSON with email address only. Creates an invitation in invitation mode, 201 with metadata and the raw code shown once. |
| POST /{id}/revoke | Revokes the invitation, 204. Returns 404 if missing. |

The repository checks active administrator role again within the database
transaction. Creating a duplicate active invitation or an invitation for an
existing account is rejected. Revoke the active invitation before issuing a
replacement. A raw code cannot be retrieved later and must not be included in
issues or chat transcripts. The authorized administrator should share it
privately with the intended recipient. The API does not send invitations
automatically. Issuance is disabled outside invitation mode; list and revoke
remain available for authorized administrators. The administration dashboard now lists outstanding invitations and the configured
registration policy. Issuance is available only in invitation mode; revocation
requires confirmation. A newly issued code is displayed once in an ephemeral
read-only field, cleared on refresh, navigation, tab hiding, another invitation
action, or session invalidation. The dashboard does not email codes or change
registration policy. If a code is lost, revoke and issue a replacement.

## Persistence and enrollment

Two additive SQLite tables store invitation metadata and a binding from an email
challenge digest to an invitation ID. Raw invitation codes contain 32 random
bytes encoded as 43 URL-safe characters; only their SHA-256 digest is stored.
Invitations last seven days, one outstanding per normalized email and at most
100 active invitations. Expired rows are cleaned on issuance. Revocation removes
the invitation but retains the pending challenge binding so the old proof cannot
fall back to owner-mode registration. Challenge expiry or rotation removes the
binding by foreign-key cascade. Existing email cooldown, challenge bounds and
deployment mutation budgets continue to apply.

Malformed codes use normal validation errors. Missing, mismatched, expired or
revoked well-formed invitations get the same generic 202 response from the
verification request endpoint, without a delivery task. This does not claim
identical timing, guaranteed delivery or public-grade rate limiting. Database
transactions serialize invitation creation, revocation, proof issuance and
completion. Completion checks the invitation again and atomically consumes it,
creates a verified ordinary user and records the audit event. Replays fail.
Failed account insertion rolls back consumption. No onboarding path can set an
admin role or raise quotas; new accounts inherit the existing default user role
and deployment policy. Existing admin promotions remain operator-only.

Audit entries include action, actor and non-secret identifiers, not invitation
codes. Invitation metadata is administrator-only and receipt responses are not
cached. Database backups now also contain invitation metadata and proof
digests; keep backup handling private. Restoring an older archive can restore
older enrollment state, so review and revoke outstanding invitations after any
future recovery before reopening enrollment.

## First-use guidance

New accounts created through either registration transaction receive an additive
`account_onboarding` record. Existing accounts without a record are treated as
already introduced; no conversation, document or credential is migrated. The
account page shows optional guidance after the initial sign-in and until the
user selects Finish introduction. Opening the workspace does not require
completing this step. The completion timestamp survives restart, is idempotent,
and is deleted by foreign-key cascade when the account is deleted.

`GET /api/v1/accounts/onboarding` returns only `{"pending": true|false}`;
`POST /api/v1/accounts/onboarding/complete` returns `{"pending": false}`.
Both require owner access, a current active session and an exact workspace
identity header. Completion rechecks the unexpired session inside the write
transaction. The guide never modifies roles, provider settings, quotas or
workspace content. No account or onboarding state is stored in browser storage.

## Validate offline

```bash
python -m pytest tests/unit/test_registration_invitations.py \
    tests/integration/test_registration_controls.py \
    tests/unit/test_account_email.py \
    tests/integration/test_account_email_api.py \
    tests/unit/test_account_onboarding.py \
    tests/integration/test_account_onboarding_api.py -q
node --test tests/frontend/*.cjs
```

All new tests use synthetic addresses and temporary databases. No paid model
or actual email calls are needed. The default deployment remains private.
Real email delivery, additional public abuse controls, security findings review
and public readiness remain future work.
