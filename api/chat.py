"""POST /api/chat. M3: input checks, rate limits and the no-LLM path. M4 adds the agent."""
from __future__ import annotations

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    session_id: str | None = Field(default=None, max_length=64)


def register_chat(app: FastAPI, guard) -> None:
    settings = app.state.settings

    @app.post("/api/chat", dependencies=[Depends(guard)])
    def chat(body: ChatIn, request: Request):
        if len(body.message) > settings.max_input_chars:
            raise HTTPException(413, f"Please keep questions under {settings.max_input_chars} characters.")
        app.state.limiter.check(body.session_id or (request.client.host if request.client else "anon"))
        if not settings.llm_configured:
            return {"session_id": body.session_id, "status": "llm_not_configured",
                    "narrative": "LLM not configured: set GEMINI_API_KEY to ask questions in plain English. "
                                 "Rankings, hub details and methodology still work below.",
                    "result": None, "meta": app.state.meta()}
        raise HTTPException(501, "chat agent not implemented yet")
