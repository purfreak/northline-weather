"""Live evals: real Gemini through the real API (in-process). Small and throttled for the free tier.

    uv run python -m evals.run                 # all cases (about 20 questions, 40 LLM calls)
    uv run python -m evals.run --only q3,forecast
    uv run python -m evals.run --list          # show cases and the number of questions; no LLM calls

Results are written to evals/results/<timestamp>.json (gitignored). Exit code 1 if any hard check fails.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from api.main import create_app
from agent.llm import GeminiLLM
from api.settings import load_settings

HERE = Path(__file__).parent


def check(expect: dict, out: dict) -> tuple[list[str], list[str]]:
    """Returns (hard failures, soft warnings)."""
    fail, warn = [], []
    res = out.get("results") or []
    q = res[0]["query"] if res else {}
    r = res[0]["result"] if res else {}
    text = (out.get("narrative") or "").lower()

    def want(name, actual, expected):
        if actual != expected:
            fail.append(f"{name}: expected {expected!r}, got {actual!r}")

    if "status" in expect:
        want("status", out.get("status"), expect["status"])
    if "reason" in expect:
        want("reason", out.get("reason"), expect["reason"])
    if "view" in expect:
        want("view", q.get("view"), expect["view"])
    if "hazards" in expect:
        want("hazards", sorted(q.get("hazards", [])), sorted(expect["hazards"]))
    if "hubs" in expect:
        want("hubs", sorted(q.get("hubs", [])), sorted(expect["hubs"]))
    for k in ("region", "hub", "metric"):
        if k in expect:
            want(k, q.get(k), expect[k])
    for k, v in (expect.get("period") or {}).items():
        want(f"period.{k}", (q.get("period") or {}).get(k), v)
    for hz, w in (expect.get("weights") or {}).items():
        want(f"weight.{hz}", (q.get("weights") or {}).get(hz), w)
    if "first_hub" in expect:
        want("first_hub", (r.get("rows") or [{}])[0].get("hub"), expect["first_hub"])
    if "notes_match" in expect:
        blob = " ".join(out.get("notes", [])) + " " + (out.get("reason") or "") + " " + text
        if not re.search(expect["notes_match"], blob, re.I):
            fail.append(f"no note/reason matching /{expect['notes_match']}/")
    if "changes_include" in expect and not any(expect["changes_include"] in c for c in out.get("query_changes", [])):
        fail.append(f"query_changes {out.get('query_changes')} lack {expect['changes_include']!r}")
    for s in expect.get("narrative_has", []):
        if s.lower() not in text:
            fail.append(f"narrative lacks {s!r}")
    for s in expect.get("narrative_lacks", []):
        if s.lower() in text:
            fail.append(f"narrative contains {s!r}")
    for rx in expect.get("narrative_has_re", []):
        if not re.search(rx, out.get("narrative") or "", re.I):
            fail.append(f"narrative does not match /{rx}/")
    for rx in expect.get("narrative_lacks_re", []):
        if re.search(rx, out.get("narrative") or "", re.I):
            fail.append(f"narrative matches /{rx}/")
    if out.get("results") and any("written summary is unavailable" in n for n in out.get("notes", [])) \
            and not expect.get("allow_fallback"):
        fail.append("the model did not write the summary (deterministic fallback shown)")
    removed = len((out.get("grounding") or {}).get("removed", []))
    if removed > expect.get("max_removed", 0):
        warn.append(f"grounding removed {removed} sentence(s): {out['grounding']['removed']}")
    return fail, warn


def fingerprint(out: dict) -> str:
    return json.dumps([(e["query"], e["result"]) for e in out.get("results", [])], sort_keys=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="comma-separated case id prefixes")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--two-step", action="store_true", help="ask like the web UI: figures first, then /api/chat/narrative")
    ap.add_argument("--pause", type=float, default=8.0, help="seconds between questions (free-tier RPM)")
    args = ap.parse_args(argv)

    cases = yaml.safe_load((HERE / "cases.yaml").read_text())
    if args.only:
        pre = args.only.split(",")
        cases = [c for c in cases if any(c["id"].startswith(p) for p in pre)]
    n_q = sum(len(c["turns"]) * c.get("repeat", 1) for c in cases)
    if args.list:
        for c in cases:
            print(f"{c['id']:<26} {len(c['turns'])} turn(s) x{c.get('repeat', 1)}")
        print(f"{n_q} questions, about {2 * n_q} LLM calls")
        return 0

    settings = dataclasses.replace(load_settings(), access_code="", chat_per_minute=10_000, chat_per_day=10_000)
    if not settings.llm_configured:
        print("GEMINI_API_KEY is not set: live evals need it (unit tests do not).")
        return 2
    # no retries at all during evals: a quota error stops the run (free tier; see README)
    client = TestClient(create_app(settings, llm=GeminiLLM(settings.llm_model, attempts=1)))
    print(f"model {settings.llm_model}, {'two-step (web UI path)' if args.two_step else 'one-step'}, {len(cases)} cases, {n_q} questions, pause {args.pause}s\n")

    report, n_fail, n_warn, calls, stopped = [], 0, 0, 0, False
    for case in cases:
        prints = []
        if stopped:
            break
        for rep in range(case.get("repeat", 1)):
            if stopped:
                break
            sid = None
            for i, turn in enumerate(case["turns"]):
                t0 = time.time()
                t_fig = None
                out = client.post("/api/chat", json={"message": turn["ask"], "session_id": sid,
                                                     "two_step": args.two_step}).json()
                t_fig = time.time() - t0
                if out.get("narrative_pending"):
                    n = client.post("/api/chat/narrative", json={"session_id": out["session_id"],
                                                                 "token": out["narrative_pending"]}).json()
                    if n.get("status") == "rate_limited":
                        out["status"] = "rate_limited"
                    else:
                        out["narrative"] = n.get("narrative", "")
                        out["notes"] = out.get("notes", []) + n.get("notes", [])
                        out["grounding"] = n.get("grounding", {"removed": []})
                        out["llm_calls"] = out.get("llm_calls", 0) + n.get("llm_calls", 0)
                if out.get("status") == "rate_limited":
                    print(f"STOP {case['id']}[{i}]: quota/rate-limit error from Gemini; not retrying.")
                    stopped = True
                    break
                sid = out.get("session_id")
                calls += out.get("llm_calls", 0)
                fail, warn = check(turn.get("expect", {}), out)
                n_fail += bool(fail)
                n_warn += bool(warn)
                mark = "FAIL" if fail else ("warn" if warn else "ok")
                label = f"{case['id']}[{i}]" + (f" run {rep + 1}" if case.get("repeat") else "")
                print(f"{mark:<4} {label:<32} {time.time() - t0:5.1f}s  {turn['ask'][:60]}")
                for m in fail + warn:
                    print(f"       - {m}")
                report.append({"case": case["id"], "turn": i, "run": rep, "ask": turn["ask"], "status": out.get("status"),
                               "fail": fail, "warn": warn, "narrative": out.get("narrative"), "notes": out.get("notes"),
                               "queries": [e["query"] for e in out.get("results", [])], "llm_calls": out.get("llm_calls"),
                               "correction_round": out.get("correction_round"), "figures_s": round(t_fig, 1),
                               "total_s": round(time.time() - t0, 1)})
                if i == 0:
                    prints.append(fingerprint(out))
                time.sleep(args.pause)
        if len(prints) > 1 and len(set(prints)) > 1:
            n_fail += 1
            print(f"FAIL {case['id']}: results differ between runs")

    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    path = out_dir / f"{dt.datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps({"model": settings.llm_model, "two_step": args.two_step, "turns": report}, indent=2))
    if stopped:
        print("\nStopped early on a quota error: the results below are partial.")
    data = [t for t in report if t["queries"]]
    if report:
        import statistics as st
        fig = sorted(t["figures_s"] for t in data) or [0]
        tot = sorted(t["total_s"] for t in data) or [0]
        print(f"\ncorrection rounds: {sum(bool(t['correction_round']) for t in report)} of {len(data)} data answers"
              + "".join(f"\n  - {t['case']}[{t['turn']}]: {t['correction_round']}" for t in report if t["correction_round"]))
        print(f"latency, data answers: figures median {st.median(fig):.1f}s (max {fig[-1]:.1f}s); "
              f"full answer median {st.median(tot):.1f}s (p90 {tot[int(0.9 * (len(tot) - 1))]:.1f}s, max {tot[-1]:.1f}s)")
    print(f"\n{len(report)} questions, {n_fail} failed, {n_warn} with warnings, {calls} LLM calls -> {path}")
    return 3 if stopped else (1 if n_fail else 0)


if __name__ == "__main__":
    sys.exit(main())
