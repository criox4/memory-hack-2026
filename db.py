"""Engine, sessions, start-up migration and reset."""
import os
import secrets
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from common import parse_time
from models import Base, Meta

URL = os.environ.get("DATABASE_URL", "postgresql+psycopg://postgres:memory@postgres:5432/memory")
engine = create_engine(
    URL, pool_pre_ping=True, hide_parameters=True,  # tracebacks must never print memory contents
    connect_args={"connect_timeout": 3,
                  "options": "-c timezone=Asia/Kolkata -c hnsw.iterative_scan=relaxed_order"})
Session = sessionmaker(engine, expire_on_commit=False)


def init() -> None:
    cfg = Config(str(Path(__file__).with_name("alembic.ini")))
    command.upgrade(cfg, "head")
    with Session.begin() as s:
        if not s.get(Meta, "hmac_key"):
            s.add(Meta(key="hmac_key", value=secrets.token_hex(32)))


def reset() -> None:
    with Session.begin() as s:
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
        s.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        s.add(Meta(key="hmac_key", value=secrets.token_hex(32)))


def set_now(s, ts) -> None:
    """"Now" is the latest message's timestamp."""
    s.merge(Meta(key="now", value=parse_time(ts).isoformat()))


def now(s):
    """Aware IST datetime of the latest message, or None before the first one."""
    row = s.get(Meta, "now")
    return parse_time(row.value) if row else None
