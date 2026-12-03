"""The ONLY module that knows which LLM provider is used. Switching provider = rewriting this file.

Interface (provider-neutral):
    choose_tools(system, user_text, tools) -> LLMTurn     # forced tool use: the model must call >= 1 tool
    write(turn, results, system, tools)     -> str        # narrative over tool results, no tool use

Gemini implementation: google-genai 3.6.1, Interactions API (documented as the current, recommended API).
- No temperature/top_p/top_k: the docs say Gemini 3.6+ ignores them and to remove them. Reproducibility
  comes from the deterministic core, not from sampling settings.
- thinking_level "low" for snappy replies (default is medium).
- Retries capped (2 attempts, <= 2 s): a 429 becomes a friendly "busy" message instead of a 60 s wait.
- previous_interaction_id is used only within one question (tool call -> narrative). Conversation memory is
  our own structured query state, sent as text, so the provider is never the source of truth.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Protocol

log = logging.getLogger("agent.llm")


class LLMError(Exception):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind   # rate_limited | unavailable | bad_response | not_configured


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class LLMTurn:
    tool_calls: list[ToolCall]
    had_text: bool = False          # model answered in text despite forced tool use (never shown)
    handle: Any = None              # provider continuation handle (Gemini: interaction id)
    n_calls: int = 1
    usage: dict = field(default_factory=dict)


class LLM(Protocol):
    model: str

    def choose_tools(self, system: str, user_text: str, tools: list[dict]) -> LLMTurn: ...

    def write(self, turn: LLMTurn, results: list[tuple[ToolCall, dict]], system: str, tools: list[dict]) -> str: ...


class GeminiLLM:
    def __init__(self, model: str | None = None, api_key: str | None = None, attempts: int = 2):
        from google import genai
        from google.genai import types

        key = api_key or os.getenv("GEMINI_API_KEY")
        if not key:
            raise LLMError("not_configured", "GEMINI_API_KEY is not set")
        self.model = model or os.getenv("LLM_MODEL", "gemini-3.8-flash")
        # thinking per step; tunable without code changes (see DECISIONS D26)
        self.thinking = {"choose": os.getenv("LLM_THINKING_CHOOSE", "low"), "write": os.getenv("LLM_THINKING_WRITE", "low")}
        self.last_usage: dict = {}
        self._client = genai.Client(api_key=key, http_options=types.HttpOptions(
            timeout=60_000,  # ms, per request (tool choice with thinking took >30 s in the live check)
            retry_options=types.HttpRetryOptions(attempts=attempts, initial_delay=1.0, max_delay=2.0)))

    @staticmethod
    def _decls(tools: list[dict]) -> list[dict]:
        return [{"type": "function", "name": t["name"], "description": t["description"], "parameters": t["parameters"]}
                for t in tools]

    def _create(self, **body):
        from google.genai import _interactions as gi
        try:
            return self._client.interactions.create(model=self.model, **body)
        except gi.RateLimitError as e:
            raise LLMError("rate_limited", "The language model is busy (rate limit). Please try again in a minute.") from e
        except gi.APITimeoutError as e:
            log.warning("LLM timeout")
            raise LLMError("unavailable", "The language model took too long to respond. Please try again.") from e
        except (gi.APIConnectionError, gi.InternalServerError) as e:
            log.warning("LLM unavailable: %s", type(e).__name__)
            raise LLMError("unavailable", "The language model is temporarily unavailable.") from e
        except gi.APIStatusError as e:
            log.warning("LLM API error %s", getattr(e, "status_code", "?"))
            raise LLMError("unavailable", "The language model returned an error.") from e

    def choose_tools(self, system: str, user_text: str, tools: list[dict]) -> LLMTurn:
        it = self._create(input=user_text, system_instruction=system, tools=self._decls(tools),
                          generation_config={"tool_choice": "any", "thinking_level": self.thinking["choose"], "max_output_tokens": 2048})
        calls = [ToolCall(s.id, s.name, dict(s.arguments or {})) for s in (it.steps or [])
                 if getattr(s, "type", None) == "function_call"]
        return LLMTurn(calls, had_text=bool(getattr(it, "output_text", None)) and not calls, handle=it.id,
                       usage=_usage(it))

    def write(self, turn: LLMTurn, results: list[tuple[ToolCall, dict]], system: str, tools: list[dict]) -> str:
        inputs = [{"type": "function_result", "name": c.name, "call_id": c.id,
                   "result": [{"type": "text", "text": json.dumps(r, separators=(",", ":"))}]} for c, r in results]
        # No tool declarations here (D28 fix): with tools present and tool_choice "none", Gemini still sometimes
        # returned a tool call (a rerun of the ranking it had just received), which left the summary empty.
        # `tools` stays in the signature for other LLM implementations.
        it = self._create(input=inputs, previous_interaction_id=turn.handle, system_instruction=system,
                          generation_config={"thinking_level": self.thinking["write"], "max_output_tokens": 1024})
        self.last_usage = _usage(it)
        text = getattr(it, "output_text", None) or ""
        if not text.strip():
            # e.g. status requires_action: the model asked for another tool instead of writing (seen 2026-12-03)
            raise LLMError("bad_response", f"empty narrative (status {getattr(it, 'status', '?')}, "
                                           f"steps {[(getattr(s, 'type', '?'), getattr(s, 'name', None), dict(getattr(s, 'arguments', None) or {})) for s in (getattr(it, 'steps', None) or []) if getattr(s, 'type', '') != 'thought']})")
        return text.strip()


def _usage(it) -> dict:
    u = getattr(it, "usage", None)
    return u.model_dump(exclude_none=True) if hasattr(u, "model_dump") else {}


def make_llm(model: str | None = None) -> LLM | None:
    """GeminiLLM if a key is configured, else None (the app then serves deterministic endpoints only)."""
    try:
        return GeminiLLM(model)
    except LLMError:
        return None
