# P0 account isolation and legacy Library recovery

Date: November 27, 2026. Status: the owner-approved G1 migration committed once.
Corrected read-only verification confirms the approved database transformation.
Real authenticated UI visibility remains unverified under the no-production-writes
restriction.

## Git and real data

Work branch: `feature/p0-account-isolation-library-recovery`, created from
`feature/security-auth-ai-sandbox` at `91b4249e73cb20fc86ba1cb42a0ef0637562f7e6`.
`main` remains at `9b93f02c66cf345681f4a63bd6ddfa3da4f4277b`. No remote writes,
merge, deployment, publication, project copy or archive is part of this work.

Before the approved migration, read-only inspection found this historical inventory:

| Item | Count |
| --- | ---: |
| PDF document records | 15 |
| Referenced stored PDF files present | 15 |
| Missing or unsafe referenced file paths | 0 |
| Unreferenced files in the upload directory | 0 |
| Registered accounts | 1 |
| Documents owned by registered accounts | 0 |
| Legacy guest identities with documents | 9 |
| Documents owned by legacy guests | 15 |

One guest identity had seven PDF records and nine related conversations; eight other
guest identities had one PDF each. This is grouping evidence, not human ownership
proof. Duplicate filenames/content are also not proof that identities belong to the
same person. No duplicate records or files were removed.

The newly registered account's Library was initially empty because `core.all_docs` filters by
authenticated owner ID. Account registration intentionally creates a new identity and
does not adopt guest records. The files were not deleted by authentication migration.
Following explicit ownership confirmation and approval, the selected seven documents
and nine conversations belong to the destination account. The remaining eight guest
documents and all original course/history records retain their original ownership.

The owner's requested inventory, including original filenames, upload dates (UTC),
bytes, full guest owner IDs, courses and recorded chat IDs, is private local metadata:

- `output/p0-recovery/pdf-inventory-owner-review.md`
- `output/p0-recovery/pdf-inventory-owner-review.json`

These files are ignored by Git. PDF contents, message text, passwords, session tokens
and provider credentials are not included. Filenames are included only with the
explicit `--include-filenames` inventory option. The owner has confirmed the
destination account and selected seven documents; private account identifiers and
the exact proposed mapping remain in ignored local review artifacts.

## Operator recovery design

There is no recovery web endpoint or first-account claim. This is a local operator
tool; its approval flags are not authentication credentials. It assumes the operator
already has filesystem/database authority and has verified the human owner's claim
through a trusted channel. Guest UUIDs, filenames and dates cannot establish that
claim automatically. The owner must approve the exact final mapping before application.

`studyforge/library_recovery.py` and `tools/recover_library.py` implement:

1. Existing-database-only connections: inventory and planning use SQLite `mode=ro`,
   query-only connections and consistent read transactions. They do not import/start
   the server, call `core.init`, create a database or run a schema migration.
2. Explicit source guest IDs, an enabled target account ID and a list of document IDs.
   Registered-account documents cannot be treated as guest data. Loose files without
   records are counted but never claimed.
3. Relationship closure across current attachment links, compatibility JSON and saved
   message source/provenance/attachment metadata. Related chats move only when their
   references are covered by the selected documents and verified source identities.
   Foreign-owner references, malformed source metadata and incomplete scope block the
   dry run. Unrelated source conversations are left untouched; extra chat IDs require
   explicit selection.
4. File presence, safe-path, checksum, workspace-owner, account-enabled and quota checks.
   Active chat leases block planning. File bytes and relevant pages, chunks, vectors,
   messages, attachment links and source workspaces are fingerprinted without putting
   their contents in the plan/report.
5. An exact reviewed plan digest, repeated source/destination confirmation and explicit
   operator attestation are all required for application. An edited or stale plan is
   refused. Eligibility means structural eligibility; it does not mean ownership has
   been proved or approval granted.
6. `BEGIN IMMEDIATE`, a fresh in-transaction plan comparison, conditional ownership
   updates and pre-commit postconditions. Failure rolls back all updates and the audit
   entry. Another account's changed ownership is not overwritten.
7. Existing document IDs, stored filenames, file bytes, page/chunk/vector IDs, chat IDs,
   message history and chat-document links remain intact. No PDFs or embeddings are
   copied. The default `rehome` mode uses the target's existing internal workspace.
   The optional `preserve` mode instead creates target-owned course metadata with
   the original names, tags, icons and metadata dates, and maps document/chat course
   IDs explicitly. It preserves grouping without assigning original course rows or
   their unreviewed lesson, quiz and event records. Proposed course IDs are bound to
   the plan digest; collisions or changed allocation require a fresh dry run.
   Old course rows remain intact. Original owner/workspace relationships, newly
   created course fingerprints and expected post-migration ownership/version maps
   are saved in `library_recovery_events.original_mapping` audit JSON.
8. Chat versions increase and leases are cleared to invalidate in-flight stale results.
   The audit row records the approved scope/digest and operator attestation. A replay
   cannot duplicate records, files or vectors.

**The approved migration has already committed once. Do not reapply it.** It updated
only the selected document owner/course fields and nine chat owner/course/version/
lease fields, inserted four course metadata rows and added one recovery audit event.
The first independent verifier falsely failed because it hashed integer `0` while
SQLite returned REAL `0.0` for `chat_sessions.lease_until`. A read-only diagnosis
reproduced the exact failed expectation and confirmed no other difference.

The owner approved a verifier-only correction. `studyforge/recovery_verification.py`
now reconstructs and verifies the complete original row hashes, applies the approved
transformation in Python with expected REAL `0.0`, and compares every actual column
and JSON value type. It does not cast actual values, skip fields, change canonical
hashing, start the app or call the migration. It also reproduces the old faulty
expectation without editing the original execution record.

Verification uses SQLite `mode=ro`, query-only mode, an authorizer denying writes,
one pinned read snapshot and a post-snapshot data-version check. A concurrent WAL
commit is refused rather than reported as a current match. Integrity, foreign keys,
all original content/vector/message/link hashes, other owners' records, PDF byte
fingerprints, course metadata and the complete audit mapping are checked read-only.

## Commands and approval boundary

Read-only inventory, optionally including names in a private report:

```powershell
.\.venv\Scripts\python.exe tools/recover_library.py inventory `
  --database data/studyforge.db --uploads data/studyforge_uploads `
  --include-filenames --out output/p0-recovery/owner-inventory-new.json
```

After the owner identifies the records and confirms the destination, prepare a fresh
plan. Repeat `--source-owner` and `--document-id` for every explicitly verified source
and document. Use a new output filename; report files are written exclusively to avoid
overwriting earlier reviewed material.

```powershell
.\.venv\Scripts\python.exe tools/recover_library.py plan `
  --database data/studyforge.db --uploads data/studyforge_uploads `
  --source-owner VERIFIED_GUEST_ID --target-account CONFIRMED_ACCOUNT_ID `
  --document-id SELECTED_ID --course-mode preserve `
  --out output/p0-recovery/reviewed-plan.json
```

Do not apply until the owner has approved that exact document/chat/course mapping
and digest. The approved historical G1 proposal is recorded in
`output/p0-recovery/g1-shared-pdf8-reviewed-dry-run.md` and
`output/p0-recovery/g1-shared-pdf8-reviewed-plan.json`. A requested course/chat
exclusion was assessed read-only: it shares a selected PDF with a retained course's
conversation. Excluding it would leave an unusable cross-owner attachment. The
review therefore retained that conversation under the owner's dependency exception.
The owner approved that exact digest, and it has been applied. The dependency assessment
and synthetic in-memory backend check are recorded in
`output/p0-recovery/g1-shared-pdf8-exclusion-assessment.json`. Earlier preliminary plans are
superseded and are not approved for application.
The `apply` subcommand requires `--plan`, `--approve-digest`, every
`--confirm-source-owner`, `--confirm-target-account` and `--owner-confirmed` in addition
to the database/upload paths. An earlier preliminary candidate must be regenerated
after scope selection; it is not approval to recover any documents.

After approved application, sign in to the confirmed account and refresh Library.
Verify the selected documents, private previews/downloads and related chat history
through authenticated HTTP requests. Recheck a different account's denied requests.
The CLI deliberately returns `authenticated_library_verified: false`: a successful
database transaction alone is not a claim of completed owner-visible recovery.

For the already committed G1 recovery, use only the separate read-only verifier:

```powershell
.\.venv\Scripts\python.exe tools/verify_library_recovery.py `
  --database data/studyforge.db --uploads data/studyforge_uploads `
  --plan output/p0-recovery/g1-shared-pdf8-reviewed-plan.json `
  --execution-record output/p0-recovery/g1-execution-record.json `
  --review output/p0-recovery/g1-shared-pdf8-exclusion-assessment.json `
  --out output/p0-recovery/reverification-new.json
```

The corrected result is stored separately at
`output/p0-recovery/g1-corrected-verification.json`. The original failed execution
and diagnostic reports remain unchanged. Report paths must be outside the private
database/upload directories and must not already exist.

## Verification

The complete suite, including the verifier-only correction, passed **115 tests**,
with two known dependency deprecation warnings. All **10 focused verifier tests**
also passed separately. Every database used by pytest is isolated under ignored
`output/`; production database, upload and original evidence fingerprints remained
unchanged across verification and the full test run.

The tests use fresh temporary databases, two disposable accounts, synthetic PDFs and
mocked providers. They verify:

- Each account sees only its own Library and chat/history, including after recovery.
- Guessed IDs fail for metadata/status, preview/download, messages, rename, attachment,
  delete and reindex requests; ordinary authorized reads/edits still succeed.
- Owner filtering happens in backend handlers and service/retrieval queries.
- Semantic embedding inputs and returned vectors/passages exclude the other account.
- Logged-out/expired sessions cannot read recovered files or conversations.
- Dry runs leave database bytes and upload bytes unchanged; names require an opt-in.
- Approval omissions, changed owners, altered plans/files/vectors/messages, disabled
  targets and partial historical attachment scope are refused.
- Injected SQL update failure rolls the entire recovery back.
- Files, vectors, messages and links are preserved, replay is refused, original course
  ownership is retained in the audit and other guest/unreferenced files are not adopted.
- Course grouping is preserved through new metadata without claiming old course
  history; changed course-ID allocation is refused and failed transfers roll back
  the new metadata too. A controlled metadata reversal is rehearsed on disposable
  data. There is no automatic post-commit rollback command: real reversal needs
  separate approval, fresh drift checks and checks for every remaining course reference.
- REAL zero round-trips as float `0.0` and matches the corrected expectation, while
  JSON hashes continue to distinguish integer and float values for every field.
- Modified titles, numeric version types, leases, document fields, message content,
  deleted vectors and added columns are refused by the strict verifier.
- The verifier cannot call the migration or execute write statements. A concurrent
  WAL commit is detected even when the original read snapshot remains consistent.

Test artifacts are under ignored `output/p0-recovery/`; the full suite command was:

```powershell
.\.venv\Scripts\python.exe -m pytest -q --basetemp output/p0-isolation-full-a `
  --junitxml output/p0-recovery/security-test-results.xml
```

The earlier course-preserving suite used `--basetemp output/p0-g1-preserve-full` and
`--junitxml output/p0-recovery/g1-preserve-full-tests.xml` (102 passed). The final
verifier correction suite used `--basetemp output/p0-verifier-correction-full` and
`--junitxml output/p0-recovery/g1-verifier-correction-full-tests.xml` (115 passed).

The verifier-only update adds `studyforge/recovery_verification.py` and
`tools/verify_library_recovery.py`, and updates `tests/test_library_recovery.py` and
this report. It does not change the migration, authentication or runtime owner
checks. No verified cross-account bypass was found in the tested paths.

## Remaining limitations

The approved database transformation is verified. Authenticated real-account UI and
HTTP verification were deliberately not invoked because session and rate-limit
handling can write to production. Successful authenticated UI/API isolation tests
concern disposable accounts, not a newly observed real-account browser session.
Do not describe the owner-visible Library recovery as complete before that check.

This strict verifier compares the exact historical post-migration state. Later
legitimate activity, including changes to session/rate records, will intentionally
make the whole-database comparison fail. It is not an ongoing health check.

Operator attestation is a human verification record, not cryptographic proof of a lost
guest identity. A malicious filesystem/database administrator can bypass an offline
tool. Existing PDFs are not reparsed or rewritten during recovery; earlier documented
PDF permission-sandbox and public-deployment limitations still apply. The current
115-test run is local Windows verification, not a distributed-load or Linux CI result.
