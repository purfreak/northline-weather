"""Access code and rate limiting (Sam: "what stops people using it as a free chatbot").

- A shared access code (ACCESS_CODE) protects /api/* except /health and /api/login. Off when unset (local dev).
- Chat is rate-limited per client (per minute and per day) and the whole service has a daily LLM-call budget,
  which keeps a public URL from draining the Gemini quota.
"""
from __future__ import annotations

import hmac
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

COOKIE = "nl_access"


def check_access(request: Request, code: str | None) -> None:
    if not code:
        return
    given = request.headers.get("x-access-code") or request.cookies.get(COOKIE) or ""
    if not hmac.compare_digest(given.encode(), code.encode()):
        raise HTTPException(status_code=401, detail="access code required")


class RateLimiter:
    def __init__(self, per_minute: int, per_day: int, daily_budget: int):
        self.per_minute, self.per_day, self.daily_budget = per_minute, per_day, daily_budget
        self.hits: dict[str, deque] = defaultdict(deque)
        self.llm_calls: deque = deque()

    def check(self, client: str) -> None:
        now = time.monotonic()
        q = self.hits[client]
        while q and now - q[0] > 86400:
            q.popleft()
        if sum(1 for t in q if now - t < 60) >= self.per_minute:
            raise HTTPException(429, "Too many questions in a minute. Please wait a moment.")
        if len(q) >= self.per_day:
            raise HTTPException(429, "Daily question limit reached for this session.")
        q.append(now)

    def llm_budget_left(self) -> bool:
        now = time.monotonic()
        while self.llm_calls and now - self.llm_calls[0] > 86400:
            self.llm_calls.popleft()
        return len(self.llm_calls) < self.daily_budget

    def record_llm_calls(self, n: int) -> None:
        now = time.monotonic()
        self.llm_calls.extend([now] * n)
