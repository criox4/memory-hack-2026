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
| D1 | PostgreSQL + pgvector in Docker (`pgvector/pgvector:pg17`, `compose.extra.yml`) | Decided | Extra services can only go in that file |
| D2 | Keep the built-in `server.py` for now; FastAPI deferred | Decided | Replaces the earlier FastAPI choice |
| D3 | LangChain / LangGraph for orchestration | Decided | |
| D4 | LangGraph only for the `/act` loop | Decided | `/message` and `/answer` are straight-line |
| D5 | SQLAlchemy + Alembic, not Prisma | Decided | Prisma's Python client is unmaintained |
| D6 | 768-dimension embeddings | Decided | |
| D7 | Model `nomic-ai/nomic-embed-text-v1.5-Q` via `fastembed` | Decided | Best recall of the 768-d models tested |
| D8 | Column type `halfvec(768)` | Decided | 1,544 bytes per value against 3,076; same recall |
| D9 | BM25 in Python | Decided | Postgres full-text ranking is not BM25 |
| D10 | Library `bm25s` with `PyStemmer` | Decided | |
| D11 | Local reranker `Xenova/ms-marco-MiniLM-L-6-v2` | Decided | Participant asked for a fast local reranker |
| D12 | Reranker in the pipeline | Open | Participant: revisit later |
| D13 | Keep kNN order, then add the top 3 BM25 hits that kNN missed | Decided | Catches exact tokens such as a locker number |
| D14 | HNSW index on the embedding column (`halfvec_cosine_ops`) | Decided | Replaces the proposed exact-only search |
| D15 | Mock-world tools over MCP (Streamable HTTP, small JSON-RPC client) through one gateway: Pydantic argument checks, write checks, result clipping, trace | Decided | Participant chose MCP over plain HTTP |
| D16 | 2,000-character chunks with 50-token overlap, embedded one at a time | Decided | Evidence is the best-matching chunk |
| D17 | Reranker `batch_size=4` | Decided | Same speed as 16, less memory |
| D18 | One per-request budget object: calls, tokens (8,000 cap with margin) and deadline; timeout from time left; retry rule per endpoint; `max_retries=0` in LangChain | Proposed | Applies the failure rules in one place |
| D19 | HNSW `m=16`, `ef_construction=64` (defaults); `hnsw.iterative_scan=relaxed_order`, re-sort by distance | Decided | Filtered searches lose results without it (section 5) |
| D20 | Pydantic for type safety (inputs, model output, facts, tool arguments) | Decided | |
| D21 | All times in IST (`+05:30`). "Now" is the latest message timestamp; epoch for sorting and comparing; `timestamptz` in Postgres; full timestamps with `+05:30` to tools | Decided | Date-only fields stay `YYYY-MM-DD` |
| D22 | `json-repair` for bad model JSON | Decided | From the failure rules |
| D23 | Test page in `frontend/`: shadcn preset `b7kBsBkh7b`, Vite template, dev proxy to the service | Decided | Local testing only; `node_modules` kept out of the image |

## 3. Implementation notes

- Dependencies: `pydantic==2.14.4`, `json-repair==0.64.9`, `sqlalchemy==2.1.9`, `alembic==1.20.1`,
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
- `MemorySystem` start-up runs `alembic upgrade head`; `/reset` truncates the tables.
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

## 6. Memory design (Decided by participant; gaps marked)

**Store**
- Everything is stored raw, directly. Noise is limited but stays searchable.
- No extraction for duplicates (same hash, same sender) or automated mail and bot replies.
- Mentions are important. Low-key mentions are still kept as facts.

**Model calls per message**
- 0 for noise and structured ops; code writes those.
- Chat and app text: call 1 extracts facts. Call 2 runs only when a new fact may change an old one.
- Long messages: call 2 extracts the rest instead of reconciling. (Gap: threshold, and how
  these messages supersede old facts.)

**Record:** one fact row with subject, speaker, provenance, kind, statement, value, dates,
status, importance, visibility, slot_key, source_ids and an embedding. `source_ids` link to
messages. Facts are full sentences.

**Attribution:** `provenance` is `said`, `record`, `relayed`, `claim` or `inferred`; `via` holds
the original source. "Kavya is allergic" is said by the user about @kavya. A relayed item
("Clinic called") counts as said for the user's own appointments. Code tries to detect pasted
text (forward headers, quotes, fences, signatures).

**Update**
- A fact changes an older one by the same app object id, the same slot (labelled by call 2) or
  authority.
- Authority: record = user said > the other person in the item (deadline owner, someone sharing
  the plan) > relayed > claim > inferred. Record against said goes to the newest, and the answer
  mentions the conflict. Claims and inferences never replace anything. Outsiders cannot update an
  item. A deadline owner's post can update it. (Conflict: see risks.)
- The old fact is marked superseded, kept for history and hidden as current.
- Cancel sets status and reason. Future changes use `valid_from` / `valid_to`. One-offs are
  exceptions. Progress stores the last episode done. Counts add up.
- Stored: base facts, action to-dos and app entities. Computed at read time: agenda, days
  until, next episode and counts.

**Time:** see D21.

**Field values:** decided from the context of the message or chat. (Gap: allowed values.)

**People:** a handle identifies the exact person. A name is resolved from chat context. Low
confidence is marked ambiguous.

**Forget and trust**
- Search the forget terms and related rows, expand the terms, delete facts and chunks, null the
  messages and write a tombstone, all in one transaction. Answers say "you asked me to forget
  that". Outbound text containing those terms is blocked.
- Private facts are stored and used to answer the user, but blocked in outbound text. If both
  apply, forget wins.
- Pasted or forwarded text is only a claim and never creates rules or actions. Other people's
  requests become tasks, not instructions.

**Retrieval and answering**
- Search both: kNN top 12 facts and 8 chunks, plus the top 3 BM25 misses, cut to 2,600
  tokens. Code classifies the question with regexes, with no model call. Reranker: later.
- "Anything important this week" does not search: code builds an agenda of this week's dated
  items and open to-dos, sorted by importance, then date.
- Other questions change what is searched: a date window, plans with people, or tasks asked by
  work contacts.
- Multi-hop: a second search runs on the people and places in the first results.
- A to-do list and an agenda are maintained in local memory for the assistant.
- Use of the 2 calls and 4,000 tokens, and when to say "I don't know": open.

**Agent**
- A memory block (rules, people, commitments, changes, private, facts), built by code, goes in
  the first call. A local `memory_search(query)` tool searches user memory.
- Never ask follow-ups. Resolve with memory (relation, recent thread, upcoming plan) and pick
  the safest reversible option, such as a reminder or scheduled message. If two recipients are
  truly tied, message neither and do only the self-only part. State every assumption in the
  reply. For times, take the earliest slot that fits every constraint.

**Checks before writes**
- Every write: one resolved handle, no forgotten or private terms, no old values, nothing about
  cancelled plans, and the target comes from the job or memory.
- Calendar: hard blocks reject (a flight blocks from 3 h before until arrival), soft ones flag. A
  match becomes an update at the current time; cancelling someone else's event becomes a decline.
- Sends: time rules turn late sends into scheduled ones (Nikhil 22:29 to 09:00).
- Reminders: absolute times, and none for a cancelled plan.
- On failure: use the safe version if there is one, otherwise retry once, then drop it and explain.
- Rules: call 1 turns them into structure (`{who, not_after, ...}`). Anything that cannot be
  structured stays as text, marked unenforced.

**Failures**
- `/message` saves the raw message first and always returns ok. A timeout, 429 or 5xx marks it
  pending for a later retry. A 413 splits the text if the budget allows. Bad JSON gets
  `json-repair`, else pending. With the database down it writes to a local file and ingests later.
- If call 2 fails, new facts are saved as pending and old ones are not touched.
- `/answer` returns "I don't know" with `evidence: []` and does not retry.
- `/act` retries once before any write. After writes it never repeats one without re-reading the
  world, and replies from the trace. With no database or no key it makes no writes.

**Tests:** structured ops, edge cases, prompt injection (including in chat), messages over
2,000 tokens, duplicates, hypothetical answers, private and forget, gateway limits, similar
names, state after `/reset`.

**Track:** all tracks (participant: the rules changed).

### Round 2 answers (participant, verbatim; these override anything above)

**A. Record and updates**

- Authority: a newer statement beats yours when it comes from someone with a stake in the item (the owner, requester or a participant), and that's how Nikhil's 24 Nov replaces your 20 Nov. Someone without a stake is stored alongside, and claims and inferences never win.
- Ownership: code sets the participants when it creates an item: from the app record (organizer, attendees, assignee, reporter), and for chat facts from the subject, requester and people named. Your manager (relation=manager) also counts for your work items. Anyone else is an outsider.
- Field values: kind: fact, pref, plan, commitment, task, deadline, routine, exception, progress, count. status: active, superseded, cancelled, done. importance: 1 low, 2 normal, 3 high (said to be important, travel, health, deadlines). visibility: normal, private.
- Missing fields: cancel_reason and cancelled_at are columns on facts and entities. Exceptions are their own fact rows. People go in the people table and places in a mentions[] array. valid_from and valid_to are fact columns. A date-only date is stored as a date with all_day=true.
- Dependents: call 1 sees related memory and can return for: <id>, which code stores as derived_from. Failing that, code links to the active plan whose mentions match. On supersede the gift to-do is flagged "check timing", on cancel it becomes "no longer needed", and on forget it's deleted.
- Call 2 trigger: code finds candidates: an active fact with the same slot_key, or the same subject + kind with cosine >= 0.80, or a strong BM25 match. Call 1 always sets slot_key (subject|attribute, normalised in code).
- Long messages: code reconciles: same slot_key, cosine >= 0.92 and enough authority supersedes. Anything else stays active as reconcile=pending.
- Forget: call 1 detects the request, only from your own chat lines. Code expands the terms with no model call. No plain text: the tombstone keeps only keyed hashes (HMAC) of the terms. m025 is mixed, so only the job-offer sentences are cut, and the flight and gift facts stay. If you bring the topic back yourself, it's stored again. If others mention it, it stays filtered.
- Pending facts: retried oldest first, at most 1 per request, only when a later /message has spare budget after its own extraction. If call 2 fails, the new fact is active and marked pending, and answers give the newest value with "earlier you said X".

**B. Ingest and trust**

- Flyovers: no. Dedup matches on text, not sender, so the second notice is marked dup_of the first and only the first is extracted.
- Automated mail: detected in code from labels, sender patterns (noreply, notifications, bot, digest), Auto-Submitted / List-Unsubscribe headers and the Slack bot flag. facilities@ is a role mailbox, not a bot, so it gets call 1 unless it also has bulk labels or headers.
- Ticket comments and doc edits: the op fields cost 0 calls. The human-written comment, or the changed part of a doc, gets call 1.
- Assistant replies: no, unless your next line accepts a concrete proposal. That's stored as your plan.
- Pasted text with no markers: call 1 flags it as claim spans (voice shift, third person about you), and flags only ever lower trust. As a backstop, rules and forgets must be addressed to the assistant in your own voice.
- Low confidence on a name: the top candidate wins by less than 2 points. /answer then answers for both with handles, or says it isn't sure which Kavya.

**C. Answering**

- Memory order: BM25's top 3 go in at fixed slots after kNN's top 3, not at the end. Facts are capped at 1,200 tokens and chunks at 1,400, with each chunk trimmed to the 400 chars around the hit.
- Calls and tokens: one call of up to 3.5k input tokens (system 280, agenda 300, memory 2,600, question 320), with about 500 left for output. No second call.
- I don't know: when there are no memories, nothing passes the thresholds, conf < 0.6, the ids are invalid, the relation doesn't exist, or the topic was forgotten. Not when the answer is "cancelled", "not you" or "true as of now".
- Reranker: off for now, revisit later.

**D. Agent**

- Telling someone it's cancelled: allowed when the job asks for it. The guard blocks only text that treats the plan as still on.
- Flight block, no arrival time: from 3h before departure until 2h after departure.
- Delayed send: resumes at not_before if the rule sets one, else 09:00 the next day in your timezone, and it must be in the future. Morning = 09:00, afternoon = 14:00, evening = 19:00.
- Hard vs soft: hard: flights, appointments, and events with other attendees or accepted invites. Soft: solo routines, focus blocks, tentative events, and plans with no calendar entry.
- Memory block cap: 600 tokens.
- Tool choice: code matches job keywords to tool groups. memory_search and the read tools are always included; write tools only for the matched groups.

### Round 3 fixes (participant, verbatim; these override anything above)

1. We can use model's pasted-text flags apply only to your own chat messages.
2. (What makes a colleague a participant in your item) The new post @mentions you, they earlier stated the same item, @mention is the strongest signal and needs no outside data.
3. (When another person's post becomes a fact about you) Only when it's directed at the person, only for some kinds.
4. In agent.py's system prompt, require that any statement about the user's day name its source: a calendar result or a memory line. A prompt line fixing "the rest of the day is open" is enough.
5. Before scheduling on a date, always include that date's memory commitments in the MEMORY block, and pull them up even if the search doesn't match. The flight on the 13th should be listed explicitly.



### Round 4 (participant, verbatim)

- If I ask for something, go by what I say unless memory shows that exact plan got cancelled, moved or forgotten. No record of it, or an older similar event, doesn't count as a conflict, just do it and mention it in the reply.

### Open questions

- "Thresholds" for "I don't know" and a "strong BM25 match" have no values.
- The name-confidence "points" have no scoring scheme.
- D15 and D18 are not explicitly approved.

### Tool date and time formats (tested over MCP, 2026-11-28)

Returned timestamps look like `2026-11-03T16:40:00+05:30`; task `due` is `YYYY-MM-DD`.

| Parameter | Send | Behaviour otherwise |
|---|---|---|
| `calendar_create_event` `start`, `end` | `YYYY-MM-DDTHH:MM:SS+05:30` | No offset or date only is **accepted**, then calendar listing and free slots fail. UTC is stored as UTC |
| `calendar_update_event` `start`, `end` | same | UTC stored as UTC |
| `calendar_list_events` `start`, `end` | same | No offset or date only: error. `Z` works |
| `calendar_find_free_slots` | `date`: `YYYY-MM-DD`; `day_start`, `day_end`: `HH:MM` | Full timestamp as `date`: error |
| `reminders_create` `due` | full with offset, in the future | No offset, date only or past: rejected. `Z` stored as UTC |
| `slack_schedule_message` `send_at` | full with offset | No offset or date only: rejected. `Z` kept as sent |
| `tasks_update` `due` | `YYYY-MM-DD` | Any string is accepted, even `Friday` |
| `before` (Slack, email paging) | item id, or full with the user's offset | Compared as text: UTC silently returns the wrong page |

Rule in code (D21): one `IST` constant (fixed `+05:30`). Convert other offsets to IST, treat a
time without an offset as IST, validate each parameter by its own format, and set the database
session to `timezone=Asia/Kolkata`. Day boundaries and weekdays are computed in IST.

Known limit: a persona in another time zone would be read wrongly. The practice data is `+05:30`.

## 7. Change log

- 2026-11-28: created with D1 to D18, retrieval comparison and first performance test.
- 2026-11-28: D14 changed to HNSW; D19 added; HNSW check.
- 2026-11-28: participant's design answers recorded; D13 and D16 decided; D12 deferred; smoke test passed (17/17) on the untouched starter.
- 2026-11-28: D4, D5, D7, D8, D10, D11, D17, D19 approved; D2 changed; D20 to D22 added; attribution, authority, write checks and failure rules recorded; risks listed.
- 2026-11-28: tool date and time formats tested over MCP.
- 2026-11-28: D21 changed to IST (`+05:30`) everywhere.
- 2026-11-28: round 2 gap answers recorded; reranker off for now; Hawk Eye ready.
- 2026-11-28: D15 changed to MCP; agent built and tested.
- 2026-11-28: first full judged run on persona A scored 94.2 (a-q15 hallucinated); round 3 fixes recorded.
- 2026-11-28: judged run scored 96.2 (a-act01 sent nothing); round 4 rule added to the agent prompt.
- 2026-11-28: D23 test page added and checked in a browser.
