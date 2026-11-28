# Technical Requirements and Decisions

Living record for this project. `SPEC.md` and `RULES.md` override anything here.
Last updated: 2026-11-28.

**Status:** `Fixed` = set by the event rules. `Decided` = chosen by the participant.
`Proposed` = suggested by the coding assistant, not yet confirmed. `Open` = not decided.

## 1. Constraints (Fixed)

| Request | Model calls | Input tokens in total | Time |
|---|---|---|---|
| `/message` | 2 | 10,000 | 30 s (all messages: 20 min) |
| `/answer` | 2 | 4,000 | 30 s |
| `/act` | 12 | 60,000 | 90 s |

- At most 8,000 input tokens per call, tool schemas included.
- Runtime model: `deepseek/deepseek-v4.1-flash` through `OPENAI_BASE_URL` / `OPENAI_API_KEY` only.
- 4 CPUs, 6 GB RAM, no GPU, offline apart from the LLM gateway and the mock world.
- `Dockerfile` and `docker-compose.yml` must not be edited.
- No agent-memory products or framework memory classes.

## 2. Decisions

| ID | Decision | Status | Reason / note |
|---|---|---|---|
| D1 | PostgreSQL + pgvector (`pgvector/pgvector:pg17`) in `compose.extra.yml` | Decided | Extra services can only go in that file |
| D2 | FastAPI backend; `server.py` starts uvicorn | Decided | The Dockerfile runs `python server.py` |
| D3 | LangChain / LangGraph for orchestration | Decided | |
| D4 | LangGraph only for the `/act` loop | Proposed | `/message` and `/answer` are straight-line |
| D5 | SQLAlchemy + Alembic, not Prisma | Proposed | Prisma's Python client is unmaintained |
| D6 | 768-dimension embeddings | Decided | |
| D7 | Model `nomic-ai/nomic-embed-text-v1.5-Q` via `fastembed` | Proposed | Best recall of the 768-d models tested |
| D8 | Column type `halfvec(768)` | Proposed | 1,544 bytes per value against 3,076; same recall |
| D9 | BM25 in Python | Decided | Postgres full-text ranking is not BM25 |
| D10 | Library `bm25s` with `PyStemmer` | Proposed | |
| D11 | Local reranker `Xenova/ms-marco-MiniLM-L-6-v2` | Proposed | Participant asked for a fast local reranker |
| D12 | Whether the reranker is in the pipeline | Open | No clear gain yet (section 4) |
| D13 | How kNN and BM25 results are combined | Open | |
| D14 | HNSW index on the embedding column (`halfvec_cosine_ops`) | Decided | Replaces the proposed exact-only search |
| D15 | Mock-world tools over plain HTTP, no MCP adapter | Proposed | Schemas go straight into `bind_tools` |
| D16 | Embed at most ~500 tokens per input, one input at a time | Proposed | Memory and consistency (section 5) |
| D17 | Reranker `batch_size=4` | Proposed | Same speed as 16, less memory |
| D18 | LLM client: `max_retries=0`, ~20 s timeout, token guard before each call | Proposed | Protects the call and token budgets |
| D19 | HNSW `m=16`, `ef_construction=64` (defaults); `hnsw.iterative_scan=relaxed_order`, re-sort by distance | Proposed | Filtered searches lose results without it (section 5) |

## 3. Implementation notes

- Dependencies: `fastapi==0.165.0`, `uvicorn==0.54.0`, `sqlalchemy==2.1.9`, `alembic==1.20.1`,
  `psycopg[binary]==3.3.9`, `pgvector==0.5.1`, `langgraph==1.2.24`, `langchain-openai==1.8.5`,
  `httpx==0.29.0`, `fastembed==0.9.1`, `bm25s==0.3.17`, `PyStemmer==3.1.0`.
- `compose.extra.yml`: `DATABASE_URL=postgresql+psycopg://postgres:memory@postgres:5432/memory`,
  `depends_on` with a `pg_isready -h 127.0.0.1` healthcheck, no published database port.
- `build.sh` downloads both models into `/opt/models`; load them with `local_files_only=True`.
- nomic needs the prefixes `search_document: ` (storing) and `search_query: ` (searching).
- Index, in the model's `__table_args__`: `Index(name, embedding, postgresql_using="hnsw",
  postgresql_with={"m": 16, "ef_construction": 64},
  postgresql_ops={"embedding": "halfvec_cosine_ops"})`. Order by `cosine_distance` so it can be used.
- `hnsw.ef_search` (default 40) limits how many rows an index scan returns without iterative
  scanning; raise it if a query asks for more.
- The first migration runs `CREATE EXTENSION IF NOT EXISTS vector`; add
  `import pgvector.sqlalchemy` to `script.py.mako`.
- Startup runs `alembic upgrade head`; `/reset` truncates the tables.
- Run locally with `COMPOSE_FILE=docker-compose.yml:compose.extra.yml`.

## 4. Retrieval quality

Raw practice messages, 19 questions with labelled evidence. Recall@k = share of that
evidence in the top k. One question is worth about 0.05, so small gaps mean little.

| Method (nomic, queries embedded one at a time) | Recall@5 | Recall@10 |
|---|---|---|
| BM25 | 0.89 | 0.92 |
| kNN | 0.92 | 1.00 |
| Reciprocal rank fusion (k=60) | 0.92 | 0.92 |
| Fusion, then rerank top 20 | 0.92 | 0.95 |

## 5. Performance test (2026-11-28)

Setup: image built with the shipped `Dockerfile` on arm64, no internet, app and Postgres
sharing 4 CPUs, app capped at 6 GB. Synthetic history: 175 messages, ~41,000 tokens, the
longest ~2,000 tokens. Long messages split into 2,000-character pieces; rerank batch 4.

| Measure | Result | Limit |
|---|---|---|
| Image build / size | 89 s / 0.72 GB | none stated |
| Cold start (imports and both models) | 1.5 s | none stated |
| Offline model loading | works | required |
| Ingest per message, worst | 1.27 s | 30 s |
| Ingest, all 175 messages | 23.7 s | 1,200 s |
| Retrieval with rerank 40, worst (201 to 5,000 rows) | 2.1 s | 30 s |
| App peak memory | 1.08 GB | 6 GB for everything |
| Postgres peak memory | 0.20 GB | (shared) |

| Step (p95) | 201 rows | 1,000 rows | 5,000 rows |
|---|---|---|---|
| Embed query | 29 ms | 22 ms | 20 ms |
| kNN in Postgres | 5 ms | 2 ms | 3 ms |
| BM25 load, index and score | 16 ms | 41 ms | 220 ms |
| Rerank 20 | 997 ms | 834 ms | 860 ms |
| Rerank 40 | 1,979 ms | 1,717 ms | 1,744 ms |

Findings:

- Without splitting long messages and with rerank batch 16, app peak memory was **4.4 GB**.
  Embedding one ~2,000-token input alone reached 2.1 GB.
- The quantized embedding model depends on the batch: the same text embedded alone and next
  to a long text had cosine 0.973. This is why D16 embeds one input at a time.
- Reranking is most of retrieval time.

Not tested: LLM calls and token budgets (nothing built yet), the full service end to end,
amd64, the evaluation machine, and concurrent requests. The test scripts are not committed.

### HNSW check

pgvector 0.8.7, clustered synthetic vectors, 30 queries, `LIMIT 40`. The filter matches 10% of
rows, like excluding most records by status. Index scans were forced for the HNSW rows.

| Rows | Planner picks HNSW | Exact | HNSW | Recall@40 |
|---|---|---|---|---|
| 200 | no | 0.2 ms | 0.2 ms | 1.00 |
| 1,000 | no | 0.4 ms | 0.4 ms | 1.00 |
| 5,000 | yes | 1.7 ms | 0.3 ms | 1.00 |

| Filtered search at 5,000 rows | Returned of 40 | Recall | Time |
|---|---|---|---|
| `iterative_scan=off` (default) | 4.2 | 0.11 | 0.3 ms |
| `strict_order` | 40 | 0.88 | 1.6 ms |
| `relaxed_order` | 40 | 0.95 | 1.4 ms |

Insert cost with the index was about 2 ms per row. Synthetic vectors only show behaviour;
recall on real embeddings was not measured.

## 6. Memory design (Open, participant to write)

1. What is stored or skipped, and how many model calls each message gets.
2. What a record contains, including its source and who said it.
3. How a new fact replaces an old one and anything derived from it.
4. What "forget" deletes.
5. How context is picked within 4,000 tokens, and when to answer "I don't know".
6. How instructions inside pasted text are handled.
7. What `/act` checks before it writes anything.

## 7. Change log

- 2026-11-28: created with D1 to D18, retrieval comparison and first performance test.
- 2026-11-28: D14 changed to HNSW; D19 added; HNSW check.
