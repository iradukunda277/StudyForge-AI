# NVIDIA semantic embedding migration

StudyForge uses `nvidia/nemotron-3.5-embed-1b` with an explicit output dimension
of 2048. NVIDIA passage mode indexes document chunks and query mode embeds search
questions. The cache key includes endpoint, model, dimension, and asymmetric-mode
version, so vectors from the retired model are never scored against replacement
vectors merely because both have 2048 values.

The operator migration is deliberately separate from normal application startup.
Importing either the migration module or CLI cannot make network calls or database
changes. An apply requires the reviewed plan digest, confirmed account, exact model,
exact dimension, explicit authorization to send the approved passages, and a private
execution-record path. It validates ownership, chunk identity, content hashes, PDF
fingerprints, the full historical-vector manifest, SQLite integrity, and foreign keys.
Provider work occurs before a write transaction. The transaction revalidates every
source, inserts only into the new namespace, and rolls back on any conflict or drift.

Replaying a completed plan performs read-only verification and inserts zero rows.
Partial target namespaces are treated as an error. Historical embeddings are retained;
cleanup requires a separate approval. A document with no extracted chunks remains in
the Library but is not represented as semantically searchable.
