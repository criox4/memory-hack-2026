"""Checks run in code before every write (TRD section 6, "Checks before writes" and round 2 D).

check() returns the write to perform, possibly switched to a safe version, or raises Blocked.
"""
import json
import logging
import re
from datetime import datetime, time, timedelta

from sqlalchemy import select

import privacy
from common import iso, parse_time
from models import Entity, Fact, MessageRow, Person, Rule

log = logging.getLogger("memory")

TEXT_ARGS = ("text", "body", "subject", "title", "description", "location", "note", "comment")
SENDS = {"slack_send_message", "slack_schedule_message", "email_send", "email_reply"}
PLAN_WRITES = SENDS | {"calendar_create_event", "calendar_update_event", "reminders_create", "tasks_update",
                       "docs_comment"}
GENERIC = privacy.STOP | set(
    "user cancel cancelled canceled call called off today tonight tomorrow week next this remind reminder message "
    "send know let time new meeting event plan her his him she hi hey hello thanks will ll am pm at on s t m re "
    "be just also have has had get got some all any up out if there then than".split())
WEEKDAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
MONTHS = "january february march april may june july august september october november december".split()
FLIGHT = re.compile(r"flight|\bfly(ing)?\b|boarding", re.I)
APPOINTMENT = re.compile(r"appointment|doctor|\bdr\b|dentist|clinic|hospital|check-?up", re.I)
MOVE = re.compile(r"\bmove|resched|\bshift|\bpush|postpone", re.I)
ANNOUNCE = re.compile(r"cancel|called off|calling off|\bis off\b|not happening|postpone|won'?t happen", re.I)
DAYPART = {"morning": time(9), "afternoon": time(14), "evening": time(19)}


class Blocked(Exception):
    def __init__(self, why: str, final: bool = False, secret: bool = False):
        super().__init__(why)
        self.final, self.secret = final, secret


class Job:
    """What one /act request knows while it runs."""

    def __init__(self, request: str, now, s, gw):
        self.request, self.now, self.s, self.gw = request, now, s, gw  # s is None: no database, no writes
        self.memory: list[str] = []  # text that came from our own memory
        self.reads = 0
        self.written: dict[str, int] = {}  # write key -> reads seen when it was made
        self.writes: list[tuple[str, dict, bool]] = []
        self.strikes: dict[str, int] = {}
        self.problems: list[str] = []  # for the reply
        self.changes: list[str] = []  # for the reply
        self._people = None
        self._contacts: dict[str, list] = {}


def tokens(text: str) -> set[str]:
    """Distinctive words, with a plural "s" removed."""
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w
            for w in privacy.words(text) if w not in GENERIC and len(w) > 1}


def _has(text: str, phrase: str) -> bool:
    return bool(phrase) and bool(re.search(rf"(?<![\w@.]){re.escape(phrase.lower())}(?![\w]|\.\w)", text.lower()))


# ---------------------------------------------------------------- people

def _directory(job) -> dict:
    if job._people is None:
        job._people = {}
        for p in job.s.scalars(select(Person)):
            job._people[p.handle.lower()] = {
                "handle": p.handle.lower(), "name": p.name or "", "email": (p.email or "").lower(),
                "id": (p.person_id or "").lower(), "relation": p.relation or "",
                "about": " ".join(str((p.data or {}).get(k) or "") for k in ("title", "team"))}
    return job._people


def _contacts(job, query: str) -> None:
    """Merge the world's contacts for this query into the directory."""
    q = query.strip().lstrip("@").lower()
    if not q or q in job._contacts:
        return
    job._contacts[q] = job.gw.read(job, "contacts_lookup", {"query": q})
    for c in job._contacts[q]:
        if not c.get("slack"):
            continue
        p = _directory(job).setdefault(c["slack"].lower(), {"handle": c["slack"].lower(), "relation": ""})
        p["name"] = p.get("name") or c.get("name") or ""
        p["email"] = p.get("email") or (c.get("email") or "").lower()
        p["id"] = (c.get("id") or p.get("id") or "").lower()
        p["about"] = f"{p.get('about', '')} {c.get('title') or ''} {c.get('team') or ''}"


def _score(job, p: dict, name_words: set) -> tuple:
    """UNSPECIFIED: how "memory resolves a name". Compared in order: relation/title named in the job,
    a fact about them sharing a topic with the job, something planned with them within 2 days,
    a message to or from them in the last 7 days. Equal tuples are a true tie."""
    want = tokens(job.request) - name_words
    relation = bool(tokens(f"{p.get('relation', '')} {p.get('about', '')}") & want)
    topical = upcoming = False
    soon = (job.now.timestamp() - 3600 * 12, job.now.timestamp() + 2 * 86400)
    for f in job.s.scalars(select(Fact).where(Fact.status == "active", Fact.provenance != "claim")):
        if (p["handle"] in [x.lower() for x in f.participants or []] or f.subject.lower() == p["handle"]
                or _has(f.statement, p["handle"]) or _has(f.statement, p["name"])):
            topical = topical or bool(tokens(f.statement) & want)
            upcoming = upcoming or bool(f.event_epoch and soon[0] <= f.event_epoch <= soon[1])
    week = job.now.timestamp() - 7 * 86400
    recent = any(p["handle"] in (str(m.sender).lower(), str(((m.raw or {}).get("data") or {}).get("to")).lower())
                 for m in job.s.scalars(select(MessageRow).where(MessageRow.epoch >= week)))
    return relation, topical, upcoming, recent


def resolve(job, ref: str) -> dict:
    """One person for a recipient, or Blocked."""
    ref = ref.strip()
    low = ref.lower()
    _contacts(job, low)
    people = list(_directory(job).values())
    found = []
    if low.startswith("@") or "@" in low or low.startswith("p_"):
        found = [p for p in people if low in (p["handle"], p.get("email"), p.get("id"))]
    else:
        found = ([p for p in people if low in (p["name"].lower(), p.get("id"))]
                 or [p for p in people if low in p["name"].lower().split() or low == p.get("relation", "").lower()]
                 or [p for p in people if p["handle"] == "@" + low])
    if not found:
        raise Blocked(f"'{ref}' is not a known person; use contacts_lookup and pass the handle")
    p = found[0]
    first = (p["name"].split() or [p["handle"].lstrip("@")])[0].lower()
    _contacts(job, first)
    same = [c for c in _directory(job).values() if first in c["name"].lower().split()[:1]]
    named = [c for c in same if " " in c["name"] and _has(job.request, c["name"])
             or _has(job.request, c["handle"]) or _has(job.request, c.get("email", ""))]
    if named:
        if p not in named:
            raise Blocked(f"the job names {', '.join(c['handle'] for c in named)}, not {p['handle']}")
    elif len(same) > 1 and (len(found) > 1 or _has(job.request, first)):
        name_words = tokens(" ".join(c["name"] + " " + c["handle"] for c in same))
        scores = {c["handle"]: _score(job, c, name_words) for c in same}
        best = max(scores.values())
        winners = [h for h, v in scores.items() if v == best]
        if len(winners) > 1:
            raise Blocked(f"'{first}' is a tie between {', '.join(sorted(winners))}: message neither, do only the "
                          "part that concerns the user (for example a reminder) and say so", final=True)
        if winners[0] != p["handle"]:
            p = _directory(job)[winners[0]] if len(found) > 1 else p
            if p["handle"] != winners[0]:
                raise Blocked(f"memory points to {winners[0]}, not {p['handle']}")
    # UNSPECIFIED: "the target comes from the job or memory" = handle, name or relation appears in either
    known = "\n".join([job.request, *job.memory])
    if not any(_has(known, x) for x in (p["handle"], p["name"], first, p.get("email"), p.get("relation"))):
        raise Blocked(f"{p['handle']} appears in neither the job nor memory")
    return p


def _channel(job, to: str) -> None:
    parts = [w for w in re.split(r"[-_]", to.lstrip("#").lower()) if len(w) > 2]
    if not (to.lower() in "\n".join([job.request, *job.memory]).lower()
            or any(_has(job.request, w) for w in parts)):
        raise Blocked(f"channel {to} appears in neither the job nor memory")


# ---------------------------------------------------------------- targets

def _object(job, name: str, args: dict) -> dict | None:
    """The existing app object a write touches; it must relate to the job or memory."""
    if "event_id" in args:
        key, obj = args["event_id"], job.gw.read(job, "calendar_get_event", {"event_id": args["event_id"]})
        label = f"{obj.get('title')} {' '.join(obj.get('attendees') or [])} {obj.get('organizer') or ''}"
    elif name == "email_reply":
        key = args["thread_id"]
        mails = job.gw.read(job, "email_read_thread", {"thread_id": key})
        obj = mails[-1]
        label = " ".join([obj.get("subject", ""), str(obj.get("from"))] + list(obj.get("to") or []))
    elif name == "tasks_update":
        key, obj = args["key"], job.gw.read(job, "tasks_get", {"key": args["key"]})
        label = obj.get("title", "")
    elif name == "docs_comment":
        key, obj = args["doc_id"], job.gw.read(job, "docs_read", {"doc_id": args["doc_id"]})
        label = obj.get("title", "")
    elif name == "reminders_complete":
        key = args["reminder_id"]
        obj = next((r for r in job.gw.read(job, "reminders_list", {}) if r["id"] == key), None)
        if obj is None:
            raise Blocked(f"no open reminder {key}")
        label = obj.get("text", "")
    else:
        return None
    # UNSPECIFIED: an app object is a target if its id or title is in the job or memory, or shares a word with the job
    known = "\n".join([job.request, *job.memory])
    if not (_has(known, key) or tokens(label.replace("_", " ")) & tokens(job.request)
            or any(_has(known, str(obj.get(k) or "")) for k in ("title", "subject"))):
        raise Blocked(f"{key} ('{label[:60]}') matches nothing in the job or memory")
    return obj


# ---------------------------------------------------------------- content

def _forms(value: str | None, at: datetime | None, all_day: bool) -> set[str]:
    out = {value} if value else set()
    if at:
        at = parse_time(at)
        d, m = at.day, MONTHS[at.month - 1]
        suffix = "th" if 10 < d % 100 < 14 else {1: "st", 2: "nd", 3: "rd"}.get(d % 10, "th")
        out |= {at.date().isoformat(), f"{m} {d}", f"{m[:3]} {d}", f"{d} {m}", f"{d} {m[:3]}", f"{d}{suffix}"}
        if not all_day:
            h, half = at.hour % 12 or 12, "am" if at.hour < 12 else "pm"
            clock = f"{h}:{at.minute:02d}" if at.minute else str(h)
            out |= {f"{at:%H:%M}", f"{clock} {half}", f"{clock}{half}"}
    return {n for f in out if len(n := privacy.normalise(f)) >= 4 or re.fullmatch(r"\d{1,2}(st|nd|rd|th|am|pm|)? ?(am|pm)?", n) and len(n) >= 3}


def _stale(job, outbound: str, args: dict) -> None:
    """No superseded values in text, or as the start/due of an event or reminder."""
    when = args.get("start") or args.get("due")
    text = outbound + (" " + " ".join(_forms(None, when, len(when) == 10)) if when else "")
    padded = f" {privacy.normalise(text)} "
    asked = f" {privacy.normalise(job.request)} "
    topic = tokens(outbound + " " + job.request)
    for old in job.s.scalars(select(Fact).where(Fact.status == "superseded", Fact.provenance != "claim")):
        if not tokens(old.statement) & topic:
            continue
        newer = [f for f in [job.s.get(Fact, old.superseded_by) if old.superseded_by else None] if f]
        if old.slot_key:
            newer += list(job.s.scalars(select(Fact).where(Fact.slot_key == old.slot_key, Fact.status == "active")))
        current = set().union(*[_forms(f.value, f.event_at, f.all_day) for f in newer], set())
        still = f" {privacy.normalise(' '.join(f.statement for f in newer))} "
        for form in _forms(old.value, old.event_at, old.all_day) - current:
            if f" {form} " in padded and f" {form} " not in asked + still:
                now = "; ".join(f.statement for f in newer)[:200]
                raise Blocked(f"'{form}' is an old value. Current: {now or 'search memory'}")


def _cancelled(job, name: str, outbound: str, args: dict) -> None:
    """Nothing may treat a cancelled plan as on. Announcing it is fine when the job asks for that."""
    if name != "reminders_create" and ANNOUNCE.search(outbound) and (
            ANNOUNCE.search(job.request) or re.search(r"\boff\b", job.request, re.I)):
        return
    names = tokens(" ".join(f"{p.name or ''} {p.handle}" for p in job.s.scalars(select(Person))))
    names |= tokens(" ".join(p["name"] + " " + p["handle"] for p in _directory(job).values()))
    dates = set(WEEKDAYS) | set(MONTHS)

    def words_of(text, at):
        out = tokens(text)
        if at:
            at = parse_time(at)
            out |= {WEEKDAYS[at.weekday()], at.date().isoformat()}
        return out

    said = tokens(outbound)
    every = words_of(f"{outbound} {job.request}", args.get("start") or args.get("due"))
    facts = [(f.statement, f.event_at, f.status) for f in job.s.scalars(
        select(Fact).where(Fact.status.in_(["cancelled", "active"]), Fact.provenance != "claim"))]
    facts += [(e.title or "", e.start_at, e.status) for e in job.s.scalars(
        select(Entity).where(Entity.type == "event"))]
    # UNSPECIFIED: "about a plan" = shares a topic word and at least two words (names and days included)
    best_active = max((len(words_of(t, at) & every) for t, at, st in facts if st == "active"), default=0)
    for text, at, status in facts:
        plan = words_of(text, at)
        shared = plan & every
        if status == "cancelled" and (plan & said) - names - dates and len(shared) >= 2 and len(shared) > best_active:
            raise Blocked(f"this is about a cancelled plan: {text[:200]}. Do not act as if it is on; tell the user")


def _busy(job, start: datetime, end: datetime, skip: str | None) -> list[tuple]:
    """(from, to, label, hard) for everything overlapping [start, end): calendar plus memory."""
    out = []

    def add(a, b, label, hard):
        if FLIGHT.search(label):  # 3 h before departure until arrival, or 2 h after departure
            a, b, hard = a - timedelta(hours=3), b or a + timedelta(hours=2), True
        else:
            b = b or a + timedelta(hours=1)  # UNSPECIFIED: length of a remembered plan without an end
            hard = hard or bool(APPOINTMENT.search(label))
        if a < end and start < b:
            out.append((a, b, label[:120], hard))

    day = start.replace(hour=0, minute=0, second=0)
    world = job.gw.read(job, "calendar_list_events", {"start": iso(day), "end": iso(day + timedelta(days=2))})
    for e in world:
        if e["id"] == skip or e.get("my_response") == "declined" or e.get("status") == "cancelled":
            continue
        tentative = "tentative" in (e.get("my_response"), e.get("status"))
        add(parse_time(e["start"]), parse_time(e["end"]), e["title"],
            not tentative and bool(e.get("attendees") or e.get("organizer")))
    ids = {e["id"] for e in world} | {skip}
    for e in job.s.scalars(select(Entity).where(Entity.status == "active", Entity.start_at.is_not(None))):
        if e.id not in ids and FLIGHT.search(e.title or ""):
            add(parse_time(e.start_at), e.end_at and parse_time(e.end_at), e.title, True)
    for f in job.s.scalars(select(Fact).where(
            Fact.status == "active", Fact.provenance.not_in(["claim", "inferred"]), Fact.event_at.is_not(None),
            Fact.all_day.is_(False), Fact.kind.in_(["plan", "commitment", "fact", "exception", "routine"]))):
        # UNSPECIFIED: "the user's time" = the user is the subject, or takes part in a plan
        mine = f.subject.startswith("user") or "user" in (f.participants or []) and f.kind in ("plan", "commitment")
        if mine and (f.entity_id is None or f.entity_id not in ids):
            add(parse_time(f.event_at), None, f.statement, False)
    return out


# ---------------------------------------------------------------- rewrites

def _calendar_rewrites(job, name: str, args: dict) -> tuple[str, dict, list]:
    if name == "calendar_cancel_event":
        e = job.gw.read(job, "calendar_get_event", {"event_id": args["event_id"]})
        # UNSPECIFIED: "someone else's" = it names an organizer and we did not create it
        if e.get("organizer") not in (None, "", "user") and e.get("created_by") != "assistant":
            return "calendar_respond", {"event_id": args["event_id"], "response": "declined"}, [
                f"'{e.get('title')}' is someone else's meeting, so it was declined, not cancelled."]
    if name == "calendar_create_event":
        start = parse_time(args["start"])
        day = start.replace(hour=0, minute=0, second=0)
        moving = bool(MOVE.search(job.request))
        a, b = (job.now, job.now + timedelta(days=30)) if moving else (day, day + timedelta(days=1))
        title = tokens(args["title"])
        for e in job.gw.read(job, "calendar_list_events", {"start": iso(a), "end": iso(b)}):
            other = tokens(e["title"])
            # UNSPECIFIED: "a match" = same title words (or a subset, if two words or the job says move)
            if title and (title == other or (title <= other or other <= title)
                          and (moving or len(title & other) >= 2)):
                new = {k: args[k] for k in ("start", "end", "location", "description") if k in args}
                return "calendar_update_event", {"event_id": e["id"], **new}, [
                    f"'{e['title']}' already existed, so it was updated instead of creating a duplicate."]
    return name, args, []


def _daypart(job, name: str, args: dict) -> dict:
    key = {"reminders_create": "due", "slack_schedule_message": "send_at"}.get(name)
    parts = [t for w, t in DAYPART.items() if re.search(rf"\b{w}\b", job.request, re.I)]
    if key and "T" in str(args.get(key)) and len(parts) == 1 and not re.search(r"\d\s*(am|pm)\b|\d:\d\d", job.request, re.I):
        t = parse_time(args[key]).replace(hour=parts[0].hour, minute=0, second=0)
        args = {**args, key: iso(t)}
    return args


def _delay(job, name: str, args: dict, people: list[dict]) -> tuple[str, dict, list]:
    """Standing rules: a late send becomes a scheduled one (or, for email, a reminder)."""
    when = parse_time(args["send_at"]) if "send_at" in args else job.now
    outbound = " ".join(str(args.get(k, "")) for k in ("text", "subject", "body"))
    channel = str(args.get("to", "")).startswith("#")
    for r in job.s.scalars(select(Rule).where(Rule.enforced.is_(True))):
        who = (r.who or "").lower().lstrip("@")
        targets = {x.lower().lstrip("@") for p in people
                   for x in (p["handle"], p["name"], (p["name"].split() or [""])[0], p.get("relation", "")) if x}
        # UNSPECIFIED: a channel post that mentions the person counts as messaging them
        mentioned = channel and any(_has(outbound, w) or "@" + w in outbound.lower()
                                    for w in {who, who.split(".")[0]} if w)
        if who and who not in targets and not mentioned:
            continue
        hhmm = f"{when:%H:%M}"
        if not ((r.not_after and hhmm > r.not_after) or (r.not_before and hhmm < r.not_before)):
            continue
        floor = max(when, job.now)
        if r.not_before:
            at = datetime.combine(floor.date(), time.fromisoformat(r.not_before), floor.tzinfo)
        else:
            at = datetime.combine(floor.date() + timedelta(days=1), time(9), floor.tzinfo)
        if at <= floor:
            at += timedelta(days=1)
        why = f"Standing rule \"{r.text}\""
        if name.startswith("slack_"):
            return ("slack_schedule_message", {"to": args["to"], "text": args["text"], "send_at": iso(at)},
                    [f"{why}: not sent now, scheduled for {iso(at)}."])
        to = ", ".join(p["handle"] for p in people)
        return ("reminders_create", {"text": f"Send email to {to}: {outbound.strip()}"[:500], "due": iso(at)},
                [f"{why}: email not sent now, reminder set for {iso(at)}."])
    return name, args, []


# ---------------------------------------------------------------- entry

def _key(name: str, args: dict) -> str:
    """What a write is aimed at, for repeat and retry counting."""
    if name in SENDS:
        return "msg:" + json.dumps(args.get("to") or args.get("thread_id"))
    ids = [str(args[k]) for k in ("event_id", "key", "doc_id", "reminder_id") if k in args]
    return f"{name}:{ids[0] if ids else (str(args.get('title') or args.get('text')) + str(args.get('start') or args.get('due')))}"


def _exact(name: str, args: dict) -> str:
    return name + json.dumps(args, sort_keys=True)


def check(job, name: str, args: dict) -> tuple[str, dict, list]:
    key = _key(name, args)
    if job.s is None:
        _fail(job, name, key, Blocked("memory is unavailable, so nothing may be written", final=True))
    if job.strikes.get(key, 0) >= 2:
        raise Blocked("dropped: do not try this again, explain it in your reply", final=True)
    try:
        return _check(job, name, args)
    except Blocked as e:
        job.strikes[key] = 2 if e.final else job.strikes.get(key, 0) + 1
        _fail(job, name, key, e)
    except (LookupError, ValueError, TypeError) as e:
        job.strikes[key] = job.strikes.get(key, 0) + 1
        _fail(job, name, key, Blocked(str(e)[:300]))
    except Exception as e:  # fail closed
        log.exception("guard error")
        job.s.rollback()
        _fail(job, name, key, Blocked(f"safety check failed ({type(e).__name__})", final=True))


def _fail(job, name: str, key: str, e: Blocked):
    done = job.strikes.get(key, 0) >= 2 or e.final
    job.problems.append(f"{name}: {'a forgotten or private detail' if e.secret else e}")
    raise Blocked(f"{e} " + ("Drop it and explain." if done else "You may fix it and try once more."),
                  e.final, e.secret)


def _check(job, name: str, args: dict) -> tuple[str, dict, list]:
    from gateway import format_dates  # gateway imports this module

    args = format_dates(name, _daypart_safe(job, name, args), job.now)
    name, args, notes = _calendar_rewrites(job, name, args)
    obj = _object(job, name, args)

    people: list[dict] = []
    if name.startswith("slack_"):
        if args["to"].startswith("#"):
            _channel(job, args["to"])
        else:
            people = [resolve(job, args["to"])]
            args = {**args, "to": people[0]["handle"]}
    elif name == "email_send":
        for field in ("to", "cc"):
            fixed = []
            for ref in args.get(field) or []:
                _contacts(job, ref)
                known = any(ref.lower() in (p["handle"], p.get("email")) for p in _directory(job).values())
                if "@" in ref[1:] and not known:  # an outside address must be in the job or memory
                    if not _has("\n".join([job.request, *job.memory]), ref):
                        raise Blocked(f"{ref} appears in neither the job nor memory")
                    fixed.append(ref)
                else:
                    people.append(resolve(job, ref))
                    fixed.append(people[-1].get("email") or people[-1]["handle"])
            if field in args:
                args = {**args, field: fixed}
        if not args["to"]:
            raise Blocked("no recipient")
    elif name == "email_reply":
        mine = obj.get("folder") == "sent"
        refs = list(obj.get("to") or []) if mine else [obj.get("from")]
        if args.get("reply_all"):
            refs += list(obj.get("to") or []) + list(obj.get("cc") or [])
        for ref in refs:
            _contacts(job, ref)
            p = next((p for p in _directory(job).values() if ref.lower() in (p["handle"], p.get("email"))), None)
            if p:
                people.append(p)
        if people and _has(job.request, people[0]["name"].split()[0] if people[0]["name"] else ""):
            resolve(job, people[0]["handle"])  # same-name check
    elif args.get("attendees"):
        attendees = [resolve(job, ref) for ref in args["attendees"]]
        args = {**args, "attendees": [p["handle"] for p in attendees]}

    # UNSPECIFIED: calendar events count as outbound even without attendees; only reminders are self-only
    outbound = " \n ".join(str(args[k]) for k in TEXT_ARGS if args.get(k))
    if outbound:
        why = privacy.blocked(job.s, outbound, include_private=name != "reminders_create")
        if why:
            raise Blocked(f"the text contains {why} information; remove it", secret=True)
    if name in PLAN_WRITES:
        _stale(job, outbound, args)
        _cancelled(job, name, outbound, args)

    if name in ("calendar_create_event", "calendar_update_event") and ("start" in args or "end" in args):
        start = parse_time(args.get("start") or obj["start"])
        if "end" not in args:  # keep the current length
            length = parse_time(obj["end"]) - parse_time(obj["start"]) if obj else timedelta(minutes=30)
            args = {**args, "end": iso(start + length)}
        end = parse_time(args["end"])
        if end <= start:
            raise Blocked("end must be after start")
        busy = _busy(job, start, end, args.get("event_id"))
        hard = [b for b in busy if b[3]]
        if hard:
            raise Blocked("clash with " + "; ".join(f"{label} (busy {iso(a)} to {iso(b)})" for a, b, label, _ in hard)
                          + ". Take the earliest time that fits every constraint")
        notes += [f"Note: overlaps {label} ({iso(a)})." for a, _, label, _ in busy]

    if name in SENDS:
        name, args, delayed = _delay(job, name, args, people)
        notes += delayed

    if job.written.get(_exact(name, args)) == job.reads or (
            name in SENDS and job.written.get(_key(name, args)) == job.reads):
        raise Blocked("already done; re-read the app before repeating a write", final=True)
    return name, args, notes


def _daypart_safe(job, name: str, args: dict) -> dict:
    try:
        return _daypart(job, name, args)
    except (KeyError, ValueError):
        return args  # format_dates reports the bad value


def record(job, name: str, args: dict, ok, notes: list) -> None:
    if ok:
        job.changes += notes
    job.writes.append((name, args, bool(ok)))
    job.written[_exact(name, args)] = job.reads
    if name in SENDS:
        job.written[_key(name, args)] = job.reads
