# Decision log

Running log of decisions, D1–D30 in order. Format: **Decision** · Options considered · Why · What we'd ask the customer.
Settled inputs (customer answers, decisions made before the build) are listed at the end for reference.
Thresholds and weights live in `config/methodology.yaml` (versioned) and are served at `/api/methodology`.

---

### D1. GHCN source: NCEI per-station files primary, AWS mirror fallback
- **Options:** AWS Open Data per-station CSVs (fast, ~3 s each); NCEI per-station CSVs (8–80 s each); AWS per-year files (current but ~150 MB each).
- **Why:** measured on 2026-12-02, the AWS per-station files were **last modified 2025-02-09**, with no data after early Feb 2025. NCEI was current to 2026-11-22. Using the mirror would have given silently wrong "last year" answers. Ingest is offline, so NCEI's slowness costs nothing at question time. The ingest stamps "data as of" from each station's last observation and warns on staleness.
- **Ask:** none. Operational note for IT: the refresh job tolerates a slow or unavailable NCEI by retrying and falling back.

### D2. History window: 1996–2025 (30 complete years); winters 1996–97 → 2025–26 (30 seasons)
- **Options:** longer GHCN history (back to the 1940s) for station metrics only; a rolling recent window (e.g. 20 years).
- **Why:** Storm Events coverage of all event types starts in 1996, and HURDAT2 currently ends with the 2025 season. One window for every hazard keeps the composite comparable. 30 years is a standard climate-normal length. Partial 2026 data is shown when asked, labeled partial, and kept out of default rankings.
- **Ask:** would they prefer a recent-years view (e.g. last 10) as the default, to reflect a changing climate?

### D3. Missing data: coverage threshold 90 % per period, 50 % of periods per window, station fallbacks
- **Options:** treat blanks as zero (last year's spreadsheet); impute; drop the hub; fall back to a nearby station.
- **Why:** blanks-as-zero made LA "safest for snow". A period counts only if ≥ 90 % of its days have a valid, quality-passed value from one station. Each hub has an ordered station list. The airport comes first; fallbacks were chosen by measured coverage of the gap years (Denver Central Park, UCLA, Jonesboro, Memphis WFO, U of MN St Paul, Kent, Miami NWSFO). Stations are never mixed within a period, and the station used is recorded per period. Window averages need ≥ 50 % valid periods. Answers always show "based on N of 30".
- **Result:** every hub has ≥ 15 of 30 valid winters. **Miami is exactly at the 50 % threshold (15/30)**, so its winter figure is shown with "based on 15 of 30 winters". Raising the threshold would drop Miami from winter rankings.
- **Ask:** is a station up to ~20 km from the airport acceptable as a stand-in for a hub's weather?

### D4. Winter definition: snow ≥ 1.0 in at the station, or a winter storm / blizzard / ice storm / heavy snow report for the hub's zone
- **Options:** snowfall only; snow depth; cold-temperature days; Storm Events only.
- **Why:** snowfall alone misses ice storms, which hurt southern hubs (Dallas, Memphis, Atlanta). Reports alone depend on NWS reporting practice. The union of distinct days is explainable in one sentence. "Snow days" (station only) is kept as its own sub-metric so "how many snow days did Denver have in 2025" has exactly one answer. 1.0 in is a common operational "plowable" threshold.
- **Known limitation:** 1990s reports were sometimes filed across all of a forecast office's zones (e.g. 3 Winter Storm reports for downtown LA's zone in 1996–97, probably mountain snow). We don't read narratives (D15), so these count as filed: 0.1 winter days/yr for LA, each traceable to an event id.
- **Ask:** at what snowfall does a hub actually slow down? Should extreme cold (e.g. Dallas, Feb 2021) count as winter?

### D5. Hurricane definition: storm centre within 100 miles at ≥ 34 kt, counted once per storm, Atlantic + NE Pacific
- **Options:** 50 mi (only 6 storms each for Miami and Houston in 30 years, too sparse); Storm Events hurricane reports (zone-based, inconsistent); landfall counts.
- **Why:** 100 mi roughly matches the extent of tropical-storm-force winds and gives a usable sample (Miami 17, Houston 13 in 1996–2025). Distance uses track segments, not just 6-hourly points, with dateline handling. NE Pacific is included so LA isn't zero by construction (Hilary 2023 had become post-tropical before reaching LA; under this definition it doesn't count, and its rain appears in flooding).
- **Edge cases:** Harvey 2017 counts for Houston at 99 mi; Cindy 2017 and Alex 2022 at 100 mi. Shown in the evidence list with their distance.
- **Ask:** is 100 miles the right "affects the hub" distance for their operations?

### D6. Flood definition: days on which a Flood / Flash Flood (county) or Coastal Flood (zone) report began
- **Options:** radius around the hub using report lat/lon; heavy-rain days from the station (≥ 2 in).
- **Why:** lat/lon is missing on ~100 % of flood reports before 2005, so a radius would undercount early years. County coding is complete and stable (Miami-Dade = 086 throughout). Counting the begin day avoids multi-day river floods inflating counts.
- **Known limitation:** counties differ in size (LA County includes mountains and desert). Stated on the methodology page.
- **Ask:** do they care about river flooding of access routes, or only flooding at the site?

### D7. Heat definition: max temperature ≥ 100 °F at the station
- **Options:** ≥ 95 °F; heat index; Storm Events heat reports.
- **Why:** at 95 °F Dallas has 66 days/yr and Houston 54, which is ordinary Texas summer, not severe weather. At 100 °F, Dallas has 23/yr, 2.5× the next hub: clear and explainable (it's why Dallas ranks high). Heat reports are filed inconsistently between NWS offices. Limitation: humidity (Miami/Houston) isn't captured.
- **Ask:** do they track heat impact on staff or equipment, and at what temperature?

### D8. Forecast-zone mapping is explicit and time-aware
- **Options:** match zone names by regex; current zone–county correlation file.
- **Why:** zones are renumbered and split over time (Cook 2020, Harris 2018, LA 2022, Seattle three times; one year spells "CENRTRAL COOK", so names aren't reliable keys), and LA County zones include mountains. Name matching would count San Gabriel snowstorms as "Los Angeles". `config/hubs.yaml` lists `(state, zone, valid years)` per hub = the lowland zone(s) covering the hub city's home county. `ingest/discover_zones.py` makes it auditable. The ingest flags any hub-year with zero zone reports as a possible mapping gap.
- **Gap warnings reviewed (first build, 2026-12-03):** 23 hub-years with zero zone reports. 13 are Los Angeles (its lowland zone gets ~1 report/yr). The rest are scattered single years in zones mapped continuously (e.g. Hennepin 2015 and 2017 have no reports at all in the raw files), so these are real, not mapping errors. The audit also showed TX-Z163 "HOUSTON" is Houston *County*: name matching would have been wrong.
- **Known bias:** some hubs map to several zones (Miami, Chicago post-2020), others to one. Counting *distinct days*, not reports, limits that.
- **Ask:** confirm each hub's county (e.g. is the Kansas City hub in Jackson County, or near the airport in Platte?).

### D9. Scoring: frequency, normalized per hazard to the worst Northline hub, equal weights by default
- **Options:** sum raw days (heat swamps hurricanes); average rank (loses magnitude); z-scores (hard to explain); winter weighted ×2 by default.
- **Why:** "100 = the most-affected Northline hub for this hazard" is explainable to a committee and shows *why* A is above B: each hazard's contribution is a visible segment of the bar. The customer is split on winter weight, so the default is neutral and stated, and Marcus can say "weight winter double" (shown as a chip). The winter-only ranking already answers "winter is what kills us". Ties break by score (rounded to 0.1), then name.
- **Ask:** settle default weights with Dana and Marcus. Does winter matter twice as much?

### D10. Reported damage shown separately, never in the score
- **Why:** Priya asked "frequency or cost?", and Marcus said there's no per-hub cost data. Storm Events `DAMAGE_PROPERTY` is all property in the county/zone, often blank, nominal dollars, so it's labeled as such. Blank = unknown (never 0), and the count of unestimated events is shown.

### D11. Evidence, not recommendation
- **Why:** the service ranks and explains. "Should we invest in Miami?" gets a fixed server-written line ("that's a decision for the committee") plus the evidence. Investment depends on things we don't see (capacity, lease, revenue), and a tool that recommends would be shouted at like the people it replaces.
- **Ask:** would a structured "evidence pack per hub" for the committee be useful?

### D12. "Tell me when something changes" = monthly refresh + diff view
- **Options:** email/push alerts; per-user watch lists.
- **Why:** the sources update monthly at best (Storm Events lags ~3 months, HURDAT2 yearly). A diff per refresh (rank moves, new events, metric changes ≥ 5 %, coverage changes, window roll-forward) in a What changed view + `/api/changes` gives Rob what he asked for without accounts or notification infrastructure. Push can be added in the portal later.
- **Ask:** which changes would they act on? Who should be told?

### D13. Follow-ups via a structured query state, canonicalized server-side
- **Why:** "ok, and without heat?" must re-run *the same* ranking minus heat. The session stores `QueryState`. The model emits full new tool arguments, the server canonicalizes them (defaults, sorted lists, expanded regions) and shows what changed. Canonicalization also makes Priya's repeated question produce identical arguments even if the model phrases them differently.

### D14. LLM integration: Gemini Interactions API, manual tool loop, forced tool choice, no temperature
- **Options:** `generate_content` with automatic function calling; Interactions API.
- **Why:** Google's current docs (read 2026-12-02) call the Interactions API GA and "recommended for all new projects", and `generate_content` legacy. SDK pinned at `google-genai==3.6.1` (latest on PyPI, 2026-11-18). A manual loop is where the iteration cap, read-only dispatch and argument validation live. Docs state Gemini 3.6+ **ignores** custom temperature/top_p/top_k and says to remove them, so none is set; reproducibility comes from the deterministic core. `thinking_level: "low"` for speed (default is medium). `previous_interaction_id` is used only within one question's tool loop. Conversation memory is our own `QueryState`, so the provider isn't the source of truth (switching providers = changing `agent/llm.py`).
- **Tier:** built and evaluated on the free tier, where Google may use prompts to improve its products (acceptable for questions about public weather data). Production runs on the paid tier: no training use (D28).

### D15. Deterministic refusals
- **Why:** off-topic, forecasting, non-hub locations and override attempts route to `scope_note(reason)`, and the **server** writes the refusal text. The model can't be argued into writing a poem, because it never gets a free-text turn when it declines. Data answers can't be "pretend Dallas is safest": rankings come from tools, and the narrative is grounding-checked.

### D16. Storage: SQLite
- **Why:** the data is small (few MB) and read-mostly, the standard library handles it, it's a single file to commit and ship, and queries are simple aggregates over ~10⁴ rows. DuckDB would only matter for much larger analytical scans. Nothing found that justifies switching.

### D17. Fixed normalization: each hazard is scored against the worst of all 12 hubs (user change, 2026-12-03)
- **Options:** normalize to the worst hub *in the current question* (original plan); fixed against all 12.
- **Why:** with per-question normalization the same hub got a different score for "Midwest in winter" than for "all hubs in winter", which is the "different answer depending on how you ask" problem Priya raised. Now a hub's per-hazard score for a given window is the same in every view, and filters only change which hubs are listed. The baseline is per time window (a single winter is compared with all 12 hubs in that same winter). Hubs with insufficient data for a hazard are excluded from the baseline and listed as not ranked. Covered by a test: Midwest-only and all-hub rankings give identical scores for the Midwest hubs.

### D18. Committee link: shareable, LLM-free, snapshot-stamped (user change, 2026-12-03)
- **What:** every answer's evidence panel has **Copy link**. The link encodes the canonical query + the snapshot ID. Opening it renders from the deterministic endpoint, with no LLM call, so Priya gets the identical list in front of the committee. If the live snapshot is newer than the link's, a banner says "Data refreshed since this link was created" and links to What changed.
- **Options:** store answers server-side by ID; keep every old snapshot so old links reproduce exactly.
- **Why:** the query-in-URL approach needs no storage and no accounts and works inside a portal. Keeping old snapshots would reproduce old numbers exactly but adds storage and versioning. The banner makes the change visible and links to the diff, which is enough for v1.
- **Ask:** do they need an old link to show the *old* numbers (audit trail), or is "current numbers + refresh notice" right?

### D19. Winter season with insufficient snow data is insufficient, never "reports only" (user question, 2026-12-03)
- **Why:** if missing station data quietly fell back to storm reports, winter counts would drop exactly in the unmeasured seasons: blank-as-zero in a quieter form. A winter-day value requires sufficient snow coverage for the period. Test: a season with storm reports but < 90 % snow coverage → insufficient.

### D20. Comparisons are computed in core, not by the model (user question, 2026-12-03)
- **Why:** a narrative like "2.5× the next hub" must pass the grounding check. `rank_hubs` and `explain_hub` return, per hazard and for the composite, the ratio and difference to the next-ranked hub and to the median of all 12, pre-rounded as they'd be quoted. The prompt tells the model to quote these fields and never derive numbers. Test: a quoted tool ratio passes; a model-made ratio is stripped.

### D21. Show when adjacent ranks are too close to matter (2026-12-03)
- **Finding:** on the real data, the default all-hazard top three are within 0.7 points (Houston 49.1, Dallas 48.5, Miami 48.4 of 100). The order is deterministic but rests on methodology choices (thresholds, radius, equal weights).
- **Decision:** when two adjacent hubs differ by < 2 points, the evidence panel marks them "close", and the narrative can quote the precomputed difference. This guards against a committee reading #1 vs #3 as a real gap.
- **Ask:** is a "close" band useful, or would they rather see tiers (high / medium / low)?

## D22. Snapshot ID covers data, config, cutoff and computing code (2026-12-03)
The snapshot ID is `<station data date>-<hash>`, where the hash covers the config, every raw input file, the as-of cutoff
and the source of the modules that compute the numbers (`core/hazards.py`, `geo.py`, `periods.py`, `ingest/parse.py`,
`ingest/build.py`). So a committee link (D18) flags "data refreshed" whenever its figures *could* differ, including after
a bug fix in the hazard rules, not only after new NOAA data. Changes to ranking/presentation code (`core/analysis.py`)
are covered by the methodology version instead.

## D23. What changed: how the diff works and the demo history (2026-12-03)
`python -m ingest build` diffs the new snapshot against the one it replaces, using the same deterministic core as the
answers, and stores the result (plus all earlier history) in the new snapshot's `changes` table. Recorded per refresh:
the comparison header, window roll-forward, methodology version, coverage (a hub entering or leaving a ranking, or the
number of *missing* periods changing; the window simply growing is not news), rank moves in the default overall and
per-hazard rankings, per-hazard averages moving at least 5%, and new hazard days/passes dated after the previous
snapshot's data cut-off. New events include the current, incomplete year: such periods never get a value (they are
insufficient until complete) but keep their dated evidence so this view can list them.

There has only been one real build so far, so the committed history comes from a **simulated earlier refresh**: the same
raw files cut at 2025-06-30 (`--as-of 2025-06-30 --note "simulated earlier refresh: ..."`), then the current build on top.
The note is stored with that snapshot and shown in a warning box on the page, so nobody mistakes it for a real past
release. Most of its 12 rank moves are one effect: Miami's winter coverage reaches 15 of 30 when winter 2025-26 is added
(D3), Miami enters the overall ranking at #3, and everyone below moves down one place.

## D24. A winter-only question defaults to winter seasons (2026-12-03)
Found in the live check: for "Which Midwest hubs get hit worst in winter?" the model left out the period type, and the
default (calendar years) produced "13.9 winter days per year, 28 of 30 years". That number is right, but it's in the
wrong unit for a winter question: a calendar year splits each winter in two. The fix is deterministic, in
`canonicalize`: a ranking or damage query whose only hazard is winter defaults to Nov–Mar seasons. An explicit
`kind: "year"` is still honored. The tool description says the same, so the model and the code agree.

## D25. Missing snow data counts as zero only on evidence that it doesn't snow (2026-12-03, methodology 1.1.0)
Problem: Miami's airport station has never reported snowfall, and its backup covers only some winters. Under D3 Miami
had data for just 15 of 30 winters, so it dropped out of any recent-window ranking ("data for 2 of 10 years").
That's confusing for the committee. Scoring missing winters as zero by default would be the blanks-as-zero mistake
(Rob's LA case) again. Both options were rejected in favor of an **evidence rule** (decided by the user):

Missing snowfall data for a complete period counts as **zero** only if **all** of these hold, checked over the whole
data window at build time (`core/hazards.py: apply_zero_snow_evidence`):
1. every quality-checked snowfall reading from any of the hub's stations is 0 (a single trace disqualifies);
2. at least one winter was fully recorded (so the zeros are a record, not an empty file: Rob's LA case, where the
   station has no snowfall readings at all, stays insufficient);
3. the hub's forecast zones have no Winter Storm, Ice Storm, Blizzard or Heavy Snow reports.

Affected periods (snow days and winter, years and seasons) get value 0 with `basis = zero_by_evidence` and the label
"No snowfall recorded and no winter reports in 30 years; treated as zero". The label appears in the ranking row, the
"why" view, the hub detail table (each such period tagged "0 (treated as zero)"), the answer data the model quotes, and
the Methodology page, which shows the evidence counts. Incomplete periods are never filled.

**Who qualifies (snapshot 20261121-299d2dad): Miami only.** 9,556 snowfall readings, all zero; 15 of 30 winters fully
recorded; no winter reports. Los Angeles also never recorded snowfall but has 3 winter reports in its zone, so it does
not qualify (it doesn't need to: its backup station covers 30 of 30 winters). Every other hub recorded real snow.

**Effect:** the default 30-year rankings (overall, winter, without heat) do not change: Miami's winter average was
already 0 over its 15 recorded winters. In windows where Miami had fewer than half its winters recorded, it is now
ranked instead of dropped. Last 10 years overall: Miami enters at #1 (50.0), on hurricanes (0.7 passes/yr) and
flooding (13.8 flood days/yr, both #1 of 12), and everyone else moves down one place. Last 10 winters, winter only:
Miami enters at #12 with 0. Older snapshots (no `basis` column) are read as all-observed, so the diff and old shared
links keep working. What changed records the methodology change and names the rule.

## D26. Latency: figures first, summary second (2026-12-03)
Measured on gemini-3.8-flash, free tier, Dana's five questions:
- One-step (tool choice + summary in one response): **typical 9–11 s, worst 42 s** (eval run: median 12.6 s,
  range 3.5–28.6 s; one earlier 30.8 s timeout).
- Where the time goes: two LLM calls of **3.5–7 s each, with occasional free-tier stalls (one tool choice took 37 s)**.
  Our own computation is **0.02 s**. Grounding and envelope: milliseconds. Output is tiny (11–47 tokens to choose a
  tool, 55–195 for the summary) and the model reports 0 thinking tokens at `low`, so the time is per-call service
  latency, not generation. A bare "reply OK" call takes 3.3–4.2 s: that is the floor per call.
- **Lower thinking:** `low` is the lowest level this model accepts (`minimal` is rejected with HTTP 400), and it
  already uses no thinking tokens. Not a lever. (Made configurable per step: `LLM_THINKING_CHOOSE/WRITE`.)
- **Smaller prompt:** a paired, interleaved test of tool choice with the full prompt (10k chars) vs. a stripped one
  (3k chars, no descriptions): median 7.4 s vs 9.4 s, i.e. **no gain**, and the stripped prompt **got Denver wrong**
  (dropped "last year" = 2025). The summary step took the same time with 3.6k and 12k input tokens. Not a lever.
- **What we did instead:** the web UI asks in two steps (`two_step: true`). `/api/chat` returns as soon as the tool
  has run (one LLM call), so the evidence panel fills, and `/api/chat/narrative` then writes the summary over the
  exact same results, with the same grounding check. A single-use token means a summary for an old question can
  never land under a newer one. Measured: **figures on screen typically 8–10 s (3.0–13.2 s), summary about 4–5 s
  later (7.2–17.8 s)**. The chat shows a spinner with elapsed seconds ("Working on it: choosing the right data"),
  then "Figures ready on the right. Writing the summary", and after 20 s it says the AI service is slow.
  The one-step API stays for evals and API clients.
- Request timeout raised to 60 s (D24 follow-up). Remaining lever, not taken: a paid tier or a different model, which
  is an outward-facing cost decision.

## D27. Reporting-change check, heavy-rain cross-check, Miami flood label (2026-12-03, methodology 1.2.0)
**Finding.** Miami's flood days went from 2.0 a year (1996–2015) to 13.8 (2016–2025) while days with 2 in or more of
rain at the airport stayed flat (6.5 vs 6.7). The jump is a step in 2015 and is reporting, not weather. The Miami NWS
office began filing Coastal Flood reports for king tides (2 reports in 2007–2014, 36 in 2015, all Aug–Nov) and
recording rain-driven street flooding as "Flood" (1 report in 1996–2014, about 10 a year since; only 2 of 104 mention
tides). Every other hub changed by 0.4–1.8× between the periods; Miami by 11.4×. Before 2015 Miami ranked #10 of 12 for
flooding; over 30 years it is #2. Its #3 overall holds without flooding (#4), on hurricanes.

**Decision (user).** Keep the published counts in the score. Rejected: a 1996–2014 view, and counting Flash Flood only
(Flash Flood also rose 2.4×, so it isn't clean either). Instead:
1. **Label.** A flagged figure carries the tag "Reporting changed in 2015; see Methodology" wherever it appears:
   ranking row, why view, hub view, the data the AI writes from, and the Methodology page (with the computed detail,
   including the rank before the step). The answer always mentions it: the prompt asks for it, and if the written
   summary doesn't, the code appends a fixed sentence built only from the result fields, so grounding passes.
2. **Heavy-rain days** (at least 2.0 in of rain at the station, same coverage and fallback rules as other station
   metrics) for every hub, shown next to flood days in the hub view and the why view. Not scored.
3. **General check, not a hand label** (`core/reporting.py`, every build): split the default window into two equal
   halves (1996–2010, 2011–2025); flag a hub-hazard when reported days in the later half are more than 3× the earlier
   half while heavy-rain days changed by less than 30%. Added guard (mine): at least 10 reported days in the later
   half, so a handful of reports can't make a "trend". The step year is the best two-level (least-squares) split,
   with at least 3 years on each side. My first version picked the split with the largest gap in means; it said 2019
   because Miami's peak years come later, and was replaced. New and cleared flags appear in What changed. The
   explanation of *why* (the office's reporting practice) comes from my analysis, not from the build. It is kept in
   `methodology.yaml: reporting_change.known_causes` and shown only while the check flags that hub and hazard.
   Applied to flooding, the hazard heavy rain can cross-check. Winter reports would need a snow-days cross-check; not
   added.

**Result (snapshot 20261121-47fb577e).** Flags: **Miami flooding only**. Reports ×10.2 (1.1 → 10.9 flood days a year
between halves) while heavy-rain days rose 18% (6.0 → 7.1). Step 2015 (1.2 a year before, 14.2 after); #10 of 12
before 2015. All default rankings are byte-identical to before.

**Found while verifying D27 (same day):**
- *Empty summaries.* My first prompt rule ("quote heavy-rain days when flooding is discussed") made the model ask for
  another tool during the write step whenever a ranking had no heavy-rain data (status `requires_action`). Two flood
  answers silently fell back to the one-line summary, and the evals still passed them. Fixes: flood rankings carry each
  hub's heavy-rain days; the rule says quote them only when present; the cause is logged by name. The evals now
  **fail** any answer whose summary fell back (`tests/test_evals.py`).
- *Half-specified period.* After the D24 winter-season default, the follow-up "And for flooding instead?" made the
  model send `{kind: year, start: 1996}` with no end, which the canonicalizer reads as one period: it answered for
  1996 only. At the tool boundary a period now needs both start and end. The error triggers the existing correction
  round (one extra call; seen live). The REST API keeps "start only = one period" for people. That eval turn now
  checks the period.
- *Schema instead of correction (feature freeze, 2026-12-03).* The tool schema now requires `kind`, `start` and
  `end` whenever a period is given (leaving the period out still means the default window). Before: the follow-up
  "And for flooding instead?" sent a start without an end in 3 of 4 live runs after D24 (two silently answered for
  1996 only, one needed a correction call); no other question ever did (0 of 14 in a replay). After: full eval on the
  figures-first path, **0 correction rounds in 14 data answers**, and that follow-up sends 1996–2025 on its first
  call. The tool-boundary check stays as a backstop.

## D28. Paid tier for the Gemini key; figures first stays (2026-12-03, feature freeze)
**Decision (user).** The API key's project moves to the paid tier. No model change (feature freeze). Reason:
latency, and the paid tier's data terms (prompts not used for training).

**Free-tier baseline** (gemini-3.8-flash, full eval on the figures-first path, run `20261203-030342`, 14 data answers):
figures on screen **median 10.0 s, worst 36.8 s**; full answer with summary **median 14.4 s, p90 33.2 s, worst
42.4 s**. Our computation is 0.02 s; the rest is the AI service (D26). The slow answers came from the
tool-choice call and clustered at the end of the run (the same Midwest question took 22 s at the start, 25–42 s at
the end): free-tier variance.

**Paid-tier measurement (2026-12-03, 12 calls, `evals/results/latency-paid-*.json`).** The same six questions as the
free-tier baseline (Dana's Q1–Q4, the all-hubs ranking, and the flood follow-up), on the figures-first path:

| | Free tier, run `20261203-030342` | Paid tier |
|---|---|---|
| Figures on screen, median / worst | 5.5 s / 17.9 s | 4.5 s / 21.1 s |
| Full answer, median / worst | 9.6 s / 22.4 s | 9.4 s / 26.6 s |

Medians are within normal variation and the worst case is no better: the first question of the run took 21 s on
the paid tier too. **Not clearly faster.**

**Decision (user's rule).** Keep the paid tier for its data terms; **the figures-first UI (D26) stays the latency
mitigation**. No model change (feature freeze).

**Found in this run, then fixed (bug fix, allowed in the freeze):** the flood follow-up's summary fell back to the
deterministic one-liner. The summary call set `tool_choice: "none"`, yet Gemini returned a tool call
(`requires_action`: a rerun of the flood ranking it had just received). The figures were correct and complete. Seen
in 1 of 6 answers here, 0 of 14 in the previous full eval.
- **Fix:** the summary call sends **no tool declarations** (and no `tool_choice`), so a tool call isn't possible.
  It still continues the same interaction, so the model writes over the exact results it chose. Unit test:
  `test_gemini_summary_call_sends_no_tools`.
- **Live check:** the follow-up cases (Midwest winter → flooding; rank all → without heat → winter double → last ten
  years): 6 of 6 pass, all summaries written by the model, 12 calls.
- **Full eval after the fix** (run `20261203-035458`, paid tier, 32 calls): **18 of 18, 0 fallback summaries, 0
  correction rounds.** The summary step's median time is 4.6 s, as before. This run was slower overall (figures
  median 12.9 s, worst 42.7 s; full answer median 20.2 s, worst 47.4 s) because of the first, tool-choice call,
  which the fix doesn't touch: a single-call refusal took 38 s. That's the service variance described above, and
  the reason figures-first stays.

**Rule agreed in advance:** if the paid tier isn't clearly faster, the figures-first UI (D26) stays the mitigation:
the evidence panel fills after one call and the summary follows. `LLM_DAILY_BUDGET` (400 calls/day) stays as a cost
cap on the paid tier.

## D29. Deployment: Cloudflare tunnel, headers in the app, per-IP limits on access codes (2026-12-03)
**Setup (user).** Shared Ubuntu server with other services; their containers aren't touched. Own Compose project
`northline` on **127.0.0.1:8010** (port 8000 is taken). The server's existing dashboard-managed `cloudflared` publishes
`northline.dmitriyp.ru` → `http://localhost:8010`; no Caddy, no extra tunnel container. Code copied with rsync, never
`.env` or raw downloads. `.env` on the server was created with placeholders and filled in by the user.

**Security headers move into the app.** Caddy used to add the CSP and the other headers; the tunnel doesn't. A
middleware now sets them on every response, so they hold behind any proxy. The FastAPI `/docs` page is exempt from
the CSP because it loads Swagger from a CDN. Checked: the page renders under the CSP.

**Wrong access codes are limited per IP (user request).** Before this there was no limit at all. Wrong codes are
counted per IP on `/api/login` and on the `x-access-code` header. Requests that present no code don't count, so
opening the page before logging in can't lock anyone out.
- **First version:** 10 wrong codes per 10 minutes, then 429 until the window passed (up to 10 minutes).
- **Loosened the same day (user):** reviewers may share one office IP, so one person's typos shouldn't lock everyone
  out. Now **30 wrong codes within 10 minutes lock that IP for 2 minutes**.
- **While locked:** every code attempt gets 429, "Too many attempts. Please wait N min and try again.", with
  `Retry-After`, the right code included; otherwise guessing could carry on through the lockout. The lockout resets
  the count, so afterwards one typo doesn't re-lock.
- **Why 30 / 2 minutes is still enough:** at most about 30 guesses every 2 minutes per IP.
- **Tests:** the limits are tested in unit tests, not against the public URL.

**Login page usability (user).**
- **Show/hide toggle:** an eye button on the code field. It's a real `<button>`, so Tab and Space/Enter work; its
  `aria-label` switches between "Show access code" and "Hide access code", with `aria-pressed`.
- **Spaces:** surrounding spaces are trimmed in the browser and on the server (login and header).
- **Enter:** submits the form.
- **Checked in Edge, by keyboard only:** the toggle, then a padded code submitted with Enter.
- **One eye icon only:** Edge adds its own reveal button to password fields while you type, which made two eye icons.
  It's hidden with `::-ms-reveal` / `::-ms-clear { display: none }`. Checked in Edge 158, Chromium 159 and Firefox 159
  with screenshots while typing and after toggling: one icon each. A control run against the old CSS showed both.

**Stale JavaScript after a deploy (found while verifying the login page).** The public page had the new HTML but old
behaviour: Cloudflare's edge was serving the previous `/static/app.js` from its cache (`cf-cache-status: HIT`,
4-hour TTL), while the server had the new file. Fix: the page links `app.js`, `styles.css` and the icon with a
content hash (`?v=…`), so every deploy gets new URLs no cache has seen; the page itself is sent with `no-cache`.
Test: `test_page_links_assets_by_content_hash_and_is_not_cached`.

**The client IP comes from `CF-Connecting-IP`, not `X-Forwarded-For` (found while adding the limit).** uvicorn runs
with `--forwarded-allow-ips *` and then takes the *leftmost* `X-Forwarded-For` entry. Through Cloudflare the caller
controls that entry, so a fresh fake IP per request would have dodged any per-IP limit. Cloudflare sets
`CF-Connecting-IP` itself, and the app port is bound to 127.0.0.1, so only the tunnel can reach the app with that
header. It's configurable (`CLIENT_IP_HEADER`); the Caddy alternative must set it empty. The same IP now keys the
chat rate limit, which used the caller-chosen session ID before.

**Public check (2026-12-03, from outside):**
- `/health` 200; page 200 with CSP and HSTS.
- `/api/meta` 401 with no code and 401 with a wrong code. Wrong login 401; right login 200 with a Secure, HttpOnly
  cookie.
- "Which Midwest hubs get hit worst in winter?": winter seasons 1996–2025; Minneapolis 100, Chicago 85.8, Columbus
  62.5, Kansas City 48.8. Figures in 6.4 s; summary written by the model.
- Follow-up "And for flooding instead?": flooding, Midwest kept, 1996–2025, Chicago first. Figures in 3.0 s; summary
  written by the model.
- Lockout (first version, 10 per 10 min): 8 more wrong codes, each with a different fake `X-Forwarded-For`. The
  11th wrong attempt got 429, the right code was refused while locked, and `/health` stayed open. Not repeated for
  the loosened limit: that's covered by unit tests.

## D30. Usability fixes from user testing, including the hub selector as a deliberate exception to the feature freeze (2026-12-03)
**Decision (user, after testing the service as a user).** UI and wording only; methodology, scores and the API's
numbers are unchanged. The hub selector is new functionality, added despite the feature freeze because testing showed
it's needed.

1. **Sources.** The footer now reads "Sources (all NOAA): GHCN-Daily station data · Storm Events reports · HURDAT2
   hurricane tracks", so it no longer seems to contradict "answers come from NOAA". The Methodology link left the
   footer (it has its own tab); the Methodology page's heading is "Sources (all NOAA)".
2. **Data date shown once, in plain words.** The header no longer repeats data dates, methodology and snapshot. The
   footer under the evidence says "Data: 1996–2025 · updated 3 Dec 2026 · Methodology v1.2.0".
   - "Updated" is the date the published snapshot last changed. No NOAA fetch date is recorded, and showing one
     date for all sources would wrongly suggest they're all current to it.
   - Per-source end dates (stations, storm reports, hurricane season) are in a tooltip and in a new Methodology
     section, "Data dates and snapshot".
   - The snapshot ID left the visible UI. It stays in shared links, on the Methodology page and in the API.
   - The refreshed-link banner and What changed no longer show IDs: refreshes are named by type and date.
3. **Data notes.** Every extra label on a hub is now a consistent "Data note" badge with one plain line, linking to
   the Methodology section that explains it (Scoring, Missing data or Reporting changes). The wording follows the
   actual rules:
   - Reporting change: "Flood reports rose from 2015 because of how they're recorded; heavy rain barely changed."
     I wrote "barely changed", not the suggested "didn't change", because heavy-rain days rose 18%.
   - Zero by evidence: "No snowfall recorded and no winter-storm reports in 30 years; winters without station data
     count as zero." Only the 15 unrecorded winters are counted as zero, not every year.
   - Partial coverage: "Winter: data for 27 of 30 years; the missing years are left out, not counted as zero."
   - Close scores: "Very close to the next hub (0.6 points); effectively tied." The Methodology page's Scoring
     section now explains the 2-point rule.
   Used in the ranking, the Why view and the hub view.
4. **Hint text.** "Refine the last answer, e.g. 'ok, and without heat?'"
5. **Hazard toggles.** All four hazards are always shown. Active ones are filled; removed ones are greyed out and
   dashed ("+ Heat") and can be clicked to add back. The last active one can't be removed (it says so). No AI call:
   the same deterministic endpoint as before, with the chat kept in sync.
6. **What changed.**
   - A one-line purpose at the top: "Shows what moved after each monthly data refresh, so you can see when a hub's
     picture changes."
   - Each refresh is named by type and date, and leads with a computed summary, rank moves first (e.g. "9 hubs
     changed overall rank · 3 moves in single-hazard rankings · 240 new event days · 2 coverage changes"). The full
     list is behind "Show details".
   - The simulated-refresh note stays.
7. **Hub selector (feature-freeze exception).** "All hubs / Midwest / Choose hubs…", next to the chips.
   - "Choose hubs…" opens 12 checkboxes (a bottom sheet on phones).
   - It uses the deterministic endpoint (no AI call) and syncs the query into the chat, even before the first question, so "and without heat?" keeps
     the chosen hubs (unit test: `test_hub_selector_choice_reaches_the_next_follow_up`).
   - Scores stay relative to all 12 hubs (D17); the popover says so and the test checks it.

**Checked:** 118 unit tests pass. Screenshots in Edge at 1440 and 390 px of the ranking with Data notes, the hazard
toggles (removed, added back, last-one guard, keyboard), the hub selector (Midwest, three chosen hubs, the popover)
and What changed (summary and details). The six-view check at 1440/1280/1024/390 shows no sideways overflow. Found
and fixed on the way:
- On phones the hub popover ran off the screen; it's now a bottom sheet.
- The Data notes wrapped into narrow columns; the text now wraps under the badge, and the Hub column is wider.
- A removed hazard showed both "+" and an empty dot; the dot is gone.

**"Very close" follows the list being shown (user, same day).** When hubs are filtered, the "very close to the next
hub" note compares neighbours in the list being shown, so it can change with the filter; the scores never do. Kept
that way: the note describes the order on screen.

---

## Settled inputs (from the customer and the brief)
12 hubs (Atlanta is the 12th), city level · Midwest = Chicago, Minneapolis, Kansas City, Columbus · "last year" = calendar year; winter = Nov–Mar as one season · hazards: winter, hurricanes, flooding, heat · rank on frequency, losses shown separately · no internal closure data · forecasting and voice out of scope · Python 3.12 / FastAPI / Gemini / SQLite · offline-first snapshot · deploy via Docker + Caddy, deployment itself confirmed separately.
