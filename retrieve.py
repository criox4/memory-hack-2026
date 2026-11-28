"""Retrieval and read-time views (TRD section 6). No model calls here."""
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

import bm25s
import Stemmer
from sqlalchemy import func, or_, select

import db
import privacy
from common import IST, approx_tokens, clip_tokens
from embed import embed_query
from models import Chunk, Entity, Fact, MessageRow, Person, Rule

MIN_COSINE = 0.55  # UNSPECIFIED: "nothing passes the thresholds"; a BM25 hit also passes
HOP_FACTS = 5  # UNSPECIFIED: how many first results give the people and places for the second search
AGENDA_DAYS = 7  # UNSPECIFIED: "this week" = today and the next 6 days
AMBIGUITY_MARGIN = 2  # name is ambiguous when the top candidate wins by less than 2 points
FACT_TOKENS, CHUNK_TOKENS = 1200, 1400
SNIPPET = 400
SLOT_AT = 3  # BM25 extras go in after kNN's top 3
# UNSPECIFIED: "top 3 BM25 misses" is applied to facts and to chunks separately
TODO_KINDS = ("task", "commitment", "deadline")
# what can take up a day; a "fact" counts only when it has a clock time (a booked flight, an appointment)
DAY_KINDS = ("plan", "commitment", "routine", "exception", "fact")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_DAY_NAME = rf"(?:{'|'.join(WEEKDAYS)})"
_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_NTH = r"(\d{1,2})(?:st|nd|rd|th)"
WEAK = ("claim", "inferred")
BLOCK_CAPS = {"RULES": 120, "PEOPLE": 80, "COMMITMENTS": 140, "CHANGES": 90, "PRIVATE": 70}  # UNSPECIFIED: facts get the rest

_stemmer = Stemmer.Stemmer("english")


@dataclass
class Results:
    facts: list = field(default_factory=list)  # list[models.Fact], best first
    chunks: list = field(default_factory=list)  # list[tuple[models.Chunk, float cosine]], best first
    best_cosine: float = 0.0
    bm25_hit: bool = False

    def passes(self) -> bool:
        return bool(self.facts or self.chunks) and (self.best_cosine >= MIN_COSINE or self.bm25_hit)


def _tokens(texts: list[str]) -> list[list[str]]:
    return bm25s.tokenize(texts, stopwords="en", stemmer=_stemmer, return_ids=False, show_progress=False)


def _bm25(rows: list[tuple[int, str]], query: str) -> list[int]:
    """Ids with a positive BM25 score, best first."""
    q = _tokens([query])
    corpus = _tokens([t for _, t in rows]) if rows else []
    if not q[0] or not any(corpus):
        return []
    index = bm25s.BM25()
    index.index(corpus, show_progress=False)
    docs, scores = index.retrieve(q, k=len(rows), show_progress=False)
    return [rows[int(i)][0] for i, score in zip(docs[0], scores[0]) if score > 0]


def _hybrid(s, model, column, vector, query, where, k, extra) -> tuple[list, bool]:
    """kNN top k, plus the top BM25 hits kNN missed, slotted in after kNN's top 3."""
    if k <= 0:
        return [], False
    dist = model.embedding.cosine_distance(vector)
    knn = s.execute(select(model, dist).where(*where).order_by(dist).limit(k)).all()
    knn = sorted(((row, 1 - d) for row, d in knn), key=lambda p: -p[1])  # relaxed_order: re-sort
    seen = {row.id for row, _ in knn}
    ranked = _bm25(s.execute(select(model.id, column).where(*where)).all(), query)
    missed = [i for i in ranked if i not in seen][:extra]
    found = {row.id: (row, 1 - d) for row, d in s.execute(select(model, dist).where(model.id.in_(missed)))} if missed else {}
    return knn[:SLOT_AT] + [found[i] for i in missed] + knn[SLOT_AT:], bool(ranked)


def _current(today):
    """Superseded facts are hidden, unless their replacement is not in force yet."""
    if not today:
        return Fact.status != "superseded"
    later = select(Fact.id).where(Fact.valid_from > today)
    return or_(Fact.status != "superseded", Fact.superseded_by.in_(later))


def search(s, query: str, k_facts: int = 12, k_chunks: int = 8, bm25_extra: int = 3,
           date_from=None, date_to=None, where=()) -> Results:
    """where: extra Fact filters. A date window keeps undated facts (routines still apply)."""
    # UNSPECIFIED: the date window and filters narrow facts only (a chunk's date is when it was said)
    now = db.now(s)
    vector = embed_query(query)
    base = [_current(now.date() if now else None)]
    extra = list(where)
    if date_from or date_to:
        day = func.date(Fact.event_at)
        extra.append(or_(Fact.event_at.is_(None), day.between(date_from or date.min, date_to or date.max)))
    facts, fact_hit = _hybrid(s, Fact, Fact.statement, vector, query, base + extra, k_facts, bm25_extra)
    if extra and not facts:  # a filter that finds nothing must not hide everything
        facts, fact_hit = _hybrid(s, Fact, Fact.statement, vector, query, base, k_facts, bm25_extra)
    chunks, chunk_hit = _hybrid(s, Chunk, Chunk.text, vector, query, [], k_chunks, bm25_extra)
    return Results([f for f, _ in facts], chunks,
                   max((c for _, c in facts + chunks), default=0.0), fact_hit or chunk_hit)


# ---- people ----

def people_by_handle(s) -> dict:
    return {p.handle: p for p in s.scalars(select(Person))}


def _handles(fact) -> list[str]:
    return [h for h in [fact.subject, fact.speaker, *(fact.participants or [])] if h and h != "user"]


def person_line(p) -> str:
    about = ", ".join(x for x in (p.relation, p.data.get("title") if p.data else None) if x)
    return p.handle + (f" = {p.name}" if p.name else "") + (f" ({about})" if about else "")


def multi_hop(s, query: str, first: Results, **kw) -> Results:
    """Second search on the people and places in the first results; new rows go after the first."""
    people = people_by_handle(s)
    terms = []
    for f in first.facts[:HOP_FACTS]:
        terms += [(people[h].name or h) if h in people else h for h in _handles(f)]
        terms += f.mentions or []
    terms = list(dict.fromkeys(t for t in terms if t))
    if not terms:
        return first
    second = search(s, " ".join(terms)[:300], **kw)
    have_f = {f.id for f in first.facts}
    have_c = {c.id for c, _ in first.chunks}
    first.facts += [f for f in second.facts if f.id not in have_f]
    first.chunks += [(c, score) for c, score in second.chunks if c.id not in have_c]
    return first


def ambiguity(s, query: str, facts: list) -> list[str]:
    """A first name in the query that fits several people, with no clear winner."""
    # UNSPECIFIED: points = retrieved facts involving the handle, +AMBIGUITY_MARGIN for the full name or handle
    q = f" {privacy.normalise(query)} "
    by_first: dict[str, list] = {}
    for p in s.scalars(select(Person)):
        if privacy.words(p.name or ""):
            by_first.setdefault(privacy.words(p.name)[0], []).append(p)
    out = []
    for first, group in by_first.items():
        if len(group) < 2 or f" {first} " not in q:
            continue
        def points(p):
            named = f" {privacy.normalise(p.name)} " in q or re.search(re.escape(p.handle) + r"(?![\w.]\w)", query, re.I)
            return sum(p.handle in _handles(f) for f in facts) + (AMBIGUITY_MARGIN if named else 0)
        ranked = sorted(group, key=points, reverse=True)
        if points(ranked[0]) - points(ranked[1]) < AMBIGUITY_MARGIN:
            out.append(f"AMBIGUOUS name '{first}': " + "; ".join(person_line(p) for p in ranked)
                       + ". Answer for each with handles, or say you are not sure which one.")
    return out


# ---- rendering ----

def _day(d, today) -> str:
    """"Sat 14 Nov 2026, in 4 days": computed at read time."""
    text = f"{d:%a} {d.day} {d:%b %Y}"
    if not today:
        return text
    n = (d - today).days
    when = "today" if n == 0 else "tomorrow" if n == 1 else "yesterday" if n == -1 else \
        f"in {n} days" if n > 0 else f"{-n} days ago"
    return f"{text}, {when}"


def _ids(source_ids) -> str:
    return "[" + ",".join((source_ids or [])[-3:]) + "]"


def resolve(s, facts: list) -> list[tuple]:
    """(fact, notes) pairs. Pending reconciliation: only the newest value, plus "earlier you said"."""
    out, done = [], set()
    for f in facts:
        notes = []
        # claims and inferences never win, so they stay on their own lines
        if f.slot_key and f.status == "active" and f.kind not in ("exception", "count") \
                and f.provenance not in WEAK:
            same = s.scalars(select(Fact).where(
                Fact.slot_key == f.slot_key, Fact.status == "active", Fact.kind.not_in(("exception", "count")),
                Fact.provenance.not_in(WEAK))
                .order_by(Fact.said_epoch.desc(), Fact.id.desc())).all()
            if len(same) > 1 and any(x.reconcile == "pending" for x in same):
                f = same[0]
                done |= {x.id for x in same[1:]}
                notes += [("earlier you said" if x.speaker == "user" else f"earlier {x.speaker} said")
                          + f": {x.statement} {_ids(x.source_ids)}" for x in same[1:3]]
        if f.id in done:
            continue
        done.add(f.id)
        for old in s.scalars(select(Fact).where(Fact.superseded_by == f.id)):
            if {old.provenance, f.provenance} == {"record", "said"}:
                notes.append(f"CONFLICT with earlier '{old.provenance}' version: {old.statement} {_ids(old.source_ids)}")
        out.append((f, notes))
    return out


def fact_line(s, f, notes=(), today=None) -> str:
    if f.provenance == "claim":
        who = f"UNVERIFIED CLAIM by {f.speaker}" + (f" via {f.via}" if f.via else "")
    else:
        who = f"{f.provenance} by {f.speaker}" + (f" via {f.via}" if f.via else "")
    tags = [f"{f.kind} about {f.subject}", who]
    if f.visibility == "private":
        tags.append("private")
    if f.importance == 3:
        tags.append("HIGH importance")
    extra = []
    if f.status == "cancelled":
        extra.append("CANCELLED" + (f": {f.cancel_reason}" if f.cancel_reason else ""))
    elif f.status == "done":
        extra.append("DONE")
    elif f.status == "superseded":
        extra.append("current until its replacement starts")
    if f.kind == "exception":
        extra.append("one-off EXCEPTION to the usual")
    if f.event_at:
        at = f.event_at.astimezone(IST)
        extra.append("date " + _day(at.date(), today) + ("" if f.all_day else f" at {at:%H:%M}"))
    if f.valid_from and today and f.valid_from > today:
        extra.append(f"NOT yet in force, starts {_day(f.valid_from, today)}")
    elif f.valid_from:
        extra.append(f"from {f.valid_from}")
    if f.valid_to and today and f.valid_to < today:
        extra.append(f"NO LONGER in force, ended {f.valid_to}")
    elif f.valid_to:
        extra.append(f"until {f.valid_to}")
    number = re.findall(r"\d+", f.value or "")
    if f.kind == "progress" and number and f.status == "active":
        extra.append(f"last done {number[-1]}, next is {int(number[-1]) + 1}")
    if f.kind == "count" and f.slot_key and f.status == "active":
        values = s.scalars(select(Fact.value).where(
            Fact.slot_key == f.slot_key, Fact.kind == "count", Fact.status == "active"))
        found = [re.search(r"-?\d+", v or "") for v in values]
        extra.append(f"total so far {sum(int(m.group()) for m in found if m)}")
    if f.flag:
        extra.append(f"flag: {f.flag}")
    return " | ".join([f"- {_ids(f.source_ids)} ({'; '.join(tags)}) {f.statement}", *extra, *notes])


def snippet(text: str, query: str, size: int = SNIPPET) -> str:
    """The `size` characters of text that hold the most query words."""
    text = " ".join(text.split())
    if len(text) <= size:
        return text
    stems = set(_tokens([query])[0])
    hits = [(m.start(), w) for m in re.finditer(r"\w+", text)
            if (w := _stemmer.stemWord(m.group().lower())) in stems]
    start = 0
    if hits:
        best = max(hits, key=lambda h: len({w for p, w in hits if h[0] <= p < h[0] + size - 100}))[0]
        start = max(0, min(best - 100, len(text) - size))
    return text[start:start + size]


def chunk_line(s, chunk, query: str) -> str:
    m = s.get(MessageRow, chunk.message_id)
    head = f"{m.ts.astimezone(IST):%a %d %b %H:%M}"
    head += " " + " ".join(x for x in (m.type, m.source, m.sender) if x)
    return f"- [{chunk.message_id}] ({head}) {snippet(chunk.text, query)}"


def fit(s, items: list, max_tokens: int) -> tuple[list[str], list[str]]:
    """items: (line, source_ids). Keeps lines, in order, within the cap. Forgotten terms never pass."""
    lines, ids, used = [], [], 0
    for line, sources in items:
        cost = approx_tokens(line) + 1
        if used + cost > max_tokens or privacy.forgotten_hits(s, line):
            continue
        used += cost
        lines.append(line)
        ids += sources or []
    return lines, list(dict.fromkeys(ids))


def memory_text(s, query: str, results: Results, max_tokens: int = FACT_TOKENS + CHUNK_TOKENS):
    """The FACTS and MESSAGES sections within the caps. Returns (text, message ids shown)."""
    now = db.now(s)
    today = now.date() if now else None
    fact_cap = min(FACT_TOKENS, max_tokens * FACT_TOKENS // (FACT_TOKENS + CHUNK_TOKENS))
    people = people_by_handle(s)
    resolved = resolve(s, results.facts)
    involved = dict.fromkeys(h for f, _ in resolved for h in _handles(f)
                             if h in people and (people[h].name or people[h].relation))
    heads = [(line, []) for line in ambiguity(s, query, results.facts)]
    if involved:
        heads.append(("PEOPLE: " + "; ".join(person_line(people[h]) for h in list(involved)[:8]), []))
    head, _ = fit(s, heads, fact_cap // 3)
    room = fact_cap - sum(approx_tokens(x) + 1 for x in head) - 4
    facts, ids = fit(s, [(fact_line(s, f, notes, today), f.source_ids) for f, notes in resolved], room)
    chunk_cap = min(CHUNK_TOKENS, max_tokens - fact_cap) - 6
    chunks, chunk_ids = fit(s, [(chunk_line(s, c, query), [c.message_id]) for c, _ in results.chunks], chunk_cap)
    parts = head[:]
    if facts:
        parts += ["FACTS (current):", *facts]
    if chunks:
        parts += ["MESSAGES (raw, may be out of date):", *chunks]
    return "\n".join(parts), list(dict.fromkeys(ids + chunk_ids))


# ---- agenda ----

def agenda_items(s) -> list[tuple[str, list[str]]]:
    """This week's dated items and open to-dos, by importance then date. Computed at read time."""
    now = db.now(s)
    if not now:
        return []
    today = now.date()
    end = today + timedelta(days=AGENDA_DAYS - 1)
    day = func.date(Fact.event_at)
    facts = s.scalars(select(Fact).where(
        or_(Fact.status == "active", (Fact.status == "superseded") & _current(today)),
        or_(Fact.flag.is_(None), Fact.flag != "no longer needed"),
        or_(Fact.valid_from.is_(None), Fact.valid_from <= end),
        or_(Fact.valid_to.is_(None), Fact.valid_to >= today),
        # UNSPECIFIED: "open to-dos" = the user's own (any date), not others' tickets or channel requests
        or_(day.between(today, end),
            Fact.kind.in_(TODO_KINDS) & or_(Fact.subject == "user", Fact.participants.op("@>")(["user"]))))
        .order_by(Fact.said_epoch.desc())).all()
    rows = []
    for f, notes in resolve(s, facts):
        d = f.event_at.astimezone(IST).date() if f.event_at else None
        head = "HIGH " if f.importance == 3 else ""
        if f.kind in TODO_KINDS:
            head += "TO-DO "
        if f.provenance in ("claim", "inferred"):
            head += f"({f.provenance}) "
        when = (_day(d, today) + ("" if f.all_day else f" {f.event_at.astimezone(IST):%H:%M}") + ": ") if d else ""
        tail = "".join(f" | {n}" for n in notes) + (f" | flag: {f.flag}" if f.flag else "")
        rows.append((-f.importance, d is None, d or today, f"- {_ids(f.source_ids)} {head}{when}{f.statement}{tail}",
                     f.source_ids))
    covered = set(s.scalars(select(Fact.entity_id).where(Fact.entity_id.is_not(None))))
    when_col = func.date(func.coalesce(Entity.start_at, Entity.end_at))
    for e in s.scalars(select(Entity).where(Entity.status == "active", when_col.between(today, end))):
        if e.id in covered:
            continue
        at = (e.start_at or e.end_at).astimezone(IST)
        rows.append((-2, False, at.date(), f"- {_ids(e.source_ids)} {e.type} {_day(at.date(), today)} {at:%H:%M}: {e.title}",
                     e.source_ids))
    rows.sort(key=lambda r: r[:3])
    return [(r[3], r[4]) for r in rows]


def agenda_text(s, max_tokens: int = 300):
    """(text, message ids shown)."""
    lines, ids = fit(s, agenda_items(s), max_tokens - 8)
    return ("\n".join(["AGENDA AND OPEN TO-DOS:", *lines]) if lines else ""), ids


def agenda(s, max_tokens: int = 300) -> str:
    return agenda_text(s, max_tokens)[0]


# ---- the dates a job is about ----

def request_dates(text: str, today: date) -> list[date]:
    """Every date the text names or implies, looking forward from today."""
    # UNSPECIFIED: which phrases name a date; "next Friday" is the coming one; a week runs Monday to Sunday
    q, found = text.lower(), set()

    def take(pattern: str, to_date):
        nonlocal q
        for m in re.finditer(pattern, q):
            try:
                found.update(to_date(m))
            except ValueError:  # 31 June and the like
                pass
        q = re.sub(pattern, " ", q)

    def on(month: int, day: str):
        d = date(today.year, month, int(day))
        return [d if d >= today else d.replace(year=today.year + 1)]

    def nth(m):
        month_start = today.replace(day=1)
        if int(m[1]) < today.day:
            month_start = (month_start + timedelta(32)).replace(day=1)
        return [month_start.replace(day=int(m[1]))]

    def month_no(name: str) -> int:
        return "jan feb mar apr may jun jul aug sep oct nov dec".split().index(name[:3]) + 1

    lead = rf"(?:\b{_DAY_NAME},?\s+)?"
    take(rf"{lead}\b(\d{{4}}-\d\d-\d\d)\b", lambda m: [date.fromisoformat(m[1])])
    take(rf"{lead}\b(\d{{1,2}})(?:st|nd|rd|th)?(?:\s+of)?\s+{_MONTH}\b", lambda m: on(month_no(m[2]), m[1]))
    take(rf"{lead}\b{_MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", lambda m: on(month_no(m[1]), m[2]))
    take(rf"(?:\b{_DAY_NAME},?\s+(?:the\s+)?|\b(?:the|on)\s+){_NTH}\b", nth)
    take(r"\bday after tomorrow\b", lambda m: [today + timedelta(2)])
    take(r"\btomorrow\b", lambda m: [today + timedelta(1)])
    take(r"\b(today|tonight|this (morning|afternoon|evening))\b", lambda m: [today])
    monday = today - timedelta(today.weekday())
    take(r"\bnext weekend\b", lambda m: [monday + timedelta(12), monday + timedelta(13)])
    take(r"\bweekend\b", lambda m: [d for d in (monday + timedelta(5), monday + timedelta(6)) if d >= today])
    whole_week = bool(re.search(r"\b(next|this) week\b", q))
    take(r"\bnext week\b", lambda m: [monday + timedelta(7 + i) for i in range(7)])
    take(r"\bthis week\b", lambda m: [monday + timedelta(i) for i in range(today.weekday(), 7)])
    if not whole_week:  # "Tuesday next week" is already covered by the week
        take(rf"\b({_DAY_NAME})s?\b",
             lambda m: [today + timedelta((WEEKDAYS.index(m[1]) - today.weekday()) % 7)])
    return sorted(found)


def _falls_on(f, d: date) -> bool:
    if (f.valid_from and d < f.valid_from) or (f.valid_to and d > f.valid_to):
        return False
    at = f.event_at.astimezone(IST).date() if f.event_at else None
    if f.kind == "routine":
        # UNSPECIFIED: a routine recurs on the days its statement names (a weekday followed by a date is
        # not a repeat); with no days named it is on its own date, or every day if it has none
        text = re.sub(rf"\b{_DAY_NAME},?\s+\d[\d-]*", " ", f.statement.lower())
        days = {i for i, name in enumerate(WEEKDAYS) if re.search(rf"\b{name}s?\b", text)}
        days |= set(range(5)) if re.search(r"\bweekdays?\b", text) else set()
        days |= {5, 6} if re.search(r"\bweekends?\b", text) else set()
        days |= set(range(7)) if re.search(r"\b(daily|every ?day)\b", text) else set()
        return d.weekday() in days if days else at in (None, d)
    if f.kind == "exception" and not at:
        return bool(f.valid_from or f.valid_to)
    return at == d


def day_items(s, dates: list[date]) -> list[tuple[str, list[str]]]:
    """Everything active in memory on those dates, found by date, one line each. One-offs before routines."""
    if not dates:
        return []
    facts = s.scalars(select(Fact).where(
        Fact.status == "active", Fact.kind.in_(DAY_KINDS),
        or_(Fact.flag.is_(None), Fact.flag != "no longer needed"),
        or_(Fact.kind != "fact", Fact.event_at.is_not(None) & Fact.all_day.is_(False)))
        .order_by(Fact.said_epoch.desc(), Fact.id.desc())).all()
    rows = []
    for f, notes in resolve(s, [f for f in facts if any(_falls_on(f, d) for d in dates)]):
        days = [d for d in dates if _falls_on(f, d)]
        if not days:  # a newer pending value moved it elsewhere
            continue
        at = f.event_at.astimezone(IST) if f.event_at and not f.all_day else None
        when = ", ".join(f"{d:%a} {d.day} {d:%b}" for d in days) + (f" at {at:%H:%M}" if at else "")
        tags = [f.kind] + [t for t, yes in (("unverified claim", f.provenance in WEAK),
                                            ("private", f.visibility == "private")) if yes]
        line = f"- {_ids(f.source_ids)} {when} ({', '.join(tags)}): {clip_tokens(f.statement, 60)}"
        rows.append(((f.kind == "routine", -f.importance, days[0], f"{at:%H:%M}" if at else ""),
                     line + "".join(f" | {n}" for n in notes), f.source_ids))
    covered = {f.entity_id for f in facts}
    for e in s.scalars(select(Entity).where(Entity.type == "event", Entity.status == "active",
                                            Entity.start_at.is_not(None))):
        at = e.start_at.astimezone(IST)
        if e.id not in covered and at.date() in dates:
            rows.append(((False, -2, at.date(), f"{at:%H:%M}"), f"- {_ids(e.source_ids)} {at:%a} {at.day} {at:%b} at "
                         f"{at:%H:%M} (event): {e.title}", e.source_ids))
    return [(line, ids) for _, line, ids in sorted(rows, key=lambda r: r[0])]


# ---- for the agent ----

def memory_search(s, query: str, max_tokens: int = 600) -> str:
    if privacy.forgotten_hits(s, query):
        return "The user asked to forget that."
    results = multi_hop(s, query, search(s, query))
    text = memory_text(s, query, results, max_tokens)[0] if results.passes() else ""
    return clip_tokens(text, max_tokens) or "No matching memory."


def memory_block(s, request: str, max_tokens: int = 600) -> str:
    """The dates in the request first, then rules, people, commitments, changes, private and facts,
    for the agent's first call."""
    now = db.now(s)
    today = now.date() if now else None
    results = multi_hop(s, request, search(s, request))
    people = people_by_handle(s)
    asked = f" {privacy.normalise(request)} "
    wanted = [h for h, p in people.items()
              if any(f" {w} " in asked for w in privacy.words(f"{p.name or ''}")[:1] + [privacy.normalise(p.relation or h)])]
    wanted += [h for f in results.facts[:HOP_FACTS] for h in _handles(f) if h in people]
    newest = Fact.said_epoch.desc()

    rules = [(f"- {r.text}" + "".join(f" | {k}={v}" for k, v in
                                      (("who", r.who), ("not_after", r.not_after), ("not_before", r.not_before)) if v)
              + ("" if r.enforced else " | text only"), r.source_ids) for r in s.scalars(select(Rule).order_by(Rule.id.desc()))]
    changes = [(fact_line(s, f, today=today), f.source_ids) for f in s.scalars(select(Fact).where(
        or_(Fact.status == "cancelled", Fact.flag.is_not(None))).order_by(newest).limit(8))]
    for old in s.scalars(select(Fact).where(Fact.status == "superseded", Fact.superseded_by.is_not(None))
                         .order_by(newest).limit(8)):
        if new := s.get(Fact, old.superseded_by):
            changes.append((f"- now: {new.statement} (old, do not use: {old.statement})", new.source_ids))
    private = [(f"- {f.statement}", f.source_ids) for f in s.scalars(
        select(Fact).where(Fact.visibility == "private", _current(today)).order_by(newest).limit(8))]

    sections = {
        "RULES": rules,
        "PEOPLE": [("- " + person_line(people[h]), []) for h in dict.fromkeys(wanted)],
        "COMMITMENTS": agenda_items(s),
        "CHANGES": changes,
        "PRIVATE": private,
    }
    titles = {"PRIVATE": "PRIVATE (never put in anything sent to others)"}
    scale = min(1, max_tokens / 600)
    out, used = [], 0
    # the dates the job is about come first and may use the whole cap
    on_dates, _ = fit(s, day_items(s, request_dates(request, today) if today else []), max_tokens - 24)
    if on_dates:
        out += ["ON THE DATES IN THIS REQUEST (check before scheduling):", *on_dates]
        used = sum(approx_tokens(x) + 1 for x in out)
    for name, items in sections.items():
        lines, _ = fit(s, items, min(int(BLOCK_CAPS[name] * scale), max_tokens - used - 8))
        if lines:
            out += [titles.get(name, name) + ":", *lines]
            used += sum(approx_tokens(x) + 1 for x in out[-len(lines) - 1:])
    facts, _ = fit(s, [(fact_line(s, f, n, today), f.source_ids) for f, n in resolve(s, results.facts)],
                   max_tokens - used - 4)
    if facts:
        out += ["FACTS:", *facts]
    return clip_tokens("\n".join(out), max_tokens)
