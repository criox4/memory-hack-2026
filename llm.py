"""The only path to the model. One Budget per request (TRD D18): calls, tokens, deadline.

No retries here or in LangChain; each endpoint applies its own retry rule.
"""
import json
import os
import time
from dataclasses import dataclass, field

import json_repair
import openai
from langchain_core.messages import AIMessage, BaseMessage, convert_to_openai_messages
from langchain_openai import ChatOpenAI

from common import approx_tokens

CALL_CAP = 7800  # the gateway refuses above 8,000; keep a margin


class LLMError(Exception):
    """kind: no_key | budget | too_big | timeout | rate_limit | server | bad_json | other"""

    def __init__(self, kind: str, detail: str = ""):
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind


@dataclass
class Budget:
    calls: int
    tokens: int
    seconds: float
    used_calls: int = 0
    used_tokens: int = 0
    started: float = field(default_factory=time.monotonic)

    def seconds_left(self) -> float:
        return self.seconds - (time.monotonic() - self.started)

    def calls_left(self) -> int:
        return self.calls - self.used_calls

    def tokens_left(self) -> int:
        return self.tokens - self.used_tokens


def estimate(messages: list, tools: list | None = None) -> int:
    """Tokens as the gateway counts them: contents, tool calls and tool schemas."""
    msgs = convert_to_openai_messages(messages) if any(isinstance(m, BaseMessage) for m in messages) else messages
    parts = []
    for m in msgs:
        parts.append(str(m.get("content") or ""))
        for key in ("name", "tool_call_id"):
            if m.get(key):
                parts.append(str(m[key]))
        if m.get("tool_calls"):
            parts.append(json.dumps(m["tool_calls"], ensure_ascii=False))
    if tools:
        parts.append(json.dumps(tools, ensure_ascii=False))
    return approx_tokens(" ".join(parts))


def chat(budget: Budget, messages: list, tools: list | None = None, max_tokens: int = 800,
         timeout: float = 12, json_mode: bool = False) -> AIMessage:
    """messages: OpenAI-style dicts or LangChain messages. tools: OpenAI function schemas."""
    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        raise LLMError("no_key")
    n = estimate(messages, tools) + (10 if json_mode else 0)
    if n > CALL_CAP:
        raise LLMError("too_big", str(n))
    timeout = min(timeout, budget.seconds_left() - 1)
    if budget.calls_left() < 1 or n > budget.tokens_left() or timeout < 1:
        raise LLMError("budget")
    budget.used_calls += 1
    budget.used_tokens += n
    model = ChatOpenAI(
        model=os.environ.get("MODEL", "deepseek/deepseek-v4.1-flash"),
        base_url=os.environ.get("OPENAI_BASE_URL"), api_key=key, max_retries=0, timeout=timeout,
        max_tokens=max_tokens, temperature=0, extra_body={"reasoning": {"effort": "none"}})
    if tools:
        model = model.bind_tools(tools)
    if json_mode:
        model = model.bind(response_format={"type": "json_object"})
    try:
        return model.invoke(messages)
    except openai.LengthFinishReasonError as e:  # cut off at max_tokens: hand back the partial text (json-repair)
        return AIMessage(content=e.completion.choices[0].message.content or "")
    except openai.APITimeoutError as e:
        raise LLMError("timeout") from e
    except openai.APIStatusError as e:
        kind = {429: "rate_limit", 413: "too_big"}.get(e.status_code, "server" if e.status_code >= 500 else "other")
        raise LLMError(kind, str(e.status_code)) from e
    except Exception as e:
        raise LLMError("other", type(e).__name__) from e


def chat_json(budget: Budget, system: str, user: str, **kw) -> dict:
    reply = chat(budget, [{"role": "system", "content": system}, {"role": "user", "content": user}],
                 json_mode=True, **kw)
    out = json_repair.loads(reply.content or "")
    if not isinstance(out, dict) or not out:
        raise LLMError("bad_json")
    return out
