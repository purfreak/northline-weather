/* Northline hub weather risk: thin client over the JSON API. No build step, no dependencies.
   Every number shown here comes from the API's deterministic results; text is inserted with
   textContent only (model output and data can never inject markup). */
"use strict";

const HZ_ORDER = ["winter", "flood", "hurricane", "heat"];   // validated stack order (see styles.css)
const HZ_COLOR = { winter: "var(--winter)", flood: "var(--flood)", hurricane: "var(--hurricane)", heat: "var(--heat)" };
const SUGGESTIONS = [
  ["Which Midwest hubs get hit worst in winter?", "Winter seasons (Nov–Mar), 1996–2025"],
  ["Miami against Houston for hurricanes and flooding.", "Two hubs, two hazards"],
  ["How many snow days did Denver have last year?", "Exact count with every dated day"],
  ["Why does Dallas keep showing up so high?", "What drives a hub's rank"],
  ["Rank all hubs, then try: ok, and without heat?", "Then refine the answer in plain words"],
];
const S = { session: null, meta: null, current: null, busy: false };

/* ------------------------------------------------------------------ helpers */
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style") el.style.cssText = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const $ = (id) => document.getElementById(id);
const fmt = (x, d = 1) => (x == null ? "–" : Number(x).toFixed(d).replace(/\.0+$/, d ? "" : ""));
const one = (x) => (x == null ? "–" : (Math.round(x * 10) / 10).toString());
const d1 = (x) => (x == null ? "–" : Number(x).toFixed(1));   // fixed decimals for table columns
const icon = (path) => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true");
  s.innerHTML = path;  // static, trusted SVG markup only
  return s;
};
const ICON_COPY = '<rect x="8" y="8" width="12" height="12" rx="2" fill="none" stroke="currentColor" stroke-width="2"/><path d="M16 8V5a1 1 0 0 0-1-1H5a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h3" fill="none" stroke="currentColor" stroke-width="2"/>';

function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.hidden = false;
  clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), 2200);
}

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, credentials: "same-origin", ...opts });
  if (res.status === 401) { showLogin(); throw new Error("access code required"); }
  let body = null;
  try { body = await res.json(); } catch { /* non-JSON */ }
  if (!res.ok) throw new Error((body && body.detail) || `Request failed (${res.status})`);
  return body;
}

/* ------------------------------------------------------------------ tooltip */
function tip(el, text) {
  el.addEventListener("mouseenter", () => { const t = $("tooltip"); t.textContent = text; t.hidden = false; });
  el.addEventListener("mousemove", (e) => {
    const t = $("tooltip");
    t.style.left = Math.min(e.clientX + 12, innerWidth - t.offsetWidth - 8) + "px";
    t.style.top = (e.clientY + 14) + "px";
  });
  el.addEventListener("mouseleave", () => ($("tooltip").hidden = true));
}

/* ------------------------------------------------------------------ dates */
// "2026-12-03" or an ISO timestamp -> "3 Dec 2026" (the calendar date as written, no time-zone shift)
function dateLong(iso) {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return `${d} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][m - 1]} ${y}`;
}
function sourceDates(d) {
  return `station data to ${dateLong(d.stations)}, storm reports to ${dateLong(d.storm_events)}, hurricane tracks to the ${d.hurricanes.slice(0, 4)} season`;
}

/* ------------------------------------------------------------------ chat */
function addMsg(role, ...kids) {
  $("chat-empty")?.remove();
  const m = h("div", { class: `msg ${role}` }, ...kids);
  $("chat-log").append(m);
  m.scrollIntoView({ block: "end", behavior: "smooth" });
  return m;
}

/* "working on it" indicator with elapsed seconds, so a slow model never looks like a frozen page */
function working(label) {
  const secs = h("span", { class: "secs num" });
  const el = h("div", { class: "typing", role: "status", "aria-live": "polite" },
    h("span", { class: "spinner", "aria-hidden": "true" }), h("span", { class: "label" }, label), secs);
  const t0 = Date.now();
  const iv = setInterval(() => {
    const s = Math.round((Date.now() - t0) / 1000);
    secs.textContent = s >= 3 ? ` ${s} s` : "";
    if (s === 20) el.querySelector(".label").textContent = label + " (the AI service is slow right now)";
  }, 1000);
  return { el, stop: () => clearInterval(iv), set: (t) => (el.querySelector(".label").textContent = t) };
}

async function ask(question) {
  if (S.busy || !question.trim()) return;
  S.busy = true; $("send").disabled = true;
  addMsg("user", question);
  const w = working("Working on it: choosing the right data");
  const msg = addMsg("bot", w.el);
  try {
    const r = await api("/api/chat", { method: "POST", body: JSON.stringify({ message: question, session_id: S.session, two_step: true }) });
    S.session = r.session_id;
    const notes = r.notes || [];
    const text = h("div", { class: "text" }, r.narrative || "");
    const kids = [
      ...notes.filter((n) => /committee|can't change/.test(n)).map((n) => h("div", { class: "note" }, n)),   // fixed lines first
      text,
      ...notes.filter((n) => !/committee|can't change/.test(n)).map((n) => h("div", { class: "note warn" }, n)),
    ];
    if (r.query_changes && r.query_changes.length)
      kids.push(h("div", { class: "changes" }, r.query_changes.map((c) => h("span", { class: "change" }, c))));
    if (r.status === "rate_limited" || r.status === "unavailable" || r.status === "budget_exhausted")
      kids.push(h("div", { class: "meta-line" }, "The tables and methodology still work without the AI."));
    if (r.results && r.results.length) renderEvidence(r.results[0], { secondary: r.results.slice(1), viaChat: true });
    w.stop();
    if (r.narrative_pending) {
      // figures are on screen; the written summary follows (D26)
      const w2 = working("Figures ready on the right. Writing the summary");
      text.replaceChildren(w2.el);
      msg.replaceChildren(...kids);
      try {
        const n = await api("/api/chat/narrative", { method: "POST", body: JSON.stringify({ session_id: r.session_id, token: r.narrative_pending }) });
        if (n.status !== "stale") {
          text.replaceChildren(n.narrative || "");
          for (const note of n.notes || []) text.after(h("div", { class: "note warn" }, note));
        }
      } catch (e) {
        text.replaceChildren(h("span", { class: "meta-line" }, "The written summary is unavailable; the figures on the right are complete."));
      } finally { w2.stop(); }
    } else {
      msg.replaceChildren(...kids);
    }
    msg.scrollIntoView({ block: "end", behavior: "smooth" });
  } catch (e) {
    w.stop();
    msg.replaceChildren(h("div", { class: "note warn" }, e.message));
  } finally {
    S.busy = false; $("send").disabled = false; $("input").focus();
  }
}

async function syncState(query) {
  // Always sync, even before the first question: the server starts a session if needed, so a first message like
  // "and without heat?" after using the hub selector or the chips still starts from what's on screen.
  try {
    const r = await api("/api/chat/state", { method: "POST", body: JSON.stringify({ session_id: S.session, query }) });
    S.session = r.session_id;
  } catch { /* best effort */ }
}

/* ------------------------------------------------------------------ deterministic re-query (chips) */
function qs(q) {
  const p = new URLSearchParams();
  if (q.hazards) p.set("hazards", q.hazards.join(","));
  if (q.weights) p.set("weights", Object.entries(q.weights).map(([k, v]) => `${k}:${v}`).join(","));
  if (q.region) p.set("region", q.region);
  else if (q.hubs && q.hubs.length && q.hubs.length < S.meta.hubs.length) p.set("hubs", q.hubs.join(","));
  if (q.period) { p.set("kind", q.period.kind); p.set("start", q.period.start); p.set("end", q.period.end); }
  return p.toString();
}
async function requery(q, why) {
  const path = { ranking: "/api/rankings", damage: "/api/damage" }[q.view];
  const env = path ? await api(`${path}?${qs(q)}`) : await api(`/api/query?q=${encodeURIComponent(encodeQuery(q))}`);
  renderEvidence(env, {});
  syncState(env.query);
  if (why) addMsg("bot", h("div", { class: "changes" }, h("span", { class: "change" }, why)),
                  h("div", { class: "meta-line" }, "Updated directly from the data (no AI involved)."));
}
function encodeQuery(q) {
  const json = JSON.stringify(sortKeys(q));
  return btoa(unescape(encodeURIComponent(json))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}
function sortKeys(o) {
  if (Array.isArray(o)) return o.map(sortKeys);
  if (o && typeof o === "object") return Object.fromEntries(Object.keys(o).sort().map((k) => [k, sortKeys(o[k])]));
  return o;
}

/* ------------------------------------------------------------------ evidence panel */
const hzLabel = (id) => (S.meta.hazards.find((x) => x.id === id) || {}).label || id;
const hzUnit = (id) => (S.meta.hazards.find((x) => x.id === id) || {}).unit || "";
const hubName = (id) => (S.meta.hubs.find((x) => x.id === id) || {}).name || id;
const ordered = (hz) => HZ_ORDER.filter((x) => hz.includes(x));
const perLabel = (p) => (p.kind === "winter" ? "per winter" : "per year");

function chipsFor(env) {
  const q = env.query, view = q.view, out = [];
  const canEdit = view === "ranking" || view === "damage";
  const hz = q.hazards || [];
  const wt = (id) => (q.weights && q.weights[id] && q.weights[id] !== 1 ? ` ×${fmt(q.weights[id], 2)}` : "");
  if (canEdit) {
    // All four hazards as toggles: active = filled, removed = greyed and clickable to add back. No AI call (deterministic endpoint).
    for (const id of HZ_ORDER) {
      const on = hz.includes(id), last = on && hz.length === 1, label = hzLabel(id);
      out.push(h("button", {
        type: "button", class: `chip toggle${on ? " on" : ""}`, "aria-pressed": String(on), "aria-disabled": last ? "true" : null,
        title: last ? "At least one hazard stays selected" : on ? `Remove ${label} from the ranking` : `Add ${label} back`,
        onclick: () => {
          if (last) { toast("At least one hazard stays selected."); return; }
          if (on) requery({ ...q, hazards: hz.filter((x) => x !== id), weights: Object.fromEntries(Object.entries(q.weights || {}).filter(([k]) => k !== id)) }, `Removed: ${label}`);
          else requery({ ...q, hazards: ordered([...hz, id]) }, `Added: ${label}`);
        },
      }, h("span", { class: "dot", style: on ? `background:${HZ_COLOR[id]}` : null }), on ? label + wt(id) : label));
    }
    out.push(hubControl(q));
  } else {
    for (const id of ordered(hz)) out.push(h("span", { class: "chip static" }, h("span", { class: "dot", style: `background:${HZ_COLOR[id]}` }), hzLabel(id) + wt(id)));
    if (q.region || (q.hubs && q.hubs.length && q.hubs.length < S.meta.hubs.length))
      out.push(h("span", { class: "chip static" }, q.region ? regionLabel(q.region) : q.hubs.map(hubName).join(", ")));
  }
  if (q.hub) out.push(h("span", { class: "chip static" }, hubName(q.hub)));
  if (env.result.period) out.push(h("span", { class: "chip static num" }, env.result.period.label));
  return h("div", { class: "chips" }, out);
}

const regionLabel = (r) => r[0].toUpperCase() + r.slice(1);
function hubSelection(q) {
  if (q.region) return { mode: q.region, hubs: S.meta.regions[q.region] || [] };
  if (q.hubs && q.hubs.length && q.hubs.length < S.meta.hubs.length) return { mode: "custom", hubs: q.hubs };
  return { mode: "all", hubs: S.meta.hubs.map((x) => x.id) };
}
// Which hubs are listed: All / each region / a chosen set. Scores stay relative to all 12 hubs (D17); only the list changes.
function hubControl(q) {
  const sel = hubSelection(q);
  const seg = (label, mode, onclick, extra = {}) => h("button", { type: "button", class: `seg-btn${sel.mode === mode ? " on" : ""}`, "aria-pressed": String(sel.mode === mode), onclick, ...extra }, label);
  const pop = h("div", { class: "hub-pop", hidden: true, role: "dialog", "aria-label": "Choose hubs" });
  const close = () => { pop.hidden = true; choose.setAttribute("aria-expanded", "false"); document.removeEventListener("click", outside, true); };
  const outside = (e) => { if (!pop.contains(e.target) && e.target !== choose) close(); };
  const openPop = () => {
    const boxes = S.meta.hubs.map((x) => h("label", { class: "hub-opt" },
      h("input", { type: "checkbox", value: x.id, checked: sel.hubs.includes(x.id) ? true : null }), x.name));
    const err = h("div", { class: "hub-err", role: "alert" });
    const apply = () => {
      const chosen = [...pop.querySelectorAll("input:checked")].map((i) => i.value);
      if (!chosen.length) { err.textContent = "Choose at least one hub."; return; }
      close();
      const all = chosen.length === S.meta.hubs.length;
      requery({ ...q, region: null, hubs: all ? [] : chosen }, all ? "Hubs: all hubs" : `Hubs: ${chosen.map(hubName).join(", ")}`);
    };
    pop.replaceChildren(
      h("fieldset", {}, h("legend", {}, "Hubs to list"), h("div", { class: "hub-grid" }, boxes)),
      h("p", { class: "hub-help" }, "Scores stay relative to all 12 hubs; this only changes which hubs are listed."), err,
      h("div", { class: "hub-actions" },
        h("button", { type: "button", class: "btn btn-link", onclick: () => pop.querySelectorAll("input").forEach((i) => (i.checked = true)) }, "Select all"),
        h("button", { type: "button", class: "btn btn-link", onclick: () => pop.querySelectorAll("input").forEach((i) => (i.checked = false)) }, "Clear"),
        h("span", { class: "spacer" }),
        h("button", { type: "button", class: "btn", onclick: close }, "Cancel"),
        h("button", { type: "button", class: "btn btn-primary", onclick: apply }, "Apply")));
    pop.hidden = false; choose.setAttribute("aria-expanded", "true");
    pop.classList.toggle("flip", false);
    if (innerWidth > 600 && pop.getBoundingClientRect().right > document.documentElement.clientWidth - 8) pop.classList.add("flip");
    pop.querySelector("input").focus();
    setTimeout(() => document.addEventListener("click", outside, true));
  };
  pop.addEventListener("keydown", (e) => { if (e.key === "Escape") { close(); choose.focus(); } });
  const choose = seg(sel.mode === "custom" ? `${sel.hubs.length} hub${sel.hubs.length === 1 ? "" : "s"}…` : "Choose hubs…", "custom",
    () => (pop.hidden ? openPop() : close()),
    { "aria-haspopup": "dialog", "aria-expanded": "false", title: sel.mode === "custom" ? sel.hubs.map(hubName).join(", ") : "Pick which hubs to list" });
  return h("div", { class: "hub-ctl" },
    h("div", { class: "seg-group", role: "group", "aria-label": "Hubs" },
      seg("All hubs", "all", () => sel.mode !== "all" && requery({ ...q, region: null, hubs: [] }, "Hubs: all hubs")),
      Object.keys(S.meta.regions).map((r) => seg(regionLabel(r), r, () => sel.mode !== r && requery({ ...q, region: r, hubs: [] }, `Hubs: ${regionLabel(r)}`))),
      choose),
    pop);
}

function headFor(env, title, sub) {
  const copy = h("button", { class: "btn", title: "Copy a link that reopens exactly this result, without the AI", onclick: () => copyLink(env) }, icon(ICON_COPY), "Copy link");
  return h("div", { class: "ev-head" },
    h("div", { class: "ev-title" }, h("h2", {}, title), sub ? h("div", { class: "sub" }, sub) : null), copy);
}

function copyLink(env) {
  const url = `${location.origin}/?q=${env.link.q}&snap=${encodeURIComponent(env.link.snap)}`;
  (navigator.clipboard ? navigator.clipboard.writeText(url) : Promise.reject()).then(
    () => toast("Link copied. It reopens this exact result, without the AI."),
    () => prompt("Copy this link:", url));
}

function footerFor(env) {
  // One plain line about the data; per-source dates live on the Methodology page (each source ends at a different date),
  // and the snapshot ID only in the shared link, the Methodology page and the API.
  const m = env.meta, w = m.default_window.years;
  const ext = (href, text) => h("a", { href, target: "_blank", rel: "noopener" }, text);
  return h("div", { class: "footer-meta" },
    h("span", {}, `Data: ${w[0]}–${w[1]} · `,
      h("span", { class: "updated", title: `Date of the last update. Sources end at different dates: ${sourceDates(m.data_as_of)} (see Methodology).` },
        `updated ${dateLong(m.built_at)}`),
      ` · Methodology v${m.methodology_version}`),
    h("span", {}, "Sources (all NOAA): ",
      ext("https://www.ncei.noaa.gov/products/land-based-station/global-historical-climatology-network-daily", "GHCN-Daily station data"), " · ",
      ext("https://www.ncei.noaa.gov/stormevents/", "Storm Events reports"), " · ",
      ext("https://www.nhc.noaa.gov/data/#hurdat", "HURDAT2 hurricane tracks")));
}

function renderEvidence(env, { secondary = [], viaChat = false } = {}) {
  S.current = env;
  const r = env.result;
  const body = { ranking: renderRanking, explain: renderExplain, hub_detail: renderDetail, damage: renderDamage }[r.view](env);
  const extra = secondary.map((s) => h("div", { class: "section" }, h("h3", {}, "Also relevant"), ({ ranking: renderRanking, explain: renderExplain, hub_detail: renderDetail, damage: renderDamage }[s.result.view])(s, true)));
  $("evidence").replaceChildren(body, ...extra, footerFor(env));
  $("evidence").scrollTop = 0;
}

/* ---- data notes: one consistent badge + one plain line, linking to the Methodology section that explains it */
function dataNote(text, section, detail) {
  return h("a", { class: "dnote", href: "#method", title: detail || "Open the Methodology section that explains this",
                  onclick: (e) => { e.preventDefault(); e.stopPropagation(); goMethod(section); } },
    h("span", { class: "dnote-badge" }, "Data note"), h("span", { class: "dnote-text" }, text));
}
const REPORT_NOUN = { flood: "Flood", winter: "Winter-storm", hurricane: "Hurricane", heat: "Heat" };
function reportingNote(hazard, f) {
  const lead = `${REPORT_NOUN[hazard] || hzLabel(hazard)} reports rose from ${f.step_year}`;
  return dataNote(f.known_cause ? `${lead} because of how they're recorded; heavy rain barely changed.`
                                : `${lead} while heavy rain barely changed; likely a change in how they're recorded.`,
                  "m-reporting", f.detail);
}
function zeroNote(c) {
  return dataNote(`No snowfall recorded and no winter-storm reports in ${c.n_total} years; winters without station data count as zero.`,
                  "m-missing", c.treated_as_zero_note);
}
function coverageNote(label, c, kind) {
  const unit = kind === "winter" ? "winters" : "years";
  return dataNote(`${label}: data for ${c.n_valid} of ${c.n_total} ${unit}; the missing ${unit} are left out, not counted as zero.`, "m-missing");
}
function closeNote(vs) {
  return dataNote(`Very close to the next hub (${one(vs.diff)} points); effectively tied.`, "m-scoring",
                  `${one(vs.diff)} points above ${vs.name}. The order rests on the thresholds and weights, so treat them as tied.`);
}

/* ---- ranking */
function renderRanking(env, compact = false) {
  const r = env.result, hz = ordered(r.hazards);
  const single = hz.length === 1;
  const title = single ? `${hzLabel(hz[0])} ranking` : (hz.length === 4 ? "Overall weather-risk ranking" : `Ranking: ${hz.map(hzLabel).join(", ")}`);
  const sub = single
    ? `${hzUnit(hz[0])[0].toUpperCase() + hzUnit(hz[0]).slice(1)} ${perLabel(r.period)}, averaged over ${r.period.label}. Score: 100 = most-affected of all 12 hubs.`
    : `Score 0–100 per hazard (100 = most-affected of all 12 hubs), combined as a weighted mean. ${r.period.label}.`;
  const legend = h("div", { class: "legend" }, hz.map((id) => h("span", {}, h("i", { style: `background:${HZ_COLOR[id]}` }), hzLabel(id))));
  const thead = h("tr", {}, h("th", {}, "#"), h("th", {}, "Hub"), h("th", {}, "Score (0–100)"),
    hz.map((id) => h("th", { class: "r hzcol" }, h("span", { class: "hz-head" }, h("i", { style: `background:${HZ_COLOR[id]}` }), hzLabel(id)), h("div", { class: "unit" }, perLabel(r.period)))));
  const rows = r.rows.map((row) => {
    const segs = hz.map((id) => {
      const c = row.hazards[id];
      const seg = h("div", { class: "seg", style: `width:${c.contribution}%;background:${HZ_COLOR[id]}` });
      tip(seg, `${hzLabel(id)}: ${one(c.mean_per_period)} ${c.unit} ${perLabel(r.period)} · score ${one(c.score)} · rank ${c.rank_of_all} of 12 · adds ${one(c.contribution)} to the total`);
      return seg;
    }).filter((s) => parseFloat(s.style.width) > 0);
    const notes = [
      ...hz.filter((id) => row.hazards[id].reporting_change).map((id) => reportingNote(id, row.hazards[id].reporting_change)),
      ...hz.filter((id) => row.hazards[id].n_treated_as_zero).map((id) => zeroNote(row.hazards[id])),
      ...hz.filter((id) => row.hazards[id].n_valid < row.hazards[id].n_total && !row.hazards[id].n_treated_as_zero)
          .map((id) => coverageNote(hzLabel(id), row.hazards[id], r.period.kind)),
      row.vs_next && row.vs_next.diff < 2 ? closeNote(row.vs_next) : null,
    ].filter(Boolean);
    return h("tr", { class: "row-link", title: `Why is ${row.name} here?`, onclick: () => openExplain(row.hub, env.query) },
      h("td", { class: "pos num" }, row.rank),
      h("td", { class: "hub" }, h("span", { class: "hubname" }, row.name), notes.length ? h("div", { class: "dnotes" }, notes) : null),
      h("td", { class: "barcell" }, h("div", { class: "bar-wrap" }, h("div", { class: "bar-track" }, h("div", { class: "bar" }, segs)), h("span", { class: "score num" }, d1(row.score)))),
      hz.map((id) => h("td", { class: "r num hzcol" }, d1(row.hazards[id].mean_per_period))));
  });
  const table = h("table", { class: "rank" }, h("thead", {}, thead), h("tbody", {}, rows));
  const nr = r.not_ranked.length ? h("div", { class: "section" }, h("div", { class: "callout warn" },
    h("strong", {}, "Not ranked (insufficient data): "),
    r.not_ranked.map((x) => `${x.name}: ${x.insufficient.map((m) => `${m.label} has data for ${m.n_valid} of ${m.n_total} periods`).join(", ")}`).join("; "),
    ". Missing data is never counted as zero.")) : null;
  const base = h("div", { class: "section" }, h("div", { class: "callout" },
    "100 on each hazard = ", Object.entries(r.baselines).filter(([id]) => hz.includes(id)).map(([id, b]) => `${hzLabel(id)}: ${b.name} (${one(b.mean)} ${b.unit} ${perLabel(r.period)})`).join(" · "),
    ". Scores do not change when you filter hubs. Click a hub to see why it ranks there."));
  const wrap = h("div", {}, compact ? null : headFor(env, title, sub), compact ? null : chipsFor(env), single || !compact ? null : legend, h("div", { class: "table-scroll" }, table), nr, compact ? null : base);
  return wrap;
}

async function openExplain(hub, q) {
  const p = new URLSearchParams();
  if (q.hazards) p.set("hazards", q.hazards.join(","));
  if (q.weights) p.set("weights", Object.entries(q.weights).map(([k, v]) => `${k}:${v}`).join(","));
  if (q.period) { p.set("kind", q.period.kind); p.set("start", q.period.start); p.set("end", q.period.end); }
  const env = await api(`/api/hubs/${hub}?${p}`);
  renderEvidence(env); syncState(env.query);
}

/* ---- explain */
function renderExplain(env, compact = false) {
  const r = env.result;
  if (!r.ranked) {
    return h("div", {}, compact ? null : headFor(env, `${r.name}: not ranked`, r.period.label),
      h("div", { class: "callout warn" }, `${r.name} cannot be ranked for this selection: `,
        r.not_ranked.insufficient.map((m) => `${m.label} has data for ${m.n_valid} of ${m.n_total} periods`).join(", "), ". Missing data is never counted as zero."));
  }
  const unitP = perLabel(r.period);
  const max = Math.max(...r.drivers.map((d) => d.contribution), 1);
  const drivers = h("div", { class: "drivers" }, ordered(r.drivers.map((d) => d.hazard)).map((id) => {
    const d = r.drivers.find((x) => x.hazard === id);
    const lead = d.rank_of_all === 1 && d.vs_next && d.vs_next.ratio ? ` · ${one(d.vs_next.ratio)}× ${d.vs_next.name}, the next hub` : "";
    return h("div", { class: "driver" },
      h("span", { class: "label" }, h("i", { style: `background:${HZ_COLOR[id]}` }), d.label),
      h("div", { class: "track" }, h("div", { class: "fill", style: `width:${(100 * d.contribution) / max}%;background:${HZ_COLOR[id]}` })),
      h("div", { class: "desc num" }, `${d1(d.mean_per_period)} ${d.unit} ${unitP} · rank ${d.rank_of_all} of 12 · ${d.share_pct}% of the score${lead}` +
        (d.n_valid < d.n_total ? ` · data for ${d.n_valid} of ${d.n_total} periods` : "") +

        (id === "flood" && r.cross_checks && r.cross_checks.heavy_rain_days
          ? ` · heavy-rain days ${d1(r.cross_checks.heavy_rain_days.mean_per_period)} ${unitP} (cross-check, not scored)` : "")),
      d.n_treated_as_zero ? h("div", { class: "flagline" }, zeroNote(d)) : null,
      d.reporting_change ? h("div", { class: "flagline" }, reportingNote(id, d.reporting_change), h("div", { class: "flag-detail" }, d.reporting_change.detail)) : null);
  }));
  const without = Object.keys(r.rank_without).length ? h("div", { class: "section" }, h("h3", {}, "Rank without each hazard"),
    h("dl", { class: "facts num" }, ordered(Object.keys(r.rank_without)).flatMap((id) => [h("dt", {}, `Without ${r.rank_without[id].label.toLowerCase()}`), h("dd", {}, r.rank_without[id].rank_of_all ? `#${r.rank_without[id].rank_of_all} of 12` : "not ranked")]))) : null;
  const worst = h("div", { class: "section" }, h("h3", {}, `Worst ${r.period.kind === "winter" ? "winters" : "years"} for ${r.top_driver.label.toLowerCase()}`),
    h("dl", { class: "facts num" }, r.top_driver.worst_periods.flatMap((p) => [h("dt", {}, p.period), h("dd", {}, `${p.value} ${p.unit}`)])));
  const head = compact ? h("h3", {}, `${r.name}: rank ${r.rank_of_all} of ${r.n_ranked}`) : headFor(env, `Why ${r.name} ranks #${r.rank_of_all} of ${r.n_ranked}`,
    `Score ${one(r.score)} · largest driver: ${r.top_driver.label.toLowerCase()} (${r.top_driver.share_pct}% of the score) · ${r.period.label}`);
  return h("div", {}, head, compact ? null : chipsFor(env), drivers, without, worst);
}

/* ---- hub detail */
function renderDetail(env, compact = false) {
  const r = env.result;
  const single = r.period.start === r.period.end;
  const head = compact ? h("h3", {}, `${r.name}: ${r.label}`) : headFor(env, `${r.name}: ${r.label.toLowerCase()}`, r.definition);
  if (single) {
    const p = r.periods[0] || {};
    if (r.value == null) {
      return h("div", {}, head, chipsFor(env), h("div", { class: "callout warn" }, `No reliable figure for ${r.period.label}: ${p.reason || "insufficient data"}. Missing data is never counted as zero.`));
    }
    const days = (r.days || []).map((d) => h("li", {}, h("span", { class: "d" }, d.date),
      h("span", {}, d.sources ? d.sources.join(" · ") : d.snow_in != null ? `${d1(d.snow_in)} in of new snow` : d.tmax_f != null ? `${d.tmax_f} °F maximum` : d.storm ? `${d.storm}, ${d.distance_mi} mi from the hub, ${d.wind_kt} kt` : "")));
    return h("div", {}, head, compact ? null : chipsFor(env),
      h("div", { class: "big" }, h("span", { class: "n num" }, r.value), h("span", { class: "u" }, `${r.unit} in ${r.period.label}`)),
      h("dl", { class: "facts" },
        h("dt", {}, "Station"), h("dd", {}, p.station ? `${p.station}${p.fallback_station ? " (nearby stand-in for the airport)" : ""}` : "NOAA reports (no station needed)"),
        p.coverage_pct != null && p.station ? [h("dt", {}, "Days with data"), h("dd", { class: "num" }, `${p.coverage_pct}%`)] : null),
      days.length ? h("div", { class: "section" }, h("h3", {}, "Every counted day"), h("ul", { class: "days" }, days)) : null);
  }
  const hasStation = r.periods.some((p) => p.station);   // report-based metrics (flood, hurricane) have none: no empty columns
  const rows = r.periods.map((p) => h("tr", {}, h("td", { class: "num" }, p.period),
    h("td", { class: "r num" }, !p.sufficient ? h("span", { class: "tag warn", title: p.reason || "" }, "insufficient")
      : p.treated_as_zero ? h("span", { class: "tag", title: p.reason }, "0 (treated as zero)") : p.value),
    "heavy_rain_days" in p ? h("td", { class: "r num" }, p.heavy_rain_days == null ? "–" : p.heavy_rain_days) : null,
    hasStation ? [h("td", {}, p.station || ""), h("td", { class: "r num" }, p.coverage_pct != null && p.station ? `${p.coverage_pct}%` : "")] : null));
  return h("div", {}, head, compact ? null : chipsFor(env),
    h("div", { class: "big" }, h("span", { class: "n num" }, one(r.summary.mean)), h("span", { class: "u" }, `${r.unit} ${perLabel(r.period)} on average (` + (r.summary.n_treated_as_zero
        ? `${r.summary.n_valid - r.summary.n_treated_as_zero} of ${r.summary.n_total} recorded, ${r.summary.n_treated_as_zero} treated as zero)`
        : `${r.summary.n_valid} of ${r.summary.n_total} with data)`))),
    r.summary.treated_as_zero_note ? h("div", { class: "callout" }, zeroNote(r.summary)) : null,
    r.reporting_change ? h("div", { class: "callout warn" }, reportingNote(r.metric, r.reporting_change), h("div", { class: "flag-detail" }, r.reporting_change.detail)) : null,
    r.cross_checks && r.cross_checks.heavy_rain_days ? h("div", { class: "meta-line", style: "margin:10px 0 12px" },
      `Cross-check (not scored): ${d1(r.cross_checks.heavy_rain_days.mean_per_period)} heavy-rain days (2 in or more) ${perLabel(r.period)} at the station, ${r.cross_checks.heavy_rain_days.n_valid} of ${r.cross_checks.heavy_rain_days.n_total} with data.`) : null,
    h("div", { class: "table-scroll" }, h("table", { class: "rank" }, h("thead", {}, h("tr", {}, h("th", {}, "Period"), h("th", { class: "r" }, r.unit), r.metric === "flood" ? h("th", { class: "r" }, "Heavy-rain days") : null, hasStation ? [h("th", {}, "Station"), h("th", { class: "r" }, "Days with data")] : null)), h("tbody", {}, rows))));
}

/* ---- damage */
function renderDamage(env, compact = false) {
  const r = env.result, hz = ordered(r.hazards);
  const rows = r.rows.map((row) => h("tr", {}, h("td", { class: "hub" }, row.name),
    h("td", { class: "r num" }, row.total_display), h("td", { class: "r num" }, row.per_period_display),
    hz.map((id) => {
      const c = row.hazards[id];
      return h("td", { class: "r num hzcol" }, c.total_display, h("div", { class: "unit" }, `${c.n_events} reports, ${c.n_without_estimate} without estimate`));
    })));
  return h("div", {}, compact ? null : headFor(env, "Reported property damage", `NOAA Storm Events, ${r.period.label}. Not part of the ranking.`),
    compact ? null : chipsFor(env),
    h("div", { class: "callout warn" }, r.caveat),
    h("table", { class: "rank", style: "margin-top:12px" }, h("thead", {}, h("tr", {}, h("th", {}, "Hub"), h("th", { class: "r" }, "Total"), h("th", { class: "r" }, perLabel(r.period)),
      hz.map((id) => h("th", { class: "r hzcol" }, h("span", { class: "hz-head" }, h("i", { style: `background:${HZ_COLOR[id]}` }), hzLabel(id)))))), h("tbody", {}, rows)));
}

/* ------------------------------------------------------------------ methodology & changes */
async function renderMethod() {
  const m = await api("/api/methodology");
  const meth = m.methodology;
  const defs = HZ_ORDER.map((id) => h("div", { class: "def" },
    h("div", { class: "k" }, h("i", { style: `background:${HZ_COLOR[id]}` }), meth.hazards[id].label),
    h("div", { class: "v" }, meth.hazards[id].definition)));
  defs.push(h("div", { class: "def" }, h("div", { class: "k" }, "Snow days"), h("div", { class: "v" }, meth.metrics.snow_days.definition)));
  defs.push(h("div", { class: "def" }, h("div", { class: "k" }, "Heavy-rain days"), h("div", { class: "v" }, meth.metrics.heavy_rain_days.definition)));
  const hubs = h("table", { class: "plain" }, h("thead", {}, h("tr", {}, h("th", {}, "Hub"), h("th", {}, "Weather stations (in order of use)"), h("th", {}, "Forecast zones"), h("th", {}, "County (floods)"))),
    h("tbody", {}, m.hubs.map((x) => h("tr", {}, h("td", {}, x.name),
      h("td", {}, x.stations.map((s) => `${s.name} (${s.id})`).join(" → ")),
      h("td", {}, x.zones.map((z) => `${z.zone}${z.from > 1996 || z.to ? ` (${z.from}–${z.to || ""})` : ""}`).join(", ")),
      h("td", {}, `${x.county.name} (${x.county.fips})`)))));
  $("method").replaceChildren(
    h("h2", {}, `Methodology ${m.version}`),
    h("p", { class: "lead" }, "How every number is produced. The same rules apply to every hub and every question, and the same question always returns the same list."),
    h("h3", {}, "Hazards"), h("div", { class: "defs" }, defs),
    h("h3", { id: "m-scoring" }, "Scoring"),
    h("ul", {}, h("li", {}, meth.scoring.normalization), h("li", {}, meth.scoring.composite), h("li", {}, `Ties: ${meth.scoring.tie_break}`),
      h("li", {}, "Very close scores: when a hub is less than 2 points above the next one, the ranking marks it as effectively tied. The order still follows the rules above, but it rests on the thresholds and weights, so the gap isn't meaningful."),
      h("li", {}, "Rankings are by frequency (how often), not cost. Reported damage is shown separately and never enters the score.")),
    h("h3", { id: "m-missing" }, "Missing data"),
    h("ul", {}, h("li", {}, `A year or winter counts only if at least ${Math.round(meth.coverage.min_period_coverage * 100)}% of its days have a valid reading from one station. Otherwise it is "insufficient data", never zero.`),
      h("li", {}, `A hub's average needs at least ${Math.round(meth.coverage.min_valid_period_share * 100)}% of periods with data; answers say how many ("based on 15 of 30 winters").`),
      h("li", {}, "When the airport station has a gap, a nearby station with complete records for that period is used instead, and the answer names it. Stations are never mixed within a period."),
      h("li", {}, "A winter without reliable station snowfall is insufficient, even if storm reports exist."),
      h("li", {}, meth.coverage.zero_snow_evidence)),
    Object.keys(m.zero_snow_evidence).length ? h("div", { class: "callout" },
      h("strong", {}, "Treated as zero: "),
      Object.values(m.zero_snow_evidence).map((z) => `${z.name}: ${z.note}. ${z.snowfall_readings.toLocaleString("en-US")} snowfall readings, all zero; ${z.seasons_fully_recorded} of ${z.seasons_in_window} winters fully recorded; no winter reports.`).join(" ")) : null,
    h("h3", { id: "m-reporting" }, "Reporting changes"),
    h("p", {}, m.reporting_change.definition),
    ...(m.reporting_change.flags.length ? m.reporting_change.flags.map((f) => h("div", { class: "callout warn" },
        h("strong", {}, `${f.name}, ${hzLabel(f.hazard).toLowerCase()}: ${f.tag.replace("; see Methodology", "")}. `), f.detail,
        f.known_cause ? h("p", { style: "margin:8px 0 0" }, "Why: " + f.known_cause.replace(/\s+/g, " ")) : null))
      : [h("p", {}, "No hub is flagged in this snapshot.")]),
    h("h3", {}, "Hubs, stations and areas"), hubs,
    h("h3", { id: "m-sources" }, "Sources (all NOAA)"),
    h("ul", {}, Object.values(m.sources).map((s) => h("li", {}, s))),
    h("h3", { id: "m-data" }, "Data dates and snapshot"),
    h("ul", {},
      h("li", {}, `Default window: ${S.meta.default_window.years[0]}–${S.meta.default_window.years[1]} (winters ${S.meta.default_window.winters[0]}–${String(S.meta.default_window.winters[1] + 1).slice(2)}).`),
      h("li", {}, `Each source ends at a different date: ${sourceDates(S.meta.data_as_of)}. A period that extends past a source's last date is not counted yet.`),
      h("li", {}, `Last updated ${dateLong(S.meta.built_at)}. Snapshot `, h("span", { class: "num" }, S.meta.snapshot_id), ": shared links carry this ID, so a link made before a refresh says so when opened.")),
    h("h3", {}, "Known limitations"),
    h("ul", {}, h("li", {}, "Heat uses temperature only (no humidity), so Miami and Houston heat stress is understated."),
      h("li", {}, "Flood reports are county-wide; large counties (Los Angeles) include areas far from the hub."),
      h("li", {}, "Storms at the edge of the 100-mile radius count (e.g. Harvey 2017 for Houston at 99 mi). Hilary 2023 had become post-tropical before reaching Los Angeles, so it is not a hurricane pass; its rain appears under flooding."),
      h("li", {}, "Reported damage covers all property owners, is not inflation-adjusted, and many reports have no estimate.")));
}

// Rank moves first: they are what a planner acts on.
const CHANGE_GROUPS = [["rank_move", "Rank moves"], ["new_events", "New events"], ["coverage", "Data coverage (a hub entering or leaving a ranking moves the others)"],
  ["metric_change", "Averages that moved 5% or more"], ["reporting_change", "Data notes"], ["methodology", "Methodology"], ["window", "Time window"]];
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;
function refreshSummary(xs) {
  const moves = xs.filter((x) => x.kind === "rank_move"), parts = [];
  const overall = new Set(moves.filter((x) => x.metric === "overall").map((x) => x.hub_id));
  const other = moves.filter((x) => x.metric !== "overall").length;
  if (overall.size) parts.push(`${plural(overall.size, "hub")} changed overall rank`);
  if (other) parts.push(`${plural(other, "move")} in single-hazard rankings`);
  if (!moves.length) parts.push("No rank changes");
  const ev = xs.filter((x) => x.kind === "new_events").reduce((n, x) => n + ((x.payload && x.payload.count) || 0), 0);
  if (ev) parts.push(`${plural(ev, "new event day")}`);
  const cov = xs.filter((x) => x.kind === "coverage").length;
  if (cov) parts.push(plural(cov, "coverage change"));
  const met = xs.filter((x) => x.kind === "metric_change").length;
  if (met) parts.push(plural(met, "average", "averages") + " moved 5%+");
  const notes = xs.filter((x) => x.kind === "reporting_change");
  if (notes.length) parts.push(`new data note: ${notes.map((x) => `${x.payload.name} ${hzLabel(x.payload.hazard).toLowerCase()}`).join(", ")}`);
  const win = xs.find((x) => x.kind === "window");
  if (win) parts.push(`window now ${win.payload.new.years[0]}–${win.payload.new.years[1]}`);
  return parts.join(" · ");
}
async function renderChanges() {
  const c = await api("/api/changes");
  const refreshes = [...new Set(c.changes.map((x) => x.snapshot_id))].reverse();   // newest first
  const blocks = refreshes.map((snap, i) => {
    const xs = c.changes.filter((x) => x.snapshot_id === snap);
    const head = xs.find((x) => x.kind === "refresh"), p = head && head.payload;
    const meth = xs.find((x) => x.kind === "methodology");
    const sameData = p && JSON.stringify(p.previous_data_as_of) === JSON.stringify(p.new_data_as_of);
    const title = sameData ? `Methodology update${meth ? `: ${meth.detail.replace(/^Methodology changed from (\S+) to (\S+)\.$/, "$1 → $2")}` : ""} (same data)`
      : p ? `Data refresh: station data to ${dateLong(p.new_data_as_of.stations)}` : "Refresh";
    const sim = p && p.previous_note;
    const compared = sim ? `Simulated earlier refresh, built to demonstrate this page: compared with the same NOAA files cut at ${dateLong(p.previous_data_as_of.stations)}.`
      : p && !sameData ? `Compared with the previous refresh (station data to ${dateLong(p.previous_data_as_of.stations)}).` : null;
    const details = xs.filter((x) => x.kind !== "refresh");
    return h("div", { class: "section refresh" },
      h("h3", {}, i === 0 ? h("span", { class: "tag" }, "Latest") : null, " ", title),
      h("p", { class: "refresh-summary" }, refreshSummary(xs)),
      compared ? h("div", { class: `callout${sim ? " warn" : ""}` }, compared) : null,
      details.length ? h("details", { class: "refresh-details" }, h("summary", {}, `Show details (${details.length})`),
        CHANGE_GROUPS.map(([kind, label]) => {
          const g = details.filter((x) => x.kind === kind);
          return g.length ? h("div", { class: "change-group" }, h("h4", {}, `${label} (${g.length})`),
            h("ul", {}, g.map((x) => h("li", { class: "change-item" }, x.detail)))) : null;
        })) : null);
  });
  $("changes").replaceChildren(
    h("h2", {}, "What changed"),
    h("p", { class: "lead" }, "Shows what moved after each monthly data refresh, so you can see when a hub's picture changes."),
    h("p", { class: "meta-line" }, "Each refresh is compared with the one before: rank moves in the default rankings, new events, averages that moved 5% or more, and data coverage."),
    ...(blocks.length ? blocks : [h("div", { class: "callout" }, "No changes recorded yet: this is the first data refresh.")]));
}

/* ------------------------------------------------------------------ navigation, login, boot */
function show(view) {
  if (location.hash !== `#${view}`) history.replaceState(null, "", view === "ask" ? location.pathname + location.search : `#${view}`);
  for (const t of document.querySelectorAll(".tab")) t.classList.toggle("is-active", t.dataset.view === view);
  for (const v of ["ask", "method", "changes"]) $(`view-${v}`).hidden = v !== view;
  if (view === "method") return renderMethod().catch((e) => $("method").replaceChildren(e.message));
  if (view === "changes") return renderChanges().catch((e) => $("changes").replaceChildren(e.message));
  return Promise.resolve();
}
async function goMethod(section) {
  await show("method");
  const el = section && $(section);
  if (el) { el.scrollIntoView({ block: "start" }); el.classList.add("flash"); setTimeout(() => el.classList.remove("flash"), 1600); }
}
function showLogin() { $("login").hidden = false; $("login-code").focus(); }

async function boot() {
  for (const t of document.querySelectorAll(".tab")) t.addEventListener("click", () => show(t.dataset.view));
  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const code = $("login-code").value.trim();             // pasted codes often carry spaces (the server trims too)
    if (!code) { $("login-error").textContent = "Enter the access code."; return; }
    try { await api("/api/login", { method: "POST", body: JSON.stringify({ code }) }); $("login").hidden = true; $("login-error").textContent = ""; start(); }
    catch (err) { $("login-error").textContent = err.message === "access code required" ? "Wrong code." : err.message; }
  });
  $("login-toggle").addEventListener("click", () => {
    const field = $("login-code"), show = field.type === "password";
    field.type = show ? "text" : "password";
    $("login-toggle").setAttribute("aria-pressed", String(show));
    $("login-toggle").setAttribute("aria-label", show ? "Hide access code" : "Show access code");
    field.focus();
  });
  const input = $("input");
  $("composer").addEventListener("submit", (e) => { e.preventDefault(); const v = input.value; input.value = ""; autosize(); ask(v); });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("composer").requestSubmit(); } });
  input.addEventListener("input", autosize);
  $("suggestions").replaceChildren(...SUGGESTIONS.map(([q, hint], i) =>
    h("button", { class: "suggestion", type: "button", onclick: () => ask(i === 4 ? "Rank all hubs." : q) }, q, h("small", {}, hint))));
  start();
  if (["#method", "#changes"].includes(location.hash)) show(location.hash.slice(1));
}
function autosize() {
  const t = $("input"); t.style.height = "auto";
  const h = Math.min(t.scrollHeight, 120); t.style.height = h + "px";
  t.style.overflowY = t.scrollHeight > 120 ? "auto" : "hidden";   // no scroll arrows until the text really needs them
}

async function start() {
  try { S.meta = await api("/api/meta"); } catch { return; }
  if (!S.meta.llm_configured) $("hint").textContent = "LLM not configured: plain-English questions are off. Tables, links and methodology still work.";
  const params = new URLSearchParams(location.search);
  if (params.get("q")) {
    const env = await api(`/api/query?q=${encodeURIComponent(params.get("q"))}&snap=${encodeURIComponent(params.get("snap") || "")}`);
    renderEvidence(env);
    if (env.link_status.refreshed_since) {
      const b = $("banner");
      b.replaceChildren("The data has been updated since this link was created. Figures below use the current data. ",
        h("a", { href: "#", onclick: (e) => { e.preventDefault(); show("changes"); } }, "See what changed"));
      b.hidden = false;
    }
    return;
  }
  renderEvidence(await api("/api/rankings"));
}

boot();
