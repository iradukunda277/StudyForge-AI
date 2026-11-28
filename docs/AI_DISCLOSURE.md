# AI and third-party disclosure

Use this text in the repository and adapt it accurately to the final submission form.

## Runtime AI

After explicit consent in each conversation, StudyForge uses NVIDIA-hosted models through
the OpenAI-compatible NIM API:

- Generation: `nvidia/nemotron-3.5-lightning-30b-a3b`
- Embeddings: `nvidia/nemotron-3.5-embed-1b` (explicit 2048 dimensions)

General chat sends the student's message and recent conversation context. A grounded turn
additionally sends only retrieved excerpts from documents selected in that conversation.
The server does not send provider keys to the browser. Messages, page text, chunks,
vectors, citations, titles, and attachment links persist locally in SQLite and the local
uploads directory.

Passage and query embeddings are persisted under a versioned namespace. The active
chatbot requests bounded Markdown. General responses are rejected if they invent `[S#]`
markers; grounded responses are rejected unless every marker maps to an actual retrieved
filename/page passage. Explicit source questions with no evidence abstain.

Model output can still be incomplete, inaccurate, or unsafe. Students are told to verify
important explanations and cited pages. StudyForge does not make admissions, grading,
legal, immigration, employment, or hiring decisions.

Student Jobs queries the documented Himalayas API. Search terms and location filters are
sent to that provider. StudyForge displays source/application links but never applies.

## AI-assisted development

An OpenAI Codex coding agent assisted with:

- architecture and dependency auditing;
- the FastAPI/chat/RAG refactor;
- HTML, CSS, and JavaScript implementation;
- regression and provider-contract tests;
- live NVIDIA/Himalayas and browser verification;
- security review and documentation drafting.

Human review and approval are still required. No claim is made that all code was written
without AI assistance.

## Prior work

StudyForge extends supplied StudyForge v2 and the earlier Corpus Forge academic capstone.
Pre-existing document processing, database concepts, interface work, and project
materials remain credited to their original contributors. The November 19–20 rebuild
created the single-app chat architecture, normal conversation service, simplified UI,
attachment/Library workflow, and replacement verification suite while reusing and
isolating earlier safe utilities.

The extracted workspace contains no Git history, so this repository alone cannot prove
original creation dates, contributor permissions, or hackathon build-window eligibility.
Do not describe the whole project as newly created. Obtain contributor permission and
organizer guidance before submission.

## Third-party software

The server uses FastAPI, Uvicorn, Pydantic, httpx, pypdf, python-docx, python-dotenv,
itsdangerous, and SQLite. The browser bundles Marked, DOMPurify, KaTeX, Highlight.js, and
Bootstrap Icons locally. Their licenses are preserved in
`studyforge/static/vendor/licenses/`.

## Verification disclosure

Mocked tests use deterministic provider doubles and never consume real credentials.
Live verification is run separately and may incur provider usage. On 2026-11-20, live
checks used only privacy-safe synthetic/sample learning material and a generic Python job
query. They verified natural generation, 2048-dimensional persistent semantic embeddings,
the correct filename/page 2 citation, citation-free attached-document greeting,
persistence, natural incorrect-answer feedback, and 20 sourced Himalayas results. No
personal document, application, email, deployment, publication, or submission was used.

## Publication status

Nothing was published, pushed, deployed, or submitted by Codex. Publication and Devpost
submission require the owner's explicit approval plus the unresolved originality,
contributor, repository, video, team, and deployment checks in
`docs/SUBMISSION_CHECKLIST.md`.
