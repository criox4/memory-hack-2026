"""The one path from the agent to the mock world, over MCP Streamable HTTP (TRD D15).

Offered tools only, Pydantic argument checks, per-parameter date formats in IST,
guards before every write, result clipping, trace.
"""
import json
import re
from datetime import date, datetime

import httpx
from pydantic import ConfigDict, create_model

import guards
from common import approx_tokens, clip_tokens, iso, parse_time

APPS = "slack,calendar,email,docs,tasks,reminders,contacts"
WRITES = {
    "slack": ["slack_send_message", "slack_schedule_message"],
    "calendar": ["calendar_create_event", "calendar_update_event", "calendar_cancel_event", "calendar_respond"],
    "email": ["email_send", "email_reply"],
    "docs": ["docs_comment"],
    "tasks": ["tasks_update"],
    "reminders": ["reminders_create", "reminders_complete"],
}
WRITE_NAMES = {n for names in WRITES.values() for n in names}
# UNSPECIFIED: the keyword list per tool group
KEYWORDS = {
    "slack": r"\b(message|msg|tell|send|dm|ping|text|slack|post|reply|respond|ask|update|share|wish|remind|channel)\b|\blet\b.{0,40}\bknow\b|#\w",
    "calendar": r"calendar|schedul|\bmeet|event|appointment|\bblock|\bmove|resched|\bbook|set ?up|1:1|\bsync|cancel|decline|accept|rsvp|invite|session|\bpush|\bshift|postpone",
    "email": r"e-?mail|\bmail|reply|respond|inbox|thread|write to",
    "docs": r"\bdocs?\b|document|comment",
    "tasks": r"ticket|\btasks?\b|\bissue|status|assign|\bdue\b|\bmark\b|\b[a-z]{2,}-\d+\b|jira|comment",
    "reminders": r"remind|follow.?up|forget|nudge",
}
RESULT_TOKENS = 700  # per tool result shown to the model


def offered_writes(request: str) -> set[str]:
    low = request.lower()
    return {n for group, pattern in KEYWORDS.items() if re.search(pattern, low) for n in WRITES[group]}


def _day(v: str) -> str:
    return date.fromisoformat(v).isoformat()


def _clock(v: str) -> str:
    return datetime.strptime(v, "%H:%M").strftime("%H:%M")


def _stamp(v: str) -> str:
    if re.fullmatch(r"\d{4}-\d\d-\d\d", v.strip()):
        raise ValueError(f"'{v}' has no time; send YYYY-MM-DDTHH:MM:SS+05:30")
    return iso(v)


def format_dates(name: str, args: dict, now) -> dict:
    """TRD tool date/time table. Naive times are read as IST and leave with +05:30."""
    out = dict(args)
    if name in ("calendar_create_event", "calendar_update_event"):
        for k in ("start", "end"):
            if k in out:
                out[k] = _stamp(out[k])
    elif name == "calendar_list_events":
        for k, t in (("start", "00:00:00"), ("end", "23:59:59")):
            v = out[k].strip()
            out[k] = iso(f"{v}T{t}" if len(v) == 10 else v)
    elif name == "calendar_find_free_slots":
        out["date"] = _day(out["date"])
        for k in ("day_start", "day_end"):
            if k in out:
                out[k] = _clock(out[k])
    elif name in ("reminders_create", "slack_schedule_message"):
        k = "due" if name == "reminders_create" else "send_at"
        out[k] = _stamp(out[k])
        if now and parse_time(out[k]) <= now:
            raise ValueError(f"{k} must be in the future; now is {iso(now)}")
    elif name == "tasks_update" and "due" in out:
        out["due"] = _day(out["due"])
    elif "before" in out and re.match(r"\d{4}", out["before"]):
        out["before"] = _stamp(out["before"])
    return out


class Gateway:
    def __init__(self, mcp_url: str, offered_write_names: set[str]):
        self.url = mcp_url
        self.http = httpx.Client(timeout=5, headers={"Accept": "application/json, text/event-stream"})
        self.trace: list[dict] = []
        self._id = 0
        hello = self._send("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                          "clientInfo": {"name": "memory-agent", "version": "1"}})["result"]
        # the world's clock, used only when memory has no "now" yet
        found = re.search(r"\d{4}-\d\d-\d\dT[\d:]+(?:[+-]\d\d:\d\d|Z)", hello.get("instructions", ""))
        self.clock = found.group() if found else None
        self._send("notifications/initialized", notify=True)
        listed = self._send("tools/list", {"apps": APPS})["result"]["tools"]
        every = {t["name"]: {"type": "function", "function": {
            "name": t["name"], "description": t.get("description", ""), "parameters": t["inputSchema"]}}
            for t in listed}
        self.offered = {n: t for n, t in every.items() if n not in WRITE_NAMES or n in offered_write_names}
        self.models = {n: self._model(n, t["function"]["parameters"]) for n, t in every.items()}

    def _send(self, method: str, params: dict | None = None, notify: bool = False) -> dict:
        """One JSON-RPC message. The server may answer with plain JSON or an event stream."""
        message = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self._id += 1
            message["id"] = self._id
        r = self.http.post(self.url, json=message)
        r.raise_for_status()
        if "mcp-session-id" in r.headers:
            self.http.headers["Mcp-Session-Id"] = r.headers["mcp-session-id"]
        if notify:
            return {}
        if r.headers.get("content-type", "").startswith("text/event-stream"):
            events = [json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:")]
            return next((e for e in events if e.get("id") == message["id"]), {})
        return r.json()

    @staticmethod
    def _model(name: str, schema: dict):
        types = {"string": str, "integer": int, "boolean": bool, "array": list[str]}
        required = set(schema.get("required", []))
        fields = {k: (types[v["type"]], ...) if k in required else (types[v["type"]] | None, None)
                  for k, v in schema.get("properties", {}).items()}
        return create_model(name, __config__=ConfigDict(extra="forbid"), **fields)

    def check_args(self, name: str, args: dict) -> dict:
        props = self.offered[name]["function"]["parameters"].get("properties", {}) if name in self.offered else {}
        args = {k: [v] if props.get(k, {}).get("type") == "array" and isinstance(v, str) else v
                for k, v in args.items()}
        return self.models[name].model_validate(args).model_dump(exclude_none=True)

    def post(self, name: str, args: dict, retry: bool) -> tuple[bool, object]:
        """(ok, result or error text). ok is None when a request may or may not have arrived."""
        for attempt in (1, 2):
            try:
                body = self._send("tools/call", {"name": name, "arguments": args})
                if "error" in body:
                    return False, str(body["error"].get("message"))
                result = body["result"]
                text = result["content"][0]["text"]
                if result.get("isError"):
                    return False, text.removeprefix("Error: ")
                return True, json.loads(text)
            except httpx.HTTPStatusError as e:
                if e.response.status_code < 500:
                    return False, f"HTTP {e.response.status_code}"
                error = f"HTTP {e.response.status_code}"
            except (httpx.HTTPError, ValueError, KeyError, IndexError) as e:
                error = type(e).__name__
            if not retry or attempt == 2:
                return None, error

    def read(self, job, name: str, args: dict):
        """A read for the guards: traced, unclipped. Raises if the world says no."""
        ok, result = self.post(name, self.check_args(name, args), retry=True)
        self.trace.append({"tool": name, "args": args, "ok": bool(ok), "by": "guard"})
        if not ok:
            raise LookupError(f"{name}: {result}")
        return result  # job.reads counts only the model's own re-reads

    def call(self, job, name: str, args: dict) -> str:
        """A model's tool call. Always returns text for the model."""
        if name not in self.offered:
            return self._refuse(name, args, "tool not available for this job")
        try:
            args = self.check_args(name, args)
            write = name in WRITE_NAMES
            if not write:
                args = format_dates(name, args, job.now)
        except (ValueError, TypeError) as e:  # pydantic's ValidationError is a ValueError
            return self._refuse(name, args, f"bad arguments: {str(e)[:300]}")
        notes: list[str] = []
        if write:
            try:
                name, args, notes = guards.check(job, name, args)
            except guards.Blocked as e:
                return self._refuse(name, {} if e.secret else args, f"BLOCKED: {e}")
        ok, result = self.post(name, args, retry=not write)
        if write and ok is not False:
            guards.record(job, name, args, ok, notes)
        elif ok:
            job.reads += 1
        text = json.dumps(result, ensure_ascii=False)
        self.trace.append({"tool": name, "args": args, "ok": bool(ok), "result": clip_tokens(text, 120),
                           **({"notes": notes} if notes else {})})
        if ok is None:
            return f"UNKNOWN: {result}. " + ("Re-read the app before doing anything again." if write else "")
        if not ok:
            return f"ERROR: {result}"
        return " ".join(notes + [clip_result(result, RESULT_TOKENS)])

    def _refuse(self, name: str, args: dict, why: str) -> str:
        self.trace.append({"tool": name, "args": args, "ok": False, "result": why})
        return why


def _compact(item):
    """Empty fields cost tokens and say nothing."""
    return {k: v for k, v in item.items() if v not in (None, "", [])} if isinstance(item, dict) else item


def clip_result(result, max_tokens: int) -> str:
    """Drop whole list items before cutting text, and say how many went."""
    dump = lambda x: json.dumps([_compact(i) for i in x] if isinstance(x, list) else _compact(x),
                                ensure_ascii=False, separators=(",", ":"))
    text = dump(result)
    if isinstance(result, list):
        # Slack pages are oldest-first, everything else is newest or soonest first
        oldest_first = bool(result) and isinstance(result[0], dict) and {"text", "ts"} <= result[0].keys()
        items = list(result)
        while len(items) > 1 and approx_tokens(text) > max_tokens:
            items.pop(0 if oldest_first else -1)
            text = dump(items) + f" [{len(result) - len(items)} more items not shown; narrow the query]"
    cut = clip_tokens(text, max_tokens)
    return cut if cut == text else cut + " [clipped]"
