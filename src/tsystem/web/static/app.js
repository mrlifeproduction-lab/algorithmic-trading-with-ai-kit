/* Trading System · local web interface. Plain JavaScript, no libraries.
   Every text coming from the server is inserted with textContent (never as HTML). */
"use strict";

const TOKEN = (document.querySelector('meta[name="session-token"]') || {}).content || "";
const ICONS = {
  overview: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="9" rx="2"/><rect x="14" y="3" width="7" height="5" rx="2"/><rect x="14" y="12" width="7" height="9" rx="2"/><rect x="3" y="16" width="7" height="5" rx="2"/></svg>',
  run: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polygon points="6 4 20 12 6 20 6 4"/></svg>',
  settings: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="7" x2="20" y2="7"/><line x1="4" y1="17" x2="20" y2="17"/><circle cx="9" cy="7" r="2.4" fill="var(--bg)"/><circle cx="15" cy="17" r="2.4" fill="var(--bg)"/></svg>',
  reports: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><polyline points="14 3 14 8 19 8"/><line x1="9" y1="13" x2="15" y2="13"/><line x1="9" y1="17" x2="13" y2="17"/></svg>',
  help: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7"/><line x1="12" y1="17" x2="12" y2="17.01"/></svg>',
  strategies: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 17 9 11 13 15 21 7"/><polyline points="15 7 21 7 21 13"/></svg>',
  refresh: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.5 15a9 9 0 1 1-2.1-9.4L23 10"/></svg>',
};
const PAGES = [
  { id: "overview", label: "Overview", title: "Overview", sub: "Your paper account at a glance" },
  { id: "run", label: "Run", title: "Run", sub: "Checks, data and daily cycles with one click" },
  { id: "strategies", label: "Strategies", title: "Strategies", sub: "The strategies in your strategies/ folder" },
  { id: "settings", label: "Settings", title: "Settings", sub: "The few values you can change here" },
  { id: "reports", label: "Reports", title: "Reports", sub: "Everything the system has written for you" },
  { id: "help", label: "Help", title: "Help", sub: "First steps and safety notes" },
];

const state = { page: "overview", strategies: null, overview: null, commands: null, settings: null, job: null, jobOffset: 0, pollTimer: null, edits: {} };

/* ------------------------------------------------------------------ helpers */
function h(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "html") node.innerHTML = value; // only constant icon strings are passed here
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child.nodeType ? child : document.createTextNode(String(child)));
  }
  return node;
}
async function api(path, options) {
  const opts = Object.assign({ headers: {} }, options || {});
  if (opts.body !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.headers["X-Session-Token"] = TOKEN;
    opts.body = JSON.stringify(opts.body);
  }
  let response;
  try { response = await fetch(path, opts); }
  catch (err) { throw new Error("The local server does not answer. Is the window that started it still open?"); }
  let body = {};
  try { body = await response.json(); } catch (err) { /* empty body */ }
  if (!response.ok) throw new Error(body.error || `Error ${response.status}`);
  return body;
}
const money = (v, cur) => v === null || v === undefined ? "—" : new Intl.NumberFormat("en-US", { style: "currency", currency: cur || "USD", maximumFractionDigits: 2 }).format(v);
const num = (v, d = 2) => v === null || v === undefined || v === "" ? "—" : Number(v).toLocaleString("en-US", { maximumFractionDigits: d });
const pct = (v) => v === null || v === undefined ? "—" : `${Number(v).toFixed(2)} %`;
const dash = (v) => v === null || v === undefined || v === "" ? "—" : v;

function toast(message, bad) {
  let box = document.querySelector(".toasts");
  if (!box) { box = h("div", { class: "toasts" }); document.body.append(box); }
  const node = h("div", { class: "toast" + (bad ? " bad" : ""), text: message });
  box.append(node);
  setTimeout(() => node.remove(), bad ? 7000 : 3800);
}
function modal({ title, body, confirmLabel, danger, onConfirm, cancelLabel }) {
  const overlay = h("div", { class: "overlay" });
  const close = () => overlay.remove();
  const confirmBtn = h("button", { class: "btn " + (danger ? "danger" : "primary"), text: confirmLabel || "OK" });
  const cancelBtn = h("button", { class: "btn", text: cancelLabel || "Cancel", onclick: close });
  confirmBtn.addEventListener("click", async () => {
    confirmBtn.disabled = true;
    try { if ((await onConfirm(overlay)) !== false) close(); } finally { confirmBtn.disabled = false; }
  });
  overlay.addEventListener("click", (e) => { if (e.target === overlay) close(); });
  overlay.append(h("div", { class: "modal", role: "dialog", "aria-modal": "true" }, h("h3", { text: title }), body, h("div", { class: "actions" }, cancelBtn, confirmBtn)));
  document.body.append(overlay);
  const first = overlay.querySelector("input");
  (first || confirmBtn).focus();
  return overlay;
}
function empty(title, text) { return h("div", { class: "empty" }, h("b", { text: title }), text || ""); }
function table(columns, rows, emptyTitle, emptyText) {
  if (!rows.length) return empty(emptyTitle, emptyText);
  const head = h("tr", {}, columns.map((c) => h("th", { class: c.num ? "num" : "", text: c.label })));
  const body = rows.map((r) => h("tr", {}, columns.map((c) => {
    const raw = r[c.key];
    const cell = c.render ? c.render(raw, r) : dash(raw);
    return h("td", { class: c.num ? "num" : "" }, cell);
  })));
  return h("div", { class: "table-wrap" }, h("table", {}, h("thead", {}, head), h("tbody", {}, body)));
}
function tag(text, kind) { return h("span", { class: "tag " + (kind || "") }, h("i", { class: "dot" }), text); }

/* ------------------------------------------------------------------ charts */
function lineChart(points, opts) {
  const W = 800, H = opts.height || 240, L = 64, R = 14, T = 14, B = 28;
  const wrap = h("div", { class: "chart" });
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", opts.label);
  const add = (name, attrs, parent) => { const n = document.createElementNS(ns, name); for (const k in attrs) n.setAttribute(k, attrs[k]); (parent || svg).append(n); return n; };
  const ys = points.map((p) => p.y);
  let lo = Math.min(...ys), hi = Math.max(...ys);
  if (opts.zero !== undefined) { lo = Math.min(lo, opts.zero); hi = Math.max(hi, opts.zero); }
  if (hi === lo) { const d = Math.abs(hi) * 0.01 || 1; hi += d; lo -= d; }
  const pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
  const X = (i) => points.length === 1 ? (L + W - R) / 2 : L + (i * (W - L - R)) / (points.length - 1);
  const Y = (v) => T + ((hi - v) * (H - T - B)) / (hi - lo);
  const id = "g" + Math.random().toString(36).slice(2, 8);
  const defs = add("defs", {});
  const grad = add("linearGradient", { id, x1: 0, y1: 0, x2: 0, y2: 1 }, defs);
  add("stop", { offset: "0%", "stop-color": opts.color, "stop-opacity": 0.35 }, grad);
  add("stop", { offset: "100%", "stop-color": opts.color, "stop-opacity": 0.02 }, grad);
  const grid = add("g", { class: "grid" });
  for (let k = 0; k <= 4; k++) {
    const v = lo + ((hi - lo) * k) / 4, y = Y(v);
    add("line", { x1: L, x2: W - R, y1: y, y2: y }, grid);
    const t = add("text", { x: L - 8, y: y + 4, "text-anchor": "end" }, svg); t.textContent = opts.fmt(v);
  }
  [0, Math.floor((points.length - 1) / 2), points.length - 1].filter((v, i, a) => a.indexOf(v) === i).forEach((i, k, a) => {
    const t = add("text", { x: X(i), y: H - 8, "text-anchor": a.length === 1 ? "middle" : (k === 0 ? "start" : (k === a.length - 1 ? "end" : "middle")) }, svg);
    t.textContent = points[i].x;
  });
  const line = points.map((p, i) => `${i ? "L" : "M"}${X(i).toFixed(1)},${Y(p.y).toFixed(1)}`).join(" ");
  const base = opts.zero !== undefined ? Y(opts.zero) : H - B;
  if (points.length > 1) {
    add("path", { d: `${line} L${X(points.length - 1).toFixed(1)},${base} L${X(0).toFixed(1)},${base} Z`, fill: `url(#${id})` });
    add("path", { d: line, fill: "none", stroke: opts.color, "stroke-width": 2.4, "stroke-linejoin": "round", "stroke-linecap": "round" });
  } else {
    add("circle", { cx: X(0), cy: Y(points[0].y), r: 5, fill: opts.color });
  }
  const mark = add("circle", { r: 5, fill: opts.color, stroke: "#fff", "stroke-width": 2, opacity: 0 });
  const vline = add("line", { y1: T, y2: H - B, stroke: opts.color, "stroke-opacity": 0.4, opacity: 0 });
  const hit = add("rect", { x: L, y: T, width: W - L - R, height: H - T - B, fill: "transparent" });
  const tip = h("div", { class: "tip" });
  hit.addEventListener("pointermove", (e) => {
    const box = svg.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W;
    let i = points.length === 1 ? 0 : Math.round(((px - L) / (W - L - R)) * (points.length - 1));
    i = Math.max(0, Math.min(points.length - 1, i));
    const p = points[i];
    mark.setAttribute("cx", X(i)); mark.setAttribute("cy", Y(p.y)); mark.setAttribute("opacity", 1);
    vline.setAttribute("x1", X(i)); vline.setAttribute("x2", X(i)); vline.setAttribute("opacity", 1);
    tip.textContent = `${p.x} · ${opts.fmt(p.y)}`;
    tip.style.left = `${(X(i) / W) * 100}%`; tip.style.top = `${(Y(p.y) / H) * box.height}px`;
    tip.classList.add("on");
  });
  hit.addEventListener("pointerleave", () => { mark.setAttribute("opacity", 0); vline.setAttribute("opacity", 0); tip.classList.remove("on"); });
  wrap.append(svg, tip);
  return wrap;
}

/* ------------------------------------------------------------------ pages */
function banner(kind, title, text) {
  return h("div", { class: "banner " + kind }, h("div", {}, h("b", { text: title }), text));
}
function renderOverview(o) {
  const cur = o.currency;
  const out = h("div", { class: "stack" });
  if (o.config_error) out.append(banner("bad", "The configuration has a problem", o.config_error));
  if (o.pause) out.append(banner("bad", "The system is PAUSED", `${dash(o.pause.reason)} (${dash(o.pause.origin)}, ${dash(o.pause.time_utc)}). Only exits are built until you resume from the Run page.`));
  if (o.change_control.status === "drift") out.append(banner("bad", "Configuration changed outside the change log", o.change_control.detail + ". The evening cycle only allows exits."));
  const keysOk = o.env.BROKER_API_KEY === "present" && o.env.BROKER_API_SECRET === "present";
  const cc = o.change_control.status;
  const pills = [
    ["Mode: " + String(o.mode).toUpperCase(), o.mode === "paper" ? "ok" : "bad"],
    [o.pause ? "Paused" : "Running", o.pause ? "bad" : "ok"],
    [cc === "ok" ? "Change control: matches log" : cc === "no_baseline" ? "Change control: setup phase" : "Change control: " + cc, cc === "ok" ? "ok" : cc === "no_baseline" ? "warn" : "bad"],
    [keysOk ? "Broker keys: present" : "Broker keys: " + (o.env.BROKER_API_KEY || "missing"), keysOk ? "ok" : "warn"],
  ];
  out.append(h("div", { class: "pills" }, pills.map(([text, kind]) => h("span", { class: "pill " + kind }, h("i", { class: "dot" }), text))));

  const s = o.series, last = s[s.length - 1];
  if (!s.length) {
    out.append(h("div", { class: "hero" }, h("h2", { text: "No paper trading data yet" }),
      h("p", { text: "The charts and figures appear after the first evening and morning cycles have run on your paper account. To see how the system works right now, run the example: it uses made-up data and a fake broker, so nothing is sent anywhere." }),
      h("button", { class: "btn light", text: "Open the Run page", onclick: () => go("run") })));
  } else {
    out.append(h("div", { class: "kpis" },
      h("div", { class: "kpi accent" }, h("div", { class: "label", text: "Equity" }), h("div", { class: "value", text: money(last.equity, cur) }), h("div", { class: "note", text: "on " + last.date })),
      h("div", { class: "kpi" }, h("div", { class: "label", text: "Cash" }), h("div", { class: "value", text: money(last.cash, cur) }), h("div", { class: "note", text: "on " + last.date })),
      h("div", { class: "kpi" }, h("div", { class: "label", text: "Drawdown" }), h("div", { class: "value", text: pct(last.drawdown_pct) }), h("div", { class: "note", text: "from the highest equity" })),
      h("div", { class: "kpi" }, h("div", { class: "label", text: "Open positions" }), h("div", { class: "value", text: String(o.positions.length) }), h("div", { class: "note", text: `${o.state.queued_orders} order(s) queued` }))));
    const eq = h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Equity" }), h("span", { class: "muted", text: `${s[0].date} to ${last.date}` })));
    eq.append(lineChart(s.map((p) => ({ x: p.date, y: p.equity })), { color: "#2f6fed", fmt: (v) => num(v, 0), label: "Account equity over time", height: 250 }));
    eq.append(h("p", { class: "hint", text: "Paper money, not real. The first days are mostly noise: a short history says little." }));
    const dd = h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Drawdown" }), h("span", { class: "muted", text: "drop from the highest equity" })));
    dd.append(lineChart(s.map((p) => ({ x: p.date, y: -p.drawdown_pct })), { color: "#d92d20", fmt: (v) => `${v.toFixed(1)}%`, label: "Drawdown over time", height: 170, zero: 0 }));
    out.append(eq, dd);
  }

  out.append(h("div", { class: "cols" },
    h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Open positions" })),
      table([{ key: "component", label: "Part" }, { key: "ticker", label: "Ticker" }, { key: "shares", label: "Shares", num: true, render: (v) => num(v, 4) },
        { key: "entry_price", label: "Entry", num: true, render: (v) => num(v) }, { key: "stop_price", label: "Stop", num: true, render: (v) => num(v) },
        { key: "status", label: "Status", render: (v) => v ? tag(v, v === "open" ? "ok" : "warn") : "—" }], o.positions, "No open position", "The system holds nothing right now.")),
    h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Strategies" })),
      table([{ key: "component", label: "Component" }, { key: "type", label: "Type" },
        { key: "state", label: "State", render: (v) => tag(dash(v), v === "active" ? "ok" : v === "out" || v === "review" ? "bad" : "warn") }], o.strategies, "No strategy loaded", "Check config/strategies.yaml."))));

  out.append(h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Latest executions" }), h("span", { class: "muted", text: "newest first" })),
    table([{ key: "session_date", label: "Date" }, { key: "ticker", label: "Ticker" }, { key: "kind", label: "Kind", render: (v) => v ? tag(v, v === "stop" ? "bad" : "") : "—" },
      { key: "side", label: "Side" }, { key: "qty", label: "Shares", num: true, render: (v) => num(v, 4) }, { key: "fill_price", label: "Fill price", num: true, render: (v) => num(v) },
      { key: "ref_price", label: "Reference", num: true, render: (v) => num(v) }, { key: "component", label: "Part" }], o.trades, "No execution yet", "Fills appear here after the first morning check.")));

  out.append(h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Warnings and problems" }), h("span", { class: "muted", text: "last 7 days" })),
    table([{ key: "time_utc", label: "Time (UTC)" }, { key: "level", label: "Level", render: (v) => tag(dash(v), v === "CRITICAL" ? "bad" : "warn") }, { key: "code", label: "Code" }, { key: "message", label: "Message" }],
      o.events, "All quiet", "No WARNING or CRITICAL event in the last 7 days.")));
  out.append(h("p", { class: "muted", text: "Paper trading only. Nothing here is a forecast, a promise of return or financial advice." }));
  return out;
}

function renderRun() {
  const out = h("div", { class: "stack" });
  const card = h("div", { class: "card console-card", id: "console-card" }, h("div", { class: "card-head" }, h("h2", { text: "Output" }), h("span", { id: "job-chip" })),
    h("pre", { class: "console", id: "console", text: "Nothing has been run yet. Pick a command below: its output appears here." }));
  out.append(card);
  const groups = {};
  for (const c of state.commands) (groups[c.group] = groups[c.group] || []).push(c);
  const order = ["Check", "Data", "Cycles", "Safety"];
  const titles = { Check: "Check", Data: "Data", Cycles: "Daily cycles", Safety: "Safety" };
  for (const g of order) {
    if (!groups[g]) continue;
    out.append(h("div", {}, h("div", { class: "group-title", text: titles[g] }),
      h("div", { class: "cmd-grid" }, groups[g].map((c) => h("div", { class: "cmd" },
        h("div", { class: "row" }, h("h3", { text: c.label }), c.level === "paper" ? tag("paper account", "warn") : c.level === "write" ? tag("writes files", "") : tag("read only", "ok")),
        h("p", { text: c.description }),
        h("div", { class: "row" }, h("span", {}), h("button", { class: "btn primary small", text: "Run", onclick: () => askRun(c) })))))));
  }
  return out;
}
function askRun(c) {
  const fields = {};
  const body = h("div", {}, c.confirm ? h("p", { text: c.confirm }) : h("p", { text: c.description }));
  for (const p of c.params) {
    const input = h("input", { type: "text", autocomplete: "off", maxlength: "300" });
    fields[p.name] = input;
    body.append(h("label", { text: p.label }), h("div", { class: "help", text: p.help }), input);
  }
  const go2 = async () => {
    const params = {};
    for (const [k, el] of Object.entries(fields)) params[k] = el.value;
    try { await startJob(c, params); } catch (err) { toast(err.message, true); return false; }
  };
  if (!c.confirm && !c.params.length) { go2(); return; }
  modal({ title: c.label, body, confirmLabel: c.level === "paper" ? "Run on paper account" : "Run", danger: c.level === "paper", onConfirm: go2 });
}
async function startJob(c, params) {
  const job = await api("/api/run", { body: { command: c.id, params, confirmed: true } });
  state.job = job; state.jobOffset = 0;
  const box = document.getElementById("console");
  if (box) box.textContent = "";
  const card = document.getElementById("console-card");
  if (card) card.scrollIntoView({ behavior: "smooth", block: "start" });
  pollJob();
}
function paintJob(job) {
  const chip = document.getElementById("job-chip"), box = document.getElementById("console");
  if (!chip || !box) return;
  const kinds = { running: "warn", ok: "ok", failed: "bad", timeout: "bad", error: "bad" };
  const names = { running: "Running…", ok: "Finished", failed: "Finished with a problem", timeout: "Stopped: time limit", error: "Could not start" };
  chip.replaceChildren(job.status === "running" ? h("span", { class: "tag warn" }, h("i", { class: "spinner" }), ` ${job.label}`) : tag(`${job.label}: ${names[job.status]}${job.exit_code !== null && job.status !== "ok" ? ` (code ${job.exit_code})` : ""}`, kinds[job.status]),
    job.status === "running" ? h("button", { class: "btn small gap-left", text: "Stop", onclick: () => api(`/api/jobs/${job.id}/stop`, { body: {} }).catch((e) => toast(e.message, true)) }) : "");
  const near = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  box.textContent += job.output;
  if (near) box.scrollTop = box.scrollHeight;
}
async function pollJob() {
  clearTimeout(state.pollTimer);
  if (!state.job) return;
  try {
    const job = await api(`/api/jobs/${state.job.id}?offset=${state.jobOffset}`);
    paintJob(job);
    state.jobOffset = job.length;
    if (job.status === "running") state.pollTimer = setTimeout(pollJob, 900);
    else if (state.page === "overview") refresh(true);
  } catch (err) { toast(err.message, true); }
}

function renderStrategies(s) {
  const out = h("div", { class: "stack" });
  out.append(banner("info", "How it works",
    "Each strategy is a folder inside strategies/ with a card.yaml and a strategy.py (see docs/strategy_format.md; the book shows how to ask Claude to write them). "
    + "Copy a new folder there and press «Load / refresh». A strategy that loads is NOT validated: it is only readable by the system and it does not trade."));
  out.append(h("div", { class: "card console-card", id: "console-card" }, h("div", { class: "card-head" }, h("h2", { text: "Output" }), h("span", { id: "job-chip" })),
    h("pre", { class: "console", id: "console", text: "Nothing has been run yet. Press «Backtest» on a strategy: its output appears here." })));
  out.append(h("p", { class: "muted", text: `${s.count} found in the folder, ${s.loadable} accepted.` }));
  if (!s.items.length) { out.append(empty("No strategy found", "Copy a strategy folder into strategies/ and press Load / refresh.")); return out; }
  out.append(h("div", { class: "cmd-grid" }, s.items.map((i) => {
    const params = Object.entries(i.params || {}).map(([k, v]) => `${k} = ${v}`).join(" · ") || "no parameters";
    return h("div", { class: "cmd" },
      h("div", { class: "row" }, h("h3", { text: i.name }), h("span", {}, tag(i.kind === "demo" ? "demo" : "yours", ""), " ", i.loadable ? tag("accepted", "ok") : tag("rejected", "bad"))),
      h("p", { text: i.description }),
      h("div", { class: "mono muted meta", text: `id: ${i.id}` }),
      h("div", { class: "muted meta", text: `Indicators: ${(i.indicators || []).join(", ") || "—"}` }),
      h("div", { class: "muted meta", text: `Tickers: ${(i.tickers || []).join(", ") || "—"}` }),
      h("div", { class: "muted meta", text: `Parameters: ${params}` }),
      i.problems.length ? h("ul", { class: "problems" }, i.problems.map((x) => h("li", { text: x }))) : "",
      h("div", { class: "row" }, h("span", { class: "mono muted", text: i.fingerprint ? `fingerprint ${i.fingerprint.slice(0, 12)}` : "" }),
        h("button", { class: "btn primary small", text: "Backtest", disabled: !i.loadable, onclick: () => askBacktest(i) })));
  })));
  return out;
}
function askBacktest(i) {
  modal({ title: `Backtest: ${i.name}`, confirmLabel: "Run backtest",
    body: h("p", { text: "This simulates the strategy on the selection window, with costs, and records one attempt in docs/experiments.csv. The locked window is not read and the strategy stays a candidate. A result here proves nothing yet." }),
    onConfirm: async () => { try { await startJob({ id: "strategy_backtest" }, { id: i.id }); } catch (err) { toast(err.message, true); return false; } } });
}

function renderSettings(s) {
  const out = h("div", { class: "stack" });
  out.append(banner(s.locked ? "warn" : "info", s.locked ? "Settings are locked" : "Setup phase", s.lock_reason + " " + s.note));
  const groups = {};
  for (const f of s.fields) (groups[f.group] = groups[f.group] || []).push(f);
  const inputs = {};
  const saveBtn = h("button", { class: "btn primary", text: "Review and save", disabled: true });
  const mark = () => {
    let any = false;
    for (const f of s.fields) {
      const el = inputs[f.key]; if (!el) continue;
      const now = f.kind === "bool" ? el.checked : el.value.trim();
      const changed = String(now) !== String(f.value);
      el.classList.toggle("changed", changed && f.kind !== "bool");
      if (changed) { state.edits[f.key] = f.kind === "bool" ? now : now; any = true; } else delete state.edits[f.key];
    }
    saveBtn.disabled = !any;
  };
  for (const [group, fields] of Object.entries(groups)) {
    const rows = fields.map((f) => {
      let control;
      if (f.kind === "bool") {
        const input = h("input", { type: "checkbox", disabled: !f.editable, checked: f.value ? true : false, "aria-label": f.label });
        input.checked = !!f.value; inputs[f.key] = input; input.addEventListener("change", mark);
        control = h("label", { class: "switch" }, input, h("span", { class: "track" }));
      } else {
        const input = h("input", { type: "number", value: f.value, min: f.min, max: f.max, step: f.step, disabled: !f.editable, "aria-label": f.label });
        inputs[f.key] = input; input.addEventListener("input", mark); control = input;
      }
      return h("div", { class: "field" }, h("div", {}, h("div", { class: "name", text: f.label }), h("div", { class: "help", text: f.help })), control);
    });
    out.append(h("div", { class: "card" }, h("h2", { text: group }), h("div", { class: "form-grid" }, rows)));
  }
  saveBtn.addEventListener("click", () => {
    const changes = {}; const list = h("ul", { class: "diff" });
    for (const f of s.fields) if (f.key in state.edits) {
      changes[f.key] = f.kind === "bool" ? state.edits[f.key] : state.edits[f.key];
      list.append(h("li", {}, h("span", { text: f.label }), h("b", { text: `${f.kind === "bool" ? (f.value ? "on" : "off") : f.value}  →  ${f.kind === "bool" ? (state.edits[f.key] ? "on" : "off") : state.edits[f.key]}` })));
    }
    modal({ title: "Save these changes?", body: h("div", {}, h("p", { text: "The old files are copied to the backups/web folder first. Risk limits take effect at the next cycle." }), list), confirmLabel: "Save",
      onConfirm: async () => { try { await api("/api/settings", { body: { changes } }); toast("Saved."); state.edits = {}; await loadSettings(); } catch (err) { toast(err.message, true); } } });
  });
  out.append(h("div", {}, saveBtn));
  return out;
}
function renderReports(o) {
  const rows = o.reports;
  return h("div", { class: "card" }, h("h2", { text: "Reports" }), h("p", { class: "hint", text: "HTML and Markdown files from the reports folder, newest first. They open in a new tab." }),
    table([{ key: "name", label: "File" }, { key: "modified", label: "Modified (UTC)", render: (v) => String(v).replace("T", " ") }, { key: "size", label: "Size", num: true, render: (v) => `${Math.max(1, Math.round(v / 1024))} KB` },
      { key: "name", label: "", render: (v) => h("a", { href: `/reports/${encodeURIComponent(v)}`, target: "_blank", rel: "noopener", text: "Open" }) }], rows, "No report yet", "Run the asset study, the backtest or the dashboard build to create the first ones."));
}
function renderHelp() {
  const li = (t, d) => h("li", {}, h("div", {}, h("b", { text: t }), h("div", { class: "muted", text: d })));
  return h("div", { class: "stack" },
    h("div", { class: "card" }, h("h2", { text: "First steps" }), h("p", { class: "hint", text: "In this order, the first time." }),
      h("ol", { class: "steps" },
        li("Check the installation", "On the Run page press “Check the installation”. It must list every library as OK."),
        li("Try the example", "Press “Dry run with example data”. It uses made-up data and a fake broker: you see how orders are planned and nothing is sent."),
        li("Add your keys", "Create the .env file as the book explains, then press “Check the keys file”. Only “present” or “missing” is shown, never a value."),
        li("Check the paper broker", "Press “Check the paper broker connection”. It reads equity, cash and the market clock of your SIMULATED account."),
        li("Run the daily cycles", "Evening cycle after the close, morning check after the open. Use the dry-run versions first."))),
    h("div", { class: "card" }, h("h2", { text: "Safety notes" }),
      h("ul", {}, [
        "Paper trading only: the system refuses any other mode and any address that is not the paper one.",
        "This page works only on this computer. Nobody on your network or on the internet can open it.",
        "Your keys are never shown here: only whether each one is present.",
        "The settings file is read only once change control is active: changes go through the change log, not through a form.",
        "Nothing on this page is a forecast, a promise of return or financial advice.",
      ].map((t) => h("li", { text: t })))));
}

/* ------------------------------------------------------------------ shell and routing */
function shell() {
  const nav = h("nav", { class: "nav", "aria-label": "Main" }, PAGES.map((p) => h("button", { "data-page": p.id, onclick: () => go(p.id) }, h("span", { html: ICONS[p.id === "overview" ? "overview" : p.id] }), h("span", { class: "lbl", text: p.label }))));
  const side = h("aside", { class: "side" }, h("div", { class: "brand" }, h("div", { class: "brand-mark", text: "TS" }), h("div", {}, h("div", { class: "brand-name", text: "Trading System" }), h("div", { class: "brand-sub", text: "Paper trading" }))), nav,
    h("div", { class: "side-foot" }, h("b", { text: "Local only. " }), "This page runs on your computer and talks to nothing else. Your keys are never shown."));
  const main = h("main", { class: "main", id: "main" });
  document.getElementById("app").replaceChildren(h("div", { class: "shell" }, side, main));
}
function go(page) { location.hash = page; }
async function render() {
  const page = PAGES.find((p) => p.id === state.page) || PAGES[0];
  document.querySelectorAll(".nav button").forEach((b) => b.classList.toggle("active", b.dataset.page === page.id));
  const main = document.getElementById("main");
  const refreshBtn = h("button", { class: "btn small", html: ICONS.refresh + " Refresh", onclick: () => refresh(false) });
  const head = h("div", { class: "top" }, h("div", {}, h("h1", { text: page.title }), h("div", { class: "sub", text: page.sub })), page.id === "overview" || page.id === "reports" ? refreshBtn : page.id === "strategies" ? h("button", { class: "btn small", html: ICONS.refresh + " Load / refresh", onclick: () => refresh(false) }) : "");
  main.replaceChildren(head, h("div", { class: "muted", text: "Loading…" }));
  try {
    let content;
    if (page.id === "overview" || page.id === "reports") { state.overview = await api("/api/overview"); content = page.id === "overview" ? renderOverview(state.overview) : renderReports(state.overview); }
    else if (page.id === "run") { if (!state.commands) state.commands = (await api("/api/commands")).commands; content = renderRun(); }
    else if (page.id === "strategies") { state.strategies = await api("/api/strategies"); content = renderStrategies(state.strategies); }
    else if (page.id === "settings") { state.settings = await api("/api/settings").catch((e) => ({ error: e.message })); content = state.settings.error ? banner("bad", "Settings not available", state.settings.error) : renderSettings(state.settings); }
    else content = renderHelp();
    main.replaceChildren(head, content);
    if ((page.id === "run" || page.id === "strategies") && state.job) { state.jobOffset = 0; document.getElementById("console").textContent = ""; pollJob(); }
  } catch (err) {
    main.replaceChildren(head, banner("bad", "Could not load this page", err.message));
  }
}
async function loadSettings() { if (state.page === "settings") await render(); }
function refresh(quiet) { if (quiet && state.page !== "overview") return; render(); }
window.addEventListener("hashchange", () => { state.page = location.hash.replace("#", "") || "overview"; render(); });
shell();
state.page = location.hash.replace("#", "") || "overview";
render();
setInterval(() => { if (document.visibilityState === "visible" && state.page === "overview" && !document.querySelector(".overlay")) render(); }, 60000);
