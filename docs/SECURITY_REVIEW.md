# StudyForge security implementation report

Date: November 27, 2026, Europe/Paris. Security mission deadline: November 29, 2026.

## Git identity and preservation

- Repository: `C:\StudyForge_AI_Fixed_Connected_v2\StudyForge_AI`.
- Verified remote: `https://github.com/iradukunda277/StudyForge-AI.git`. GitHub reported
  the independent repository as private and empty when checked. No remote writes occurred.
- Initial baseline: `9b93f02c66cf345681f4a63bd6ddfa3da4f4277b`.
- Work branch: `feature/security-auth-ai-sandbox`. `main` remains at the baseline.
- The owner explicitly authorized initialization after the first attempt correctly
  stopped for missing Git metadata. This new commit does not establish the project's
  original creation date; prior contributor credit remains in `PROVENANCE.md`.
- All 129 prospective baseline files were audited. No private environment credential
  matched the proposed source, and no sensitive paths were staged. `.env.example`
  contains blank credential fields. `.env`, private environment variants, `data/`,
  uploads, databases/sidecars, `.studyforge_secret`, virtual environments, caches,
  logs, outputs, personal PDFs/Office documents, and archives are ignored.
- Final source audit covered 140 tracked/proposed files, with zero credential matches;
  private-path exclusions and empty secret fields in `.env.example` were rechecked.
- No project copy, ZIP backup, data reset, merge, push, publication, visibility change,
  or deployment was performed. Tests use new synthetic databases under ignored `output/`.

The initial `.git` directory is owned by the command sandbox account. A persistent
global Git trust exception was rejected by automatic approval review because it was
not explicitly authorized. No global setting was changed. Git commands were run with
`-c safe.directory=C:/StudyForge_AI_Fixed_Connected_v2/StudyForge_AI` for this one project.

## Verified baseline weaknesses

The source assessment is separate from exploit claims. In particular, missing parser
limits do not establish arbitrary code execution, and possession of a session cookie
was a prerequisite for the replay finding.

| Finding | Evidence and impact | Implemented control |
| --- | --- | --- |
| No server-side guest session expiry/revocation | `server.py` accepted an untimed signed `sf_guest` ID; browser `max_age` did not prevent replay. No logout invalidation existed. | Opaque session tokens, authoritative database records, expiration, rotation and revocation. |
| Cookie reset bypassed AI throttling | New guest cookies created fresh owner IDs and fresh in-memory rate buckets. | Account authentication plus shared SQLite account/IP rate windows; registration/login and upload/reindex limits. |
| Untrusted parser ran in the web process without an execution budget | `core.pdf_pages` parsed and extracted before checking text length, with no killable process boundary. | Dedicated parser process with tested CPU/memory/process/output/time limits. Filesystem/network authority remains a limitation. |

The baseline review found owner checks at chat, file, preview, document, and retrieval
consumers. No cross-owner IDOR was verified. The implementation retains those checks
and additionally checks ownership immediately before writing semantic vectors.

Dependency findings were reviewed separately from the offline source assessment:

- Bundled DOMPurify 3.2.6 fell in an affected advisory range; it is now 3.5.0.
  An application-specific exploit chain for that old version was not demonstrated.
  See the [DOMPurify advisory](https://github.com/advisories/GHSA-v8jm-5vwx-cfxm).
- Old KaTeX 0.16.22 was exposed to a conditional trust-bypass advisory requiring
  existing prototype pollution, which was not found here. It is now 0.19.1; trust
  remains disabled. See the [KaTeX advisory](https://github.com/KaTeX/KaTeX/security/advisories/GHSA-238p-pmpm-9mq7).
- Local `pip` 24.3.1 had advisory records, including duplicates. The development
  installer was upgraded to 26.3. These were installer findings, not demonstrated
  web runtime exploits.
- Final Python and pinned browser dependency audits report no known vulnerabilities.
  Advisory databases cannot establish the absence of undisclosed vulnerabilities.

## Authentication and data isolation

`auth.py` adds `accounts`, `auth_sessions` and `rate_buckets`; existing owner tables
and IDs are retained. Each registration gets a new random owner. Neither a signed
legacy cookie nor an email match claims old guest records. Repeated additive migration
was tested with synthetic legacy documents/chats, preserving rows and stored bytes.

Passwords use Argon2id: 64 MiB, three iterations, parallelism two, random salts, with
rehashing at login when parameters change. Passwords are 12–128 characters; plaintext
passwords and raw session tokens are not persisted. Only two password-hashing operations
run concurrently per process.

Session cookies are HttpOnly, SameSite Strict and host-only. Secure is enabled for HTTPS
or `STUDYFORGE_HTTPS=1`; loopback HTTP remains usable. Tokens are 256-bit random values,
stored only as SHA-256 hashes. Authentication rotates the pre-login token. Server
expiration is 12 hours absolute and approximately 30 minutes idle (activity writes are
coalesced to one minute); pre-login sessions expire in 15 minutes. Logout deletes the
server record, so a copied cookie fails afterward.

Every private API requires a live authenticated owner. Mutations, including login and
registration, require a token derived from that session, a custom request header, and
same-origin checks when Origin is present. Cross-site fetch metadata is rejected;
there is no permissive CORS configuration. Security headers and no-store caching also
apply to authentication errors. The launcher ignores forwarded client-IP headers.

Shared rate windows include login IP/email limits, registration IP/email limits,
180 API calls/minute/IP, 60 AI calls/minute/IP, 30 chat turns/minute/account, five AI
checks/minute/account, ten uploads/minute/account and five reindexes/minute/account.
Fixed windows can permit bursts at a boundary. Shared IPs also share IP budgets.

## Document and AI controls

- PDF extension, version/header and end signature are checked, followed by strict
  parsing and bounded object-graph validation. Script actions, automatic actions,
  embedded files, XFA and unsafe link schemes are rejected. Encrypted, malformed,
  over-100-page, oversized, and excessively expanded inputs fail closed.
- Uploads remain capped at 5 MiB; complete request bodies at 6 MiB, including chunked
  bodies. Extracted text is capped at 500,000 characters, PDF page streams at 8 MiB,
  and DOCX declared expansion at 20 MiB/2,000 entries. Existing 30-document quota remains.
- New upload filenames are random server-generated names outside static assets.
  New POSIX directories/files request modes 0700/0600. Windows uses inherited ACLs;
  POSIX modes do not establish Windows access isolation. Downloads enforce ownership
  and correctly encode Unicode display filenames. PDFs retain same-origin previews.
- All supported formats are parsed in a child process with a clean environment and
  isolated Python imports. NVIDIA credentials and the application dotenv loader are
  absent from that process's environment/import path.
- System instructions remain separate from JSON-encoded, user-role document evidence.
  Filenames, URLs and passages are explicitly untrusted. Citation markers are checked.
  There is no model tool dispatcher; unsolicited tool-call responses are rejected.
- Provider calls have concurrency limits, response size bounds, HTTPS validation,
  redirect refusal and timeout handling. Timeout tests confirm no partial turn is saved
  and no raw diagnostic/credential is returned. No live paid provider calls were needed
  for this security verification.
- DOMPurify sanitizes Markdown HTML. Citation buttons are built from text nodes after
  sanitization, rather than rewriting HTML attributes. Unsafe automatic-load elements,
  data attributes and styles are removed. CSP supplies a further execution boundary.

## PDF isolation: measured boundary and remaining risk

Windows tests exercised the actual constrained interpreter, not the venv launcher:
384 MiB committed-memory budget, nominal eight seconds user CPU (Windows checks this
periodically), one active process, 15-second wall timeout, 4 MiB output, two concurrent
parsers, and kill-on-job-close. Tests verified allocation rejection, child-process
rejection, OS CPU termination, wall timeout and oversized-output rejection.

A controlled canary outside the worker directory remained readable, and a controlled
loopback network connection succeeded. Therefore this is **not a filesystem/network
sandbox**. A compromised parser could still exercise the server OS user's authority,
including potentially reading credential files. Environment scrubbing does not remove
that authority. No real credential file was read by the boundary probe.

Docker's CLI is installed, but its Linux engine pipe was unavailable. A dedicated
container boundary could not be tested here. Before public exposure, use and test a
separate unprivileged parser service with no network, a read-only runtime, only one
input mount, bounded temporary storage and no application data/secrets mounts. Windows
AppContainer/restricted-token isolation was not implemented. POSIX hard-rlimit code is
included but this run did not execute Linux CI.

## Validation and UI review

The final complete Python run passed **76 tests**, with two dependency deprecation
warnings and no failures. Original chatbot, NVIDIA payload, RAG page/vector, Library
and Himalayas/jobs contracts remain covered. New tests cover registration/login,
wrong passwords, session rotation/logout/idle/absolute expiry, CSRF/CORS, cross-user
read/write/download/preview/export/retrieval, guest quarantine, malformed/active/large
PDFs, DOCX expansion, request limits, injection-as-data, tool-call refusal, provider
timeouts, throttling and process limits. No test uses real credentials or paid APIs.

Reproduction (choose a new basetemp path; pytest owns that disposable directory):

```powershell
.\.venv\Scripts\python.exe -m pytest -q --basetemp output/security-recheck --junitxml output/security-test-results.xml
node --check studyforge/static/workspace.js
node --check studyforge/static/auth.js
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m pip install -r requirements-security.txt
.\.venv\Scripts\python.exe -m pip_audit
npm.cmd ci --ignore-scripts
npm.cmd audit --omit=dev
```

`package.json`/lock record the locally bundled browser libraries. The updater
`tools/sync_security_vendor_assets.py` reproduces the two updated bundles and licenses.
Node is not required to launch the app. `requirements-tested-py313.txt` records the
tested application dependency closure, excluding optional audit tooling.

After the final mobile navigation adjustment, four focused migration/UI/header checks
also passed, along with JavaScript syntax checks. The migration check explicitly
recreates the missing auth tables/version-4 baseline in a disposable synthetic database
before upgrading twice; legacy document ownership and bytes remain intact.

Browser QA used real local HTML/JS/API and synthetic provider/job responses and documents
in a separate ignored data directory. This was not a fresh live NVIDIA or Himalayas
connectivity certification. Chrome was inspected at 1440×960, 390×844 and 320×740.

| UI check | Observed result |
| --- | --- |
| Registration and validation | Mismatched passwords produced a focused error; correcting them and pressing Enter opened the chat workspace. |
| Login/logout and keyboard | Wrong password rejected; correct password accepted with Enter; mobile sign-out returned to login; password/show-password controls reachable with Tab. |
| Themes and responsiveness | Light/dark screens inspected; theme persisted across logout; no horizontal overflow at phone widths. |
| Chat and consent | First-message consent appeared; normal messages persisted and replayed in the UI. |
| Library/RAG/PDF | Synthetic PDF uploaded, showed Ready, attached to chat, produced a page-1 citation and opened the authenticated PDF viewer. |
| Malicious output | Synthetic script/image-event/javascript-link payload did not execute; unsafe final elements/links were absent. CSP blocked attempted inline handlers during the negative probe. |
| Math library | Normal rendering succeeded; an untrusted JavaScript link command produced no link. |
| Jobs | Search rendered one clearly marked synthetic listing with Himalayas attribution and source/application links; no application link was followed. |
| Mobile navigation | Fixed menu availability outside chat and preview closure when switching views; verified Library/Jobs navigation and scrollable results. |

Screenshots are retained under ignored `output/playwright/`, including desktop login,
chat, PDF preview and jobs; mobile registration validation, Library, Jobs and login.
Browser snapshots/logs are under ignored `.playwright-cli/`. Expected wrong-login HTTP
errors and CSP violations from the deliberate malicious HTML probe are not described
as a clean console or as vulnerabilities that executed successfully.

## Files changed

- Auth/storage/API: `auth.py`, `core.py`, `server.py`, `parser_process.py`, `parser_worker.py`.
- AI/retrieval/launcher: `chat.py`, `providers.py`, `rag.py`, `run.py`.
- UI: `templates/auth.html`, `templates/workspace.html`, `static/auth.css`, `static/auth.js`,
  `static/workspace.css`, `static/workspace.js`, updated DOMPurify/KaTeX bundles and licenses.
- Verification: `tests/test_auth_and_ai_security.py`, `tests/conftest.py`, `tests/helpers.py`,
  `tests/test_semantic_rag.py`, `tools/verify_submission.py`, vendor sync tool.
- Configuration/docs: `.gitignore`, `.env.example`, Python requirement files, browser
  package manifest/lock, README, architecture/provenance and this report.

## Known limitations and merge recommendation

Prompt wording cannot guarantee that an LLM will ignore every malicious document;
tests establish structural separation and absence of executable tools, not universal
model compliance. No new harness, runtime agent, Codex, DeepSeek or agentic Gemini
integration was added; pre-existing optional provider adapters remain.

There is no email ownership verification, password recovery, MFA, account administration,
automatic legacy-data claim, malware scanning, encryption at rest, global disk quota,
production monitoring, formal accessibility certification or public-deployment approval.
Recovery of old guest data requires an operator-reviewed future migration with verified
ownership. Session/password/provider concurrency caps are per process; SQLite rate
buckets are shared by processes using the same database. Distributed/load/cost testing
and fresh live-provider acceptance are not part of this run.

Recommendation: suitable for an owner-reviewed **local-demo merge**, with the limitations
above accepted. Automated and browser checks passed. Public multi-user deployment remains
unsuitable without a tested parser permission sandbox and additional production controls.
No merge was performed; it still requires the owner's explicit approval.
