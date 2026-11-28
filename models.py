"""Database schema. All timestamps are timestamptz; *_epoch columns are for sorting and comparing."""
from datetime import date, datetime

from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import ARRAY, BigInteger, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

DIM = 768


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), str: Text, list[str]: ARRAY(String), dict: JSONB}


def _hnsw(name: str, column: str = "embedding") -> Index:
    return Index(name, column, postgresql_using="hnsw", postgresql_with={"m": 16, "ef_construction": 64},
                 postgresql_ops={column: "halfvec_cosine_ops"})


class MessageRow(Base):
    """Every message, raw, as received. raw/text are cut or nulled by forget."""
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(primary_key=True)
    ts: Mapped[datetime]
    epoch: Mapped[int] = mapped_column(BigInteger, index=True)
    type: Mapped[str]
    source: Mapped[str | None]
    op: Mapped[str | None]
    sender: Mapped[str | None]
    raw: Mapped[dict | None]
    text: Mapped[str | None]
    text_hash: Mapped[str | None] = mapped_column(index=True)
    dup_of: Mapped[str | None]
    noise: Mapped[bool] = mapped_column(default=False)
    status: Mapped[str] = mapped_column(default="done")  # done | pending (extraction still owed)


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (_hnsw("ix_chunks_hnsw"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), index=True)
    idx: Mapped[int]
    text: Mapped[str]
    embedding: Mapped[list] = mapped_column(HALFVEC(DIM))


class Fact(Base):
    __tablename__ = "facts"
    __table_args__ = (_hnsw("ix_facts_hnsw"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    subject: Mapped[str]  # "user", a handle, or a thing
    speaker: Mapped[str]
    provenance: Mapped[str]  # said | record | relayed | claim | inferred
    via: Mapped[str | None]  # original source
    kind: Mapped[str] = mapped_column(index=True)
    statement: Mapped[str]  # a full sentence with absolute dates
    value: Mapped[str | None]
    event_at: Mapped[datetime | None]
    event_epoch: Mapped[int | None] = mapped_column(BigInteger, index=True)
    all_day: Mapped[bool] = mapped_column(default=False)  # event_at is date-only
    valid_from: Mapped[date | None]
    valid_to: Mapped[date | None]
    status: Mapped[str] = mapped_column(default="active", index=True)
    importance: Mapped[int] = mapped_column(default=2)
    visibility: Mapped[str] = mapped_column(default="normal")
    slot_key: Mapped[str | None] = mapped_column(index=True)  # "subject|attribute"
    source_ids: Mapped[list[str]] = mapped_column(default=list)
    mentions: Mapped[list[str]] = mapped_column(default=list)  # places and other named things
    participants: Mapped[list[str]] = mapped_column(default=list)  # handles with a stake
    derived_from: Mapped[int | None] = mapped_column(ForeignKey("facts.id", ondelete="SET NULL"))
    entity_id: Mapped[str | None] = mapped_column(index=True)  # app object, if any
    superseded_by: Mapped[int | None]
    flag: Mapped[str | None]  # "check timing" | "no longer needed"
    reconcile: Mapped[str | None]  # "pending"
    cancel_reason: Mapped[str | None]
    cancelled_at: Mapped[datetime | None]
    said_epoch: Mapped[int] = mapped_column(BigInteger)
    embedding: Mapped[list] = mapped_column(HALFVEC(DIM))


class Entity(Base):
    """Latest state of an app object: calendar event, ticket, email, doc, reminder."""
    __tablename__ = "entities"
    id: Mapped[str] = mapped_column(primary_key=True)  # app id or ticket key
    type: Mapped[str] = mapped_column(index=True)  # event | task | email | doc | reminder
    title: Mapped[str | None]
    start_at: Mapped[datetime | None]
    end_at: Mapped[datetime | None]
    status: Mapped[str] = mapped_column(default="active")
    participants: Mapped[list[str]] = mapped_column(default=list)
    data: Mapped[dict] = mapped_column(default=dict)
    source_ids: Mapped[list[str]] = mapped_column(default=list)
    cancel_reason: Mapped[str | None]
    cancelled_at: Mapped[datetime | None]


class Person(Base):
    __tablename__ = "people"
    handle: Mapped[str] = mapped_column(primary_key=True)  # "@kavya"
    name: Mapped[str | None]
    email: Mapped[str | None]
    person_id: Mapped[str | None]
    relation: Mapped[str | None]
    data: Mapped[dict] = mapped_column(default=dict)
    source_ids: Mapped[list[str]] = mapped_column(default=list)


class Rule(Base):
    """A standing instruction from the user, e.g. never message @nikhil after 21:00."""
    __tablename__ = "rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    text: Mapped[str]
    who: Mapped[str | None]
    not_after: Mapped[str | None]  # HH:MM
    not_before: Mapped[str | None]  # HH:MM
    enforced: Mapped[bool] = mapped_column(default=False)  # False: kept as text only
    source_ids: Mapped[list[str]] = mapped_column(default=list)


class Tombstone(Base):
    """What was forgotten, as keyed hashes only. No plain text."""
    __tablename__ = "tombstones"
    id: Mapped[int] = mapped_column(primary_key=True)
    hashes: Mapped[list[str]]
    message_id: Mapped[str]
    epoch: Mapped[int] = mapped_column(BigInteger)


class Meta(Base):
    __tablename__ = "meta"
    key: Mapped[str] = mapped_column(primary_key=True)  # now | hmac_key
    value: Mapped[str]
