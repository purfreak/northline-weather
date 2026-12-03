"""All configuration comes from environment variables (and a local .env, never committed)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from core.config import ROOT


@dataclass(frozen=True)
class Settings:
    db_path: Path
    access_code: str | None
    llm_model: str
    llm_configured: bool
    max_input_chars: int
    chat_per_minute: int
    chat_per_day: int
    llm_daily_budget: int
    max_tool_rounds: int
    cookie_secure: bool
    client_ip_header: str | None = None     # e.g. cf-connecting-ip behind a Cloudflare tunnel; else the socket address
    code_attempts: int = 30                 # wrong access codes per client IP within ...
    code_window_s: int = 600                # ... this many seconds lock that IP for ...
    code_lockout_s: int = 120               # ... this long (429)


def load_settings() -> Settings:
    load_dotenv(ROOT / ".env", override=False)  # values are read, never logged or echoed
    return Settings(
        db_path=Path(os.getenv("DB_PATH", str(ROOT / "data" / "northline.sqlite"))),
        access_code=os.getenv("ACCESS_CODE") or None,
        llm_model=os.getenv("LLM_MODEL", "gemini-3.8-flash"),
        llm_configured=bool(os.getenv("GEMINI_API_KEY")),
        max_input_chars=int(os.getenv("MAX_INPUT_CHARS", "500")),
        chat_per_minute=int(os.getenv("CHAT_PER_MINUTE", "6")),
        chat_per_day=int(os.getenv("CHAT_PER_DAY", "150")),
        llm_daily_budget=int(os.getenv("LLM_DAILY_BUDGET", "400")),
        max_tool_rounds=int(os.getenv("MAX_TOOL_ROUNDS", "2")),
        cookie_secure=os.getenv("COOKIE_SECURE", "false").lower() == "true",
        client_ip_header=(os.getenv("CLIENT_IP_HEADER") or "").strip().lower() or None,
        code_attempts=int(os.getenv("ACCESS_CODE_ATTEMPTS", "30")),
        code_window_s=int(os.getenv("ACCESS_CODE_WINDOW_S", "600")),
        code_lockout_s=int(os.getenv("ACCESS_CODE_LOCKOUT_S", "120")),
    )
