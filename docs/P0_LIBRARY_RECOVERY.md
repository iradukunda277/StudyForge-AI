# P0 account isolation and legacy Library recovery

Date: November 27, 2026. Status: real recovery is awaiting owner identification,
destination email confirmation, and approval of an exact fresh dry run.

## Git and real data

Work branch: `feature/p0-account-isolation-library-recovery`, created from
`feature/security-auth-ai-sandbox` at `91b4249e73cb20fc86ba1cb42a0ef0637562f7e6`.
`main` remains at `9b93f02c66cf345681f4a63bd6ddfa3da4f4277b`. No remote writes,
merge, deployment, publication, project copy or archive is part of this work.

Read-only inspection of the configured real database found:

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

One guest identity has seven PDF records and nine related conversations; eight other
guest identities have one PDF each. This is grouping evidence, not human ownership
proof. Duplicate filenames/content are also not proof that identities belong to the
same person. No duplicate records or files were removed.

The newly registered account's Library is empty because `core.all_docs` filters by
authenticated owner ID. Account registration intentionally creates a new identity and
does not adopt guest records. The files were not deleted by authentication migration.

The owner's requested inventory, including original filenames, upload dates (UTC),
bytes, full guest owner IDs, courses and recorded chat IDs, is private local metadata:

- `output/p0-recovery/pdf-inventory-owner-review.md`
- `output/p0-recovery/pdf-inventory-owner-review.json`

These files are ignored by Git. PDF contents, message text, passwords, session tokens
and provider credentials are not included. Filenames are included only with the
explicit `--include-filenames` inventory option. The proposed account remains
unconfirmed until its owner confirms the email and desired document IDs.

## Operator recovery design

There is no recovery web endpoint or first-account claim. This is a local operator
tool; its approval flags are not authentication credentials. It assumes the operator
already has filesystem/database authority and has verified the human owner's claim
through a trusted channel. Guest UUIDs, filenames and dates cannot establish that
claim automatically. The owner has asked to review the inventory before approving.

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
   copied. Documents/chats are rehomed to the target's existing internal workspace.
   Old course rows remain intact, and original owner/workspace relationships are saved
   in the transaction's `library_recovery_events.original_mapping` audit JSON.
8. Chat versions increase and leases are cleared to invalidate in-flight stale results.
   The audit row records the approved scope/digest and operator attestation. A replay
   cannot duplicate records, files or vectors.

**No real apply command has been run.** The real database has no recovery audit table
created by this work. If later approved, only selected `documents.user_id/course_id`
and related `chat_sessions.user_id/course_id/version/lease` fields change, plus the
additive audit table/entry. Other owners' records, courses, messages and vectors are
not reassigned or copied.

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
  --document-id SELECTED_ID --out output/p0-recovery/reviewed-plan.json
```

Do not apply until the owner has approved that exact document/chat mapping and digest.
The `apply` subcommand requires `--plan`, `--approve-digest`, every
`--confirm-source-owner`, `--confirm-target-account` and `--owner-confirmed` in addition
to the database/upload paths. An earlier preliminary candidate must be regenerated
after scope selection; it is not approval to recover any documents.

After approved application, sign in to the confirmed account and refresh Library.
Verify the selected documents, private previews/downloads and related chat history
through authenticated HTTP requests. Recheck a different account's denied requests.
The CLI deliberately returns `authenticated_library_verified: false`: a successful
database transaction alone is not a claim of completed owner-visible recovery.

## Verification

The complete existing suite plus new recovery tests passed: **98 tests**, with two
known dependency deprecation warnings. After the audit mapping addition, all **22
focused recovery tests** passed again. Compilation and dependency-consistency checks
also passed.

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

Test artifacts are under ignored `output/p0-recovery/`; the full suite command was:

```powershell
.\.venv\Scripts\python.exe -m pytest -q --basetemp output/p0-isolation-full-a `
  --junitxml output/p0-recovery/security-test-results.xml
```

New files: `studyforge/library_recovery.py`, `tools/recover_library.py`,
`tests/test_library_recovery.py` and this report. No runtime auth or existing ownership
check was relaxed; no verified cross-account bypass was found in the tested paths.

## Pending decisions and limitations

The owner must identify which PDF IDs are theirs and confirm the target account email
before an exact recovery mapping can be verified and approved. No real recovery is
complete, and no statement about the recovered real account's visible Library is made.
The successful visibility/isolation checks so far concern disposable test accounts.

Operator attestation is a human verification record, not cryptographic proof of a lost
guest identity. A malicious filesystem/database administrator can bypass an offline
tool. Existing PDFs are not reparsed or rewritten during recovery; earlier documented
PDF permission-sandbox and public-deployment limitations still apply. The current
98-test run is local Windows verification, not a distributed-load or Linux CI result.
