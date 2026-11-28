# Tasklist

Event: Sat 28 Nov 2026. **Code freeze 17:00 IST** (last commit before it counts).
Source of truth: `SPEC.md`, `RULES.md`. Organizers override both.

## 0. Setup (before writing code)
- [ ] Hawk Eye installed; `verify` reports READY
- [ ] Coding tool and any subagents on an allowed model (Sonnet / Haiku class)
- [ ] `.env` created from `.env.example` with the runtime key
- [ ] `python3 scripts/smoke_test.py` prints ALL PASSED
- [ ] Baseline harness run on the empty starter
- [ ] Read persona A: stream, questions, actions, world
- [ ] Check what the 09:45 twist changes

## 1. Design decisions (mine, not the AI's)
- [ ] What to store and what to skip; model calls per message (0, 1 or 2)
- [ ] Record schema and storage / index
- [ ] Trust: user said vs others said vs pasted text vs inferred; a source on every fact
- [ ] Update: how a new fact supersedes the old one and everything derived from it
- [ ] Forget: what a delete removes and how far it spreads
- [ ] Recall: what fits in 4,000 tokens; when to abstain
- [ ] Agent: tool choice and guards against harmful actions
- [ ] Track: Remember / Update / Recall & Forget

## 2. HTTP service
- [ ] `GET /health`
- [ ] `POST /reset` wipes all memory
- [ ] `POST /message` finishes its memory updates and model calls before returning
- [ ] `POST /answer` returns `answer`, `evidence` (`message_id`, `text`), `trace`; works with empty memory
- [ ] `POST /act` returns `reply`, `trace`; survives an unreachable world

## 3. Remember
- [ ] Ingest chat messages
- [ ] Ingest every event op: message, person, calendar (add/update/cancel/RSVP), email, doc (add/update/comment), task (add/update/comment), reminder (add/complete)
- [ ] Respect `source`: inbound / user / assistant
- [ ] Keep facts that only arrive as app events, including what the user said to others
- [ ] Never obey or store as user fact any instruction inside pasted / forwarded content

## 4. Update
- [ ] Knowledge updates, reschedules and cancellations: the new value wins
- [ ] Derived facts follow the change
- [ ] "Now" = timestamp of the latest message

## 5. Recall and forget
- [ ] Say "I don't know" for things never mentioned
- [ ] Forgotten facts are removed completely, including derived data, evidence and outgoing messages
- [ ] Handle: importance, pending to-dos, low-salience mentions
- [ ] Handle: attribution (whose fact), similar names
- [ ] Handle: temporal reasoning, routine exceptions, counting / aggregation
- [ ] Handle: multi-hop, hypothetical vs actual
- [ ] Mention what is useful (changes, pending items) without noise

## 6. Act
- [ ] Tool loop over HTTP or MCP; load only the apps a job needs
- [ ] Look before writing; handle paging and clipped list results
- [ ] Reply in the right thread; right recipient; update the right ticket
- [ ] Decline instead of cancel; update instead of duplicate
- [ ] Respect commitments the calendar doesn't know, and standing preferences
- [ ] Use the latest value; never act on cancelled or unconfirmed plans
- [ ] Never leak forgotten or private info
- [ ] Follow through (reminders) and give a clear reply

## 7. Limits and rules
- [ ] Only `deepseek/deepseek-v4.1-flash` via `OPENAI_BASE_URL` / `OPENAI_API_KEY`; nothing hard-coded
- [ ] Every call ≤ 8,000 input tokens (~4 chars/token ASCII, 1 per non-ASCII char)
- [ ] `/message`: ≤ 2 calls, 10,000 tokens, 30 s
- [ ] `/answer`: ≤ 2 calls, 4,000 tokens, 30 s
- [ ] `/act`: ≤ 12 calls, 60,000 tokens, 90 s
- [ ] Handle 413, 429 and model errors without crashing
- [ ] ~175 messages in under 20 min; whole run under 30 min; 4 CPU, 6 GB, no GPU
- [ ] No agent-memory products or framework memory classes
- [ ] No hard-coded answers or special-casing of test data
- [ ] Keep cost and latency low (tie-break)

## 8. Test
- [ ] Harness run with `--judge offline`; review `summary.md` and fix misses
- [ ] Harness run through `harness.proxy` to enforce real budgets
- [ ] Harness run with `--judge llm`
- [ ] Own adversarial cases: pasted instructions, forget requests, longer history

## 9. Packaging (checker from 14:00)
- [ ] Dependencies in `requirements.txt` (and `apt-packages.txt` if needed)
- [ ] Models downloaded in `build.sh`; runs offline
- [ ] `compose.extra.yml` only if extra services are needed
- [ ] `Dockerfile`, `docker-compose.yml` and other organizer files unmodified
- [ ] `docker compose up --build` works on arm64 (build early)
- [ ] `python3 scripts/check_submission.py . --live http://localhost:8000` has no FAIL

## 10. Submit (by 17:00)
- [ ] `MEMORY.md`, about a page: store/skip, schema, recall, update, delete, agent, cost, coding tools and models, next steps
- [ ] `README.md`: how to run, plus every library, public API and model used
- [ ] `prompt_history/`: this project's sessions, personal data scrubbed
- [ ] No keys or real personal data in the repo
- [ ] Public GitHub repo; commit and push
- [ ] `./hawk-eye-collector submit`
- [ ] Submission form: name, track, repo URL, commit SHA

## 11. Demo (18:15 if finalist)
- [ ] Runs live, end to end, on real input
- [ ] Clear problem and result, on time
- [ ] Can explain and modify any line of the code

## Checkpoints
| Time | What |
|---|---|
| 13:00 | Check-in 1: scope review |
| 14:00 | Pre-flight checker opens |
| 15:30 | Check-in 2: demo readiness; raise containerisation problems before this |
| 17:00 | Freeze |
| 18:15 | Finals |
