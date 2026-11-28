# P1 implementation and verification

Date: November 28, 2026. Branch: `feature/p1-ai-streaming-smooth-scroll`.
Starting commit and unchanged main: `bb243cc2220b8e4c10c326573e86cabeb9202424`.

## Result

NVIDIA responses now reach the browser as real provider deltas through authenticated
POST SSE. The existing chat pipeline performs ownership-scoped retrieval, builds the
untrusted evidence prompt, validates citations and saves the complete user/assistant
pair in one transaction. Exact source markers are included in evidence to make the
required format explicit to Nemotron. Invalid drafts are rejected, including after
the existing single repair attempt. No citations are appended or fabricated locally.

Stop/disconnect cancels upstream generation and prevents partial answer storage.
The session, consent, owner and conversation version are checked before persistence.
Request IDs prevent duplicate committed messages; replay includes the saved title.
The original nonstreaming API and structured jobs provider remain available.

The frontend shows an immediate status and an unsaved draft, batches sanitized
Markdown/math/code rendering, reuses saved message nodes and provides Stop/retry.
Automatic follow pauses for reader input. Jump to latest supports keyboard activation
and reduced motion. Resize/layout changes do not masquerade as reader scrolling.
See [the architecture](P1_STREAMING.md) for transport and resource limits.

## Deterministic verification

The complete pytest suite passes **147 tests**, including 27 new P1 cases. The two
existing warnings concern Starlette TestClient/httpx and pypdf's deprecated add_js
test helper. No tests were skipped in this environment.

New coverage includes greetings, long answers, exact delta reconstruction, fragmented
UTF-8/CRLF SSE, malformed/truncated/tool-call responses, size bounds, timeout/provider
failures, physical-page citations and citation repair, malicious document instructions,
cross-account retrieval/vector isolation, CSRF/consent, expiration/logout during a
turn, active leases, IP throttling, persistence, replay and request-ID conflict.
An actual ASGI disconnect closes the mocked upstream generator and stores no partial
messages. Native Gemini's explicitly nonstreaming path is covered.

Node exercises five contracts against the exact browser SSE reader, including an
oversized frame supplied in three-byte fragments using a backpressured stream.
Recovery verifier strict REAL/INTEGER tests and the existing chatbot/jobs tests pass.
All automated databases and uploads are isolated under test temporary directories.

## Live NVIDIA verification (separate from mocks)

Model: `nvidia/nemotron-3.5-lightning-30b-a3b` at the configured NVIDIA endpoint.
The adapter probe returned 16 genuine content deltas, first text in 0.900 seconds,
193 characters in 1.052 seconds, with validated stop and `[DONE]`.

A separate synthetic account/PDF exercised the real chat controller. General chat
persisted successfully. The grounded answer streamed nine content deltas, first text
in 0.903 seconds, and cited `synthetic-botany.pdf`, physical page 1, as S1. There
were four saved messages after both successful turns. Replay added no messages;
integrity and foreign-key checks passed in this isolated database.

The initial live grounded drafts omitted citations and were rejected without saving.
Making allowed marker strings explicit in the prompt resolved that observed case;
strict citation validation remains in place.

The configured semantic embedding endpoint returned `model_unavailable`. Live RAG
therefore used the existing labelled lexical fallback. Mocked semantic/vector
isolation tests pass. No embedding model configuration or existing vectors changed.

## Browser verification

Chrome via Playwright used the existing launcher/application with a synthetic
provider and isolated database. Checks passed at 1440×900, 820×1180 and 390×844:

- Progressive text, activity indicator, Stop, retry, saved history and reload.
- Near-bottom follow, pause while reading, keyboard Jump to latest, viewport resize.
- Unchanged reader position as additional text arrived, and after completion.
- Markdown, rendered mathematics, highlighted code, citation metadata and PDF preview.
- Reduced-motion preference and no horizontal viewport overflow.
- Touch-enabled mobile context plus native Chrome touch input: scroll position moved
  upward from 6817.33 to 6459.33 and Jump to latest became available.

No browser console errors or warnings were recorded in either QA session. No tasks
over 50 ms were recorded during the final sampled streaming/scroll checks; this is
not a comprehensive performance profile or physical-device benchmark.

Screenshots and detailed local evidence are intentionally ignored by Git:

- `output/playwright/desktop-streaming.png` and `desktop-reading.png` (1440×900).
- `output/playwright/tablet-streaming.png` and `tablet-reading.png` (820×1180).
- `output/playwright/mobile-streaming.png` and `mobile-reading.png` (390×844).
- `output/playwright/desktop-citations.png`.
- `output/p1-verification/`: pytest/JUnit, browser results, live metrics and audits.

## Files changed

| File | Purpose |
| --- | --- |
| `studyforge/provider_stream.py` | Bounded asynchronous NVIDIA/OpenAI SSE adapter |
| `studyforge/chat_streaming.py` | Cancellable streaming controller and live guards |
| `studyforge/chat.py` | Shared claim/save lifecycle, exact markers, replay title |
| `studyforge/server.py` | Authenticated streaming route and shared IP AI limit |
| `studyforge/static/stream.js` | Incremental browser UTF-8/SSE reader |
| `studyforge/static/workspace.js` | Draft/retry/Stop rendering and reader-aware follow |
| `studyforge/static/workspace.css` | Stream controls, indicator and scroll styling |
| `studyforge/templates/workspace.html` | Accessible controls and stream reader asset |
| `tests/test_streaming.py` | Provider/controller/security/persistence regressions |
| `tests/test_stream_client.py` | Execute native browser decoder contracts |
| `tests/stream_client_checks.cjs` | Fragmentation, interruption and size contracts |
| `tests/browser_streaming_fixture.py` | Explicitly isolated synthetic browser provider |
| `tests/browser_streaming_checks.js` | Responsive scroll, Stop/reload and keyboard QA |
| `tests/browser_completion_checks.js` | Completion, retry, citations and reduced motion |
| `docs/P1_STREAMING.md` | Architecture, limits and verification entry points |
| `docs/P1_VERIFICATION.md` | This report |

## Safety and remaining limitations

Secret/sensitive-data scanning covers tracked source, proposed new files and reachable
history, including comparison against known private values and hashed private text.
No credentials, student records, PDFs or databases are included. Import-safety checks
pass for streaming modules, the browser fixture and recovery tools. Recovery strict
SQLite type checks remain enabled. Historical production recovery fingerprints are
not used as a gate after legitimate student activity.

No production database writes or schema migrations were performed. Library recovery
was not rerun. No PDFs, ownership or user conversations were changed by testing.
No runtime dependencies, second runtime server/launcher, backups or archives were
introduced. Main and existing branches are preserved; no merge, push or deployment.

Remaining limits: live semantic retrieval needs the existing embedding configuration
investigated separately; only Chrome and emulated mobile sizes were tested, not
physical phones, Safari or Firefox. Synchronous retrieval may finish after Stop,
but guards prevent saving its cancelled answer. Output/timeout bounds fail closed;
model citation accuracy beyond valid source IDs still requires student review.
Local audit results do not constitute external security certification. P1 remains
on its feature branch for review before any separately approved merge.
