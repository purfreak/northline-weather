"""POST /api/chat: plain-English questions. Input limit, rate limits and LLM budget run before any LLM call."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from agent.llm import make_llm
from agent.loop import Sessions, _fallback_summary, _with_reporting_notes, answer, narrate


class StateIn(BaseModel):
    session_id: str | None = Field(default=None, max_length=64)   # none yet: the UI was used before the first question
    query: dict


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, max_length=64)
    two_step: bool = False   # the web UI sets this: figures first, written summary from /api/chat/narrative (D26)


class NarrativeIn(BaseModel):
    session_id: str = Field(max_length=64)
    token: str = Field(max_length=32)


def register_chat(app: FastAPI, guard, llm=None) -> None:
    settings = app.state.settings
    sessions = Sessions()
    app.state.sessions = sessions
    if llm is None and settings.llm_configured:
        llm = make_llm(settings.llm_model)
    app.state.llm = llm

    @app.post("/api/chat/state", dependencies=[Depends(guard)])
    def set_state(body: StateIn):
        """The UI changed the query without the LLM (chip removed, committee link opened): keep follow-ups in sync."""
        from core.query import QueryError, canonicalize
        session = sessions.get(body.session_id)
        try:
            session.state = canonicalize(body.query, app.state.cfg, app.state.store.window)
        except QueryError as e:
            raise HTTPException(400, str(e)) from None
        return {"session_id": session.id, "query": session.state.to_dict()}

    @app.post("/api/chat", dependencies=[Depends(guard)])
    def chat(body: ChatIn, request: Request):
        message = body.message.strip()
        if len(message) > settings.max_input_chars:
            raise HTTPException(413, f"Please keep questions under {settings.max_input_chars} characters.")
        app.state.limiter.check(app.state.client_ip(request))   # per IP: a session id is chosen by the caller
        session = sessions.get(body.session_id)
        if app.state.llm is None:
            return {"session_id": session.id, "status": "llm_not_configured",
                    "narrative": "LLM not configured: set GEMINI_API_KEY to ask questions in plain English. "
                                 "Rankings, hub details and methodology still work below.",
                    "results": [], "notes": [], "query_changes": [], "meta": app.state.meta()}
        if not app.state.limiter.llm_budget_left():
            return {"session_id": session.id, "status": "budget_exhausted",
                    "narrative": "The daily question budget is used up. The rankings and hub pages still work.",
                    "results": [], "notes": [], "query_changes": [], "meta": app.state.meta()}
        out = answer(message, session, app.state.llm, app.state.store, app.state.cfg, app.state.meta(),
                     app.state.envelope, defer_narrative=body.two_step)
        app.state.limiter.record_llm_calls(out.get("llm_calls", 0))
        return out

    @app.post("/api/chat/narrative", dependencies=[Depends(guard)])
    def chat_narrative(body: NarrativeIn):
        """Second half of a two-step answer. Part of the same question: no extra rate-limit slot, but the
        LLM call counts against the daily budget; with no budget left, a deterministic summary is returned."""
        session = sessions.get(body.session_id)
        p = session.pending
        if app.state.llm is None or (p and p["token"] == body.token and not app.state.limiter.llm_budget_left()):
            text = (_with_reporting_notes(_fallback_summary(p["envs"], app.state.cfg), p["envs"])
                    if p and p["token"] == body.token else "")
            session.pending = None
            return {"session_id": session.id, "status": "budget_exhausted" if app.state.llm else "llm_not_configured",
                    "narrative": text, "notes": [], "grounding": {"removed": []}}
        out = narrate(session, body.token, app.state.llm, app.state.cfg)
        app.state.limiter.record_llm_calls(out.get("llm_calls", 0))
        return out
