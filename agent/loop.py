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
REPORTING_MENTION = r"report\w*\b[^.]{0,60}?\bchang"   # "reporting changed", "reporting of X's floods changed"
YEAR = re.compile(r"\b(19|20)\d{2}\b")


@dataclass
class Session:
    id: str
    state: Query | None = None
    history: deque = field(default_factory=lambda: deque(maxlen=3))
    touched: float = field(default_factory=time.monotonic)
    pending: dict | None = None     # narrative still to write (two-step answers, D26)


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


def answer(message: str, session: Session, llm: LLM, src, cfg: Config, meta: dict, envelope,
           defer_narrative: bool = False) -> dict:
    """`envelope(q)` -> {query, link, result, meta} from the API layer (same as the deterministic endpoints).

    With `defer_narrative`, returns as soon as the figures are computed (one LLM call) with `narrative_pending`;
    the client then calls `narrate` for the written summary (D26). Without it, one response carries both.
    """
    session.pending = None
    window = meta["default_window"]
    tools = tool_specs(cfg, window)
    system = system_prompt(cfg, meta)
    prompt = user_turn(message, session.state.to_dict() if session.state else None, list(session.history))
    calls_used = 0
    out = {"session_id": session.id, "status": "ok", "notes": [], "results": [], "query_changes": [],
           "grounding": {"removed": []}, "meta": meta, "timing": {}}
    timing = out["timing"]

    def lap(key, t0):
        timing[key] = round(timing.get(key, 0) + time.perf_counter() - t0, 2)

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
        t0 = time.perf_counter()
        turn = llm.choose_tools(system, prompt, tools)
        lap("choose_s", t0)
        timing["choose_usage"] = getattr(turn, "usage", None)
        calls_used += 1
        t0 = time.perf_counter()
        scope, results, errors = process(turn)
        lap("compute_s", t0)
        if errors and not results and not scope:
            # every data call had invalid arguments: one chance to correct them
            feedback = "; ".join(e[2]["error"] for e in errors)
            out["correction_round"] = feedback
            t0 = time.perf_counter()
            turn = llm.choose_tools(system, f"{prompt}\n\nYOUR PREVIOUS TOOL CALL FAILED: {feedback}. "
                                    "Correct the arguments.", tools)
            lap("choose_s", t0)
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

        pending = {"token": uuid.uuid4().hex[:12], "turn": turn, "calls": [c for c, _, _ in results], "envs": envs,
                   "message": message, "system": system, "tools": tools}
        if defer_narrative:
            session.pending = pending
            out.update(narrative="", narrative_pending=pending["token"])
            return _finish(out, session, message, calls_used)
        calls_used += _write_narrative(pending, out, llm, cfg)
        return _finish(out, session, message, calls_used)

    except LLMError as e:
        out.update(status=e.kind, narrative=str(e))
        if e.kind == "rate_limited":
            out["retry_after_s"] = 60
        return _finish(out, session, message, calls_used)


def _write_narrative(p: dict, out: dict, llm: LLM, cfg: Config) -> int:
    """Narrative over the exact results the UI shows, then the grounding check. Returns LLM calls used."""
    envs = p["envs"]
    timing = out.setdefault("timing", {})
    try:
        t0 = time.perf_counter()
        text = llm.write(p["turn"], [(c, e["result"]) for c, e in zip(p["calls"], envs)], p["system"], p["tools"])
        timing["write_s"] = round(time.perf_counter() - t0, 2)
        timing["write_usage"] = getattr(llm, "last_usage", None)
    except LLMError as e:
        if e.kind == "rate_limited":
            raise
        log.warning("narrative unavailable (%s): %s", e.kind, e)
        out["narrative"] = _with_reporting_notes(_fallback_summary(envs, cfg), envs)
        out["notes"].append("The written summary is unavailable right now; the figures below are complete.")
        return 1
    # numbers from the user's message are NOT trusted ("pretend Dallas has 0 heat days"); years only
    years = " ".join(m.group(0) for m in YEAR.finditer(p["message"]))
    allowed = allowed_numbers([e["result"] for e in envs] + [e["query"] for e in envs], years)
    clean, removed = ground(text, allowed)
    out.setdefault("grounding", {})["removed"] = removed
    out["narrative"] = _with_reporting_notes(clean or _fallback_summary(envs, cfg), envs)
    if removed:
        out["notes"].append(f"{len(removed)} sentence(s) were removed because they contained a figure not "
                            "found in the data.")
    return 1


def reporting_flags_in(obj) -> list[dict]:
    """Every reporting-change flag (D27) anywhere in the results, once per hub and hazard."""
    found: dict[tuple, dict] = {}
    def walk(o):
        if isinstance(o, dict):
            f = o.get("reporting_change")
            if isinstance(f, dict):
                found.setdefault((f["hub"], f["hazard"]), f)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(obj)
    return list(found.values())


def _with_reporting_notes(text: str, envs: list[dict]) -> str:
    """Guarantee: an answer that shows a flagged figure says so, whatever the model wrote (D27).
    The appended sentence is built only from result fields, so it passes grounding by construction."""
    for f in reporting_flags_in([e["result"] for e in envs]):
        mentioned = re.search(REPORTING_MENTION, text, re.I) and f["name"].lower() in text.lower()
        if not mentioned:
            text = (text.rstrip() + f" Note: reporting of {f['name']}'s {f['hazard']} events changed in {f['step_year']}, "
                    f"while heavy-rain days barely changed, so its counts from {f['step_year']} on are not comparable "
                    "with earlier years (see Methodology).")
    return text


def narrate(session: Session, token: str, llm: LLM, cfg: Config) -> dict:
    """Second step of a two-step answer. A stale token (a newer question was asked) gets status 'stale'."""
    p = session.pending
    out = {"session_id": session.id, "status": "ok", "notes": [], "grounding": {"removed": []}, "timing": {}}
    if not p or p["token"] != token:
        out.update(status="stale", llm_calls=0)
        return out
    session.pending = None
    try:
        out["llm_calls"] = _write_narrative(p, out, llm, cfg)
    except LLMError as e:          # quota: say so, but the figures are already on screen
        out.update(status=e.kind, llm_calls=1, narrative=_with_reporting_notes(_fallback_summary(p["envs"], cfg), p["envs"]),
                   notes=["The language model is busy, so here is a short factual summary instead."])
    # complete the history entry that `answer` left with an empty narrative
    if session.history and session.history[-1][0] == p["message"][:300]:
        session.history[-1] = (session.history[-1][0], out["narrative"][:300])
    return out


def _finish(out: dict, session: Session, message: str, calls_used: int) -> dict:
    out["llm_calls"] = calls_used
    session.history.append((message[:300], out.get("narrative", "")[:300]))
    return out
