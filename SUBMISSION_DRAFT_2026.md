# StudyForge AI — Devpost submission draft

**Project title:** StudyForge AI  
**Suggested primary track:** Education  
**Tagline:** A natural NVIDIA study chat that turns selected PDFs into page-cited help—and
keeps real student jobs one click away.

## Inspiration

Students already have general AI chat, course PDFs, and job boards, but those tools rarely
work together cleanly. Earlier StudyForge versions became too much like an LMS: ordinary
messages could be trapped inside exercise states and the interface asked for setup before
the student could simply say hello. We rebuilt the product around one idea: start with a
normal conversation, then add the student's sources only when they are useful.

## What it does

StudyForge opens directly to a minimalist chatbot. A student can greet it, ask what Python
is, request code, switch topics, or learn mathematics with conversational follow-ups. New
Chat is immediate; the first successful message creates a useful title automatically.

The composer `+` button uploads a PDF or selects a previous Library document. When the
student asks about that material, StudyForge creates a query embedding, retrieves
owner-scoped passages, asks NVIDIA Nemotron to explain them, and cites the actual filename
and physical page. A PDF can stay attached while unrelated greetings remain normal and
citation-free. Strict source requests abstain when the material does not support them.

The same workspace retains Student Jobs as a separate tool. It displays real Himalayas
records with attribution and original listing/application links, without inventing
vacancies or applying for the student.

## How we built it

The application uses Python, FastAPI, SQLite, HTML, CSS, and JavaScript. NVIDIA
`nvidia/nemotron-3.5-lightning-30b-a3b` generates Markdown conversation. NVIDIA
`nvidia/nemotron-3-embed-1b` creates passage/query embeddings stored persistently at its
native 2048 dimensions.

Uploads are content-hashed so exact duplicates reuse one Library record. PDF chunks stay
inside physical page boundaries and retain offsets/hashes. Hybrid ranking combines
semantic similarity with lexical overlap. The server—not the model—enforces attachment
ownership, consent, citation IDs, replay safety, leases, and persistence. General model
output cannot claim a source, and grounded output may cite only retrieved passages.

The UI bundles Marked, DOMPurify, KaTeX, Highlight.js, and Bootstrap Icons locally. It has
a narrow navigation panel, dominant chat panel, and optional same-origin PDF preview,
with responsive drawer/overlay behavior on tablets and phones.

## Challenges

The first challenge was architectural: Flask, FastAPI, duplicate launchers, two UIs, and
a rigid tutor state coexisted. We created a consistent private backup, isolated reusable
document extraction, archived legacy runtime surfaces, and reduced the active product to
one launcher and 31 routes.

The second challenge was provider reliability. NVIDIA's constrained JSON mode could
return malformed escaped Markdown on longer code/explanation responses even when marked
complete. We moved the normal chatbot to bounded Markdown and validate citation markers
locally, preserving security and natural formatting without trusting brittle JSON.

The third was visual/browser correctness. Real QA caught the anti-framing CSP blocking
our own PDF preview. We narrowed only the private file response to same-origin framing and
kept every other surface non-frameable.

## Verification highlights

- 25 deterministic/mock tests pass; JavaScript and Python compilation pass.
- A separate sanitized live verifier passed Nemotron general chat, automatic titles,
  reload persistence, two 2048-dimensional persistent page vectors, and the correct
  filename/page 2 citation.
- With that PDF attached, a live greeting returned zero citations.
- Live conversational tutoring corrected an intentionally wrong claim about the constant
  of integration, cited page 1, and used no forced lesson controls.
- The live browser restored messages/title/attachment after refresh and passed desktop,
  tablet, and mobile geometry with zero console errors after fixes.
- A live Himalayas query returned 20 attributed listings; no application was sent.

## Built with

Python, FastAPI, SQLite, Pydantic, httpx, pypdf, NVIDIA Nemotron 3.5 Lightning,
NVIDIA Nemotron 3 Embed 1B, Himalayas, optional Adzuna/Gemini/OpenAI-compatible adapters,
HTML, CSS, JavaScript, Marked, DOMPurify, KaTeX, Highlight.js, Bootstrap Icons, pytest,
and Playwright.

## Next steps

Production accounts/recovery and authorization, encryption-at-rest, malware scanning and
parser isolation, OCR, monitoring, retention controls, accessibility and load/cost review,
stronger multilingual evaluation, and a deployment-ready privacy policy.

## Required prior-work and AI disclosure

StudyForge extends supplied StudyForge v2 and the earlier Corpus Forge academic capstone.
Parts of the document/database/interface foundation predate this rebuild. An OpenAI Codex
agent assisted with architecture, implementation, testing, browser/live QA, and
documentation. The extracted workspace has no Git history; contributor permission and
organizer clearance for prior-code eligibility remain required. Do not describe all code
as newly created.

## Fields still required

- Public GitHub URL after owner approval and secret/private-data review
- <=6 minute YouTube/Vimeo demo URL
- Final team members and contributor permissions
- Written organizer response on prior-work eligibility
- Deployed URL, if required, and verification of that exact build
- Explicit owner approval to publish and separate approval to submit

**Status:** local engineering and live-provider demo verified. Not published, deployed,
or submitted.
