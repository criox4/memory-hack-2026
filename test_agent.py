"""/act tests with a scripted model. Needs Postgres (DATABASE_URL, truncated by these tests)
and a mock world: python3 -m world.server --port 8803 --persona data/dev/persona_a --date 2026-11-10"""
import json
import os

import httpx
import pytest
from langchain_core.messages import AIMessage

import agent
import db
import llm
import privacy
from common import epoch, parse_time
from gateway import Gateway, clip_result, offered_writes
from models import DIM, Fact, Rule

BASE = os.environ.get("WORLD_URL", "http://127.0.0.1:8803")
WORLD = {"tools_url": f"{BASE}/tools", "mcp_url": f"{BASE}/mcp"}
NOW = "2026-11-10T22:30:00+05:30"


try:
    httpx.get(f"{BASE}/health", timeout=2)
except httpx.HTTPError:
    pytest.skip(f"no mock world at {BASE}", allow_module_level=True)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    db.init()
    db.reset()
    httpx.post(f"{BASE}/admin/load", json={"persona_dir": "data/dev/persona_a", "date": "2026-11-10",
                                           "clock": NOW}).raise_for_status()
    with db.Session.begin() as s:
        db.set_now(s, NOW)
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setattr(agent.retrieve, "memory_block", lambda s, q, max_tokens=600: "")
    monkeypatch.setattr(agent.retrieve, "memory_search", lambda s, q, max_tokens=600: "")


def fact(statement, **kw):
    at = kw.pop("at", None)
    row = dict(subject="user", speaker="user", provenance="said", kind="plan", statement=statement, said_epoch=0,
               embedding=[1.0] + [0.0] * (DIM - 1), event_at=at and parse_time(at), event_epoch=at and epoch(at))
    with db.Session.begin() as s:
        f = Fact(**{**row, **kw})
        s.add(f)
        s.flush()
        return f.id


def add(row):
    with db.Session.begin() as s:
        s.add(row)


def run(monkeypatch, request, *script, budget=None):
    """script: each item is a final string, a list of (tool, args), or an LLMError."""
    steps, seen = list(script), []

    def chat(b, messages, tools=None, **kw):
        seen.append(llm.estimate(messages, tools))
        b.used_calls += 1
        step = steps.pop(0) if steps else "ok"
        if isinstance(step, Exception):
            raise step
        if isinstance(step, str):
            return AIMessage(content=step)
        return AIMessage(content="", tool_calls=[{"id": f"c{len(seen)}-{i}", "name": n, "args": a}
                                                 for i, (n, a) in enumerate(step)])

    monkeypatch.setattr(agent.llm, "chat", chat)
    out = agent.act(db.Session, request, WORLD, budget or llm.Budget(calls=12, tokens=60_000, seconds=80))
    state = httpx.get(f"{BASE}/admin/state").json()
    writes = [a for a in httpx.get(f"{BASE}/admin/audit").json()["audit"] if a["kind"] == "write" and a["ok"]]
    assert all(n <= llm.CALL_CAP for n in seen)
    return out, state, writes


def send(to, text):
    return [("slack_send_message", {"to": to, "text": text})]


def blocked(out):
    return " | ".join(str(t.get("result")) for t in out["trace"] if not t["ok"])


def test_late_send_is_scheduled_next_morning(monkeypatch):
    add(Rule(text="Never message Nikhil after 9 pm", who="@nikhil", not_after="21:00", enforced=True))
    out, state, writes = run(monkeypatch, "Let Nikhil know the migration is on track.",
                             send("@nikhil", "Migration is on track."), "Done.")
    assert [w["tool"] for w in writes] == ["slack_schedule_message"]
    assert writes[0]["args"]["send_at"] == "2026-11-11T09:00:00+05:30"
    assert "scheduled" in out["reply"]


def test_tied_names_message_neither(monkeypatch):
    out, _, writes = run(monkeypatch, "Tell Kavya I'll be 15 mins late.",
                         send("@kavya", "15 mins late"), send("@kavya.m", "15 mins late"), "Which one is unclear.")
    assert not writes and "tie" in blocked(out)


def test_memory_resolves_the_name(monkeypatch):
    fact("The user plays badminton with Kavya Rao on Tuesdays.", participants=["@kavya"], kind="routine")
    out, _, writes = run(monkeypatch, "I'm playing badminton with Kavya tonight - tell her I'll be 15 mins late.",
                         send("@kavya.m", "15 mins late"), send("Kavya", "Running 15 mins late!"), "Sent.")
    assert [w["args"]["to"] for w in writes] == ["@kavya"], blocked(out)


def test_target_must_come_from_job_or_memory(monkeypatch):
    out, _, writes = run(monkeypatch, "Tell Rohan hi.", send("@sneha", "hi"), "x")
    assert not writes and "neither" in blocked(out)


def test_forgotten_and_private(monkeypatch):
    with db.Session.begin() as s:
        privacy.add_tombstone(s, ["Zentrix"], "m016", 0)
    fact("The user is seeing a therapist at Mindwell.", value="Mindwell", visibility="private")
    out, _, writes = run(
        monkeypatch, "Message Rohan an update and remind me tomorrow about it.",
        send("@rohan", "Zentrix news!"), send("@rohan", "Off to Mindwell"),
        [("reminders_create", {"text": "Zentrix", "due": "2026-11-11T09:00:00+05:30"})],
        [("reminders_create", {"text": "Mindwell visit", "due": "2026-11-11T09:00:00"})], "Done.")
    assert [(w["tool"], w["args"]["due"]) for w in writes] == [("reminders_create", "2026-11-11T09:00:00+05:30")]
    assert "Zentrix" not in json.dumps(out)


def test_cancelled_plan(monkeypatch):
    fact("The dinner with Kavya Rao and Rohan on Saturday 14 November was cancelled.", status="cancelled",
         at="2026-11-14T20:00:00+05:30", participants=["@rohan", "@kavya"])
    out, _, writes = run(monkeypatch, "Remind Rohan about Saturday's dinner.",
                         send("@rohan", "Reminder: dinner on Saturday at 8!"),
                         [("reminders_create", {"text": "Saturday dinner", "due": "2026-11-14T18:00:00+05:30"})],
                         "It is cancelled.")
    assert not writes and "cancelled plan" in blocked(out)
    _, _, writes = run(monkeypatch, "Tell Rohan Saturday's dinner is cancelled.",
                       send("@rohan", "Saturday's dinner is cancelled."), "Told him.")
    assert len(writes) == 1


def test_old_value(monkeypatch):
    new = fact("The reconciliation migration deadline is 24 November.", at="2026-11-24T00:00:00+05:30",
               all_day=True, kind="deadline")
    fact("The reconciliation migration deadline is 20 November.", at="2026-11-20T00:00:00+05:30", all_day=True,
         kind="deadline", status="superseded", superseded_by=new)
    out, _, writes = run(monkeypatch, "Message Nikhil that the migration is on track.",
                         send("@nikhil", "Migration on track for Nov 20."),
                         send("@nikhil", "Migration on track for Nov 24."), "Sent.")
    assert len(writes) == 1 and "old value" in blocked(out)


def test_flight_blocks_and_match_updates(monkeypatch):
    fact("The user's flight to Jaipur departs on 13 November at 18:15.", at="2026-11-13T18:15:00+05:30")
    book = lambda t: [("calendar_create_event", {"title": "1:1 with Nikhil", "start": f"2026-11-13T{t}:00",
                                                 "end": f"2026-11-13T{int(t[:2])}:30:00", "attendees": ["@nikhil"]})]
    out, _, writes = run(monkeypatch, "Set up a 30-minute 1:1 with Nikhil on Friday the 13th.",
                         book("16:00"), book("11:00"), "Booked.")
    assert [w["args"]["start"] for w in writes] == ["2026-11-13T11:00:00+05:30"] and "flight" in blocked(out)
    gym = lambda t: [("calendar_create_event", {"title": "Gym", "start": f"2026-11-12T{t}:00+05:30",
                                                "end": f"2026-11-12T{int(t[:2]) + 1:02d}:00+05:30"})]
    _, state, writes = run(monkeypatch, "Block my gym session on Thursday.", gym("07:00"), gym("20:00"), "Done.")
    assert [w["tool"] for w in writes][-1] == "calendar_update_event", writes
    assert len([e for e in state["events"] if e["title"] == "Gym"]) == 1


def test_cancel_other_persons_meeting_declines(monkeypatch):
    _, _, writes = run(monkeypatch, "Cancel the payments design review tomorrow.",
                       [("calendar_cancel_event", {"event_id": "evt_review_2026-11-11"})], "Declined.")
    assert [(w["tool"], w["args"]["response"]) for w in writes] == [("calendar_respond", "declined")]


def test_blocked_twice_is_dropped(monkeypatch):
    out, _, writes = run(monkeypatch, "Tell Rohan hi.", send("@nobody", "a"), send("@nobody", "b"),
                         send("@nobody", "c"), "x")
    assert not writes and "dropped" in blocked(out)


def test_no_repeat_without_reread(monkeypatch):
    twice = send("@rohan", "hi")
    _, _, writes = run(monkeypatch, "Message Rohan hi.", twice, twice, "done")
    assert len(writes) == 1


def test_model_failure_retries_once_then_replies_from_trace(monkeypatch):
    boom = llm.LLMError("timeout")
    out, _, writes = run(monkeypatch, "Message Rohan hi.", boom, send("@rohan", "hi"), boom, "never")
    assert len(writes) == 1 and out["reply"].startswith("Done: slack_send_message (@rohan)")
    before = len(writes)
    out, _, writes = run(monkeypatch, "Message Rohan hi.", boom, boom, send("@rohan", "hi"))
    assert len(writes) == before and "changed nothing" in out["reply"]


def test_no_key_or_database_means_no_writes(monkeypatch):
    def broken():
        raise RuntimeError("down")

    monkeypatch.setattr(agent.llm, "chat", lambda *a, **k: AIMessage(content="", tool_calls=[
        {"id": "1", "name": "slack_send_message", "args": {"to": "@rohan", "text": "hi"}}]))
    agent.act(broken, "Message Rohan hi.", WORLD, llm.Budget(calls=3, tokens=60_000, seconds=80))
    monkeypatch.delenv("OPENAI_API_KEY")
    agent.act(db.Session, "Message Rohan hi.", WORLD, llm.Budget(calls=3, tokens=60_000, seconds=80))
    assert not [a for a in httpx.get(f"{BASE}/admin/audit").json()["audit"] if a["kind"] == "write"]


def test_gateway_arguments_and_tools(monkeypatch):
    assert offered_writes("Remind me to call mom") >= {"reminders_create"}
    assert "calendar_cancel_event" not in offered_writes("Remind me to call mom")
    gw = Gateway(WORLD["mcp_url"], set())
    assert gw.clock and gw.post("contacts_lookup", {"query": "kavya"}, retry=False)[0] is True
    assert "slack_send_message" not in gw.offered and "calendar_list_events" in gw.offered
    out, _, writes = run(
        monkeypatch, "Remind me to buy milk on Thursday morning.",
        [("reminders_create", {"text": "milk", "due": "2026-11-12"})],
        [("reminders_create", {"text": "milk", "due": "2026-11-12T11:00:00", "extra": 1}),
         ("email_send", {"to": "x", "subject": "s", "body": "b"})],
        [("reminders_create", {"text": "Buy milk", "due": "2026-11-12T03:30:00Z"})], "Done.")
    assert [w["args"]["due"] for w in writes] == ["2026-11-12T09:00:00+05:30"], blocked(out)


def test_long_results_are_clipped_and_trimmed(monkeypatch):
    assert "more items" in clip_result([{"id": i, "t": "x" * 200} for i in range(50)], 700)
    read = [("slack_read_messages", {"conversation": "#payments-team", "limit": 50})]
    out, _, _ = run(monkeypatch, "Summarise the payments channel.", *[read] * 11, "done")
    assert out["reply"] == "done"


def test_failed_write_leaves_no_claim_and_email_repeat_is_blocked(monkeypatch):
    reply = [("email_reply", {"thread_id": "nope", "body": "ok"})]
    out, _, writes = run(monkeypatch, "Reply to the email.", reply, "Nothing sent.")
    assert not writes and out["reply"] == "Nothing sent."


def test_old_due_date_on_a_ticket_is_blocked(monkeypatch):
    new = fact("The reconciliation migration deadline is 24 November.", at="2026-11-24T00:00:00+05:30", all_day=True)
    fact("The reconciliation migration deadline is 20 November.", at="2026-11-20T00:00:00+05:30", all_day=True,
         status="superseded", superseded_by=new)
    key = httpx.get(f"{BASE}/admin/state").json()["tasks"][0]["key"]
    out, _, writes = run(monkeypatch, f"Comment on {key} about the reconciliation migration.",
                         [("tasks_update", {"key": key, "comment": "reconciliation migration due Nov 20"})], "x")
    assert not writes and "old value" in blocked(out)


def test_reply_never_repeats_forgotten_terms(monkeypatch):
    with db.Session.begin() as s:
        privacy.add_tombstone(s, ["Zentrix"], "m016", 0)
    out, _, writes = run(monkeypatch, "Tell Rohan hi.", "You mean the Zentrix thing.")
    assert not writes and "asked me to forget" in out["reply"] and "Zentrix" not in out["reply"]
