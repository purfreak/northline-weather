"""Number grounding: every number in the LLM's narrative must appear in this turn's tool results
(or in the user's own message). Sentences with an ungrounded number are removed, and the removal is reported.

This is the guard against last spring's "flood figure nobody could find": the model may phrase, but not
compute or invent. Comparisons such as ratios are precomputed by core so they can be quoted (D20).
Known limit: numbers written as words ("three") are not checked; the prompt asks for digits.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

# 1,234.5 | 12 | 0.75 | .5  (signs are ignored: "2024-25" must not read as -25)
_NUM = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)(?![\d])")
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'(\[*\-•])|\n+")


def _norm(tok: str) -> Decimal | None:
    try:
        return Decimal(tok.replace(",", "")).normalize()
    except InvalidOperation:
        return None


def numbers_in_text(text: str) -> list[str]:
    return [m.group(1) for m in _NUM.finditer(text)]


def allowed_numbers(results: Iterable[Any], extra_text: str = "") -> set[Decimal]:
    out: set[Decimal] = set()

    def walk(x: Any) -> None:
        if isinstance(x, bool) or x is None:
            return
        if isinstance(x, (int, float)):
            d = _norm(repr(abs(x)))
            if d is not None:
                out.add(d)
            return
        if isinstance(x, str):
            for t in numbers_in_text(x):
                d = _norm(t)
                if d is not None:
                    out.add(d)
            return
        if isinstance(x, dict):
            for k, v in x.items():
                walk(k)
                walk(v)
            return
        if isinstance(x, (list, tuple)):
            for v in x:
                walk(v)

    for r in results:
        walk(r)
    walk(extra_text)
    return out


def ungrounded(text: str, allowed: set[Decimal]) -> list[str]:
    return [t for t in numbers_in_text(text) if _norm(t) not in allowed]


def ground(text: str, allowed: set[Decimal]) -> tuple[str, list[str]]:
    """Return (text with offending sentences removed, removed sentences)."""
    parts = [p for p in _SENTENCE.split(text) if p is not None]
    kept, removed = [], []
    for p in parts:
        if ungrounded(p, allowed):
            removed.append(p.strip())
        else:
            kept.append(p)
    # re-join: keep line structure where the original used newlines
    cleaned = " ".join(k.strip() for k in kept if k.strip()) if "\n" not in text else "\n".join(k.rstrip() for k in kept if k.strip())
    return cleaned.strip(), removed
