"""Forget: delete matching facts (and what derives from them), cut the matching sentences everywhere else,
write the keyed-hash tombstone. No commit here: the caller owns the one transaction."""
import hashlib
import re

import Stemmer
from sqlalchemy import delete, select

from embed import chunks, embed_doc
from models import Chunk, Entity, Fact, MessageRow, Person, Rule
from privacy import STOP, add_tombstone, forgotten_hits, words

_stem = Stemmer.Stemmer("english")
SENTENCE = re.compile(r"(?<=[.!?])[ \t]+|\n+")
DATE_WORDS = set("monday tuesday wednesday thursday friday saturday sunday january february march april may june "
                 "july august september october november december today tomorrow user ist".split())


def text_hash(text: str) -> str | None:
    norm = " ".join((text or "").lower().split())
    return hashlib.sha256(norm.encode()).hexdigest() if norm else None


def cut(value, drop):
    """value (str, list or dict) without the sentences for which drop(sentence) is true."""
    if isinstance(value, dict):
        return {k: cut(v, drop) for k, v in value.items()}
    if isinstance(value, list):
        return [cut(v, drop) for v in value]
    if not isinstance(value, str) or not value:
        return value
    parts = SENTENCE.split(value)
    kept = [p for p in parts if not drop(p)]
    return value if len(kept) == len(parts) else " ".join(kept)


KEEP_KEYS = ("id", "ts", "type", "source", "op")


def cut_raw(raw: dict, drop) -> dict:
    return {k: v if k in KEEP_KEYS else cut(v, drop) for k, v in raw.items()}


def filter_forgotten(s, value):
    """Others' mentions of a forgotten topic are not stored."""
    return cut(value, lambda sentence: bool(forgotten_hits(s, sentence)))


def rechunk(s, row: MessageRow) -> None:
    s.execute(delete(Chunk).where(Chunk.message_id == row.id))
    for i, piece in enumerate(chunks(row.text or "")):
        s.add(Chunk(message_id=row.id, idx=i, text=piece, embedding=embed_doc(piece)))


def _stems(text: str) -> set[str]:
    return set(_stem.stemWords(words(text)))


def _fact_text(f: Fact) -> str:
    return " ".join(filter(None, [f.statement, f.value, (f.slot_key or "").replace("_", " "), f.via,
                                  f.cancel_reason, *(f.mentions or [])]))


def forget(s, topics: list[str], message_id: str, epoch: int) -> None:
    phrases = [[w for w in words(t) if w not in STOP][:3] for t in topics if isinstance(t, str)]
    phrases = [p for p in phrases if p]
    if not phrases:
        return
    s.flush()

    def matches(text: str, wanted: list) -> bool:
        have = _stems(text)
        return any(set(_stem.stemWords(p)) <= have for p in wanted)

    facts = list(s.scalars(select(Fact)))
    seeds = [_fact_text(f) for f in facts if matches(_fact_text(f), phrases)]
    if not seeds:  # nothing extracted yet: take the names from the matching sentences
        seeds = [x for row in s.scalars(select(MessageRow)) for x in SENTENCE.split(row.text or "")
                 if matches(x, phrases)]
    # code-side expansion: names that travel with the topic (not people, not dates)
    people = {w for p in s.scalars(select(Person)) for w in words(f"{p.name or ''} {p.handle}")}
    people |= {w for f in facts for h in [f.subject, *(f.participants or [])] if h.startswith("@") for w in words(h)}
    # ponytail: capitalised-word heuristic, skips each sentence's first word; a place named with the topic is expanded too
    # UNSPECIFIED: how terms are expanded
    names = {w.lower() for t in seeds for x in SENTENCE.split(t)
             for w in re.findall(r"(?<!^)\b[A-Z][A-Za-z0-9]{2,}", x)} - people - DATE_WORDS - STOP
    wanted = phrases + [[n] for n in sorted(names)]

    gone = {f.id for f in facts if matches(_fact_text(f), wanted)}
    while more := {f.id for f in facts if f.derived_from in gone and f.id not in gone}:
        gone |= more
    for f in facts:
        if f.id in gone:
            s.delete(f)
        elif f.superseded_by in gone:
            f.superseded_by = None

    def drop(sentence: str) -> bool:
        return matches(sentence, wanted)

    for row in s.scalars(select(MessageRow)):
        raw, text = cut_raw(row.raw or {}, drop), cut(row.text, drop)
        if text != row.text or raw != (row.raw or {}):
            row.raw, row.text = raw or None, text or None
            row.text_hash = None  # a plain hash of the old text would let it be guessed
            rechunk(s, row)
    for e in s.scalars(select(Entity)):
        e.title, e.data = cut(e.title, drop), cut(e.data or {}, drop)
        e.cancel_reason = cut(e.cancel_reason, drop)
    for r in s.scalars(select(Rule)):
        if drop(r.text):
            s.delete(r)
    add_tombstone(s, [" ".join(p) for p in phrases] + sorted(names), message_id, epoch)
    s.flush()
