# MEMORY.md

> **DRAFT built from `TRD.md`. To be rewritten in the participant's own words.**
> Unmarked = the participant's design answers.
> **[A]** = proposed by the main coding assistant (whether or not it was later approved).
> **[S]** = decided by a coding subagent where the design left it open. Review every [S].

## 1. What I store, and what I throw away

- Every message is stored raw and chunked, so noise stays searchable.
- No extraction for duplicates (matched on text, not sender; the copy is marked `dup_of`) or automated
  mail and bots (labels, sender patterns, bulk headers, Slack bot flag). Role mailboxes are not bots.
  **[S]** bulk labels and sender regex.
- Structured app operations cost 0 model calls: code writes them. Ticket comments and the changed
  part of a document get a call.
- Mentions are important; low-key mentions are still kept. Assistant replies are not facts unless
  the user accepts a concrete proposal, which becomes the user's plan.
- Provenance: `said`, `record`, `relayed`, `claim`, `inferred`, with the original source in `via`.
  Pasted text is found by code (forward headers, quotes, fences, signatures) and, in the user's own
  chats only, by model flags. Flags only lower trust. Rules and forget requests count only in the
  user's own voice. **[S]** how far a signature marks a paste.
- Another person's post becomes a fact about the user only when directed at them (DM, @mention,
  email) and only for some kinds: task, deadline, plan, commitment **[A]**. **[S]** a sole inbox
  recipient is taken to be the user while their address is unknown.

## 2. How it is stored

PostgreSQL + pgvector, SQLAlchemy + Alembic **[A]**. Tables **[A]**: `messages`, `chunks`, `facts`,
`entities` (app objects), `people`, `rules`, `tombstones`, `meta`.

- A fact: subject, speaker, provenance, kind (fact, pref, plan, commitment, task, deadline, routine,
  exception, progress, count), full-sentence statement, value, date (`all_day` if date-only),
  `valid_from`/`valid_to`, status (active, superseded, cancelled, done), importance 1-3, visibility
  (normal, private), `slot_key`, `source_ids`, mentions, participants, `derived_from`, cancel reason.
- Embeddings: `nomic-embed-text-v1.5-Q`, 768-d **[A model]**, stored as `halfvec` **[A]**, HNSW index.
  2,000-character chunks with 50-token overlap, embedded one at a time.
- All times are IST; "now" is the latest message's timestamp.

## 3. What happens at recall time

- Facts and chunks: kNN top 12 facts and 8 chunks, plus BM25's top 3 misses slotted after kNN's top
  3. BM25 runs in Python (`bm25s` **[A]**). **[S]** 3 BM25 extras for facts and 3 for chunks.
- Code classifies the question with regexes. "Anything important this week" builds an agenda instead
  of searching. A second search runs on the people and places in the first results. **[S]** top 5
  facts feed it; the agenda is today plus 6 days with the user's own to-dos only; relation words.
- One model call, at most 3.5k input tokens: system 280, agenda 300, memory 2,600 (facts 1,200,
  chunks 1,400, each cut to 400 characters around the hit), question 320.
- "I don't know": no memories, nothing passes the threshold, confidence < 0.6, invalid ids, unknown
  relation, or a forgotten topic ("You asked me to forget that"). **[S]** threshold: cosine 0.55 or any
  BM25 hit; "invalid" = no cited id was shown; at most 6 evidence messages.
- Ambiguous names: answer for both or say so. **[S]** points = retrieved facts per handle, +2 for a
  full name or handle, margin 2. Reranker: off for now.

## 4. How a fact changes

- Call 1 sees related memory and sets `slot_key`. Call 2 runs only for candidates: same slot, same
  subject and kind with cosine >= 0.80, or a strong BM25 match. **[S]** BM25 >= 4.0, 5 candidates,
  call 1 sees 12 facts / 700 tokens.
- A newer statement beats the user's when it comes from someone with a stake (owner, requester,
  participant; a manager for work items). A colleague gains that stake by @mentioning the user or by
  having stated the same item earlier (**[A]** reading "either is enough"). Claims and inferences never
  win; outsiders are stored alongside.
- Old facts are marked superseded and hidden as current. Cancel sets status and reason; future changes
  use `valid_from`/`valid_to`; one-offs are exception rows. Agenda, days-until, next episode and
  counts are computed at read time.
- Dependents use `derived_from`: flagged "check timing" on supersede, "no longer needed" on cancel.
  **[S]** only tasks are linked by the fallback; deferred changes apply to routines and preferences.
- Long messages (**[S]** over 6,000 tokens): both calls extract and code reconciles (same slot,
  cosine >= 0.92, enough authority); the rest stays pending.
- Pending items are retried oldest first, one per request, only with spare budget (**[S]** 8 s). If
  reconciliation fails, answers give the newest value with "earlier you said X".

## 5. What a delete removes

Detected by call 1 from the user's own chat; code expands the terms. Matching sentences are cut from
raw messages (other facts survive), chunks re-embedded, matching facts and their dependents deleted,
in one transaction. The tombstone holds only keyed hashes (HMAC) of the terms. If the user raises the
topic again it is stored; others' mentions stay filtered. Outbound text with forgotten terms is
blocked; private facts answer the user but never leave. **[S]** expansion by capitalised names (can
over-delete). **[A]** private terms found by a capitalised-word heuristic.

## 6. The agent

- LangGraph loop, only in `/act` **[A]**. Tools over MCP through one gateway **[A]**: per-parameter
  date checks, write guards, result clipping, trace.
- First call carries a memory block (600 tokens): the dated commitments for every date the request
  touches, found by date in code, then rules, people, commitments, changes, private, facts.
  `memory_search` is available. **[S]** section caps; routines follow named weekdays.
- Read tools always; write tools only for tool groups matched by job keywords (**[S]** keyword list).
- Code checks before every write: one resolved handle, no forgotten or private terms, no old values,
  nothing treating a cancelled plan as on, target from the job or memory; flights block 3 h before to
  arrival (or 2 h after departure); matches become updates; others' meetings are declined, not
  cancelled; time rules turn late sends into scheduled ones (09:00 next day).
  **[S]** name tie-breaking, what counts as a matching event or plan, a remembered plan lasts 1 h.
- Never asks follow-ups. The user's request is acted on unless memory shows that exact plan was
  cancelled, moved or forgotten (a prompt rule). Statements about the user's day name their source.

## 7. Cost

Practice run (43 messages, 20 questions, 8 jobs): about 1 call and 1,600 input tokens per message,
0.9 calls and 2,450 tokens per answer, 3.6 calls and 16,000 tokens per job; $0.029 in total. About
420 MB of memory. **[A]** one budget object per request enforces calls, tokens and deadlines; no
client retries. On failure: the raw message is kept and marked pending; `/answer` returns "I don't
know"; `/act` retries once before any write; with the database down, messages go to a local file.

## 8. Tools I coded with

- Claude Code with `claude-sonnet-5-5`: the main session and three subagents. Raw sessions are in
  `prompt_history/` (keys and personal details scrubbed by `prompt_history/export.py`).
- Runtime model: `deepseek/deepseek-v4.1-flash`. Local scoring only: the harness judge
  `z-ai/glm-5.3` (a first attempt with `deepseek` as judge was stopped).

## 9. With another day

Practice score with the LLM judge: 94.2, then 96.2 (the latter before the last agent prompt change).
This is the set the system was built against. Known weaknesses **[A]**, to be reordered:

- Extraction varies between runs; some older facts with a superseded date stay active.
- The user's handle is learned only from DMs to them or their own events.
- Messages far beyond the long threshold are searchable but only partly extracted.
- A message that always fails is retried indefinitely.
- Unmarked pasted text inside other people's messages is not flagged.
- The ingest side does not use name-confidence points; the reranker is unused.
- Not tested at the hidden history's size or on amd64.
