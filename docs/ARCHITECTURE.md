# StudyForge AI architecture

Verified implementation state: 2026-11-20. This is a local-demo architecture.

Security branch update (2026-11-27): the identity boundary below is historical.
`studyforge.auth` now owns additive accounts/session/rate-bucket tables. Private APIs
require a live account session; mutations also require a session-bound CSRF token.
Legacy owner IDs are preserved without automatic account adoption. Parsing is handled
by `parser_process` and a standalone `parser_worker`, with tested resource limits but
no filesystem/network isolation. See [SECURITY_REVIEW.md](SECURITY_REVIEW.md).

## Runtime boundary

`run.py` is the only active launcher. It starts `studyforge.server:app` on loopback,
normally `127.0.0.1:5055`. The FastAPI app exposes 31 routes for the web shell, health,
AI status, conversations, documents, export, and jobs. There are no active course,
lesson, quiz, tutor-action, progress, admin, French-assistant, or Flask routes.

```text
run.py
  └─ studyforge.server
       ├─ studyforge.chat
       │    ├─ studyforge.providers
       │    └─ studyforge.rag
       ├─ studyforge.core
       │    └─ studyforge.document_processing
       └─ studyforge.jobs → studyforge.adzuna (optional)
```

The static application is `studyforge/templates/workspace.html` plus one active
`workspace.css` and `workspace.js`. Local Marked, DOMPurify, KaTeX, Highlight.js, and
Bootstrap Icons assets avoid runtime CDN dependencies.

## Identity, consent, and storage

A signed, HTTP-only guest cookie scopes every resource. There is no account login or
recovery. Mutating API calls require `X-StudyForge-Request: 1`; cross-origin mutations are
rejected. Provider keys stay in server environment variables or the ignored `.env`.

SQLite stores users, an internal foreign-key workspace, documents/pages/chunks/vectors,
chat sessions/messages/document links, and job preferences/cache/link checks. The
`courses` table is retained only to preserve existing foreign keys. Old lesson, quiz,
attempt, event, and admin rows remain untouched for recovery but have no active runtime
consumer.

Consent is explicit per conversation and bound to the configured processing vendors.
General turns send the current message and recent history. Source turns additionally
send only retrieved excerpts from the selected attachments.

## Conversation pipeline

1. Validate the owner, request ID, message length, consent, provider configuration, and
   conversation lease.
2. Load the most recent 18 role-ordered messages.
3. Bypass retrieval for greetings and explicit general mode.
4. For attached documents, detect explicit source intent, broad document intent, or a
   follow-up to a sourced answer; otherwise require a relevance gate.
5. Call NVIDIA Nemotron for bounded Markdown.
6. Reject `[S#]` markers in general chat. For grounded chat, require every marker to map
   to an actual retrieved source and at least one supported citation.
7. Persist user/assistant messages, source metadata, request replay response, automatic
   title, version, and timestamp atomically.

There is no pending exercise and no `AWAIT_ANSWER` transition in the active chat service.
The assistant can teach, ask a comprehension question, and respond to an answer through
ordinary conversation history. Topic changes remain ordinary messages.

Nemotron uses non-streaming plain Markdown on the normal path. Live testing found that
NVIDIA JSON-schema responses could contain malformed JSON-escaped Markdown on longer
explanations despite reporting completion. Removing JSON from the chat path avoids that
transport artifact; citation validation remains deterministic and server-side.

## Document and semantic retrieval path

1. Validate extension/signature, 5 MB size, 100-page PDF limit, DOCX expansion bounds,
   and 500,000 extracted-character limit.
2. Content-hash the upload. Exact owner-scoped duplicate bytes reuse the Library row and
   stored file.
3. Preserve physical PDF pages. Create page-bounded chunks with ordinal, character
   offsets, and SHA-256 content hash.
4. Persist 512-dimensional local lexical vectors immediately.
5. On consented retrieval, create missing document passage embeddings in bounded batches
   and persist them by provider/base/model/dimension/input-contract namespace.
6. Create a query embedding using the provider's query input type. Rank with 85% cosine
   similarity and 15% lexical overlap; broad requests sample page-owned topics.
7. Return filename, physical page, excerpt, score, model namespace, offsets, and hash.

The verified semantic model is `nvidia/nemotron-3.5-embed-1b` with an explicitly pinned
2048-dimensional output. Passage and query modes have separate roles, and the persisted
namespace includes the endpoint, model ID, dimension, and asymmetric-mode version.
Live vectors persisted for both pages of the privacy-safe calculus PDF and were reused.
Provider availability errors fall back to truthfully labeled lexical retrieval.

`chat_documents` is the canonical many-to-many attachment link, synchronized with the
existing JSON list for compatibility. Deleting a Library document cascades its chunks and
vectors, removes bytes and links, and scrubs saved citation payloads without deleting the
conversation text.

## Browser layout

- Desktop: 198 px navigation, flexible chat, optional 390 px resizable preview.
- Tablet/phone: navigation drawer and preview overlay; no horizontal page overflow.
- Chat: sticky composer, attachment menu, sanitized Markdown, local code highlighting,
  KaTeX, copy/retry, citations, and loading/error states.
- PDF file responses permit only same-origin framing; every other page keeps
  `frame-ancestors 'none'`.

## Student Jobs

`studyforge.jobs` calls the documented Himalayas endpoint, normalizes records, rejects
unsafe URLs/expired entries, deduplicates, caches for ten minutes, ranks stated skills,
and preserves source/application links. It never infers unknown hours or eligibility and
never submits an application. Optional Adzuna France requires server credentials.

## Retirement and protected data

Retired code and redundant pre-cleanup backup artifacts were permanently removed after
dependency and runtime-path verification. The active `data/studyforge.db`, every database-
referenced file under `data/studyforge_uploads/`, and `.env` remain protected. See
`docs/ARCHITECTURAL_CLEANUP_2026-11-19.md` for the before/after inventory.

## Verification entry points

```powershell
# Deterministic, credential-free
.\.venv\Scripts\python.exe -m pytest -q
node --check studyforge\static\workspace.js

# Explicit live providers; sanitized metadata only
.\.venv\Scripts\python.exe tools\verify_submission.py `
  --output data\verification\chatbot-rebuild-live.json
```
