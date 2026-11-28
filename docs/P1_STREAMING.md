# P1 streaming architecture

The existing FastAPI application serves an authenticated POST SSE endpoint. Fetch
sends the normal session cookie, CSRF token and same-origin header. Both account
and IP AI rate limits apply. NVIDIA's OpenAI-compatible chat API is called with
`stream: true`; its model reference documents SSE deltas and `[DONE]`:
https://docs.api.nvidia.com/nim/reference/nvidia-nemotron-3-5-lightning-30b-a3b-infer

An asynchronous provider adapter validates UTF-8 SSE frames incrementally, enforces
size/time limits, rejects tool calls and requires a successful finish plus `[DONE]`.
Reasoning fields are never rendered. Existing structured JSON jobs are unchanged.
Unsupported providers retain an explicitly labelled complete-response path.

The chat controller reuses the existing RAG, evidence boundary, citation validation,
title generation and atomic persistence. A bounded worker bridges synchronous RAG
to asynchronous provider I/O. Named events are `status`, `delta`, `reset`,
`complete` and `error`. A citation repair resets the unverified draft. `complete`
is emitted only after the user/assistant pair commits. Request IDs retain existing
idempotency; retrying a committed request replays it without another insert.
Disconnect/cancel invalidates the worker and cancels upstream I/O. Ownership,
consent, session validity and the conversation lease/version are checked again
before persistence. Partial generations are never stored as completed messages.

The browser decodes fragmented UTF-8 and SSE frames, batches safe Markdown and
math/code updates to one draft bubble, and reuses rendered history. Drafts are labelled
unverified and never receive interactive citation metadata. Automatic follow uses
instant frame-batched scroll updates only while near the bottom. Reader movement
upward pauses follow; Jump to latest uses smooth scrolling unless reduced motion
is requested. Status announcements avoid reading every token aloud.

Tests use isolated databases and synthetic documents. Live provider probes use
synthetic prompts and never the student database. No recovery migration runs.

The existing nonstreaming message route is retained for integrations. Native Gemini
uses a labelled complete-response path; no simulated text increments are generated.
NVIDIA streaming has a 240-second total budget, a 60-second idle-read limit,
4,096 output tokens and a 64,000-character cap. Incomplete or length-limited output
fails closed. A citation repair may make one additional bounded provider request.
Cancelling generation closes upstream chat I/O; synchronous RAG already in progress
may finish in its bounded worker, but the cancellation guard prevents answer storage.

## Verification entry points

- `python -m pytest --basetemp=output/<new-isolated-test-directory>` runs backend,
  decoder, security, recovery-verifier and jobs tests. Node enables the native
  browser decoder contract; it is skipped explicitly when Node is absent.
- `tests/browser_streaming_fixture.py` installs a synthetic provider only when
  explicitly called with `STUDYFORGE_DATA_DIR` under `output/`. It does not launch
  a server. Browser QA calls the existing `run.main()` with this fixture installed,
  after checking that no other StudyForge instance occupies the selected port.
- `tests/browser_streaming_checks.js` and `tests/browser_completion_checks.js` are
  Playwright CLI `run-code` functions, run against that isolated fixture. The first
  expects a completed long answer; the second creates its own synthetic conversation.
- Screenshots and private local QA evidence belong under ignored `output/`.
