"""The service's four operations. Logic lives in ingest.py, answer.py and agent.py."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from sqlalchemy.exc import OperationalError

import agent
import answer as answering
import db
import ingest
from llm import Budget
from schemas import Message

log = logging.getLogger("memory")
FALLBACK = Path(os.environ.get("FALLBACK_FILE", "/tmp/memory_pending.jsonl"))  # used while the database is down
IDK = {"answer": "I don't know.", "evidence": [], "trace": []}


class MemorySystem:
    def __init__(self) -> None:
        self.ready = False
        self._ensure()

    def _ensure(self) -> None:
        if not self.ready:
            try:
                db.init()
                self.ready = True
            except Exception as e:  # the server must still start and answer /health
                log.error("database not ready: %s", type(e).__name__)

    def reset(self) -> None:
        FALLBACK.unlink(missing_ok=True)
        self._ensure()
        db.reset()

    def add_message(self, message: dict) -> None:
        """Always succeeds: a failed message is never sent again."""
        budget = Budget(calls=2, tokens=10_000, seconds=27)
        try:
            self._ensure()
            self._drain()
            with db.Session() as s:
                ingest.process(s, Message.model_validate(message), budget)
        except OperationalError:
            with FALLBACK.open("a", encoding="utf-8") as f:
                f.write(json.dumps(message, ensure_ascii=False) + "\n")
        except Exception:
            log.exception("ingest failed for %s", message.get("id"))

    def _drain(self) -> None:
        """Store messages that arrived while the database was down (raw only, extraction later)."""
        if not FALLBACK.exists():
            return
        with db.Session() as s:
            for line in FALLBACK.read_text(encoding="utf-8").splitlines():
                ingest.save_raw(s, Message.model_validate(json.loads(line)))
        FALLBACK.unlink()

    def answer(self, question: str) -> dict:
        try:
            self._ensure()
            with db.Session() as s:
                return answering.answer(s, question, Budget(calls=1, tokens=4_000, seconds=27))
        except Exception:
            log.exception("answer failed")
            return dict(IDK)

    def act(self, request: str, world: dict) -> dict:
        try:
            self._ensure()
            return agent.act(db.Session, request, world, Budget(calls=12, tokens=60_000, seconds=80))
        except Exception:
            log.exception("act failed")
            return {"reply": "I couldn't complete that safely, so I changed nothing further.", "trace": []}
