# StudyForge AI

StudyForge is a local, chat-first student assistant. It behaves like a normal NVIDIA
chatbot with no document attached, then adds page-cited semantic RAG when the student
selects Library documents. Student Jobs remains a separate, sourced Himalayas workflow.

The active product has one launcher and one web application:

```text
python run.py → FastAPI → http://127.0.0.1:5055
```

The former Flask/Corpus Forge app, rigid guided tutor, quizzes, French document
assistant, duplicate launchers, old UI, captured pages, and old tests were permanently
removed after a dependency scan proved they were outside the active import, route, test,
and configuration graph.

## What works

- Natural greetings, explanations, writing, coding, mathematics, topic changes, and
  follow-up questions through NVIDIA Nemotron.
- Conversational teaching and feedback without `AWAIT_ANSWER`, forced exercises, or
  special lesson controls.
- Automatic, persistent, editable conversation titles; New Chat has no setup dialog.
- PDF, DOCX, text, Markdown, CSV, Python, and JavaScript uploads from the composer.
- A reusable, content-hash-deduplicated Library with attach, detach, preview, search,
  delete, page text, chunks, and persistent vectors.
- NVIDIA `nvidia/nemotron-3-embed-1b` passage/query embeddings, hybrid retrieval, and
  filename/physical-page citations.
- An optional same-origin PDF preview panel opened from an attachment or citation.
- Markdown, sanitized HTML, highlighted code, and KaTeX mathematics using local assets.
- Live, attributed Himalayas job listings and original source/application links.
- Account/session isolation, per-chat AI consent, replay-safe messages, bounded
  uploads/responses, CSRF-protected mutations, and private workspace export.

### Security branch update — November 27, 2026

The security feature branch replaces browser guests with email/password accounts,
Argon2id hashing, expiring server-managed sessions, logout invalidation, and per-session
CSRF protection. Sign in or create an account, then use the same chat-first workspace.
Existing guest chats, documents and vectors remain preserved under their old owners;
new accounts do not inherit them. There is no password recovery or email verification.

PDF and other document extraction now runs in a credential-free, resource-limited
process with a killable timeout. This is **not a filesystem/network sandbox**; the
same OS user's authority remains. Keep this application on loopback. See
[`docs/SECURITY_REVIEW.md`](docs/SECURITY_REVIEW.md) for implementation, verification,
limits, dependency updates, and merge guidance. Historical verification below describes
the November 20 baseline; the security report records the new results.

## Start locally

Windows PowerShell with Python 3.13:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

Open `http://127.0.0.1:5055`. `run.py` binds only to loopback and selects the next
available local port when 5055 is occupied. Exact tested packages are recorded in
`requirements-tested-py313.txt`.

## Configure NVIDIA

Keep credentials in the ignored `.env` file or server environment. Never put a key in
browser JavaScript or commit it.

```dotenv
STUDYFORGE_AI_PROVIDER=openai
STUDYFORGE_AI_BASE_URL=https://integrate.api.nvidia.com/v1
STUDYFORGE_AI_API_KEY=your_private_key
STUDYFORGE_CHAT_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b
STUDYFORGE_EMBEDDING_PROVIDER=openai
STUDYFORGE_EMBEDDING_MODEL=nvidia/nemotron-3-embed-1b
STUDYFORGE_EMBEDDINGS=api
STUDYFORGE_JOB_PROVIDER=himalayas
```

The browser asks for consent before the first AI message in every conversation. General
chat sends the message and recent chat context. Grounded chat additionally sends only
retrieved excerpts from selected attachments. Provider-bound consent is invalidated if
the configured processor changes.

Nemotron returns bounded Markdown rather than JSON on the normal chat path. StudyForge
locally rejects source markers in general chat and requires every grounded marker to map
to a retrieved, owner-scoped passage before saving the response. This avoids malformed
JSON-escaped code while keeping citation validation server-side.

## Retrieval and persistence

Uploads are limited to 5 MB, 100 PDF pages, and 500,000 extracted characters. PDF chunks
never cross physical pages and retain offsets and SHA-256 content hashes. SQLite stores
local lexical vectors immediately. On a consented source question, missing NVIDIA passage
vectors are created in batches and persisted under a versioned provider/model/input
namespace; subsequent questions reuse them. Query embeddings use NVIDIA's `query` input
type. Ranking combines cosine similarity with lexical overlap. A provider outage is
reported as a lexical fallback, never as semantic success.

Explicit source requests abstain when retrieval has no support. Greetings bypass
retrieval even when a PDF is attached. Deleting a Library document removes its stored
bytes, page text, chunks, vectors, attachment links, and copied source payloads while
preserving conversation text. Exact duplicate bytes reuse the existing Library record.

## Student Jobs

The default integration calls the documented Himalayas search endpoint for live remote
roles. Cards preserve provider attribution, source URLs, application URLs, posting data,
country restrictions, employment type, and honest unknown-hours warnings. StudyForge
does not invent vacancies, determine eligibility, or apply. Optional Adzuna France
support remains available only when its server credentials are configured.

## Architecture

```text
run.py
  └─ studyforge.server (27 active routes)
       ├─ chat        natural conversation, titles, persistence, consent
       ├─ core        SQLite ownership and Library lifecycle
       ├─ rag         page chunks, lexical + persistent semantic retrieval
       ├─ providers   NVIDIA/OpenAI-compatible and optional Gemini adapters
       ├─ websearch   optional Brave or self-hosted SearXNG evidence
       └─ jobs        Himalayas and optional Adzuna normalization/caching
```

The internal `courses` row remains only for database foreign-key compatibility; students
never have to create or name a course. Historical lesson/quiz/admin rows are preserved in
the active database but no active route reads them. See
`docs/ARCHITECTURE.md` and `docs/ARCHITECTURAL_CLEANUP_2026-11-19.md`.

## Verification

Deterministic/mock tests never use real credentials:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
node --check studyforge\static\workspace.js
.\.venv\Scripts\python.exe -m pip check
```

Current result: **36 passed, 1 non-test deprecation warning**. The suite covers normal
chat, history, consent, automatic titles, Chat versus Study & Learn behavior, strict-source
abstention, upload reuse/deletion, ingestion status, page boundaries, persistent semantic
vectors, document and web provenance, owner isolation, NVIDIA contracts, Brave/SearXNG
failure handling, Himalayas normalization, retired-route regressions, security headers,
themes, and same-origin PDF preview.

The live verifier is separate and may incur provider usage:

```powershell
.\.venv\Scripts\python.exe tools\verify_submission.py `
  --output data\verification\chatbot-rebuild-live.json
```

On 2026-11-20 a clean isolated real-browser run passed live Nemotron greeting/general
chat, automatic-title persistence, a 70-page document upload, page-cited grounding,
provenance replay, unrelated attached-document isolation, Student Jobs, and persisted
light/dark themes. Deliberate negative checks produced visible API errors for an
unconfigured live-search provider and rejected invalid citation output; no fabricated
answer was saved. Playwright session files and the isolated database were removed after
verification; the retained screenshots and full results are listed in `TEST_RESULTS.md`.

## Privacy and limitations

This remains a local demo. Account sessions and server-side ownership checks now protect
the workspace; account recovery, email verification, MFA, encryption at rest, a dedicated
filesystem/network parser sandbox, malware scanning, production monitoring, retention
operations, load/cost testing, formal accessibility audit, OCR, and a public privacy
policy remain unfinished. DOCX/text citations refer to extracted sections rather than
guaranteed rendered pages. The launcher deliberately ignores forwarded IP headers and
continues to bind only to loopback.

The screenshot reference was visible in the conversation but unavailable as a local
image file, so independent responsive visual review passed while formal pixel-level
side-by-side QA remains blocked; see `design-qa.md`.

## Disclosure and submission status

StudyForge extends supplied StudyForge v2 and the earlier Corpus Forge academic capstone.
An OpenAI Codex agent assisted with audit, implementation, tests, live/browser QA, and
documentation. Third-party UI libraries and licenses are under
`studyforge/static/vendor/licenses/`. Full disclosure: `docs/AI_DISCLOSURE.md` and
`docs/PROVENANCE.md`.

Nothing was pushed, published, deployed, emailed, applied, or submitted. The supplied
deadline is **November 21, 2026 at 11:59 PM EST** (**November 22 at 05:59 CET in Paris**).
Public release and Devpost submission still require contributor/originality clearance,
final repository/video/team details, and the owner's explicit approval.
