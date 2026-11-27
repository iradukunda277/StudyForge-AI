# Source provenance and contribution record

## Supplied foundation

This workspace was provided as StudyForge v2, derived from an earlier Corpus Forge
academic capstone. The original contributors retain credit and rights to their work;
this record does not assign authorship or grant a license.

The supplied foundation included document parsing/retrieval concepts, SQLite data,
uploads, StudyForge pages, the Corpus Forge Flask application, learning/quiz flows,
reports, samples, and historical tests. The complete pre-cleanup source, databases,
private configuration, and uploads were backed up before migration.

## November 19–20, 2026 rebuild

With Codex assistance, the active product was rebuilt around:

- one launcher (`run.py`) and one FastAPI application;
- a normal role-based chatbot with no guided state machine;
- automatic/editable titles and persistent conversations;
- per-chat consent and selected-document scope;
- composer upload, shared deduplicated Library, detach/delete/preview;
- page-bounded chunks and persistent NVIDIA passage/query embeddings;
- server-validated citation markers and strict-source abstention;
- a minimalist responsive black/navy interface based on the user's mockup;
- retained Himalayas/optional Adzuna job integration;
- focused deterministic tests, sanitized live verifier, browser evidence, and current
  submission documentation.

Safe extraction behavior was isolated into `studyforge/document_processing.py`; active
code no longer imports the Flask package. The Flask app, rigid tutor, quiz/admin/French
assistant UI and runtime, duplicate launchers, old pages, old tests, and obsolete
verification scripts were permanently removed after dependency verification.

## Cleanup evidence

Redundant pre-cleanup SQLite snapshots and source/private ZIP backups were permanently
removed. This cleanup deliberately excluded `.env`, the active `data/studyforge.db`, and
all database-referenced files under `data/studyforge_uploads/`. None of those private
runtime files may be published.

## Runtime providers and libraries

- NVIDIA NIM generation and embedding models are hosted services; no weights are bundled.
- Himalayas supplies live remote job records. Optional Adzuna/Gemini/OpenAI-compatible
  adapters remain configurable but were not required for the final live acceptance.
- Browser library licenses are retained under `studyforge/static/vendor/licenses/`.

## Competition status

The supplied workspace had no `.git` history. On November 27, 2026 (Europe/Paris), the
owner explicitly authorized initializing an independent repository in the existing
folder. Its initial source baseline is
`9b93f02c66cf345681f4a63bd6ddfa3da4f4277b`. That commit records the supplied source at
initialization; it does not prove the project's original creation date or reconstruct
earlier history. The configured remote is `iradukunda277/StudyForge-AI`; the security
work is confined to `feature/security-auth-ai-sandbox`.

Contributor permission and organizer clearance for reuse during the competition window
remain unresolved. Nothing was published or submitted by this work. Preserve this file
and `docs/AI_DISCLOSURE.md` in any future repository or submission.
