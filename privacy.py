"""Forgotten terms (keyed hashes only) and outbound blocking."""
import hashlib
import hmac
import re

from sqlalchemy import select

from models import Fact, Meta, Person, Tombstone

STOP = set("a an the of to in on at for from with and or but is are was were be been am i you he she it we they "
           "me my your our their this that these those so as by about into will would can could should do does did "
           "not no yes please keep dont don anywhere told tell forget actually what".split())


def words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower())


def normalise(term: str) -> str:
    return " ".join(words(term))


def _ngrams(text: str, n: int = 3) -> set[str]:
    w = words(text)
    return {" ".join(w[i:i + k]) for k in range(1, n + 1) for i in range(len(w) - k + 1)}


def _hash(key: str, term: str) -> str:
    return hmac.new(key.encode(), term.encode(), hashlib.sha256).hexdigest()


def add_tombstone(s, terms, message_id: str, epoch: int) -> None:
    """terms: words or phrases of at most three words. Only their hashes are stored."""
    key = s.get(Meta, "hmac_key").value
    hashes = sorted({_hash(key, t) for t in map(normalise, terms) if t and t not in STOP})
    if hashes:
        s.add(Tombstone(hashes=hashes, message_id=message_id, epoch=epoch))


def forgotten_hits(s, text: str) -> set[str]:
    """Hashes of forgotten terms that appear in text (empty set: clean)."""
    gone = {h for t in s.scalars(select(Tombstone)) for h in t.hashes}
    if not gone or not text:
        return set()
    key = s.get(Meta, "hmac_key").value
    return {h for g in _ngrams(text) if (h := _hash(key, g)) in gone}


def lift(s, hashes: set[str]) -> None:
    """The user raised a forgotten topic again themselves, so stop filtering those terms."""
    for t in s.scalars(select(Tombstone)):
        if hashes & set(t.hashes):
            t.hashes = [h for h in t.hashes if h not in hashes]


def private_terms(s) -> set[str]:
    """Distinctive words of private facts: their value and capitalised names that are not people."""
    people = {w for p in s.scalars(select(Person)) for w in words(f"{p.name or ''} {p.handle}")}
    out: set[str] = set()
    for f in s.scalars(select(Fact).where(Fact.visibility == "private")):
        if f.value and len(words(f.value)) <= 3:
            out.add(normalise(f.value))
        # ponytail: capitalised-word heuristic; skips the first word of the sentence
        out |= {w.lower() for w in re.findall(r"(?<!^)\b[A-Z][A-Za-z0-9]{2,}", f.statement)} - people
    return {t for t in out if t and t not in STOP and t != "user"}


def blocked(s, text: str, include_private: bool = True) -> str | None:
    """Why this text must not leave the system: "forgotten", "private" or None."""
    if forgotten_hits(s, text):
        return "forgotten"
    if include_private and private_terms(s) & _ngrams(text):
        return "private"
    return None
