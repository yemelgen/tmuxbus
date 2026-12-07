# Shared agent memory

Save project decisions, lessons, and reusable knowledge with evidence. Scoped
records, history, relationships, and keyword search are implemented in the
existing SQLite database. Storage and search run locally on the tmuxbus host.
Optional local Qwen embeddings add semantic recall to the same six tools.

## Use memory

These are MCP tool calls, not shell commands:

```python
entry = write_memory(
    scope="my-project",
    actor="researcher",
    idempotency_key="local-storage-decision",
    title="Keep search local",
    content="Use local storage and indexing for project knowledge.",
    kind="decision",
    sources=[{"reference": "file:docs/decisions.md#search"}],
    entities=["search"],
)
search_memory(scope="my-project", query="local search", include_shared=True)
get_memory(scope="my-project", memory_id=entry["id"])
update_memory(
    scope="my-project",
    memory_id=entry["id"],
    actor="researcher",
    idempotency_key="clarify-storage",
    expected_version=entry["version"],
    reason="Clarify the chosen database",
    content="Use the existing local SQLite database for project knowledge.",
)
```

Use a registered workspace name, an absolute project root on the bus host, or
the reserved scope `shared`. Relative paths are rejected. Aliases for the same
canonical root share memories. Writes are explicit; messages are not copied
automatically. Restart an older MCP daemon to expose the six memory tools.

Search returns `records`, its actual `mode`, and `next_offset`; empty query text
browses active entries. Query words match any term, while every requested
`tags`/`entities` filter must match. Results include evidence and short excerpts.
Search does not return superseded or archived entries.

`get_memory` returns the current entry in `memory`. Select `section="history"`,
`"relationships"`, or `"link_history"` for additional `records`, then pass
`next_after` as `after` to continue. History runs oldest first. Pages are limited
by both count and a 256 KiB compact-JSON budget.

## Enable local semantic search

Install the optional extension and [llama.cpp](https://github.com/ggml-org/llama.cpp).
On macOS:

```sh
uv sync --group dev --extra memory
brew install llama.cpp
```

Download the official Q8 model explicitly. Startup never downloads it:

```sh
mkdir -p "$HOME/.local/share/tmuxbus/models"
curl --fail --location \
  --output "$HOME/.local/share/tmuxbus/models/Qwen3-Embedding-0.6B-Q8_0.gguf" \
  "https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/370f27d7550e0def9b39c1f16d3fbaa13aa67728/Qwen3-Embedding-0.6B-Q8_0.gguf"
```

The file is about 639 MB; its SHA256 is
`06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439`.
Set these values in the checkout's untracked `.env`, then restart the MCP server:

```dotenv
TMUXBUS_EMBEDDING_MODEL=~/.local/share/tmuxbus/models/Qwen3-Embedding-0.6B-Q8_0.gguf
TMUXBUS_LLAMA_SERVER=llama-server
```

The daemon owns a loopback-only embedding process and a separate indexing worker.
Existing memories are backfilled; new writes are immediately available to keyword
search. Hybrid results report `pending_embeddings` while indexing catches up.
Missing model files, runtime, or extension keep keyword search available with a
`fallback_reason`. Leave the model path empty to disable semantic search.

Qwen produces 1,024-dimensional normalized vectors with last-token pooling.
Documents use their title, tags/entities, and content, split into 512-token chunks
with 64-token overlap. Queries use a retrieval instruction; queries over 512 tokens
fall back to keyword search rather than silently truncating them. See the
[official model card](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF).

## Storage

Use the existing `bus.sqlite3`. Ordinary tables hold memories, revisions,
sources, and relationships. FTS5 provides keyword search; it is available in
the checkout's Python environment. See [SQLite FTS5](https://www.sqlite.org/fts5.html).

The optional, pinned [sqlite-vec](https://github.com/asg017/sqlite-vec) extension
computes cosine distance over ordinary vector tables in the same database.
Qwen generates the vectors locally. The extension is pre-v1, so upgrades need
compatibility tests. Keyword search remains usable without it.

Load model files from a configured local path using a managed llama.cpp child.
There is no remote embedding API, automatic model download,
or network fallback. If the model is unavailable, keep indexing jobs pending
and use keyword search. Clients still connect through the existing authenticated
MCP endpoint; source documents may come from the user's connected services.
Local services must use a configured Unix socket or loopback endpoint, without
proxy forwarding or remote redirects. Query embeddings follow the same rule.

Keep transactions short. Save memory, keyword indexing, and embedding jobs
atomically, with inference outside the transaction. SQLite WAL allows concurrent readers but
has one writer at a time; monitor contention before considering another store.
See [SQLite WAL](https://www.sqlite.org/wal.html).

Probe FTS5 before enabling memory; a missing capability must not prevent normal
bus startup. Vector support initializes separately and only loads its pinned
extension on connections that need it. Ordinary writes and migrations must not
depend on vector-table triggers, so removing the extension still permits keyword
search, edits, and archives. Keep pending invalidation work for the next rebuild.

## What a memory contains

| Field | Purpose |
| --- | --- |
| ID and version | Stable references and conflict detection |
| Scope | Canonical project root, or explicitly shared knowledge |
| Kind | Decision, constraint, convention, lesson, or fact |
| Title and content | A concise statement agents can retrieve and use |
| Sources | Document/ticket URLs, file references, or identifiable conversation evidence |
| Author and timestamps | Routing/audit label, creation, update, and observation times |
| Status | Active, superseded, or archived |
| Review date | When the claim should be checked again, if applicable |
| Tags and entities | Components, projects, services, or concepts it concerns |

An agent's summary remains a reported claim. Sources show what supports it;
retrieval does not turn it into verified fact or user authorization. Preserve
contradictory entries with their evidence until someone resolves the conflict.
Keep source observation times separate from edit times: rewriting a summary
does not reverify its evidence. A missing review date means freshness is unknown.
Sources are references and optional short evidence excerpts, not automatically
downloaded documents. Do not store credentials or complete terminal transcripts.

Project scope follows the canonical root, not a guest address or tmux session.
Guest cleanup and workspace restarts must not delete memory. Shared knowledge
is an explicit choice; searches must not silently include other projects.
Resolve registered projects to their manifest's root on the server, never to an
agent's working subdirectory or the daemon's current directory. Remote clients
select a registered project or supply an explicit host-local root. Symlink
aliases resolve together; separate worktrees stay separate initially. A moved
checkout needs an explicit scope migration rather than a guessed association.

Every tool carries an explicit scope, including direct ID reads, history, and
relationship traversal. Project reads include shared entries only when requested;
they filter both link endpoints and entity associations to those scopes and
never expand references into another project. Scope controls recall, not
permissions: all clients admitted by the existing shared endpoint remain trusted
by the same owner. It does not create private per-client storage.

## Tables and indexes

- `memory_items`: current metadata, content, scope, version, and status.
- `memory_revisions`: immutable content and metadata history, including the reason for a change.
- `memory_sources`: evidence references, locators, and observation dates per revision.
- `memory_entities` and `memory_entity_refs`: scoped concepts and revision associations.
- `memory_links` and `memory_link_events`: relationships and their immutable change history.
- `memory_mutations`: scoped retry keys, request digests, and committed results.
- `memory_tags`: current exact tag filters.
- `memory_search`: an FTS5 index of active content.
- `memory_embedding_models`: model/configuration fingerprints and active model.
- `memory_index_jobs`: durable inference work with expiring claims and backoff.
- `memory_vectors`: chunk vectors and excerpts keyed by memory revision/model.

Start with a small relationship vocabulary: `supports`, `contradicts`,
`supersedes`, `depends_on`, and `related_to`. These tables form the initial
knowledge graph; a separate graph database is unnecessary for these operations.
Initially, links connect memories; entity names attach through writes and updates.
Link edits require current endpoint versions and a reason, and increment both
versions with revision and edge history in the same transaction. Reject
self-links and cycles in `supersedes`. A `supersedes` link records a claim; retiring the old entry
is an explicit status update. Removing a link preserves its history. Links stay
within a scope or connect a project to shared knowledge; cross-project links
require an explicit shared entry instead.

Treat search indexes as rebuildable views of the revisioned records. An embedding
must identify its model, dimensions, revision, and content hash. Never mix vector
spaces or return an old revision after an edit. Load only the configured extension
package; callers cannot supply extension paths or SQL.

An indexing worker claims jobs with 90-second leases, renewed every 30 seconds,
and a claim token. Publishing
checks that token, the current revision/status, model fingerprint, and content
hash in one short transaction. Edits or archives invalidate earlier work even
if generation has already started. Restarting a worker can reclaim expired jobs;
errors use bounded backoff, and an unavailable model pauses work. Metadata-only
revisions reuse vectors when the indexed text has not changed. Run inference
separately from notification maintenance so it cannot delay inbox delivery.

## MCP tools

| Tool | Contract |
| --- | --- |
| `write_memory` | Create a scoped entry with sources and an idempotency key |
| `search_memory` | Search a project, optionally including shared memory, with bounded results |
| `get_memory` | Read a scoped entry and sources; paginate history and direct relationships |
| `update_memory` | Revise an entry with `expected_version` and a reason |
| `link_memories` | Add or remove a relationship with endpoint versions and a reason |
| `archive_memory` | Archive with `expected_version` and a reason, preserving history |

Results include IDs, versions, sources, scope, status, and freshness information.
Search returns short excerpts; `get_memory` retrieves the detail. Writes keep
history, and conflicting versions require rereading rather than overwriting.
Promoting project knowledge to shared scope creates an explicit shared entry
with provenance; it does not silently move project content.

All mutations require a retry key scoped by scope and actor label. Persist the
request digest and result with the change; an identical retry returns that result,
even after a later edit. Reusing a key with different arguments fails. Revision
checks happen after retry lookup, inside the transaction. Content, sources,
history, keyword indexing, and semantic jobs commit together. Foreign-key
constraints must be enabled on every memory connection.

Archives are reversible through an explicit versioned update; they are not secure
erasure. Revisions and evidence stay until a separately designed owner purge.

Existing MCP authentication remains the trust boundary. Actor labels are audit
metadata. Memory is agent data, cannot grant approval, and cannot override project
instructions. These tools do not fetch private sources or rewrite `AGENTS.md`.
Saving memory does not complete a task, mark a spec ready, or approve execution.

## Retrieval and agent workflow

At assignment start, the agent searches its project using the task and relevant
entities. Combine keyword and semantic candidates when vectors are available;
apply scope and active-revision constraints before ranking. Return evidence and
explain why an item matched. Stale entries stay identifiable and may require
source verification before use.

Use plain search text and structured filters, not raw FTS syntax. Apply scope,
status, and current-revision constraints before limiting candidates; a global
top-k followed by filtering can hide valid project matches. The vector phase
must verify its filtered query plan against the pinned extension's supported
[metadata filters](https://alexgarcia.xyz/sqlite-vec/features/vec0.html).
Merge project/shared candidates explicitly, deduplicate by memory ID, and fuse
up to 200 candidates from each retrieval channel using reciprocal ranks.
Scope/status/tag/entity filters apply before candidate limits. Similarity is
not confidence in a claim. Return the actual search mode and any fallback reason.

At a useful checkpoint, save the decision or lesson with its supporting sources.
Avoid copying every message or terminal transcript. Revisions, archives, and
relationship changes must update the keyword index and vector jobs consistently.
An embedding failure must not lose the saved memory or block normal bus delivery.

Initial bounds: 200 characters per title, 32 KiB of UTF-8 content, 20 sources,
and 20 tags and entities each per entry. Entire entries must fit in 64 KiB;
source references have at most 2,048 characters and excerpts 2,000. Search accepts
up to 2,000 characters and 64 words, and returns
10 results by default, at most 50, with excerpts capped at 500 characters.
History and relationship pages contain at most 50 records. Reject oversize writes
instead of silently truncating evidence; bound source locators and total response
bytes in the tool schemas. Sources need an identifiable reference; observation
timestamps are optional and require a timezone. Semantic pagination covers the
bounded candidate set; narrow the query to explore beyond it.

## Model changes and verification

The model-file digest, runtime-binary digest, tokenizer, pooling, dimensions,
normalization, chunking, instruction, and distance metric form its fingerprint.
Restart after changing the model/runtime; the worker backfills the new vector
space and prevents old workers from publishing into it. A model's display name
alone is insufficient.
Review dates remain optional with no automatic claim of freshness. Agents propose
shared entries explicitly; similarity alone never promotes or merges knowledge.

Acceptance checks should cover scope isolation, restart persistence, write
retries, concurrent revisions, archives, contradictory sources, graph links,
stale vector jobs, expired worker claims, and keyword-only operation after vector
support has been removed. Check direct reads and graph/history scope handling,
retries after intervening edits, model changes, plain-text query punctuation,
and contention with message delivery. Verify offline indexing and search using
fake embeddings, plus deterministic fixtures showing useful project matches
despite stronger matches in unrelated scopes. Automated checks use temporary
SQLite databases, fake models, and in-process MCP clients. A manual smoke test
can use the local model with disposable data; paid model requests are never fixtures.
