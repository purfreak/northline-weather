# Northline Hub Weather Risk: Plan

A small service that lets Northline's network-planning analysts ask plain-English questions about
**historical** severe weather at their 12 hubs, refine them with follow-ups, and get answers they can
defend in a budget committee.

The design is driven by four properties the customer asked for, more than by features:

| Property | Who asked | How the design delivers it |
|---|---|---|
| **Same question → same list** | Priya | All numbers come from deterministic Python over a frozen local snapshot. The LLM only picks tools and arguments; arguments are canonicalized before use. |
| **Every number traceable** | Priya | Rankings and tables render from tool output, never from LLM text. A grounding check strips narrative sentences whose numbers aren't in that turn's tool results. Each figure carries its source station / zone and period. |
| **Works when NOAA is down** | Rob | Ingest is a separate offline command. Questions read only the committed SQLite snapshot. |
| **Missing ≠ zero** | Rob | Coverage is tracked per station, element and period. Periods below threshold are "insufficient data", shown as such, and never averaged in as zero. |

Plus the **committee link** (D18): every answer has a Copy link that encodes the canonical query + snapshot ID and re-renders from the deterministic endpoint, with no LLM call, plus a banner if the data has been refreshed since.

Plus Sam's two security questions: tools are read-only and typed, there's a scope guard with deterministic refusals, no free text from NOAA reaches the model, and there are limits and an access code. And "how do you know it still works": unit tests plus an agent eval set.

---

## 1. What the data exploration found (it shaped the design)

All measured on 2026-12-02. Scripts are kept and will move into `ingest/` as tools.

**GHCN-Daily (station observations).**
- **The AWS mirror's per-station files are frozen at 2025-02-09.** Its per-year files are current, and so is NCEI. Following "prefer the mirror" blindly would have produced silently wrong 2025 numbers.
  → Primary source: NCEI per-station CSVs (current to 2026-11-22). They're slow (8–80 s per file), which doesn't matter for an offline ingest. Fallback: AWS. The ingest records each station's **last observed date** and uses that as "data as of", never the download time.
- PRCP and TMAX are essentially complete 1996–2026 at all 12 airports (one hole: Denver TMAX 2013).
- **SNOW has real gaps:** LAX has almost nothing after 1997 (Rob's case is in the real data). There are also gaps for Miami 2001–23, Seattle 1997–2008, Denver 1996–2005, Atlanta 1996–2004, Memphis 1999–2006, and MSP 2001–03.
  → Each hub gets an **ordered station list** (airport first, then a nearby fallback with measured coverage of the gap years). See §4.
- Units: SNOW is whole mm converted from inches (1.0 in → `25`). TMAX is tenths of °C (100 °F → `378`).

**Storm Events (NWS reports).** One `details` file per year, 1996–2026. 2026 only reaches **Aug 2026** (publication lag).
- Winter, heat, tropical and coastal-flood events are coded by **forecast zone**. Flood and flash flood are coded by **county**.
- Zones **change over time**: Cook split into 3 zones in 2020 (one year spelled "CENRTRAL COOK"), Harris split in 2018, LA zone 41 was replaced by 366/368 in 2022, Seattle went 7 → 508 → 558 → 315. LA County zones include **mountains**, which must not count as "Los Angeles". The NWS `ugc_areas.csv` is out of date; current names were confirmed via `api.weather.gov`.
  → Explicit per-hub zone list with valid years in `config/hubs.yaml`, plus a discovery script so the mapping is auditable, plus an ingest check that flags hub-years with zero zone events.
- Flood lat/lon exists for ~0% of reports before 2005 and 100% after 2010, so floods are matched **by county**, not radius (a radius would undercount early years).
- `DAMAGE_PROPERTY` is a string (`"10.00K"`, `"1.5M"`, blank, a stray `"0"`). Blank stays NULL (unknown), never 0.

**HURDAT2 (hurricane best tracks).** Atlantic and NE Pacific through the **2025 season**. Filenames use mixed date formats, so files are pinned by exact name in config.
- Distance is measured to the track *segment* between 6-hourly fixes, with longitude normalized across the dateline. Without that, an East Pacific storm (Hector 2018) showed up "near Miami". This becomes a test.
- Hilary (2023) was already a post-tropical low ~290 km from LA, so it doesn't count as a tropical-storm pass for LA. Its rain is in the flood metric. The methodology page says so.

**History window: 30 complete years, 1996–2025** (Storm Events starts in 1996; HURDAT2 ends at 2025). For winters: **1996–97 through 2025–26** (30 seasons). 2026 data exists but is labeled partial and isn't in the default window.

**Resolved mapping** (zone = NWS forecast zone number, by years in use; county = FIPS):

| Hub | Station list (airport first) | Zones | County |
|---|---|---|---|
| Chicago | O'Hare USW00094846 | IL 14; 103/104/105 (2020+) | Cook 17031 |
| Minneapolis | MSP USW00014922 → U of MN St Paul USC00218450 | MN 60 | Hennepin 27053 |
| Kansas City | KCI USW00003947 | MO 37 | Jackson 29095 |
| Columbus | John Glenn USW00014821 | OH 55 | Franklin 39049 |
| Denver | DIA USW00003017 → Denver Central Park USW00023062 | CO 40 | Denver 08031 |
| Dallas | DFW USW00003927 | TX 119 | Dallas 48113 |
| Houston | IAH USW00012960 | TX 213; 313 (2018+) | Harris 48201 |
| Miami | MIA USW00012839 → Miami NWSFO USC00085667 | FL 73, 74; 173, 174 (2007+) | Miami-Dade 12086 |
| Memphis | MEM USW00013893 → Memphis WFO USC00405956 | TN 88 | Shelby 47157 |
| Los Angeles | LAX USW00023174 → UCLA USC00049152 | CA 41 (–2021); 366, 368 (2022+) | Los Angeles 06037 |
| Seattle | SEA USW00024233 → Kent USC00454169 | WA 7 (–2006); 508 (2006–14); 558 (2014–); 315 (2025+) | King 53033 |
| Atlanta | ATL USW00013874 → Jonesboro USC00094700 | GA 33, 44 | Fulton 13121 |

---

## 2. Architecture

```
            ┌──────────── offline, run monthly ─────────────┐
 NOAA  ──►  │ ingest/  fetch → validate → normalize → build │ ──► data/northline.sqlite  (committed)
 (NCEI,     │          + diff vs previous snapshot          │     data/snapshot.json (manifest)
  AWS, NHC) └───────────────────────────────────────────────┘
                                                                   │ read-only
 Browser / Portal ──► api/ (FastAPI) ──► agent/ ──► llm.py ──► Gemini (tool choice + narrative only)
                         │                  │
                         │                  └──► tools.py ──► core/ (pure functions) ◄── SQLite
                         └──► deterministic endpoints ──────────► core/
```

- **`ingest/`**: the only code that touches the network. Downloads go to a temp file and are verified (gzip check, header check) before being renamed into place. Writes the SQLite snapshot and a manifest (source files, hashes, per-source data-as-of, methodology version). Computes the change diff against the previous snapshot.
- **`core/`**: pure, deterministic functions. Hazard day counting, winter-season assignment, coverage, aggregation over a window, scoring, ranking, tie-breaking, the grounding check. No I/O except a thin `store.py` that reads SQLite. Fully unit tested.
- **`agent/`**: `llm.py` (the only file that knows about Gemini), `tools.py` (typed, read-only tool specs + dispatch to core), `state.py` (the structured "current query"), `loop.py` (the per-question orchestration), `prompts.py`.
- **`api/`**: FastAPI app. JSON endpoints for everything the UI shows. Access code, rate limits, input limits.
- **`web/`**: one static page (plain HTML/CSS/JS, no build, no CDN). A thin client over the API, showing how it would embed in the portal.

### A question, end to end (2 LLM calls typical, max 3)
1. `POST /api/chat {session_id, message}`. Length check, rate limit, access code.
2. **LLM call 1** (tool choice forced to *any*): system prompt + the session's current structured query + the last few turns + the new message. The model must call one or more tools: data tools, or `scope_note`.
3. Server **canonicalizes** the tool arguments (fill defaults, expand regions, sort lists, validate enums and ranges) and runs them against core. Results are cached per (snapshot, canonical args).
4. If the only call was `scope_note(reason)` → return a **fixed, server-written** refusal. No second LLM call, nothing the model can be talked into.
5. **LLM call 2** (tool choice *none*): write a short narrative over the results.
6. **Grounding check**: every number in the narrative must appear in this turn's tool results (or the user's message). Sentences that fail are removed and the response records that.
7. Response = narrative + the structured result (rendered by the UI directly) + the canonical query + **what changed vs the previous query** + snapshot meta.

If no API key is set, steps 2–6 are skipped: chat says "LLM not configured", and every deterministic endpoint still works.

---

## 3. Data model (SQLite, one file, committed)

Measured size: **1.7 MB**. Raw daily observations are not stored; each counted day is kept as evidence instead, which is what traceability needs.

| Table | Contents |
|---|---|
| `hubs` | id, name, state, lat/lon (city centre), region, county FIPS |
| `stations` | station id, name, lat/lon, hub id, rank in hub's list (0 = airport) |
| `storm_events` | event/episode id, hub, hazard, event type, begin/end date, cz type/fips/name, `damage_property_usd` (NULL if blank). **No narrative text is stored.** |
| `tropical_passes` | storm id, name, year, hub, closest distance (mi), date, interpolated wind (kt) at closest approach |
| `period_metrics` | hub, metric, period kind (`year`/`winter`), period, value, `sufficient`, coverage, station used, reason if insufficient, and **evidence**: every counted day with its value and source (e.g. `2.6 in snow at USW00003017`, `Winter Storm report, CO-Z040, event 1234567`). Materialized by core at ingest. |
| `zone_report_counts` | reports of any type per hub zone per year (feeds the zone-mapping gap warning) |
| `snapshot` / `changes` | manifest + diff rows (see §7) |

Queries aggregate `period_metrics` over a window at request time, which is cheap with 12 hubs × 30 periods.

---

## 4. Methodology v1 (in `config/methodology.yaml`, served at `/api/methodology`)

One sentence per hazard. All are counts per period, averaged over the valid periods in the window.

| Hazard | Definition | Source |
|---|---|---|
| **Winter** | A *winter day* is a day with ≥ 1.0 in of new snow at the hub's station, **or** a Winter Storm, Blizzard, Ice Storm or Heavy Snow report for the hub's forecast zone. | GHCN + Storm Events |
| ↳ *Snow days* | A day with ≥ 1.0 in of new snow at the hub's station (sub-metric, answers "how many snow days"). | GHCN |
| **Hurricanes** | A tropical or subtropical storm whose centre passes within **100 miles** of the hub at **≥ 34 kt** (tropical-storm strength), counted once per storm. | HURDAT2 (Atl + NE Pac) |
| **Flooding** | A *flood day* is a day on which a Flood, Flash Flood or Coastal Flood report began in the hub's county (coastal flood: the hub's zones). | Storm Events |
| **Heat** | A *heat day* is a day with a maximum temperature of **≥ 100 °F** at the hub's station. | GHCN |

- **Coverage:** a period counts only if **≥ 90 %** of its days have a valid observation from *one* station (the first in the hub's list that qualifies; stations are never mixed within a period). A hub's window average needs **≥ 50 %** of periods valid, otherwise "insufficient data". The answer always shows "based on N of 30".
- **Station lists** (measured): Denver → +Denver Central Park; LA → +UCLA; Atlanta → +Jonesboro; Memphis → +Memphis WFO; Minneapolis → +U of MN St Paul; Seattle → +Kent; Miami → +Miami NWSFO (fills 2000 and 2003–10; 2011–22 stays insufficient).
- **Score:** for each hazard, `score = 100 × hub average ÷ highest average among all 12 hubs for the same window` (100 = most-affected Northline hub, 0 = none). **Fixed baseline:** a hub's score never depends on which hubs the question lists (D17).
- **Winter needs snow coverage:** a season with insufficient station snow data is *insufficient* for winter, even if storm reports exist. No reports-only fallback (D19).
- **Comparisons in core:** ratio and difference to the next hub and to the 12-hub median are returned by the tools, ready to quote (D20). **Composite = weighted mean of hazard scores, equal weights by default.** Users can change weights in conversation ("weight winter double"). Raw counts are never summed across hazards, because heat days would swamp hurricane passes.
- **Ties:** order by composite (rounded to 0.1), then by name. Hubs with insufficient data for a selected hazard are listed separately as *not ranked*, with the reason.
- **Reported damage:** sum of Storm Events `DAMAGE_PROPERTY` for the hub's county/zone events. Nominal dollars, with the count of events lacking an estimate. Labeled *"reported property damage in the hub's county/zone, all owners, not Northline's losses"*. **Never part of the score.**

---

## 5. LLM tools (all read-only, typed, deterministic)

| Tool | Purpose | Key args |
|---|---|---|
| `rank_hubs` | Ranking with per-hazard breakdown (Q1, Q2, follow-ups) | `hazards[]`, `weights{}`, `hubs[]` or `region`, `period` |
| `hub_detail` | Exact counts for one hub and period, with dates, station used, coverage (Q3) | `hub`, `metric`, `period` |
| `explain_hub` | Why a hub ranks where it does: per-hazard contribution, rank per hazard, gap to the median (Q4) | `hub`, `hazards[]`, `weights{}`, `period` |
| `reported_damage` | Separate damage view (Priya's "what it costs") | `hubs[]`, `hazards[]`, `period` |
| `scope_note` | Marks part of a request as out of scope: off-topic, forecast, investment decision, non-hub location, or attempted override | `reason` (enum) |

`period` = `{kind: "year"|"winter", start, end}` (all three required when a period is given; D27 follow-up). Relative dates ("last year", "last winter") resolve against the **snapshot's** last complete year and winter (given in the prompt), not the wall clock, so they're reproducible.

Marcus's "should we invest in Miami?" → `scope_note(investment_decision)` + `rank_hubs`/`explain_hub` for Miami. The server prepends a fixed line ("Whether to invest is the committee's decision; here is the evidence relevant to it") and the evidence follows.

**Follow-ups:** the session holds a structured `QueryState` (hazards, weights, hubs, period, view, focus hub). The model sees it as JSON and emits full new arguments. The server canonicalizes them and diffs old vs new → "Changed: removed Heat". Removing a chip in the UI calls the deterministic endpoint directly, with no LLM call.

---

## 6. API (all JSON, documented by FastAPI's OpenAPI at `/docs`)

As planned, with names settled during the build. The as-built list (including `/api/query` for committee links and the two-step `/api/chat/narrative`) is in the README's API section.

---

## 7. "Tell me when something changes"

A **refresh** = re-running the ingest, intended **monthly** (GHCN updates daily, Storm Events monthly with a lag of about 3 months, HURDAT2 yearly in spring). After building, the ingest diffs the new snapshot against the previous one and stores:
rank moves (composite and per hazard, default window), new events per hub since the previous data-as-of, metric changes ≥ 5 %, coverage changes, and the window rolling forward.
Shown in a **What changed** view and at `/api/changes`. No email or push in v1.
For the demo there will be a real diff: the ingest supports `--as-of DATE`, so I'll build a snapshot cut at 2025-06-30 and then the current one. It will be clearly labeled as a simulated earlier refresh.

---

## 8. Guardrails (Sam)

Scope enforced by forced tool choice + `scope_note` with **server-written** refusals · read-only tools, no web access · Storm Events narratives never stored or sent · input ≤ 500 chars · ≤ 3 LLM calls per question · per-session and per-IP rate limits + a daily LLM-call budget (free tier) · shared access code (`ACCESS_CODE` env) · 429 → one short backoff, then a friendly "busy, try again in a minute" (SDK auto-retry capped so chat stays snappy).

---

## 9. Repository layout

```
config/    hubs.yaml (hubs, stations, zones, counties), methodology.yaml (versioned thresholds/weights)
ingest/    fetch.py, parse_*.py, build.py, diff.py, discover_zones.py, __main__.py (CLI)
core/      periods.py, hazards.py, coverage.py, ranking.py, explain.py, damage.py, grounding.py, store.py
agent/     llm.py, tools.py, state.py, loop.py, prompts.py
api/       main.py, routes.py, security.py (access code, rate limit)
web/       index.html, app.js, styles.css
data/      northline.sqlite, snapshot.json   (raw downloads in data/raw/, gitignored)
tests/     unit tests (no network, no key) incl. a tiny fixture DB
evals/     cases.yaml, run.py
deploy/    Dockerfile, docker-compose.yml, Caddyfile
```

As built, the core modules are `periods, geo, hazards, reporting, query, analysis, grounding, store` and the API is `main, security, chat`; see the README's Layout.

Stack: Python 3.12 (uv, locked), FastAPI, uvicorn, pydantic, PyYAML, httpx (ingest only), `google-genai==3.6.1` (Interactions API), pytest.

---

## 10. Milestones (thin vertical slices; checklist kept current)

- [x] **M0** Read the brief, explore the data sources, write this plan + DECISIONS.md. Approved 2026-12-03 with changes D17 (fixed normalization) and D18 (committee link).
- [x] **M1** Scaffold (uv, config files) + ingest → SQLite snapshot (41 s offline, 1.7 MB). Verified: per-hub coverage matches §1 (Miami winter 15/30, exactly at threshold; LA 30/30 via UCLA); Denver 2025 = 12 snow days, identical to an independent awk count on the raw file; hurricane passes match known storms (Ike, Harvey, Beryl; Katrina, Wilma, Irma; Helene for Atlanta). Verified 2026-12-03: a full fresh download from NOAA into an empty folder gives byte-identical input files and identical values for all 3,720 period metrics. The only differences are station IDs on the incomplete 2026 periods, which the M6 partial-evidence change now records.
- [x] **M2** core: metrics, coverage, ranking, explain, damage, grounding + unit tests (LA case, winter boundaries, winter-insufficient-not-reports-only, fixed normalization across filters, determinism, ties, weights, quoted comparisons pass grounding, dateline, damage parsing). **54 tests, 0.15 s, no network/key.** Mutation-checked: re-introducing blank-as-zero fails 4 tests; per-question normalization fails 2.
- [x] **M3** API deterministic endpoints + committee-link endpoint + API tests (70 tests total). Verified over HTTP with a real uvicorn server. A test caught a real bug: `/api/login` rejected every request (model defined inside the app factory).
- [x] **M4** Agent: `llm.py` (verify SDK details against installed source), tools, state, loop, `/api/chat`; tests with a fake LLM; live run of Dana's 5 questions Live browser check 2026-12-03: Dana's Q1–Q4 plus 'without heat' answered correctly after two fixes (D24 winter-season default; 60 s LLM timeout). Committee link reopens the identical result.
- [x] **M5** Web UI (incl. Copy link + refreshed-data banner). Hazard palette validated with the dataviz validator (blue/violet adjacency failed; fixed by stack order winter, flood, hurricane, heat). Screenshot review found and fixed: triple legend, mixed decimals, an unexplained "close" tag, noisy comparisons in the explain view, raw station IDs per day, mobile overflow (grid `min-width:auto`). Screenshots via headless Edge using committee links (Linux Chromium lacks system libraries; not installed to avoid sudo).
- [x] **M6** Change tracking: `ingest/diff.py` (D23), history carried forward, partial-period evidence kept for new events, snapshot ID includes code fingerprint (D22). Demo history = simulated 2025-06-30 refresh, labeled on the page. 84 tests.
- [x] **M7** Evals: `evals/cases.yaml` (12 cases, 18 questions) + `evals/run.py` (in-process API, throttled, stops on the first quota error with no retries). Live run 2026-12-03 on gemini-3.8-flash: **18/18 passed**, 0 grounding removals, 33 LLM calls, 3 identical repeat runs. Answers spot-checked against the endpoints that compute without the AI.
- [x] **M8** Dockerfile, compose (Caddy behind `deploy` profile), CSP headers, README. Verified 2026-12-03: `docker compose up` builds and serves the app on :8000 (health = healthy, same figures as local, LLM configured from .env at runtime); non-root, read-only filesystem, `.env` not in the image; Caddyfile validated with `caddy validate`.
- [x] **M10** Post-verification changes (2026-12-03): D25 zero-snow evidence rule (methodology 1.1.0, Miami only), D26 two-step answers + latency measurements. 94 tests. Evals rerun on the two-step path (web UI): 17/18 pass; the 1 failure was a check flaw (a substring match caught Miami's true '0.0 heat days'), fixed with a Dallas-specific regex and re-scored from the saved answer with no new calls.
- [x] **M11** D27 (2026-12-03): heavy-rain cross-check, reporting-change check (flags Miami flooding only, step 2015), labels everywhere incl. a guaranteed mention in answers; methodology 1.2.0; default rankings byte-identical. Two bugs found by the flood evals and fixed (empty summaries; half-specified period). Flood eval cases rerun: 4/4. 107 tests.
- [x] **M12** Feature freeze. Period schema requires start+end (0 correction rounds, was 3 of 4 runs on the flood follow-up). Full eval on the figures-first path, 2026-12-03: **18/18**, 0 fallback summaries, 32 LLM calls. Latency for data answers: figures median 10.0 s, full answer median 14.4 s (p90 33.2 s, max 42.4 s; the slow ones were free-tier stalls in the tool-choice step). 108 tests.
- [x] **M13** Wrap-up (2026-12-03): README (status, eval usage, Known limitations and next steps), DECISIONS D1–D28 in order (D28: paid tier and latency), this checklist closed except the deploy.
- [x] **M9** Deploy (2026-12-03): https://northline.dmitriyp.ru, own Compose project `northline` on 127.0.0.1:8010 behind the server's existing Cloudflare tunnel (Caddy kept as an alternative profile). Security headers moved into the app; wrong access codes limited per IP, client IP from `CF-Connecting-IP` (D29). Public check: no code / wrong code 401, right code 200 with a Secure cookie, Midwest winter question + flooding follow-up answered with model-written summaries (6.4 s / 3.0 s to figures), 11th wrong code 429 even with spoofed X-Forwarded-For. Other containers on the server untouched. 113 tests.
- [x] **M14** Layout fix (2026-12-03): the ranking's Hub column was forced onto one line, so Miami's notes pushed the score and hazard columns off-screen at every width (table 982 px in a 660 px pane at 1280). Notes now wrap under the name; per-hazard number columns hide when the table has under 600 px (container query); report-based detail views drop their empty station columns; shorter placeholder. Checked with screenshots of six views at 1440, 1280, 1024 and 390 px: no horizontal overflow anywhere.
- [x] **M15** Login field (2026-12-03): Edge's native password-reveal button hidden, so only our toggle shows; checked in Edge, Chromium and Firefox (typing, toggle both ways, Enter).
- [x] **M16** Usability fixes from user testing (D30): NOAA sources line, one plain data line, Data note badges linked to Methodology, hint text, hazard toggles, What changed summary + details, and the hub selector (deliberate feature-freeze exception). 118 tests; screenshots at 1440/390 px.

**Status: complete. All milestones done; deployed at https://northline.dmitriyp.ru.** (M9 is numbered before M10–M13 because it was planned first and done last.)

Each milestone ends with a run of the tests, a real start of the server where relevant, and a git commit.

## 11. Deliberately not building

Forecasting (Dana: "not now"), voice, cost modelling or Northline loss data (none exists), recommendations ("invest here"), email/push alerts, user accounts, charts beyond the per-hub stacked bars, CSV export (only if it turns out nearly free), more hazards (hail, tornado, wind), sub-county precision, inflation-adjusting damage, portal integration (the API is the integration point).
