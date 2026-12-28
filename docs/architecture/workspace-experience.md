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

## Answer export (PDF and Office files)

Completed assistant answers offer **Download PDF**, a format selector with a
**Download** button, and **Copy answer**.
An exact follow-up such as "Convert to PDF", "Export this as a PDF" or
"Download PDF" exports the latest completed answer in the current conversation.
Other exact follow-ups include "Convert to Word", "Convert to Excel",
"Make it a PowerPoint presentation" and "Export as CSV".
For an earlier reply, use that reply's own download controls. An incomplete latest reply,
an empty conversation or an attached image prevents follow-up export rather
than falling back to a model request.

The browser revalidates the existing workspace identity before preparing a file.
It aborts the operation if the conversation, view or session changes during
verification. Export uses the existing safe Markdown renderer and local browser
fonts to produce a bounded A4 PDF Blob, or the local Office writer to produce
a file in the requested format. It makes no model or search request,
does not consume a chat allowance, and does not persist an export or a synthetic
chat turn. The same-origin identity check still makes a server request. Download
URLs are temporary and are revoked on expiry or session invalidation. Files
already downloaded remain under the user's control.

The PDF includes the answer, conversation title, page numbers, headings, lists,
code, table contents and source references. URLs are printed as text; no remote
media, active PDF links or executable content are embedded. Inline typography
is simplified, mathematics retains its literal TeX, and tables wider than six
columns become labelled rows. Western text uses selectable PDF fonts; other
characters use local font rendering with Unicode ActualText metadata for
compatible PDF readers. Visual glyph coverage and text selection for those
lines depend on the local fonts and PDF viewer.

Shared limits: 64,000 answer characters or 4,000 lines, 100 source records and
24,000 characters of source metadata, and 24 MiB per file. PDF is limited to
60 pages. An exceeded limit
or rendering failure is reported without silently clipping the answer.

For acceptance, export a saved answer with headings, code, equations and sources
using its button, then type "Convert to PDF" in the same conversation. Confirm
that both downloads open as PDF files, the original answer is retained, and the
model-call and chat-usage counters do not increase. Check a long reply for page
breaks and confirm that an incomplete reply cannot be exported. Test on Safari
and Chrome with trusted localhost HTTPS. The feature does not change registration,
deployment authentication or the release security gate.

### Office formats

The browser writes genuine editable Office Open XML packages without a new
Python dependency, remote converter or model request. The download formats are:

- **Word (.docx):** title, headings, paragraphs, code and native tables.
  Tables wider than eight columns become labelled rows.
- **Excel (.xlsx):** a structured Answer worksheet and separate worksheets for
  each Markdown table, with a frozen header and wrapped text. Canonical,
  unambiguous decimal values in data tables become numbers; other values,
  including formula-like input, remain literal strings. There are no formulas,
  macros or external workbook links.
- **PowerPoint (.pptx):** editable widescreen slides paginated by headings and
  bounded text lines; tables use labelled rows. This is deterministic conversion
  of existing content, not AI summarization or creative slide generation.
- **RTF (.rtf), CSV (.csv) and plain text (.txt):** portable document and data
  formats. CSV uses UTF-8 with a BOM and neutralizes formula-like prefixes.
  Use XLSX for exact identifiers because spreadsheet CSV import may infer
  types, dates and leading zeroes.
- **Email (.eml):** an Outlook-compatible plain-text MIME message with a fixed
  subject and no recipient, remote media or automatic sending. Draft opening
  behavior depends on the installed email client.

Legacy conversion commands for DOC, XLS and PPT select the corresponding
modern OOXML extension; they do not generate legacy binary files. Access
(.accdb), Visio (.vsdx), Publisher (.pub), OneNote (.one) and proprietary
Outlook (.msg) are not implemented. CSV is suitable for import into a database.
This feature exports assistant answers, not arbitrary uploaded-file conversion.
Inline rich typography is simplified, equations retain literal TeX and sources
are included as text rather than active external relationships.

The Excel writer limits exports to 32 table worksheets, 128 columns, 10,000
rows per worksheet and 32,767 characters per cell (the safe renderer may
impose tighter limits). Long prose is split into cells. PowerPoint is limited
to 120 slides; expanded labelled table text is bounded. Unsupported or
malformed content and rendering limits fail explicitly rather than falling
back to model inference.

For acceptance, download each format using an existing completed reply and
open the result in the corresponding desktop application. Verify the Word
table, Excel numeric cells and inert formula-looking strings, editable slides,
source references and Unicode. Try exact export follow-ups; usage and
conversation history must remain unchanged. Check a signed-out or stale
session, an incomplete reply and attached-image requests. No model calls are
needed to exercise these export paths.
