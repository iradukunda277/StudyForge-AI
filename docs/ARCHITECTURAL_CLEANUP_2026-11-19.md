# StudyForge architectural cleanup — November 19, 2026

## Pre-change dependency map

```text
run.py
  └─ run_studyforge.py
       └─ uvicorn → studyforge.server:app (FastAPI, port 5055)
            ├─ studyforge.core
            │    ├─ app.document_processing   ← shared utility trapped in Flask package
            │    └─ app.retrieval             ← shared lexical utility trapped in Flask package
            ├─ studyforge.rag → providers + SQLite embeddings/chunks/documents
            ├─ studyforge.tutor → rigid READY/AWAIT_ANSWER/PAUSED activity state
            ├─ studyforge.jobs → Himalayas/optional Adzuna
            └─ studyforge.admin → French administrative workflows

run_corpus_forge_legacy.py
  └─ app.create_app() (Flask, port 5000)
       ├─ app.routes / processor / generator / storage
       ├─ root templates/
       └─ root static/

dev_server.py → run_studyforge.main()
start_studyforge.* → duplicate launcher wrappers
```

FastAPI and Flask coexist because the StudyForge document layer reused two utilities from
the original Flask package while the complete legacy application, routes, templates,
entry point, tests, and Flask dependency were retained. The active browser at port 5055
does not render the root legacy templates or static assets.

## Conversation hijack

The current tutor creates structured activities for every grounded `message`, persists a
`pending` exercise, returns `AWAIT_ANSWER`, and treats that pending state as source intent
on later messages. That makes an ordinary greeting or topic change compete with the saved
exercise and selected PDF. The previous UI also exposed action selectors, guided-lesson
buttons, difficulty controls, quiz controls, progress cards, and a required naming dialog.

## Data retained by the rebuilt product

- Required: `users`, `courses` (internal foreign-key compatibility), `documents`,
  `doc_pages`, `chunks`, `embeddings`, `chat_sessions`, `chat_messages`,
  `chat_documents`, `job_preferences`, `job_cache`, and `job_link_checks`.
- Preserved but no longer allowed to control normal chat: `tutor_attempts`, `lessons`,
  `lesson_attempts`, `quiz_sessions`, `quiz_answers`, and `events`.
- Inactive: `admin_checklists` and `admin_drafts`; rows remain untouched in the active
  SQLite database.

## Protected runtime data

The cleanup preserves `.env`, `data/studyforge.db`, and every upload referenced by the
active database. Redundant SQLite snapshots, source/private ZIPs, and generated QA data
were removed without creating replacement backups.

## Cleanup target

The final runtime uses `run.py → studyforge.server:app` directly. Shared extraction and
lexical retrieval live in the `studyforge` package. The Flask application, duplicate
launchers, root legacy UI, generated HTML captures, rigid guided-study tests, and French
assistant runtime were permanently removed after dependency proof. Student Jobs,
document ownership, persisted vectors, page citations, existing chat rows, uploads,
provenance, and provider configuration remain active.

## Final inventory

### Retained and active

- `run.py` — the only launcher.
- `studyforge/server.py` — one 27-route FastAPI application.
- `studyforge/chat.py` — natural role/history conversation, consent, titles, persistence,
  source selection, replay safety and no guided state machine.
- `studyforge/core.py`, `document_processing.py`, `rag.py`, `providers.py` — owner-scoped
  documents, page chunks, persistent semantic/lexical vectors, NVIDIA generation and
  provider diagnostics.
- `studyforge/jobs.py` and `adzuna.py` — live Himalayas plus optional credentialed Adzuna.
- One HTML template, one product stylesheet, one product client script, local UI vendor
  assets/licenses, current tests, live verifier, samples, documentation and data.
- Existing user documents, conversations, database rows, provider configuration,
  attribution/provenance.

### Permanently removed

Deleted after dependency proof:

- Flask `app/`, root `templates/`, root `static/`, Corpus Forge launcher and upload tools;
- `run_studyforge.py`, `dev_server.py`, Windows/Linux wrappers;
- guided `studyforge/tutor.py`, French/admin `studyforge/admin.py`, v3 section/client;
- old guided/quiz/admin tests and verification scripts;
- generated HTML captures and a redundant KaTeX font copy.

The active source contains no import of Flask, the retired `app` package, tutor, or admin.
Flask, Werkzeug, Blinker, Jinja2, MarkupSafe, and unused Requests were removed from the
active dependency manifests.

### Preserved historical data only

Lesson, quiz, attempt, event and admin tables/rows remain in the existing active database.
The active server exposes no route that reads or mutates them; they cannot control normal
conversation.

### Verification

- Replacement deterministic suite: 36 passed, with one upstream TestClient deprecation
  warning.
- Python compile and JavaScript syntax checks: passed.
- Sanitized live verifier: NVIDIA general chat, persistent 2048-dimensional page vectors,
  correct filename/page 2 RAG citation, attached greeting without citations, persistence,
  and 20 Himalayas results passed.
- Browser: greeting, Python/follow-up, math/follow-up, automatic title, composer upload,
  Library, RAG, no irrelevant RAG, conversational incorrect-answer feedback, refresh,
  desktop/tablet/mobile, PDF preview and jobs passed.
- Publication/deployment/submission: not performed.
