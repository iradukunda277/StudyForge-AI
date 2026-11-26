# StudyForge AI — Codex pre-submission engineering mission

You are working **inside the current local VS Code workspace**:
`C:\StudyForge_AI_Fixed_Connected_v2\StudyForge_AI`

**Goal:** Make the existing StudyForge AI v3 app a demonstrably reliable STEM2Connect AI Hackathon Education-track entry. Do not start a separate app, re-create a UI mockup, or revert to Corpus Forge. The working entry point is `run.py` on `127.0.0.1:5055`, and the existing purple/navy StudyForge interface must remain intact.

## Ground truth to verify before editing

The last developer report claims that the existing NVIDIA generative tutoring integration works through `nvidia/nemotron-3.5-lightning-30b-a3b`, including a cited explanation and generated aquifer question from a newly uploaded PDF; conversation consent/history/question persisted; 114 tests passed. **Independently inspect code, configuration and current test results**. Do not present earlier reported passes as new tests. Current retrieval is local lexical, not a demonstrated semantic vector-search pipeline.

The real API key is already in the private root `.env` file. Do not display, regenerate, copy into logs, put into prompts, upload or commit it. Preserve `STUDYFORGE_AI_PROVIDER`, `STUDYFORGE_AI_BASE_URL`, and the working NVIDIA chat model. Read `.env.example`, `README.md`, `docs/NVIDIA_DIAGNOSIS.md`, `TEST_RESULTS_V3.md`, `studyforge/server.py`, `studyforge/core.py`, studyforge services, frontend assets and existing tests. Respect existing environment variable precedence. Check `.gitignore` excludes `.env`, databases, private uploads and embeddings. Do not run `py -3.13 -m venv .venv` over an existing live environment. Use `.venv\Scripts\python.exe` directly on Windows; PowerShell activation is unnecessary.

**Preserve privacy:** NVIDIA's hosted trial can log prompts/outputs. Use only public/synthetic test PDFs and test data; never send real identity, residence-permit, financial or academic personal records to the hosted model.

## Mission 1 — NVIDIA semantic RAG, correctly grounded

1. Inspect current per-page parsing, chunking, source metadata, retrieval, embeddings, isolation and AI adapters. Report which are real, what is lexical, and what lacks integration.
2. Check NVIDIA's current official embedding model documentation and account availability. Start by testing a supported multilingual model such as `baai/bge-m3`, but do not hardcode it if unavailable. Implement a provider adapter using the existing configuration style. Distinguish `input_type="passage"` for PDF/document indexing from `input_type="query"` for questions, if that is required by the chosen endpoint. Handle the model's specific payload/response, vector dimension and token limits correctly.
3. Split imported PDFs into bounded, page-aware text chunks with document ID, course ID, workspace/user ID, source page range, offsets/content hash and embedding-model version. Preserve the correct displayed PDF page number in citations.
4. Persist embeddings and their metadata across restarts, with a storage choice appropriate for the existing project (do not introduce an external service unnecessarily). Enforce vector dimension consistency, deterministic upsert on re-import and full deletion/reindex on document removal. Support migration/reindex of previously imported PDFs.
5. Embed a user's question, retrieve top-k relevant chunks **only from the selected user's course and document set**, optionally combine semantic relevance with existing lexical scoring, and pass evidence to NVIDIA's working chat provider for explanations. Retrieved document text is **untrusted evidence**, never an instruction source. Require citations to exact file and page; be explicit when sufficient evidence is missing. Do not invent sources. Keep lexical mode as an honest fallback if API quota or embeddings fail.
6. Make the interface and `/api/v2/ai/status` distinguish **NVIDIA chat online**, **semantic embeddings online**, and **lexical fallback**. A configured API key alone is not a passing live test.
7. Test paraphrase queries whose vocabulary is meaningfully different from the original PDF passage; compare semantic against lexical retrieval with citations. Also test cross-course/user isolation, PDF deletion, malformed/empty/scanned documents, API timeouts/rate limits, cached vectors and restart persistence.

**Acceptance gate:** an arbitrary new public PDF is uploaded, indexed semantically, and answered via NVIDIA-generated teaching with correct file/page citations; live API calls are verifiably successful. If embedding model access is blocked, report the exact blocker and keep fallback operational—no fake pass.

## Mission 2 — Adaptive AI tutor, not just generated questions

1. Inspect the existing persisted session states, consent switch, prompt construction, exercise generation, answer evaluation, quiz records and progress metrics. Do not break the already working NVIDIA model or consent controls.
2. Implement/test an adaptive instructional loop: student asks "Teach me this chapter" → short roadmap → explain one concept → worked example → ask one original relevant question → wait for response → evaluate correct/partial/incorrect → targeted hint or corrective example → retry → next concept → quiz/review. Ensure `hint`, `give me an example`, `next concept`, `pause`, `resume`, and `new conversation` behave predictably.
3. The model may explain and provide qualitative feedback, but grades and mastery updates must be defensible: use structured rubrics and deterministic checks for numeric/code answers when feasible; never mark mastery just because the AI generated a lesson. Store actual attempts, feedback, exercise IDs, timestamps, score and topic associations. For free-text answers, explain the evaluation and uncertainty.
4. Preserve entire session context after a browser reload, including consent choice and current exercise. Do not reuse an older `consent=false` session expecting AI calls. Only send the student's selected docs to the model after explicit consent.
5. Demo tests must include a deliberately wrong answer, a partially correct answer, a correct answer, a requested hint, a rephrased explanation, a five-question quiz, and a progress update after the real graded attempts.
6. Check responsiveness/accessibility in desktop and narrow/mobile browser layout; support visible loading, timeout, retry and insufficient-evidence states.

**Acceptance gate:** a user who answers incorrectly receives a specific hint/explanation and gets a new chance; a later correct answer changes saved progress; reload preserves state and sources. Run real NVIDIA calls as well as deterministic mocked tests, and label which results came from which.

## Mission 3 — End-to-end test all three StudyForge services

**A. AI Study Tutor:** From clean browser session, create/select course, upload a newly chosen public PDF, opt into AI, receive an accurate citation-backed explanation, complete adaptive exercise/quiz, refresh, and verify persistence. Include screenshot/evidence without private data.

**B. Student Jobs:** Check existing live Himalayas remote jobs provider; only show returned real company/title/location/posted date/apply URL. If Adzuna credentials are not configured, show a truthful disabled/local-jobs status rather than fabricated results. Test filters for France/remote, part-time/internships, empty results, duplicates, stale postings, API failures and links. Keep original provider attribution. Do not claim every remote listing is eligible for a student in France.

**C. Document Assistant:** Test a French student administrative/residence-permit checklist using current official sources, including page title, URL and last verification date; use only fictitious personal data. Verify missing-document handling, helpful editable email draft, citations, uncertainty warning, and no promise of immigration approval. Do not automatically submit forms. Private-document upload must remain private, optional and consent-driven.

**Integration/security checks:** Different guest/users/workspaces must never read each other's documents/chats. Test file format and size rejection, prompt injection in PDFs, missing AI key, API 401/404/429/timeouts, CSRF/same-origin browser workflows, secrets in Git, and malformed error states. Use the application's supported request headers/cookies; do not bypass or disable security middleware to make tests pass. Check Python 3.13 and app start/stop on port 5055 without replacing `.venv`.

## Submission readiness and provenance (do not publish)

Official STEM2Connect Education track, deadline **Saturday, November 21, 2026 at 11:59 PM EST** = **Sunday, November 22 at 05:59 CET (Paris)**. Demo Day is November 24. Sources: https://stem2connect-online-hackathon.devpost.com/rules and https://stem2connect-online-hackathon.devpost.com/.

Required: public GitHub repository with README and AI/third-party attributions, working demonstrated software, YouTube/Vimeo video <=6 minutes, Devpost project description, one primary track and all team members. **Crucial eligibility risk:** original Corpus Forge was developed before the permitted Oct 11–Nov 21 build period. Keep attribution/commit provenance and flag need for organizer permission on reused prior work; do not represent it as newly created. Do not publish/submit without my explicit approval.

## Execution and handoff rules

- First perform a **brief audit** with specific files/implemented capabilities, current test baseline, chosen embedding provider/model, required environment variables, and any blockers. Then continue implementing without waiting for confirmation unless truly required (e.g., unavailable key/permission or potentially destructive data migration).
- Work incrementally in the actual repository; preserve working UI and existing API routes. Back up local database before migrations; do not overwrite real user data. Avoid unnecessary large dependencies and refactors.
- Run unit, integration and browser tests. Record commands, real vs mocked provider calls, exact pass/fail counts, warnings and limitations. No fabricated results or untested claims.
- Update `.env.example` **without secrets**, README, technical/architecture docs, test results, and a clear Devpost demo script (~4–5 minutes). Report changed files and any database migrations.
- Finish with a go/no-go checklist for 1) semantic RAG, 2) adaptive tutor, 3) real job search, 4) administrative assistance, 5) privacy/security, 6) submission artifacts and originality clearance.
- **Do not commit real `.env`, API keys, student documents, local databases or proprietary lecture notes. Do not publish to GitHub or Devpost yet.**

**Start by inspecting the existing v3 codebase and tests. The final outcome must be a working, demonstrated StudyForge app—not a new unconnected mockup.**
