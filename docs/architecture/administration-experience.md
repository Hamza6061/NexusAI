# Administration experience (milestone 62)

Nexumetria's private administration interface uses the existing administrator
routes and workspace session client. No new backend routes, schema migrations,
provider integrations or deployment changes are required.

## Navigation and data sources

The five sections are visible only after the private workspace and administrator
context have been verified. Desktop navigation sits beside the content;
on narrower displays the section controls wrap above it. Section selection
does not change the signed-in identity, make API requests, or write browser
storage. The selected navigation button exposes its current state to assistive
technology and focuses the destination heading.

| View | Source and purpose |
| --- | --- |
| Overview | Existing deployment summary: active and non-active accounts, monthly cloud attempts, estimated spend and configured budget. Also displays the current registration policy and observed process-local request outcomes. |
| Accounts | Previously authorized account catalogue, filtered locally by email or ID, role and status. Manage loads current account usage and controls from the account-specific API. |
| Invitations | Existing registration policy and outstanding invitations; issue and revoke remain subject to the server policy and authorization. |
| Operations | Existing process-local HTTP and chat metrics, operation latency bounds, returned agent results, tool traces and routing selections. |
| Audit log | Existing administrative audit metadata and cursor-based older-event loading. |

Overview estimates are derived only from the usage ledger. The budget indicator
is capped visually at 100% but its text preserves an over-budget percentage.
These estimates are not invoices, user charges or guarantees of provider
billing limits. Process-local counters reset with the application process,
and returned agent traces are not live model quality benchmarks.

The overview, account catalogue and audit data refresh together; successful
refresh retains the selected section and reloads any selected account. If
metrics or invitations alone are unavailable, their data and corresponding
overview summary are cleared and the dashboard reports partial availability,
not a false zero. A failed main refresh clears the previous snapshot and leaves
the refresh action available for retry. Malformed account details cannot
retain an actionable selection. Account quota edits are not stored locally;
refresh or closing the details discards unsaved changes.

## Administrative boundaries

Owner authentication, the active administrator account session and the bound
workspace identity remain mandatory. The server remains authoritative for all
privileged actions. Local filtering grants no additional access. Account
activation, suspension, session revocation, and quota reductions retain their
existing APIs and confirmation behavior. Role management and account deletion
remain offline maintenance operations. The browser cannot open registration,
raise deployment limits or promote accounts.

Registration policy is read-only in this interface. Invitation issuance still
requires invitation mode and shares a one-time code with the administrator;
no email is sent by the dashboard. The receipt is erased when leaving the
invitation view, refreshing, hiding the tab, performing another invitation
operation or losing the session. A receipt invalidated while a request is
pending cannot reappear upon switching back. Revoke and reissue if a code is
lost. Never include actual codes or personal account data in screenshots.

Session invalidation hides the entire dashboard, clears overview values,
account and invitation metadata, account filter text, quota inputs, audit
records and operational metrics. In-flight responses remain bound to the
verified session. No new third-party scripts, assets, analytics or storage
are used.

## Validation

Run the complete quality gates and the browser JavaScript regression suite:

```bash
python -m ruff check .
python -m ruff format --check .
python -m mypy
python -m pytest --cov=nexusai --cov-report=term-missing
node --test tests/frontend/*.cjs
```

The admin regression fixtures exercise navigation, filtering, budget display,
account actions and constraints, invitation receipt clearing, report failure
and session invalidation, without real credentials, emails or paid model
calls. A separate local desktop/mobile visual review is required. The
existing private operator deployment and security baseline restrictions are
unchanged; this milestone does not qualify the system for public release.
