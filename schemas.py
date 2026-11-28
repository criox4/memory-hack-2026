"""Pydantic types shared across modules."""
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel
from datetime import datetime

from common import parse_time

IstTime = Annotated[datetime, AfterValidator(parse_time)]

Provenance = Literal["said", "record", "relayed", "claim", "inferred"]
Kind = Literal["fact", "pref", "plan", "commitment", "task", "deadline", "routine", "exception", "progress", "count"]
Status = Literal["active", "superseded", "cancelled", "done"]
Visibility = Literal["normal", "private"]
Importance = Literal[1, 2, 3]  # low, normal, high


class Turn(BaseModel):
    role: str
    content: str


class Message(BaseModel):
    id: str
    ts: IstTime
    type: Literal["chat", "event"]
    turns: list[Turn] = []
    source: str | None = None  # inbound | user | assistant
    op: str | None = None
    data: dict[str, Any] = {}
