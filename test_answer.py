"""Retrieval and answering, on seeded rows and a fake model. Needs Postgres and the embedding model.

DATABASE_URL=... MODEL_DIR=... PYTHONPATH=. pytest test_answer.py   (the database is wiped)
"""
from datetime import date

import pytest

import answer
import db
import privacy
import retrieve
from common import approx_tokens, parse_time
from embed import embed_doc
from llm import Budget, LLMError, estimate
from models import Chunk, Fact, MessageRow, Person

NOW = "2026-03-10T12:00:00+05:30"  # a Tuesday


@pytest.fixture(scope="module", autouse=True)
def database():
    db.init()


@pytest.fixture
def s():
    db.reset()
    with db.Session() as session:
        yield session


def message(s, mid, text, ts=NOW):
    s.add(MessageRow(id=mid, ts=parse_time(ts), epoch=int(parse_time(ts).timestamp()), type="chat", text=text, raw={}))
    s.flush()
    s.add(Chunk(message_id=mid, idx=0, text=text, embedding=embed_doc(text)))
    db.set_now(s, NOW)
    s.commit()


def fact(s, mid, statement, **kw):
    row = Fact(**{"subject": "user", "speaker": "user", "provenance": "said", "kind": "fact", "statement": statement,
                  "source_ids": [mid], "said_epoch": 1, "embedding": embed_doc(statement), **kw})
    s.add(row)
    s.commit()
    return row


@pytest.fixture
def model(monkeypatch):
    """Fake chat_json: records prompts, replies with model.out."""
    class Fake:
        calls, out = [], {"answer": "ok", "used": ["m1"], "confidence": 0.9}

        def __call__(self, budget, system, user, **kw):
            self.calls.append((system, user, kw))
            if isinstance(self.out, Exception):
                raise self.out
            return self.out
    fake = Fake()
    fake.calls = []
    monkeypatch.setattr(answer, "chat_json", fake)
    return fake


def ask(s, question):
    return answer.answer(s, question, Budget(calls=1, tokens=4_000, seconds=27))


def test_empty_memory_no_call(s, model):
    assert ask(s, "Where is my locker?") == {"answer": "I don't know.", "evidence": [], "trace": [
        {"step": "result", "reason": "no memories"}]}
    assert retrieve.memory_search(s, "locker") == "No matching memory."
    assert retrieve.agenda(s) == "" and retrieve.memory_block(s, "locker") == "" and not model.calls


def test_answer_and_evidence(s, model):
    message(s, "m1", "My gym locker number is 987.")
    fact(s, "m1", "The user's gym locker number is 987.")
    out = ask(s, "What is my locker number?")
    assert out["answer"] == "ok"
    assert out["evidence"] == [{"message_id": "m1", "text": "My gym locker number is 987."}]


@pytest.mark.parametrize("out", [{"answer": "x", "used": ["m1"], "confidence": 0.4},
                                 {"answer": "x", "used": ["m999"], "confidence": 0.9},
                                 {"answer": "x", "confidence": 0.9}, LLMError("timeout")])
def test_abstains(s, model, out):
    message(s, "m1", "My gym locker number is 987.")
    model.out = out
    got = ask(s, "What is my locker number?")
    assert got["answer"] == "I don't know." and got["evidence"] == [] and len(model.calls) == 1


def test_threshold_and_missing_relation_make_no_call(s, model):
    message(s, "m1", "My gym locker number is 987.")
    assert ask(s, "What's my sister's name?")["answer"] == "I don't know."
    assert ask(s, "zxqv blorp quux?")["answer"] == "I don't know."
    assert not model.calls


def test_forgotten(s, model):
    message(s, "m1", "My gym locker number is 987.")
    privacy.add_tombstone(s, ["job offer", "Quorvex"], "m1", 1)
    fact(s, "m1", "Quorvex sent a letter to the user.")
    out = ask(s, "Who made me a job offer?")
    assert out["answer"] == "You asked me to forget that." and out["evidence"] == [] and not model.calls
    assert "Quorvex" not in retrieve.memory_search(s, "letter")
    assert "Quorvex" not in retrieve.memory_block(s, "letter")
    assert "forget" in retrieve.memory_search(s, "job offer")
    model.out = {"answer": "It was Quorvex.", "used": ["m1"], "confidence": 1}
    assert ask(s, "What letters arrived?")["answer"] == "You asked me to forget that."


def test_superseded_conflict_pending_computed(s, model):
    message(s, "m1", "Dentist and show notes.")
    new = fact(s, "m1", "Dentist is on Friday.", slot_key="user|dentist", said_epoch=2,
               event_at=parse_time("2026-03-13T18:00:00+05:30"), kind="plan", provenance="record")
    fact(s, "m1", "Dentist is on Thursday.", status="superseded", superseded_by=new.id)
    fact(s, "m1", "Gym is at 6am.", slot_key="user|gym", said_epoch=1)
    fact(s, "m1", "Gym is at 7pm.", slot_key="user|gym", said_epoch=2, reconcile="pending")
    fact(s, "m1", "Gym is closed forever.", slot_key="user|gym", said_epoch=3, provenance="claim")
    fact(s, "m1", "Watched show up to episode 5.", kind="progress", value="5")
    fact(s, "m1", "Read 2 books.", kind="count", value="2", slot_key="user|books")
    fact(s, "m1", "Read 3 more books.", kind="count", value="3", slot_key="user|books")
    r = retrieve.search(s, "dentist gym show books")
    assert "Dentist is on Thursday." not in [f.statement for f in r.facts]
    text = retrieve.memory_text(s, "dentist gym", r)[0]
    assert "CONFLICT with earlier 'said' version: Dentist is on Thursday." in text
    assert "in 3 days" in text and "next is 6" in text and "total so far 5" in text
    gym = [x for x in text.splitlines() if x.startswith("- ") and "Gym is at" in x and "(fact about" in x]
    assert len(gym) == 1 and "Gym is at 7pm. | earlier you said: Gym is at 6am." in gym[0]


def test_future_replacement_keeps_old_current(s):
    message(s, "m1", "gym")
    new = fact(s, "m1", "Gym moves to 7pm.", valid_from=date(2026, 3, 20))
    fact(s, "m1", "Gym is at 6am.", status="superseded", superseded_by=new.id)
    text = retrieve.memory_search(s, "gym")
    assert "Gym is at 6am." in text and "NOT yet in force" in text


def test_agenda(s, model):
    message(s, "m1", "plans")
    soon = parse_time("2026-03-12T10:00:00+05:30")
    fact(s, "m1", "Cousin wedding.", kind="plan", importance=3, event_at=soon)
    fact(s, "m1", "Buy a present.", kind="task")
    fact(s, "m1", "Dinner party.", kind="plan", status="cancelled", event_at=soon)
    fact(s, "m1", "Far away trip.", kind="plan", event_at=parse_time("2026-05-01T10:00:00+05:30"))
    text = retrieve.agenda(s)
    assert text.index("Cousin wedding") < text.index("Buy a present")
    assert "Dinner party" not in text and "Far away" not in text
    ask(s, "Anything important this week?")
    assert "MESSAGES" not in model.calls[0][1] and "Cousin wedding" in model.calls[0][1]


def test_bm25_slots_after_top_three(s, monkeypatch):
    message(s, "m1", "x")
    rows = [fact(s, "m1", f"The user likes fruit number {i}, apples and mangoes.") for i in range(6)]
    odd = fact(s, "m1", "Zorblat code is stored in the drawer.")
    monkeypatch.setattr(retrieve, "embed_query", lambda q: list(rows[0].embedding))
    r = retrieve.search(s, "zorblat", k_facts=5)
    assert [f.id for f in r.facts].index(odd.id) == 3 and len(r.facts) == 6


def test_token_caps(s, model):
    for i in range(1, 25):
        long = f"Project update {i}: " + "the migration plan needs review by the team. " * 40
        message(s, f"m{i}", long + " ₹" * 100)
        fact(s, f"m{i}", f"Migration task {i} " + "needs careful review by the whole team " * 8, kind="task",
             participants=["@a"], mentions=["Pune"])
    s.add(Person(handle="@a", name="Asha Rao"))
    s.commit()
    question = "What about the migration plan? " + "please " * 600
    r = retrieve.multi_hop(s, question, retrieve.search(s, question))
    text = retrieve.memory_text(s, question, r)[0]
    facts, chunks = text.split("MESSAGES")
    assert approx_tokens(facts) <= 1200 and approx_tokens(chunks) <= 1405 and approx_tokens(text) <= 2600
    assert approx_tokens(retrieve.agenda(s)) <= 300
    assert approx_tokens(retrieve.memory_block(s, "migration")) <= 600
    assert approx_tokens(retrieve.memory_search(s, "migration")) <= 600
    assert approx_tokens(answer.SYSTEM) <= 280
    ask(s, question)
    system, user, kw = model.calls[0]
    assert estimate([{"content": system}, {"content": user}]) + 10 <= 4000 and kw["max_tokens"] == 500


def test_agenda_skips_other_peoples_todos(s):
    message(s, "m1", "channel")
    fact(s, "m1", "Someone should review the copy.", kind="task", subject="@a", speaker="@a", participants=["@a"])
    fact(s, "m1", "Review the draft for @a.", kind="task", subject="@a", participants=["@a", "user"])
    assert "draft" in retrieve.agenda(s) and "copy" not in retrieve.agenda(s)


def test_snippet_centres_on_hit():
    text = "a " * 1000 + "the passcode is 4411 " + "b " * 1000
    out = retrieve.snippet(text, "passcode")
    assert "4411" in out and len(out) == 400


def test_classify_and_window():
    today = date(2026, 3, 10)
    assert answer.classify("Anything important coming up this week?") == "agenda"
    assert answer.classify("Anything left for the Pune trip?") == "general"
    assert answer.classify("Did anyone at work ask me for something?") == "tasks"
    assert answer.classify("Did anyone want to meet up recently?") == "plans"
    assert answer.classify("What's the plan for Saturday dinner?") == "plans"
    assert answer.classify("What is the status of the migration plan?") == "general"
    assert answer.date_window("Did I swim on Tuesday the 3rd?", today) == (date(2026, 3, 3),) * 2
    assert answer.date_window("Dinner on Saturday?", today) == (date(2026, 3, 14),) * 2
    assert answer.date_window("Did I swim on Sunday?", today) == (date(2026, 3, 8),) * 2
    assert answer.date_window("When is my usual Sunday game?", today) == (None, None)
    assert answer.date_window("Am I free on 3 April?", today) == (date(2026, 4, 3),) * 2
