"""Access code and rate limiting (Sam: "what stops people using it as a free chatbot").

- A shared access code (ACCESS_CODE) protects /api/* except /health and /api/login. Off when unset (local dev).
- Wrong access codes are limited per client IP (30 in 10 minutes -> 2-minute lockout), on /api/login and the header.
- Chat is rate-limited per client (per minute and per day) and the whole service has a daily LLM-call budget,
  which keeps a public URL from draining the Gemini quota.
"""
from __future__ import annotations

import hmac
import math
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

COOKIE = "nl_access"


def client_ip(request: Request, header: str | None) -> str:
    """The caller's IP. Behind the Cloudflare tunnel use CF-Connecting-IP, which Cloudflare sets itself.
    Not X-Forwarded-For: with --forwarded-allow-ips * uvicorn takes its leftmost entry, which the caller controls.
    The app port is bound to 127.0.0.1, so only the tunnel (or the server itself) can reach it with this header."""
    if header and (v := request.headers.get(header, "").strip()):
        return v
    return request.client.host if request.client else "unknown"


class FailedCodes:
    """Wrong access codes per client IP. `limit` wrong codes within `window_s` lock that IP for `lockout_s`; while
    locked, every code attempt from it gets 429 (the right code too, or guessing would simply continue). The lock
    resets the count, so after it the IP starts fresh. Requests that present no code never count. Generous by design
    (D29): reviewers may share one office IP, so one person's typos shouldn't lock everyone out for long."""

    def __init__(self, limit: int, window_s: int, lockout_s: int):
        self.limit, self.window_s, self.lockout_s = limit, window_s, lockout_s
        self.fails: dict[str, deque] = defaultdict(deque)
        self.locked_until: dict[str, float] = {}

    def check(self, ip: str) -> None:
        until = self.locked_until.get(ip)
        if until is None:
            return
        left = until - time.monotonic()
        if left <= 0:
            del self.locked_until[ip]
            return
        raise HTTPException(429, f"Too many attempts. Please wait {math.ceil(left / 60)} min and try again.",
                            headers={"Retry-After": str(math.ceil(left))})

    def record(self, ip: str) -> None:
        now = time.monotonic()
        q = self.fails[ip]
        while q and now - q[0] > self.window_s:
            q.popleft()
        q.append(now)
        if len(q) >= self.limit:
            self.locked_until[ip] = now + self.lockout_s
            del self.fails[ip]
        if len(self.fails) > 10_000:           # bound memory: drop IPs with nothing recent
            for k in [k for k, v in self.fails.items() if not v or now - v[-1] > self.window_s]:
                del self.fails[k]


def code_matches(given: str, code: str) -> bool:
    return hmac.compare_digest(given.encode(), code.encode())


def check_access(request: Request, code: str | None, failed: FailedCodes | None = None, ip: str = "unknown") -> None:
    if not code:
        return
    given = (request.headers.get("x-access-code") or request.cookies.get(COOKIE) or "").strip()
    if given and failed:
        failed.check(ip)
    if not code_matches(given, code):
        if given and failed:
            failed.record(ip)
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
