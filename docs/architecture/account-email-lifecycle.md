# Account email lifecycle (private backend and browser experience)

Milestones 59A and 59B implement the backend and browser experience. The default pilot registration and sign-in experience
continues unchanged. No real email is sent: there is no SMTP client, hosted
provider adapter, domain requirement or email service credential in this change.
The account UI selects the active private-pilot flow from the server. Do **not** enable
the account email setting in the running deployment yet.

## Boundaries and activation

The default `Settings.account_email_enabled` value is false. Enabling it requires
production private accounts, isolated tenant workspaces, the configured HTTPS
origin and owner token, plus an explicit `AccountEmailSender` injection into
`create_app`. The factory rejects a mismatched setting and sender at startup.
The existing container entry point does not inject a sender. New endpoints
return 404 when disabled; they still require owner authentication and the
existing origin, body size and request-budget checks when enabled.

Only test fixtures inject a capture sender. This is not a real mailbox proof
test and must not be used as a transport in an exposed deployment.

## Browser experience

`GET /api/v1/accounts/capabilities` is owner-protected, requires no account
session, returns the `email_lifecycle_enabled` boolean and
`registration_mode` string, and is not cached. The account page requires a valid capability response and an
authenticated account or confirmed signed-out session before displaying forms.
In the default owner registration mode, existing private account creation and
sign-in continue unchanged when email is disabled. See
[registration controls](registration-controls.md) for closed and invitation
modes. An unavailable or malformed capability response never selects the
legacy route as a fallback.

When enabled and enrollment is permitted, the Create account action requests
a verification code first.
The Forgot password action requests a recovery code for eligible, verified
ordinary accounts. Both use the same neutral message after a 202 response;
receipt is not confirmed. Users paste the full code and choose a password
with confirmation. The code, rather than the address entered on the request
screen, determines the mailbox used at completion. Registration uses the
server-returned identity for the next sign-in; recovery requires sign-in
with the address that received the code. Neither completion signs the user in.
A successful reset broadcasts the existing workspace-session change signal.

Codes and passwords travel only in same-origin JSON POSTs; redirects are
rejected. The forms do not put them in URLs or browser storage. Secrets are
masked before a request and cleared after network completion, cancellation,
resend, email changes or departure from the page. A page restored from the
back-forward cache is reloaded to recheck its session. Duplicate submissions and navigation between form
states are blocked while a request is pending. Resend targets the address from
the previous successful request and the server still enforces the cooldown.
There is no client-side claim of email delivery, eligibility or account
verification before the required response.

## Enabled API contract

All paths below are relative to `/api/v1/accounts`. All requests are same-origin
JSON POSTs and require the private owner gate.

| Path | JSON fields | Successful response |
| --- | --- | --- |
| `/email/register/request` | email | 202, empty body |
| `/email/register/complete` | code, password | 201, new account identity |
| `/email/reset/request` | email | 202, empty body |
| `/email/reset/complete` | code, password | 204, empty body |

When enabled, the original unverified `/register` route is blocked with 409.
Requesting a registration code never creates an account or chooses a password.
The mailbox recipient must supply the code and password together, then sign in
normally. Completion fails with a generic 400 for well-formed unusable codes;
invalid payloads receive the existing non-echoing 422 response. Neither
completion creates a session.

Requests for missing, ineligible, duplicate or throttled mailboxes and eligible
requests return the same 202 status and empty body. Delivery runs in a
post-response background task; failures generate a generic warning without
recipient or code. This is not a guarantee of identical response timing or of
delivery. There is no durable email queue. The operator must review timing,
provider latency, retries, delivery limits and abuse handling before any
public signup. Delivery adapters must use narrowly scoped credentials, bounded
timeouts, verified TLS and redacted logs; never put codes in a URL or response.

## Persistence and proof

The existing account SQLite database gains two additive tables:
`verified_account_emails` and `account_email_challenges`. No account, session,
password hash, role or tenant directory is rewritten on schema initialisation.
Older accounts retain their original sign-in behavior; they are **not** assumed
to have verified mailboxes. Existing unverified accounts and administrator
accounts are ineligible for email recovery. A separate operator-approved
migration/enrollment workflow is needed before offering recovery to them.

* Codes are 32 random bytes encoded as a 43-character URL-safe string. Only
  SHA-256 digests, purpose, normalized address, issuance/expiration timestamps
  and (for reset) internal account ID are persisted. Raw codes are passed only
  to the sender, never returned to the API client or logged.
* Pending proof expires after 15 minutes. Issuance is serialized with
  completion, with one active proof per address/purpose, a 90-second resend
  cooldown, rotation after cooldown and at most 500 pending rows. Expired rows
  are removed on subsequent issuance. The existing owner request budget
  remains in effect.
* Registration consumes the proof and inserts verified identity and hash in
  one transaction. Passwords never exist in pending challenges.
* Reset is restricted to active verified ordinary users. In one transaction,
  the store consumes the code, updates the existing scrypt hash, and deletes
  sessions and outstanding reset codes for that account. A password hash
  recheck within session issuance prevents a login that verified an older hash
  immediately before reset from creating a new session afterwards.
* Suspension, explicit session revocation, role changes and deletion also
  invalidate pending reset proof. Foreign-key cascading removes verified
  markers and challenges on account deletion. A password reset notice is
  attempted after completion; no password is included.
* Already admitted in-flight operations are not cancelled by reset. Subsequent
  account-gated requests no longer accept the old session.

## Validation and next stage

Run the offline focused tests:

```bash
python -m pytest tests/unit/test_account_email.py tests/integration/test_account_email_api.py -q
```

The tests use temporary databases, synthetic addresses and a capture sender;
they make zero paid model or external email calls. Verify the entire test
suite and perform a backup before a later deployment. The remaining email
work is an existing-account enrollment policy and a reviewed production
delivery adapter, with mailbox acceptance testing. Run
`node --test tests/frontend/*.cjs` for browser behavior tests. This foundation
is not a public registration feature or release authorization.

Design reference: [OWASP Forgot Password Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Forgot_Password_Cheat_Sheet.html)
and [Email Validation and Verification](https://cheatsheetseries.owasp.org/cheatsheets/Email_Validation_and_Verification_Cheat_Sheet.html).
