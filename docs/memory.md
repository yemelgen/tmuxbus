# Shared agent memory

Use memory for decisions and lessons that should outlive a task. Keep
day-to-day updates in the task or inbox. Keyword search works with SQLite
FTS5. [Local semantic search](#enable-local-semantic-search) is optional.

## Use memory

Search before starting a task. Write a decision once you have evidence.
This example uses MCP calls for a registered project.

```python
search_memory(scope="my-project", query="CSV header")

entry = write_memory(
    scope="my-project",
    actor="worker",
    idempotency_key="TASK-123-csv-header",
    title="Include a header row in CSV exports",
    content="The importer uses column names to map fields.",
    kind="decision",
    sources=[{"reference": "reports/TASK-123.md#csv-format"}],
    entities=["export"],
)

get_memory(scope="my-project", memory_id=entry["id"])
```

## Choose a scope

| `scope` | What it covers |
| --- | --- |
| Registered workspace | Directory containing the registered project file, or the configured workspace root |
| Absolute path | Project root on the host running tmuxbus |
| `shared` | Knowledge explicitly saved for use across projects |

Symlinks resolve to the same root. Separate worktrees have separate memories.
A moved checkout needs an explicit migration. Ending a guest session or
restarting a workspace leaves memory intact.

Project reads include shared entries only with `include_shared=True`. This
applies to search, direct reads, history and both ends of a link. To share
a project decision, create a separate `shared` entry citing the original.
Scopes keep results relevant. All clients share the same access.

## MCP tools

| Tool | Use it to |
| --- | --- |
| `search_memory` | Find active entries or browse with an empty query |
| `get_memory` | Fetch an entry by ID, including archived entries |
| `write_memory` | Save a title, content and at least one source |
| `update_memory` | Revise fields, change status or restore an archive |
| `link_memories` | Add or remove a relationship |
| `archive_memory` | Hide an entry from search while retaining history and links |

## What a memory contains

Choose `decision`, `constraint`, `convention`, `lesson` or `fact` (default).
Use `tags` and `entities` for exact filtering. Each source needs a `reference`,
such as a file, ticket or URL. Add an optional `excerpt` and an ISO
`observed_at` timestamp with a timezone. tmuxbus stores the reference without
fetching the source.

Set `review_date` to `YYYY-MM-DD` or clear it with `""`. Without a date,
`freshness` is `unknown`. Editing a summary does not reverify the evidence.
Keep conflicting accounts with their sources. Exclude secrets and terminal
transcripts. Memory cannot grant authority, resolve spec questions or finish tasks.

## Retrieval and agent workflow

Search with plain text. Keyword search matches any term. All supplied tags
and entities must match exactly, ignoring case. Narrow results with `kind`.
Check `match` and the sources before relying on a result.

| Call | Response | Next page |
| --- | --- | --- |
| `search_memory` | `records` with excerpts, versions and evidence | Pass `next_offset` as `offset` |
| `get_memory` | Current entry in `memory`. Use `section="history"`, `"relationships"` or `"link_history"` for `records`. | Pass `next_after` as `after` |

History starts with the oldest revision. Stop when the cursor is null.
Pages default to 10 records, with a maximum of 50 and a 256 KiB JSON budget.

## Edit a decision

Every change needs an `actor` and an `idempotency_key`. After a lost
response, repeat the same request with that key. A retry returns the original
result even after later edits. Changing the request requires a new key.

```python
update_memory(
    scope="my-project",
    memory_id=entry["id"],
    actor="worker",
    idempotency_key="TASK-123-csv-header-v2",
    expected_version=entry["version"],
    reason="Specify the first column",
    content="Use a header row with id first. The importer maps fields by name.",
)
```

Updates and archives require a reason and the current version. On a conflict,
reread the entry. Omitted fields stay unchanged. Lists replace previous
values. Restore an archive with `status="active"`. Earlier revisions remain
readable.

For links, supply `source_id`, `target_id`, both versions, a reason and
`action="add"` or `"remove"`. A change increments both versions together.
`related_to` and `contradicts` work in both directions. `supports`,
`depends_on` and `supersedes` point from source to target. Self-links and
`supersedes` cycles fail. Retire an old entry separately with
`status="superseded"`. Cross-project links must go through shared memory.

## Limits

| Input | Maximum |
| --- | --- |
| Title / content / full entry with sources | 200 characters / 32 KiB UTF-8 / 64 KiB |
| Sources | 20 per entry, 2,048 characters per reference, 2,000 per excerpt |
| Tags and entities | 20 of each, 64 characters per label |
| Retry key / reason | 128 / 2,000 characters |
| Search | 2,000 characters, 64 terms, 500 characters per returned excerpt |

## Enable local semantic search

Install the memory extra and [llama.cpp](https://github.com/ggml-org/llama.cpp).
On macOS, run these from the checkout.

```sh
uv sync --group dev --extra memory
brew install llama.cpp
```

Download the [Qwen model](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF)
once (about 639 MB). The server never downloads models.

```sh
mkdir -p "$HOME/.local/share/tmuxbus/models"
curl --fail --location \
  --output "$HOME/.local/share/tmuxbus/models/Qwen3-Embedding-0.6B-Q8_0.gguf" \
  "https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/370f27d7550e0def9b39c1f16d3fbaa13aa67728/Qwen3-Embedding-0.6B-Q8_0.gguf"
shasum -a 256 "$HOME/.local/share/tmuxbus/models/Qwen3-Embedding-0.6B-Q8_0.gguf"
```

Expected SHA-256 is `06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439`.
Set the following in the checkout's `.env` and restart the MCP server.

```dotenv
TMUXBUS_EMBEDDING_MODEL=~/.local/share/tmuxbus/models/Qwen3-Embedding-0.6B-Q8_0.gguf
TMUXBUS_LLAMA_SERVER=llama-server
```

## Model changes and verification

Run `search_memory` with a nonempty query. Check `mode`, `semantic_status`,
`pending_embeddings` and `fallback_reason`.

- `hybrid` combines keyword and vector results. New writes are searchable by
  keyword while the background worker indexes them.
- `keyword` works without a model. Check the model path, `llama-server` and
  the pinned `sqlite-vec` package if you expected hybrid results. Queries
  over 512 tokens also fall back to keyword search.

Restart after replacing the model or runtime. The worker rebuilds vectors
for the new fingerprint. Clear `TMUXBUS_EMBEDDING_MODEL` and restart to
disable semantic search.

## Storage

The host keeps revisions, sources, links, retry results and indexes in
`bus.sqlite3`. If SQLite lacks FTS5, memory is unavailable and other bus
tools still work. See [architecture](architecture.md#memory-indexing)
for indexing, model isolation and ranking.
