"""Time and token helpers shared by every module."""
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))  # one offset for everything (TRD D21)


def parse_time(value) -> datetime:
    """Any ISO 8601 string or datetime -> aware IST. A time without an offset is read as IST."""
    t = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    return t.astimezone(IST) if t.tzinfo else t.replace(tzinfo=IST)


def iso(value) -> str:
    """The one format sent to tools: 2026-11-09T19:00:00+05:30."""
    return parse_time(value).isoformat(timespec="seconds")


def epoch(value) -> int:
    return int(parse_time(value).timestamp())


def approx_tokens(text: str) -> int:
    """Same estimate the gateway enforces: ~4 ASCII chars per token, 1 per non-ASCII char."""
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    return max(1, ascii_n // 4 + (len(text) - ascii_n))


def clip_tokens(text: str, max_tokens: int) -> str:
    while text and approx_tokens(text) > max_tokens:
        text = text[: int(len(text) * min(0.95, max_tokens / approx_tokens(text)))]
    return text
