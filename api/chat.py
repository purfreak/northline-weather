"""POST /api/chat: plain-English questions. Input limit, rate limits and LLM budget run before any LLM call."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from agent.llm import make_llm
from agent.loop import Sessions, answer


class StateIn(BaseModel):
    session_id: str = Field(max_length=64)
    query: dict


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, max_length=64)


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
        app.state.limiter.check(body.session_id or (request.client.host if request.client else "anon"))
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
                     app.state.envelope)
        app.state.limiter.record_llm_calls(out.get("llm_calls", 0))
        return out
