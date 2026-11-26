# StudyForge AI verification — November 20, 2026

Mocked/contract tests and live external-provider tests are intentionally reported
separately. Automated tests strip credentials and never call paid APIs.

## Deterministic and mocked checks

Command:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Result: **36 passed, 1 non-test warning** in 6.91 seconds.

Coverage includes:

- empty New Chat with no course/title prompt;
- explicit consent and unchanged history after a rejected pre-consent message;
- greeting/general/follow-up context with no forced activity state;
- automatic and manually edited title persistence;
- Chat versus Study & Learn behavior without a forced quiz state machine;
- strict-source abstention without fabricated citations;
- upload hashing/reuse, detach, delete, cascade, ingestion status and vector cleanup;
- physical PDF page boundaries, offsets and content hashes;
- persistent mocked semantic passage vectors, broad-document sampling and page-accurate
  citation evidence;
- per-turn attachments, document/web provenance and deterministic provenance replay;
- optional Brave/SearXNG contracts, current-information routing and safe failure behavior;
- persisted light/dark themes and exact palette regressions;
- owner isolation and NVIDIA passage/query embedding payload contracts;
- retired course/lesson/quiz/admin/action route regressions and clean-schema exclusion;
- Himalayas parsing, attribution, unsafe-URL rejection and onsite honesty;
- same-origin mutations, cross-origin denial, CSP/cache headers and upload validation;
- same-origin-only private document preview.

Additional checks passed:

```text
node --check studyforge/static/workspace.js
```

Warnings:

1. Starlette reports that its current `httpx` TestClient compatibility path is
   deprecated in favor of a future `httpx2` package.

## Live external-provider verifier

Command:

```powershell
.\.venv\Scripts\python.exe tools\verify_submission.py `
  --output data\verification\chatbot-rebuild-live-2026-11-20.json
```

Historical result before artifact cleanup: **passed**. The generated report was removed
with the other redundant verification output.

| Area | Live result |
|---|---|
| NVIDIA generation | Nemotron 3.5 Lightning; 3 general turns; 0 source citations |
| Persistence | 6 general-chat messages restored; automatic title persisted |
| Semantic RAG | Nemotron 3 Embed 1B; 2 passage vectors; 2048 dimensions |
| Citation | Correct sample filename and physical page 2 |
| Attached greeting | General answer; 0 citations |
| Grounded persistence | 4 messages and attachment restored |
| Jobs | 20 live Himalayas records; all attributed; 0 applications sent |

The verifier used a temporary isolated database and privacy-safe generated two-page PDF.
It did not print model text, excerpts, prompts, keys, cookies, or job URLs.

## Real browser acceptance

A clean `run.py` instance at `http://127.0.0.1:5058` used an isolated temporary database
and was exercised with a real Playwright browser:

1. `hello` returned a natural live NVIDIA greeting.
2. A TCP/UDP question returned an ordinary conversational answer and upgraded the title
   from **General Chat** to **TCP vs UDP**; reload restored the history and title.
3. A protected 70-page cryptography PDF was uploaded through the composer. Library showed
   **Ready**, 70/70 readable pages, 47,868 extracted characters and 70 chunks.
4. A Caesar/Diffie-Hellman question returned four page-grounded sources (pages 55, 51, 58
   and 54); clicking a citation opened the same-origin preview on page 55.
5. `Where did you get your answer?` truthfully replayed the four persisted sources and the
   NVIDIA model identity.
6. In Study & Learn mode, an unrelated water-cycle request remained general conversation
   despite the attached PDF and did not invent citations or force a quiz.
7. Student Jobs returned six attributed Himalayas listings for the browser query.
8. Theme choice survived reload; `output/playwright/studyforge-light.png` and
   `output/playwright/studyforge-dark.png` were visually inspected at 1440×900.

The live-search toggle was also tested. Because no Brave key or SearXNG endpoint is present
in `.env`, the current-information request failed visibly as **not configured** and no
answer was fabricated. A grounded Study request that twice used invalid source markers was
also rejected after the bounded repair retry and was not persisted. These deliberate
negative paths account for the browser console API errors; successful paths were clean.

The temporary database, uploaded test copy, server process and Playwright session files
were removed after the run. The active database and student uploads were not modified by
browser acceptance.

## Not verified / remaining limits

- No public deployment, authentication/recovery, load test, cost test, formal
  accessibility audit, malware scanning, parser sandbox, or encryption-at-rest test.
- OCR is not included for image-only PDFs.
- Live web search still needs either `BRAVE_SEARCH_API_KEY` or a maintained
  `SEARXNG_BASE_URL` before its positive browser path can run.
- Provider output can still fail closed when it does not honor document citation markers
  after the one repair attempt; the failed turn is intentionally not stored.
- The reference mockup was not available as a local image, so formal side-by-side
  pixel-level design QA remains blocked even though independent responsive review passed.
- No publication, application, email, or Devpost submission occurred.
