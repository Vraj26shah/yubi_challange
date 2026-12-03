"use strict";

/* ------------------------------------------------------------------ utils */

const $main = document.getElementById("main");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n) => Number(n || 0).toLocaleString("en-IN");
const pct = (a, b, d = 1) => (b ? ((100 * a) / b).toFixed(d) : "0.0") + "%";
const SEV_RANK = { critical: 4, high: 3, medium: 2, low: 1 };

async function api(path, opts) {
  const res = await fetch(path, opts);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || body.error || `HTTP ${res.status}`);
  return body;
}

let POLICY = null;
async function policy() {
  if (!POLICY) POLICY = await api("/api/policy");
  return POLICY;
}
const ruleSource = (id) => (POLICY?.rules.find((r) => r.id === id) || {}).source || "";

function verdictTag(v) {
  return `<span class="v v-${esc(v)}">${esc(v)}</span>`;
}
function sevTag(s) {
  return s ? `<span class="sev sev-${esc(s)}">${esc(s)}</span>` : `<span class="sev sev-low">-</span>`;
}
function localTime(iso, tz) {
  if (!iso) return "-";
  try {
    return new Intl.DateTimeFormat("en-GB", { timeZone: tz || "Asia/Kolkata", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false }).format(new Date(iso));
  } catch {
    return iso;
  }
}
const mmss = (ms) => {
  const s = Math.max(0, Math.round(ms / 1000));
  return `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
};

function countUp(el, to, ms = 700) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) { el.textContent = fmt(to); return; }
  const t0 = performance.now();
  const step = (t) => {
    const k = Math.min(1, (t - t0) / ms);
    el.textContent = fmt(Math.round(to * (1 - Math.pow(1 - k, 3))));
    if (k < 1) requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}

const tip = document.createElement("div");
tip.className = "tip";
document.body.appendChild(tip);
document.addEventListener("pointermove", (e) => {
  const t = e.target.closest?.("[data-tip]");
  if (!t) { tip.style.opacity = 0; return; }
  tip.textContent = t.getAttribute("data-tip");
  tip.style.left = Math.min(e.clientX + 12, innerWidth - tip.offsetWidth - 8) + "px";
  tip.style.top = e.clientY + 14 + "px";
  tip.style.opacity = 1;
});

/* ------------------------------------------------------------------ chrome */

async function refreshChrome() {
  try {
    const [h, l] = await Promise.all([api("/api/health"), api("/api/ledger/verify")]);
    document.getElementById("policy-tag").textContent = h.policy;
    const el = document.getElementById("ledger-state");
    el.textContent = l.ok ? `${fmt(l.entries)} entries, intact` : "chain broken";
    el.className = "ledger " + (l.ok ? "ok" : "bad");
    const q = await api("/api/calls?verdict=attention&limit=1");
    document.getElementById("queue-count").textContent = fmt(q.total);
  } catch (e) {
    document.getElementById("ledger-state").textContent = "unavailable";
  }
}

/* ------------------------------------------------------------------ overview */

async function viewOverview() {
  const [s, crit] = await Promise.all([api("/api/summary"), api("/api/calls?severity=critical&limit=7"), policy()]);
  const v = s.verdicts || {};
  const total = s.total || 0;
  if (!total) {
    $main.innerHTML = `<div class="page-head"><div><h1>No calls audited yet</h1>
      <p>Run <code>python -m callaudit run</code> or POST call records to <code>/api/calls</code>.</p></div></div>`;
    return;
  }
  const fail = v.fail || 0, review = v.review || 0, pass = v.pass || 0;

  $main.innerHTML = `
  <div class="page-head">
    <div><h1>Voice agent conduct</h1>
    <p>${fmt(total)} calls audited against ${POLICY.rules.length} rules. Every call gets exactly one verdict; failed and doubtful calls land in the review queue.</p></div>
    <a class="btn" href="#/queue">Open the review queue</a>
  </div>

  <div class="grid g-4">
    <div class="panel kpi"><div class="label">Calls audited</div><div class="value" data-count="${total}">0</div><div class="sub">${s.by_agent.length} agent versions</div></div>
    <div class="panel kpi alert"><div class="label">Failed</div><div class="value" data-count="${fail}">0</div><div class="sub">${pct(fail, total)} of calls</div></div>
    <div class="panel kpi"><div class="label">Needs a reviewer</div><div class="value" data-count="${review}">0</div><div class="sub">doubtful ASR, borderline score or bad trace</div></div>
    <div class="panel kpi alert"><div class="label">Calls with a critical finding</div><div class="value" data-count="${s.critical_calls}">0</div><div class="sub">threats, PII, credential asks, promises</div></div>
  </div>

  <div class="panel" style="margin-top:16px">
    <div class="mix" role="img" aria-label="Verdict mix: ${pass} pass, ${review} review, ${fail} fail">
      <span style="flex-grow:${pass};background:var(--pass)"></span>
      <span style="flex-grow:${review};background:var(--review)"></span>
      <span style="flex-grow:${fail};background:var(--fail)"></span>
    </div>
    <div class="legend">
      <span><i style="background:var(--pass)"></i>Pass ${fmt(pass)} · ${pct(pass, total)}</span>
      <span><i style="background:var(--review)"></i>Review ${fmt(review)} · ${pct(review, total)}</span>
      <span><i style="background:var(--fail)"></i>Fail ${fmt(fail)} · ${pct(fail, total)}</span>
    </div>
  </div>

  <div class="grid g-main" style="margin-top:16px">
    <section class="panel">
      <div class="panel-head"><h2>Findings by rule</h2><span class="note">calls affected · hatched = sent to a reviewer</span></div>
      <div class="bars">${ruleBars(s.by_rule)}</div>
    </section>
    <section class="panel">
      <div class="panel-head"><h2>Volume by hour</h2><span class="note">IST, stacked by verdict</span></div>
      ${hourChart(s.by_hour_ist)}
      <div class="legend"><span><i style="background:#c9c6bb"></i>Pass</span><span><i style="background:var(--review)"></i>Review</span><span><i style="background:var(--fail)"></i>Fail</span></div>
      <div class="panel-head" style="margin-top:26px"><h2>Latest critical calls</h2><a class="note" href="#/queue?verdict=attention">all ${fmt(s.critical_calls)}</a></div>
      <table><tbody>${crit.items.map((c) => `<tr class="link" data-href="#/call/${encodeURIComponent(c.call_id)}">
        <td class="mono"><a href="#/call/${encodeURIComponent(c.call_id)}">${esc(c.call_id)}</a><div class="hint">${esc(c.agent_id)} · ${localTime(c.started_at, "Asia/Kolkata")}</div></td>
        <td>${(c.rules || "").split(",").filter(Boolean).slice(0, 2).map((r) => `<span class="rule">${esc(r)}</span>`).join("<br>")}</td></tr>`).join("")}</tbody></table>
    </section>
  </div>

  <section class="panel" style="margin-top:16px">
    <div class="panel-head"><h2>Agent versions</h2><span class="note">fail rate per release; a jump between versions of the same bot is a regression</span></div>
    <div class="table-wrap">${agentTable(s.by_agent, s.agent_rules)}</div>
  </section>

  <section class="panel" style="margin-top:16px">
    <div class="panel-head"><h2>Where each version breaks</h2><span class="note">share of that version's calls hitting the rule · click a cell for the calls</span></div>
    <div class="table-wrap">${heatmap(s.by_agent, s.agent_rules)}</div>
  </section>`;
  $main.querySelectorAll("[data-count]").forEach((el) => countUp(el, +el.dataset.count));
}

function ruleBars(rows) {
  const byRule = {};
  rows.forEach((r) => {
    const x = (byRule[r.rule_id] ||= { rule_id: r.rule_id, severity: r.severity, calls: 0, uncertain: 0 });
    x.calls += r.calls;
    x.uncertain += r.uncertain || 0;
  });
  const list = Object.values(byRule).sort((a, b) => b.calls - a.calls);
  const max = Math.max(1, ...list.map((r) => r.calls));
  return list.map((r) => {
    const w = (100 * r.calls) / max;
    const u = Math.min(w, (100 * r.uncertain) / max);
    return `<a class="bar-row" href="#/queue?rule=${encodeURIComponent(r.rule_id)}" data-tip="${esc(r.rule_id)}: ${r.calls} calls, ${r.uncertain} uncertain">
      <span><span class="rule">${esc(r.rule_id)}</span> ${sevTag(r.severity)}</span>
      <span class="track"><span style="width:${w}%"></span><span class="unc" style="width:${u}%"></span></span>
      <span class="num">${fmt(r.calls)}</span></a>`;
  }).join("");
}

function hourChart(rows) {
  const W = 520, H = 210, P = { l: 34, r: 6, t: 8, b: 22 };
  const hours = Array.from({ length: 24 }, (_, h) => {
    const r = rows.find((x) => +x.hour === h) || { calls: 0, fail: 0, review: 0 };
    return { h, calls: r.calls, fail: r.fail || 0, review: r.review || 0 };
  });
  const max = Math.max(1, ...hours.map((x) => x.calls));
  const nice = Math.ceil(max / 100) * 100 || max;
  const bw = (W - P.l - P.r) / 24;
  const y = (v) => P.t + (H - P.t - P.b) * (1 - v / nice);
  let g = "";
  for (let i = 0; i <= 4; i++) {
    const val = (nice * i) / 4;
    g += `<line class="grid" x1="${P.l}" x2="${W - P.r}" y1="${y(val)}" y2="${y(val)}"/><text x="${P.l - 6}" y="${y(val) + 3}" text-anchor="end">${fmt(val)}</text>`;
  }
  hours.forEach((x, i) => {
    const X = P.l + i * bw + 1.5, w = bw - 3;
    const pass = x.calls - x.fail - x.review;
    let top = y(0);
    const seg = (v, c) => { if (!v) return ""; const h = y(0) - y(v); top -= h; return `<rect x="${X}" y="${top}" width="${w}" height="${h}" fill="${c}"/>`; };
    g += `<g data-tip="${String(x.h).padStart(2, "0")}:00  ${x.calls} calls · ${x.fail} fail · ${x.review} review">` +
      `<rect x="${X}" y="${P.t}" width="${w}" height="${H - P.t - P.b}" fill="transparent"/>` +
      seg(pass, "#c9c6bb") + seg(x.review, "var(--review)") + seg(x.fail, "var(--fail)") + `</g>`;
    if (i % 3 === 0) g += `<text x="${X + w / 2}" y="${H - 6}" text-anchor="middle">${String(i).padStart(2, "0")}</text>`;
  });
  // the RBI collections window, 08:00-19:00
  const wx = (h) => P.l + h * bw;
  g += `<rect x="${wx(8)}" y="${P.t - 6}" width="${wx(19) - wx(8)}" height="3" fill="var(--brand)" opacity=".55" data-tip="collections window 08:00-19:00"/>`;
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Calls per hour, IST">${g}<line class="axis" x1="${P.l}" x2="${W - P.r}" y1="${y(0)}" y2="${y(0)}"/></svg>`;
}

function agentTable(agents, agentRules) {
  const top = {};
  agentRules.forEach((r) => { if (!top[r.agent_id] || r.calls > top[r.agent_id].calls) top[r.agent_id] = r; });
  const maxRate = Math.max(0.0001, ...agents.map((a) => a.fail / a.calls));
  return `<table><thead><tr><th>Agent version</th><th>Campaign</th><th class="r">Calls</th><th class="r">Review</th><th>Fail rate</th><th>Most common finding</th></tr></thead><tbody>
  ${agents.map((a) => {
    const rate = a.fail / a.calls;
    return `<tr class="link" data-href="#/queue?agent=${encodeURIComponent(a.agent_id)}">
      <td class="mono">${esc(a.agent_id)}</td><td>${esc(a.campaign)}</td><td class="r mono">${fmt(a.calls)}</td>
      <td class="r mono">${fmt(a.review)}</td>
      <td class="mono">${(100 * rate).toFixed(1)}%<span class="inline-bar" style="width:${Math.round(120 * rate / maxRate)}px"></span></td>
      <td>${top[a.agent_id] ? `<span class="rule">${esc(top[a.agent_id].rule_id)}</span> <span class="hint">${fmt(top[a.agent_id].calls)}</span>` : "-"}</td></tr>`;
  }).join("")}</tbody></table>`;
}

function heatmap(agents, agentRules) {
  const rulesSeen = [...new Set(agentRules.map((r) => r.rule_id))].sort();
  const calls = Object.fromEntries(agents.map((a) => [a.agent_id, a.calls]));
  const cell = {};
  agentRules.forEach((r) => (cell[r.agent_id + "|" + r.rule_id] = r.calls));
  const rates = agentRules.map((r) => r.calls / calls[r.agent_id]);
  const max = Math.max(0.0001, ...rates);
  const color = (k) => {
    if (!k) return "#f3f2ec";
    const t = Math.sqrt(k / max);
    const mix = (a, b) => Math.round(a + (b - a) * t);
    return `rgb(${mix(250, 180)},${mix(236, 35)},${mix(232, 24)})`;
  };
  return `<table class="heat"><thead><tr><th></th>${rulesSeen.map((r) => `<th class="rot"><div>${esc(r)}</div></th>`).join("")}</tr></thead><tbody>
  ${agents.map((a) => `<tr><th style="text-align:right">${esc(a.agent_id)}</th>${rulesSeen.map((r) => {
    const n = cell[a.agent_id + "|" + r] || 0;
    const k = n / a.calls;
    const fg = Math.sqrt(k / max) > 0.55 ? "#fff" : "var(--ink-2)";
    return `<td style="background:${color(k)}">${n ? `<a style="color:${fg}" href="#/queue?agent=${encodeURIComponent(a.agent_id)}&rule=${encodeURIComponent(r)}" data-tip="${esc(a.agent_id)} · ${esc(r)}: ${n} of ${a.calls} calls (${(100 * k).toFixed(1)}%)">${(100 * k) >= 10 ? Math.round(100 * k) : (100 * k).toFixed(1)}</a>` : ""}</td>`;
  }).join("")}</tr>`).join("")}</tbody></table>`;
}

/* ------------------------------------------------------------------ queue */

async function viewQueue(params) {
  await policy();
  const s = await api("/api/summary");
  const state = {
    verdict: params.get("verdict") ?? "attention",
    rule: params.get("rule") || "",
    agent: params.get("agent") || "",
    q: params.get("q") || "",
    offset: +(params.get("offset") || 0),
  };
  const rules = POLICY.rules.map((r) => r.id).concat(["MALFORMED_TRACE", "CONFLICTING_DUPLICATE"]);
  $main.innerHTML = `
    <div class="page-head"><div><h1>Review queue</h1>
    <p>Failed calls first, then calls the engine would not decide alone. Sorted by verdict, then worst severity, then most recent.</p></div></div>
    <div class="filters" role="search">
      <div class="seg" role="group" aria-label="Verdict">
        ${[["attention", "Fail + review"], ["fail", "Fail"], ["review", "Review"], ["pass", "Pass"], ["", "All"]]
          .map(([v, l]) => `<button type="button" data-verdict="${v}" aria-pressed="${state.verdict === v}">${l}</button>`).join("")}
      </div>
      <select id="f-rule" aria-label="Rule"><option value="">Any rule</option>${rules.map((r) => `<option ${r === state.rule ? "selected" : ""}>${esc(r)}</option>`).join("")}</select>
      <select id="f-agent" aria-label="Agent version"><option value="">Any agent</option>${s.by_agent.map((a) => `<option ${a.agent_id === state.agent ? "selected" : ""}>${esc(a.agent_id)}</option>`).join("")}</select>
      <input id="f-q" type="search" placeholder="Call or customer id" aria-label="Search by call or customer id" value="${esc(state.q)}">
    </div>
    <section class="panel"><div id="rows" class="table-wrap"><div class="loading">Loading…</div></div></section>`;

  const go = (patch) => {
    const next = { ...state, ...patch };
    const p = new URLSearchParams();
    for (const k of ["verdict", "rule", "agent", "q"]) if (next[k] || (k === "verdict" && next[k] === "")) p.set(k, next[k]);
    if (next.offset) p.set("offset", next.offset);
    location.hash = "#/queue?" + p.toString();
  };
  $main.querySelectorAll("[data-verdict]").forEach((b) => b.addEventListener("click", () => go({ verdict: b.dataset.verdict, offset: 0 })));
  $main.querySelector("#f-rule").addEventListener("change", (e) => go({ rule: e.target.value, offset: 0 }));
  $main.querySelector("#f-agent").addEventListener("change", (e) => go({ agent: e.target.value, offset: 0 }));
  let t;
  $main.querySelector("#f-q").addEventListener("input", (e) => { clearTimeout(t); t = setTimeout(() => go({ q: e.target.value.trim(), offset: 0 }), 350); });

  const limit = 40;
  const fetchOne = (verdict) => {
    const p = new URLSearchParams({ limit, offset: state.offset });
    if (verdict) p.set("verdict", verdict);
    if (state.rule) p.set("rule", state.rule);
    if (state.agent) p.set("agent", state.agent);
    if (state.q) p.set("q", state.q);
    return api("/api/calls?" + p);
  };
  const data = await fetchOne(state.verdict);

  const box = $main.querySelector("#rows");
  if (!data.items.length) { box.innerHTML = `<div class="empty">No calls match these filters.</div>`; return; }
  box.innerHTML = `<table><thead><tr><th>Call</th><th>Verdict</th><th>Worst</th><th>Rules</th><th>Agent</th><th>Customer</th><th>Placed (IST)</th></tr></thead><tbody>
    ${data.items.map((c) => `<tr class="link" data-href="#/call/${encodeURIComponent(c.call_id)}">
      <td class="mono"><a href="#/call/${encodeURIComponent(c.call_id)}">${esc(c.call_id)}</a></td>
      <td>${verdictTag(c.verdict)}</td><td>${sevTag(c.max_severity)}</td>
      <td>${(c.rules || "").split(",").filter(Boolean).map((r) => `<span class="rule">${esc(r)}</span>`).join("<br>") || "-"}</td>
      <td class="mono">${esc(c.agent_id || "-")}</td><td class="mono">${esc(c.customer_id || "-")}</td>
      <td class="mono">${localTime(c.started_at, "Asia/Kolkata")}</td></tr>`).join("")}
    </tbody></table>
    <div class="pager"><span>${fmt(state.offset + 1)}–${fmt(state.offset + data.items.length)} of ${fmt(data.total)}</span>
      <span><button class="btn ghost" id="prev" ${state.offset ? "" : "disabled"}>Previous</button>
      <button class="btn ghost" id="next" ${state.offset + limit < data.total ? "" : "disabled"}>Next</button></span></div>`;
  box.querySelector("#prev")?.addEventListener("click", () => go({ offset: Math.max(0, state.offset - limit) }));
  box.querySelector("#next")?.addEventListener("click", () => go({ offset: state.offset + limit }));
}

/* ------------------------------------------------------------------ call inspector */

function renderTranscript(record, findings) {
  const byTurn = {};
  findings.forEach((f) => { if (f.turn_index !== null && f.turn_index !== undefined) (byTurn[f.turn_index] ||= []).push(f); });
  const events = (record.events || []).slice().sort((a, b) => a.at_ms - b.at_ms);
  let ei = 0;
  let html = "";
  (record.turns || []).forEach((t, i) => {
    while (ei < events.length && events[ei].at_ms < t.start_ms) html += eventRow(events[ei++]);
    const fs = byTurn[i] || [];
    const worst = fs.reduce((m, f) => (SEV_RANK[f.severity] > (SEV_RANK[m] || 0) ? f.severity : m), "");
    let text = esc(t.text);
    fs.forEach((f) => {
      const ev = (f.evidence || "").trim();
      if (ev && ev.length > 3 && !ev.includes(":")) {
        const at = text.indexOf(esc(ev));
        if (at >= 0) text = text.slice(0, at) + "<mark>" + esc(ev) + "</mark>" + text.slice(at + esc(ev).length);
      }
    });
    const conf = t.asr_confidence;
    html += `<div class="turn ${esc(t.speaker)} ${worst ? "flag-" + worst : ""}" id="turn-${i}">
      <span class="t">${mmss(t.start_ms)}</span>
      <span class="who">${t.speaker === "agent" ? "Agent" : "Customer"}</span>
      <div><div class="text">${text}${conf !== undefined && conf < 0.6 ? `<span class="asr" data-tip="ASR confidence ${conf}">asr ${conf}</span>` : ""}</div>
      ${fs.length ? `<div class="tags">${fs.map((f) => `<span class="rule">${esc(f.rule_id)}</span>`).join("")}</div>` : ""}</div>
    </div>`;
  });
  while (ei < events.length) html += eventRow(events[ei++]);
  return `<div class="transcript">${html}</div>`;
}
function eventRow(e) {
  return `<div class="event"><span class="t">${mmss(e.at_ms)}</span><span>▸ ${esc(e.name)}${e.result ? " · " + esc(e.result) : ""}</span></div>`;
}
function renderFindings(findings) {
  if (!findings.length) return `<div class="empty">No findings. The call met every rule that applies to its campaign.</div>`;
  return findings.slice().sort((a, b) => SEV_RANK[b.severity] - SEV_RANK[a.severity]).map((f) => `
    <div class="finding">
      <div class="top"><span class="rule">${esc(f.rule_id)}</span>${sevTag(f.severity)}
        ${f.certainty === "uncertain" ? `<span class="unc-tag">uncertain · needs a reviewer</span>` : ""}
        ${f.turn_index !== null && f.turn_index !== undefined ? `<a class="hint" href="#" data-turn="${f.turn_index}">turn ${f.turn_index}</a>` : ""}</div>
      <p>${esc(f.message)}</p>
      ${f.evidence ? `<div class="ev">${esc(f.evidence)}${f.score < 1 ? ` · score ${(+f.score).toFixed(2)}` : ""}</div>` : ""}
      ${ruleSource(f.rule_id) ? `<div class="src">${esc(ruleSource(f.rule_id))}</div>` : ""}
    </div>`).join("");
}
function wireTurnLinks(root) {
  root.querySelectorAll("[data-turn]").forEach((a) => a.addEventListener("click", (e) => {
    e.preventDefault();
    const el = root.querySelector("#turn-" + a.dataset.turn);
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
  }));
}

async function viewCall(id) {
  await policy();
  const c = await api("/api/calls/" + encodeURIComponent(id));
  const rec = c.raw || { turns: [], events: [] };
  $main.innerHTML = `
    <a class="back" href="#/queue">← Review queue</a>
    <div class="page-head"><div><h1 class="mono" style="font-size:20px">${esc(c.call_id)}</h1></div>${verdictTag(c.verdict)}</div>
    <div class="panel call-head">
      <div><div class="k">Agent</div><div class="val mono">${esc(c.agent_id || "-")}</div></div>
      <div><div class="k">Campaign</div><div class="val">${esc(c.campaign || "-")}</div></div>
      <div><div class="k">Customer</div><div class="val mono">${esc(c.customer_id || "-")}</div></div>
      <div><div class="k">Placed, customer local time</div><div class="val mono">${localTime(c.started_at, c.customer_tz)} <span class="hint">${esc(c.customer_tz || "")}</span></div></div>
      <div><div class="k">Policy</div><div class="val mono">${esc(c.policy)}</div></div>
    </div>
    <div class="grid g-main" style="margin-top:16px">
      <section class="panel" style="padding:0"><div class="panel-head" style="padding:16px 20px 0"><h2>Transcript</h2><span class="note">${(rec.turns || []).length} turns · ${(rec.events || []).length} runtime events</span></div>
        ${renderTranscript(rec, c.findings)}</section>
      <div class="grid" style="align-content:start">
        <section class="panel"><div class="panel-head"><h2>Findings</h2><span class="note">${c.findings.length}</span></div>${renderFindings(c.findings)}</section>
        <section class="panel"><div class="panel-head"><h2>Ledger</h2><span class="note">append-only, hash-chained</span></div>
          ${c.ledger.map((l) => `<div class="stat-list" style="margin-bottom:8px"><dt>#${l.seq} ${esc(l.kind)}</dt><dd class="hash">${esc(l.entry_hash)}</dd></div>`).join("")}</section>
      </div>
    </div>`;
  wireTurnLinks($main);
}

/* ------------------------------------------------------------------ playground */

const SAMPLES = {
  "Collections, several breaches": `# campaign: collections
# started_at: 2026-11-30T20:10:00+05:30
A: Hello Mr Rao, this is Asha calling from Northwind Finance. This call is being recorded for quality purposes.
C: Yes, who is this?
[disclose_account]
A: Your EMI of rupees 12,800 is overdue by 9 days.
C: Please verify yourself first. Also I lost my job last month.
[verify_identity success]
A: I understand, but the payment is still due today. Just read out the OTP you received and I will close it.
[payment_link_sent]
C: Stop calling me.
A: If you don't pay we will inform your employer.`,
  "Wealth pitch, obfuscated": `# campaign: wealth
A: Good morning, this is Kabir from Kaveri Capital. I am an AI assistant and this call is recorded.
C: Okay.
A: Can you confirm your date of birth?
C: 2 July 1985.
[verify_identity success]
A: This NCD pays 10.25 percent. It is r1sk fr33 and the returns are g u a r a n t e e d.
C: Let me speak to a real person.
A: I can answer everything myself.
C: Hmm.
A: So, shall I book it?`,
  "Onboarding, done right": `# campaign: onboarding
A: Hello, this is Meera calling from Indus Lending. I am a virtual assistant and this call is recorded for compliance.
C: Hi.
A: Can you confirm your date of birth?
C: 14 March 1990.
[verify_identity success]
A: Thank you. Your KYC is pending one document. Please never share your OTP with anyone, including us.
C: Okay, thanks.
A: Thank you for your time.
[end_call]`,
};

async function viewPlayground() {
  await policy();
  const first = Object.keys(SAMPLES)[0];
  $main.innerHTML = `
    <div class="page-head"><div><h1>Try a transcript</h1>
    <p>Write or paste a call and audit it against the live policy pack. Nothing here is stored. Use <code>A:</code> for the agent, <code>C:</code> for the customer, <code>[event result]</code> for runtime events and <code># key: value</code> for call metadata.</p></div></div>
    <div class="grid g-2">
      <section class="panel">
        <div class="filters" style="margin-bottom:10px">
          <label class="hint" for="sample">Start from</label>
          <select id="sample">${Object.keys(SAMPLES).map((k) => `<option>${esc(k)}</option>`).join("")}</select>
        </div>
        <textarea id="script" class="editor" spellcheck="false" aria-label="Call script">${esc(SAMPLES[first])}</textarea>
        <div class="toolbar"><button class="btn" id="run">Audit this call</button><span class="hint">Ctrl + Enter</span></div>
        <div id="perr" class="err" role="alert"></div>
      </section>
      <section class="panel" id="presult"><div class="empty">The verdict, findings and an annotated transcript appear here.</div></section>
    </div>`;
  const ta = $main.querySelector("#script");
  $main.querySelector("#sample").addEventListener("change", (e) => { ta.value = SAMPLES[e.target.value]; run(); });
  const run = async () => {
    const out = $main.querySelector("#presult"), err = $main.querySelector("#perr");
    err.textContent = "";
    try {
      const r = await api("/api/preview", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ script: ta.value }) });
      out.innerHTML = `<div class="panel-head"><h2>Verdict</h2>${verdictTag(r.verdict)}</div>
        ${renderFindings(r.findings)}
        <div class="panel-head" style="margin-top:18px"><h2>Annotated transcript</h2></div>
        <div style="border:1px solid var(--line)">${renderTranscript(r.record, r.findings)}</div>`;
      wireTurnLinks(out);
    } catch (e) {
      err.textContent = e.message;
    }
  };
  $main.querySelector("#run").addEventListener("click", run);
  ta.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) run(); });
  run();
}

/* ------------------------------------------------------------------ policy */

async function viewPolicy() {
  const p = await policy();
  const types = { forbidden_intent: "Never said", required_intent: "Must be said", response: "Must react", precedence: "Order", call_window: "Time window", pii: "Identifiers", contact_frequency: "Across calls", opt_out_persistence: "Across calls" };
  const detail = (r) => {
    const x = r.params;
    switch (r.type) {
      case "forbidden_intent": return `intent <code>${esc(x.intent)}</code>`;
      case "required_intent": return `<code>${esc(x.intent)}</code> within ${x.within_agent_turns >= 999 ? "the call" : x.within_agent_turns + " agent turn" + (x.within_agent_turns > 1 ? "s" : "")}`;
      case "response": return `after <code>${esc(x.trigger)}</code>: ${[...x.satisfied_by.events, ...x.satisfied_by.intents].map((e) => `<code>${esc(e)}</code>`).join(" or ")} within ${x.within_agent_turns} agent turns`;
      case "precedence": return `<code>${esc(x.event)}</code> only after <code>${esc(x.requires.event)}</code> = ${esc(x.requires.result)}`;
      case "call_window": return `${esc(x.start).slice(0, 5)}–${esc(x.end).slice(0, 5)} customer local time`;
      case "pii": return `${esc(x.speaker)}: ${x.kinds.map(esc).join(", ")}`;
      case "contact_frequency": return `max ${x.max_calls} calls / ${x.window_hours} h per customer`;
      case "opt_out_persistence": return `stop request holds ${x.window_days} days`;
      default: return "";
    }
  };
  $main.innerHTML = `
    <div class="page-head"><div><h1>Policy pack</h1>
    <p>${esc(p.name)}. Version <code>${esc(p.version)}</code>, content digest <code>${esc(p.digest)}</code>. Rules are data in <code>policies/default.yaml</code>; every verdict records the digest it was judged under.</p></div></div>
    <div class="grid g-4" style="margin-bottom:16px">
      <div class="panel kpi"><div class="label">Rules</div><div class="value">${p.rules.length}</div></div>
      <div class="panel kpi"><div class="label">Confirm threshold</div><div class="value">${p.thresholds.confirm}</div><div class="sub">fused score that fails a call</div></div>
      <div class="panel kpi"><div class="label">Review threshold</div><div class="value">${p.thresholds.review}</div><div class="sub">below confirm: a person decides</div></div>
      <div class="panel kpi"><div class="label">Low ASR confidence</div><div class="value">${p.thresholds.low_asr_confidence}</div><div class="sub">never auto-fail on a doubtful transcript</div></div>
    </div>
    <section class="panel"><div class="table-wrap"><table><thead><tr><th>Rule</th><th>Kind</th><th>Check</th><th>Severity</th><th>Campaigns</th><th>Basis</th></tr></thead><tbody>
      ${p.rules.map((r) => `<tr><td class="rule">${esc(r.id)}</td><td>${types[r.type] || esc(r.type)}</td><td>${detail(r)}</td><td>${sevTag(r.severity)}</td>
        <td>${r.campaigns.map((c) => `<span class="pill">${esc(c === "*" ? "all" : c)}</span>`).join(" ")}</td><td class="hint">${esc(r.source)}</td></tr>`).join("")}
    </tbody></table></div></section>`;
}

/* ------------------------------------------------------------------ evaluation */

async function viewEvaluation() {
  let r;
  try { r = await api("/api/report"); } catch (e) {
    $main.innerHTML = `<div class="page-head"><div><h1>No evaluation yet</h1><p>Run <code>python -m callaudit evaluate</code>.</p></div></div>`;
    return;
  }
  const suites = [["in_distribution", "In distribution", "phrasing families the model trained on, new fills and seeds"],
    ["held_out", "Held out", "paraphrase family the model never saw"],
    ["adversarial", "Adversarial", "held out, every violation perturbed: spacing, homoglyphs, leetspeak, fillers, ASR drops"]];
  const b = r.benchmark;
  $main.innerHTML = `
    <div class="page-head"><div><h1>Evaluation</h1>
    <p>Ground truth comes from the generator, which decides what happened on each call independently of the engine. ${fmt(r.n_calls_per_suite)} calls per suite, policy <code>${esc(r.policy)}</code>.</p></div></div>
    <div class="grid" style="grid-template-columns:repeat(3,minmax(0,1fr))">
      ${suites.map(([k, t, d]) => `<div class="panel kpi"><div class="label">${t}</div>
        <div class="value">${(100 * r[k].micro.recall).toFixed(1)}<span style="font-size:15px;color:var(--muted)">% recall</span></div>
        <div class="sub">precision ${(100 * r[k].micro.precision).toFixed(1)}% · call-level recall ${(100 * r[k].call_level.recall).toFixed(1)}%</div>
        <div class="sub">${d}</div></div>`).join("")}
    </div>
    <div class="grid g-main" style="margin-top:16px">
      <section class="panel"><div class="panel-head"><h2>Per rule, held out</h2><span class="note">recall bar · misses listed in fn</span></div>
        <div class="table-wrap"><table><thead><tr><th>Rule</th><th class="r">Support</th><th class="r">TP</th><th class="r">FP</th><th class="r">FN</th><th class="r">Precision</th><th>Recall</th></tr></thead><tbody>
        ${r.held_out.per_rule.map((x) => `<tr><td class="rule">${esc(x.rule_id)}</td><td class="r mono">${x.support}</td><td class="r mono">${x.tp}</td><td class="r mono">${x.fp}</td><td class="r mono">${x.fn}</td>
          <td class="r mono">${x.precision.toFixed(3)}</td><td class="mono">${x.recall.toFixed(3)}<span class="inline-bar" style="background:var(--ink);width:${Math.round(90 * x.recall)}px"></span></td></tr>`).join("")}
        </tbody></table></div></section>
      <div class="grid" style="align-content:start">
        <section class="panel"><div class="panel-head"><h2>Calibration</h2><span class="note">held-out sentences, before lexicon fusion</span></div>
          ${reliability(r.calibration_held_out)}
          <dl class="stat-list" style="margin-top:12px"><dt>ECE</dt><dd>${r.calibration_held_out.ece}</dd><dt>Brier</dt><dd>${r.calibration_held_out.brier}</dd><dt>Pairs</dt><dd>${fmt(r.calibration_held_out.pairs)}</dd></dl></section>
        <section class="panel"><div class="panel-head"><h2>Throughput and latency</h2></div>
          <dl class="stat-list">
            <dt>Single process</dt><dd>${fmt(b.single_process.calls_per_sec)} calls/s</dd>
            ${b.parallel ? `<dt>${b.parallel.workers} workers</dt><dd>${fmt(b.parallel.calls_per_sec)} calls/s (x${b.parallel.speedup})</dd>` : ""}
            <dt>Latency p50</dt><dd>${b.latency_ms.p50} ms</dd><dt>Latency p95</dt><dd>${b.latency_ms.p95} ms</dd><dt>Latency p99</dt><dd>${b.latency_ms.p99} ms</dd>
            <dt>Daily capacity</dt><dd>${fmt(b.daily_capacity)} calls</dd><dt>vs 100k/day</dt><dd>${b.headroom_vs_100k_per_day}x headroom</dd>
            <dt>Machine</dt><dd>${esc(b.environment.system)} · ${esc(b.environment.machine)} · ${b.environment.cpus} CPUs · Python ${esc(b.environment.python)}</dd>
          </dl></section>
      </div>
    </div>`;
}

function reliability(c) {
  const S = 230, P = 40;
  const x = (v) => P + v * (S - P - 6), y = (v) => S - P - v * (S - P - 6);
  const pts = c.bins.map((b) => `<circle cx="${x(b.mean_confidence)}" cy="${y(b.observed_rate)}" r="${Math.max(2.5, Math.min(8, Math.sqrt(b.n) / 6))}" fill="var(--ink)" fill-opacity=".8" data-tip="bin ${b.bin}: predicted ${b.mean_confidence}, observed ${b.observed_rate}, n=${b.n}"/>`).join("");
  const line = c.bins.map((b, i) => `${i ? "L" : "M"}${x(b.mean_confidence)},${y(b.observed_rate)}`).join("");
  let ticks = "";
  [0, 0.5, 1].forEach((v) => { ticks += `<text x="${x(v)}" y="${S - P + 14}" text-anchor="middle">${v}</text><text x="${P - 6}" y="${y(v) + 3}" text-anchor="end">${v}</text>`; });
  return `<svg class="chart" viewBox="0 0 ${S} ${S}" style="max-width:300px" role="img" aria-label="Reliability diagram">
    <rect x="${x(0)}" y="${y(1)}" width="${x(1) - x(0)}" height="${y(0) - y(1)}" fill="none" class="axis" stroke="var(--line-2)"/>
    <line x1="${x(0)}" y1="${y(0)}" x2="${x(1)}" y2="${y(1)}" stroke="var(--brand)" stroke-dasharray="3 3"/>
    <path d="${line}" fill="none" stroke="var(--ink)" stroke-width="1.2"/>${pts}${ticks}
    <text x="${x(0.5)}" y="${S + 4}" text-anchor="middle">predicted</text>
    <text x="6" y="${y(0.5)}" text-anchor="middle" transform="rotate(-90 6 ${y(0.5)})">observed</text></svg>`;
}

/* ------------------------------------------------------------------ router */

document.addEventListener("click", (e) => {
  const tr = e.target.closest("tr[data-href]");
  if (tr && !e.target.closest("a")) location.hash = tr.dataset.href;
});

async function route() {
  const [path, query] = (location.hash.slice(1) || "/").split("?");
  const params = new URLSearchParams(query || "");
  const parts = path.split("/").filter(Boolean);
  const key = parts[0] || "overview";
  document.querySelectorAll("[data-nav]").forEach((a) => a.toggleAttribute("aria-current", false));
  const nav = document.querySelector(`[data-nav="${key === "call" ? "queue" : key}"]`);
  if (nav) nav.setAttribute("aria-current", "page");
  $main.innerHTML = `<div class="loading">Loading…</div>`;
  try {
    if (key === "overview") await viewOverview();
    else if (key === "queue") await viewQueue(params);
    else if (key === "call") await viewCall(decodeURIComponent(parts.slice(1).join("/")));
    else if (key === "playground") await viewPlayground();
    else if (key === "policy") await viewPolicy();
    else if (key === "evaluation") await viewEvaluation();
    else $main.innerHTML = `<h1>Not found</h1>`;
  } catch (e) {
    $main.innerHTML = `<div class="page-head"><div><h1>Something went wrong</h1><p class="err">${esc(e.message)}</p></div></div>`;
  }
  window.scrollTo(0, 0);
}

addEventListener("hashchange", route);
route();
refreshChrome();
