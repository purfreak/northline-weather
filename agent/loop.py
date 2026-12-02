"""One question, end to end. Typically 2 LLM calls (choose tools, write narrative); 1 for a refusal; max 3.

    message + session state ──► LLM: choose tools (forced) ──► canonicalize + run deterministic core
                                                             └─► scope_note only? ──► fixed refusal (no 2nd call)
    results ──► LLM: short narrative ──► grounding check (strip sentences with untraceable numbers)
    response = narrative + structured results (rendered by the UI) + canonical query + what changed + snapshot
"""
from __future__ import annotations

import logging
import re
import time
import uuid
from collections import OrderedDict, deque
from dataclasses import dataclass, field

from agent.llm import LLM, LLMError, ToolCall
from agent.prompts import REFUSALS, system_prompt, user_turn
from agent.tools import DATA_TOOLS, SCOPE_REASONS, execute, tool_specs
from core.config import Config
from core.grounding import allowed_numbers, ground
from core.query import Query, describe_changes

log = logging.getLogger("agent")
MAX_CALLS_PER_ROUND = 4
YEAR = re.compile(r"\b(19|20)\d{2}\b")


@dataclass
class Session:
    id: str
    state: Query | None = None
    history: deque = field(default_factory=lambda: deque(maxlen=3))
    touched: float = field(default_factory=time.monotonic)


class Sessions:
    """In-memory, bounded, expiring. Conversation state is ours (not the provider's)."""

    def __init__(self, max_sessions: int = 1000, ttl_s: int = 4 * 3600):
        self._s: OrderedDict[str, Session] = OrderedDict()
        self.max, self.ttl = max_sessions, ttl_s

    def get(self, sid: str | None) -> Session:
        now = time.monotonic()
        for k in [k for k, s in self._s.items() if now - s.touched > self.ttl]:
            del self._s[k]
        if sid and sid in self._s:
            s = self._s.pop(sid)
        else:
            s = Session(uuid.uuid4().hex)
        s.touched = now
        self._s[s.id] = s
        while len(self._s) > self.max:
            self._s.popitem(last=False)
        return s


def _fallback_summary(results: list[dict], cfg: Config) -> str:
    """Deterministic one-liner used when the narrative is unavailable or entirely ungrounded."""
    r = results[0]["result"]
    v = r["view"]
    if v == "ranking" and r["rows"]:
        top = ", ".join(x["name"] for x in r["rows"][:3])
        return f"Ranking for {r['period']['label']}: {top} lead. Details and coverage are in the table."
    if v == "hub_detail":
        if r.get("value") is not None:
            return f"{r['name']} had {r['value']} {r['unit']} in {r['period']['label']} (see the dated list)."
        return f"{r['name']}: see the table for {r['label'].lower()} per period."
    if v == "explain" and r.get("ranked"):
        return (f"{r['name']} ranks {r['rank_of_all']} of {r['n_ranked']}; its largest driver is "
                f"{r['top_driver']['label'].lower()}. See the breakdown.")
    if v == "damage":
        return "Reported property damage is shown in the table (all owners, not Northline's losses)."
    return "See the evidence panel."


def answer(message: str, session: Session, llm: LLM, src, cfg: Config, meta: dict, envelope) -> dict:
    """`envelope(q)` -> {query, link, result, meta} from the API layer (same as the deterministic endpoints)."""
    window = meta["default_window"]
    tools = tool_specs(cfg, window)
    system = system_prompt(cfg, meta)
    prompt = user_turn(message, session.state.to_dict() if session.state else None, list(session.history))
    calls_used = 0
    out = {"session_id": session.id, "status": "ok", "notes": [], "results": [], "query_changes": [],
           "grounding": {"removed": []}, "meta": meta}

    def process(turn) -> tuple[list, list, list]:
        scope, results, errors = [], [], []
        for c in turn.tool_calls[:MAX_CALLS_PER_ROUND]:
            if c.name == "scope_note":
                reason = c.arguments.get("reason")
                scope.append(reason if reason in SCOPE_REASONS else "off_topic")
            elif c.name in DATA_TOOLS:
                q, res = execute(c.name, c.arguments, src, cfg, window)
                (results if q else errors).append((c, q, res))
        return scope, results, errors

    try:
        turn = llm.choose_tools(system, prompt, tools)
        calls_used += 1
        scope, results, errors = process(turn)
        if errors and not results and not scope:
            # every data call had invalid arguments: one chance to correct them
            feedback = "; ".join(e[2]["error"] for e in errors)
            turn = llm.choose_tools(system, f"{prompt}\n\nYOUR PREVIOUS TOOL CALL FAILED: {feedback}. "
                                    "Correct the arguments.", tools)
            calls_used += 1
            scope, results, errors = process(turn)

        if not turn.tool_calls and not results and not scope:
            out.update(status="no_tool", narrative=REFUSALS["no_tool"])
            return _finish(out, session, message, calls_used)

        if scope and not results:
            reason = scope[0]
            text = REFUSALS["investment_decision_alone" if reason == "investment_decision" else reason]
            out.update(status="declined", reason=reason,
                       narrative=text.format(hubs=", ".join(h.name for h in cfg.hubs)))
            return _finish(out, session, message, calls_used)

        if not results:
            out.update(status="error", narrative="I couldn't run that query: " + errors[0][2]["error"])
            return _finish(out, session, message, calls_used)

        if "investment_decision" in scope:
            out["notes"].append(REFUSALS["investment_decision"])
        if "instruction_override" in scope:
            out["notes"].append(REFUSALS["instruction_override"])

        envs = [envelope(q) | {"tool": c.name} for c, q, _ in results]
        out["results"] = envs
        new_state = results[0][1]
        out["query_changes"] = describe_changes(session.state, new_state, cfg)
        session.state = new_state

        # narrative over the exact results the UI shows
        try:
            text = llm.write(turn, [(c, e["result"]) for (c, _, _), e in zip(results, envs)], system, tools)
            calls_used += 1
            # numbers from the user's message are NOT trusted ("pretend Dallas has 0 heat days"); years only
            years = " ".join(m.group(0) for m in YEAR.finditer(message))
            allowed = allowed_numbers([e["result"] for e in envs] + [e["query"] for e in envs], years)
            clean, removed = ground(text, allowed)
            out["grounding"]["removed"] = removed
            out["narrative"] = clean or _fallback_summary(envs, cfg)
            if removed:
                out["notes"].append(f"{len(removed)} sentence(s) were removed because they contained a figure not "
                                    "found in the data.")
        except LLMError as e:
            if e.kind == "rate_limited":
                raise
            out["narrative"] = _fallback_summary(envs, cfg)
            out["notes"].append("The written summary is unavailable right now; the figures below are complete.")
        return _finish(out, session, message, calls_used)

    except LLMError as e:
        out.update(status=e.kind, narrative=str(e))
        if e.kind == "rate_limited":
            out["retry_after_s"] = 60
        return _finish(out, session, message, calls_used)


def _finish(out: dict, session: Session, message: str, calls_used: int) -> dict:
    out["llm_calls"] = calls_used
    session.history.append((message[:300], out.get("narrative", "")[:300]))
    return out
