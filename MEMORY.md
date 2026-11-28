# MEMORY.md

The whole design follows one rule: how far I trust a piece of text depends on who said it and whether it was directed at the user. That decides what becomes a fact, who can change it, and what can become an instruction.

`memory.py` is the entry point, with the logic in `ingest.py`, `answer.py` and `agent.py`. Each request has its own budget (model calls, input tokens, seconds): message 2 / 10,000 / 27, answer 1 / 4,000 / 27, act 12 / 60,000 / 80. A failed message never returns an error, because it isn't sent again; a failed answer is "I don't know"; a failed job says it changed nothing further. If the database is down, messages go to a fallback file, are stored by the next message that finds the database up, and are extracted later.

## 1. What I store, and what I throw away

- Every message is stored raw and chunked, so even noise stays searchable. Facts are extracted on top, and each points back to its source messages. Extraction can miss a detail, and the raw chunk is then the fallback and the evidence. Raw text alone can't say which of two values is current, so I need facts too.
- Duplicates, bots and automated mail get no model call. Neither do structured app events (calendar, tickets, reminders), which code writes. Chat and free text get one extraction call.
- Every fact records its speaker and a trust level: said / record > relayed > claim > inferred. An assistant reply becomes a fact only when the user accepts a concrete proposal.
- Pasted or forwarded text is data. Code detects forward headers, quotes and signatures, and in the user's own chats the model can also flag unmarked pastes. Flags only lower trust.
- Rules ("never message Nikhil after 9 pm") and forget requests count only in the user's own chat words, with pasted text removed first. Code enforces this, so no email or Slack message can plant an instruction.
- Another person's post becomes a fact about the user only when it's directed at them (DM, @mention, email), and only for tasks, deadlines, plans and commitments. "Lunch is at one" in #general stays the poster's.

## 2. How it is stored

Everything is in Postgres with pgvector, in these tables: `messages` (raw, with processing status), `chunks`, `facts`, `entities` (latest state of each event, ticket, email, document or reminder), `people`, `rules` (standing instructions), `tombstones` (forgotten terms) and `meta` (current time, the user's handles, the hash key). A fact is one row: subject, speaker, provenance, kind, statement, value, dates (with `valid_from` / `valid_to` for changes that start later), status (active, superseded, cancelled, done), importance, visibility, `slot_key`, `source_ids` and an embedding. Chunks are up to 2,000 characters. Facts and chunks are embedded locally with nomic-embed-text and each has an HNSW index; BM25 is built in memory at query time.

I use one generic row so that updates, cancellations and deletes work the same way for every kind of fact. A graph or a table per type would add schema and joins that one person's history doesn't need, and `source_ids` and `derived_from` carry the links I use.

## 3. What happens at recall time

- Search is hybrid: kNN over facts and chunks, plus BM25's top 3 hits that kNN missed. kNN alone found more on practice questions (recall@10 1.00 against 0.92), but BM25 catches exact tokens such as a locker number.
- "What's important this week" builds an agenda (today plus 6 days) instead of searching. For other questions, a second search follows the people and places in the first results, which covers multi-hop questions.
- Answering takes one model call with under 3.5k input tokens, inside the 4,000 budget.
- The answer is "I don't know" when nothing passes the relevance threshold or the model's confidence is low. For a forgotten topic it says "You asked me to forget that". A fact the user asked to keep secret is marked private: it can be told to the user but not sent to others.

## 4. How a fact changes

- A new fact is compared with active ones in the same slot, close ones of the same subject and kind (cosine 0.80 or higher), and strong BM25 matches, up to 5. A second model call labels each pair: replaces, cancels, done, same or separate. The model judges meaning only. Code decides whether the speaker may make the change, and message time decides which fact is newer.
- The user can change facts. When the user is only relaying someone else, this covers weak facts (relayed, claim, inferred), facts about the user, and plans.
- Anyone else needs a stake: they said the old fact, are its subject or a participant, @mention the user about an item that involves the user, or are the user's manager (tasks, deadlines and commitments only). Stating the same item of the user's makes someone a participant from then on. If they are only relaying, they can replace weak facts only.
- Claims, inferences, one-off exceptions and counts never replace anything. A change that isn't allowed is stored alongside the old fact.
- Calendar events, ticket fields and reminders skip the model. A changed record replaces the current facts in that object's record slot, including a user statement that took over that slot; facts in other slots, such as one from a ticket comment, stay.
- Example: Nikhil's "deadline moves to Nov 24, @arjun" replaces the user's 20 Nov. From a colleague with no stake and no @mention, it is stored alongside.
- I check for a stake because "newest wins" would let any passer-by overwrite the user's deadline. An @mention is a strong signal that needs no outside data, and a change that gets rejected is still stored.
- Old facts are kept. Superseded ones point to their replacement and cancelled ones keep the reason. Search hides superseded facts, the agent sees recent ones marked "old, do not use", and a guard blocks writes that contain old values. A routine or preference that starts later leaves the old one in force until that date.
- To-dos derived from a changed fact are flagged "check timing", or "no longer needed" if it was cancelled.
- If the second call fails, both facts stay active and pending. Recall shows the newest in a slot with "earlier you said", and the call is retried when there is spare budget. Very long messages are reconciled by code (same slot, cosine 0.92 or higher, same authority rules).
- Counts, days-until and "next episode" are computed at read time, so they can't go stale.

## 5. What a delete removes

When the user asks to forget something, a fact or sentence matches if it contains all the stemmed words of a topic (up to three words). Capitalised names found in the matching facts (not people or dates) are added as further terms. One transaction then cuts matching sentences from stored messages and app objects, re-embeds the chunks, and deletes matching rules, matching facts and everything derived from those facts. Later messages have matching sentences cut before they are stored, unless the user raises the topic again. Outgoing messages containing a forgotten term are blocked. People records and each message's ID, time and sender remain.

The tombstone keeps only keyed hashes of the forgotten terms, because a plain list would keep the very thing the user asked me to delete. Hashes still let me check new text. The key is in the same database, so someone with full database access could still test guesses.

The known cost is that adding capitalised names can delete more than intended.

## 6. The agent

- A LangGraph loop calls the mock world over MCP and offers write tools only for the apps the job needs. The first call carries a memory block with that date's commitments, including ones the calendar doesn't know about, such as a flight.
- Code checks every write:
  - there is one resolved recipient;
  - it has no forgotten or private terms and no outdated values;
  - nothing is done for a cancelled plan;
  - existing events are updated instead of duplicated;
  - other people's meetings are declined, not cancelled;
  - a calendar booking over a flight (from 3 h before departure), an appointment or a meeting with others is rejected, including flights and appointments known only from memory;
  - a send that breaks a time rule is scheduled instead (Slack) or becomes a reminder (email). Only rules with a person and a time are enforced; others are kept as text.
- These checks are in code because the model can ignore a prompt line, and it reads text other people wrote. A code check runs on every write whatever the model decides.
- The agent acts on the user's word unless memory shows that exact plan was cancelled, moved or forgotten. I added this after testing. A stricter version refused "tell Kavya I'll be 15 mins late" because tonight's game wasn't recorded, and a looser one would have reminded guests about a cancelled dinner.

## 7. Cost

On the practice set it took about 1 model call per message, 0.9 per answer (about 2,400 tokens) and 4.5 per job, $0.03 in total. One budget object per request enforces calls, tokens and deadlines.

## 8. Tools I coded with

- Claude Code with claude-sonnet-5-5 wrote all the code, in the main session and three subagents. Sessions are in `prompt_history/`. This write-up was also drafted with it, from `TRD.md`, the session logs and the code.
- Runtime model: deepseek/deepseek-v4.1-flash ( as instructed )

## 9. With another day

- I haven't tested at the hidden history's size (about 4x longer) or with very long messages.
- Unmarked pasted text inside other people's messages isn't flagged.
- Extraction varies between runs, and some superseded dates leave older facts active.
- A reranker is chosen but unused, and thresholds aren't tuned.

The practice score with the LLM judge is 99.4. The system was built against that set, so I expect a lower score on the hidden one.
