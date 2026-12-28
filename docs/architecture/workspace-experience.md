# Nexumetria workspace experience (milestone 61)

The private workspace remains a same-origin, server-served browser application.
The redesign changes presentation and browser interactions only: no new API,
permission, storage key, external script, stylesheet or cloud provider is
introduced.

## Views

- **Assistant:** Existing chat modes, model streaming, citations, mathematics,
  image analysis and opt-in memory. Conversation history is searchable by title
  locally in the current tab. Rename and delete use the existing conversation API
  and lock competing conversation actions during a mutation.
- **Knowledge library:** Lists verified indexed document metadata from the
  existing catalogue, offers filename search, sequential PDF/TXT indexing and
  a document-scoped "Ask about this" action. The action selects the exact
  document and opens the composer without sending a request. Selecting a mode
  that supports document context exposes the document selector. If a selected
  document disappears during catalogue refresh, a new explicit scope choice is
  required before document, combined or intelligent-routing requests.
- **Account usage:** Displays measured daily and monthly usage and configured
  allowances using the existing account-scoped report. Progress indicators
  are calculated only from returned counts and limits; no synthetic trends
  or billing figures are introduced. Unavailable and disabled states remove
  previous report values. Non-isolated local mode does not request this report.
- **Workspace settings:** Existing browser/server memory preferences, history
  clearing and saved research clearing remain available. Account and
  administration links retain their existing session and role checks.

View selection and filters are in-memory only. Switching views preserves the
draft and active conversation. Compact navigation uses an explicit close
button, backdrop and Escape; the main surface is inert while the drawer is open.
No user data is stored by the new views. Existing local-mode storage preferences
and isolated account persistence remain unchanged.

The workspace still initializes against the verified session and sends protected
API requests through the existing workspace client. Session invalidation clears
the document catalogue, search fields, conversation display, usage report and
draft; late catalogue or usage results cannot repopulate a closed workspace.

## Verification

Run the browser logic tests with synthetic account, document and usage data:

```bash
node --test tests/frontend/*.cjs
```

For a visual acceptance check on the private deployment, sign in and inspect
the Assistant, Knowledge library and Account usage views at desktop and compact
viewport widths. Check that an indexed document opens the composer with its
scope selected, search filters clear correctly, and the Settings controls and
account links remain available. Do not use real documents or send paid model
requests solely to test layout.

The workspace is still private. This milestone does not enable public
registration, bypass deployment authentication or resolve container vulnerability
findings. Usage estimates are not provider invoices or guaranteed spending caps.
