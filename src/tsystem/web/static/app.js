/* Trading System · local web interface. Plain JavaScript, no libraries.
   Every text coming from the server is inserted with textContent (never as HTML). */
"use strict";

const TOKEN = (document.querySelector('meta[name="session-token"]') || {}).content || "";
const ICONS = {
  overview: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="9" rx="2"/><rect x="14" y="3" width="7" height="5" rx="2"/><rect x="14" y="12" width="7" height="9" rx="2"/><rect x="3" y="16" width="7" height="5" rx="2"/></svg>',
  run: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polygon points="6 4 20 12 6 20 6 4"/></svg>',
  settings: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="7" x2="20" y2="7"/><line x1="4" y1="17" x2="20" y2="17"/><circle cx="9" cy="7" r="2.4" fill="var(--bg)"/><circle cx="15" cy="17" r="2.4" fill="var(--bg)"/></svg>',
  reports: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><polyline points="14 3 14 8 19 8"/><line x1="9" y1="13" x2="15" y2="13"/><line x1="9" y1="17" x2="13" y2="17"/></svg>',
  indicators: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 20h18"/><path d="M5 20V10"/><path d="M10 20V4"/><path d="M15 20v-8"/><path d="M20 20V7"/></svg>',
  help: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.4-1 .9-1 1.7"/><line x1="12" y1="17" x2="12" y2="17.01"/></svg>',
  strategies: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 17 9 11 13 15 21 7"/><polyline points="15 7 21 7 21 13"/></svg>',
  broker: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="15" r="4"/><path d="M10.8 12.2 20 3"/><path d="M16 7l3 3"/><path d="M14 9l2 2"/></svg>',
  refresh: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"/><path d="M20.5 15a9 9 0 1 1-2.1-9.4L23 10"/></svg>',
};
ICONS.command = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1"/></svg>';
ICONS.sun = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';
/* The book on Amazon: used by the header button, the banner on every page and the footer (leave url empty to hide them). */
const BOOK = { title: "Algorithmic Trading with AI", author: "Ettore Marcolin", url: "https://amzn.eu/d/03Y6cxYW" };
function bookLink(cls, label) { return BOOK.url ? h("a", { class: cls, href: BOOK.url, target: "_blank", rel: "noopener noreferrer", text: label }) : null; }
function applyTheme(name) {
  document.documentElement.dataset.theme = name;
  try { localStorage.setItem("ts-theme", name); } catch (err) { /* private mode: keep it for this visit only */ }
}
(function initTheme() { let saved = "dark"; try { saved = localStorage.getItem("ts-theme") || "dark"; } catch (err) { /* ignore */ } document.documentElement.dataset.theme = saved === "light" ? "light" : "dark"; })();
const PAGES = [
  { id: "overview", label: "Overview", title: "Overview", sub: "Your paper account at a glance" },
  { id: "command", label: "Command", title: "Command center", sub: "The whole system at work: market flow, daily cycle, account and fills" },
  { id: "run", label: "Run", title: "Run", sub: "Checks, data and daily cycles with one click" },
  { id: "strategies", label: "Strategies", title: "Strategies", sub: "The strategies in your strategies/ folder" },
  { id: "indicators", label: "Indicators", title: "Indicators", sub: "What a strategy can use: built into the kit and your own" },
  { id: "broker", label: "Broker", title: "Broker", sub: "Connect your Alpaca paper account" },
  { id: "settings", label: "Settings", title: "Settings", sub: "The few values you can change here" },
  { id: "reports", label: "Reports", title: "Reports", sub: "Everything the system has written for you" },
  { id: "help", label: "Help", title: "Help", sub: "First steps and safety notes" },
];

const state = { sample: false, range: "ALL", mode: "paper", modeInfo: null, page: "overview", strategies: null, overview: null, commands: null, settings: null, job: null, jobOffset: 0, pollTimer: null, edits: {} };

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


/* ------------------------------------------------------------------ small visuals */
function sparkline(values, color) {
  const ns = "http://www.w3.org/2000/svg", W = 96, H = 36;
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("aria-hidden", "true");
  if (values.length < 2) return svg;
  const lo = Math.min(...values), hi = Math.max(...values), span = hi - lo || 1;
  const d = values.map((v, i) => `${i ? "L" : "M"}${((i * (W - 2)) / (values.length - 1) + 1).toFixed(1)},${(H - 3 - ((v - lo) * (H - 6)) / span).toFixed(1)}`).join(" ");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", d); path.setAttribute("fill", "none"); path.setAttribute("stroke", color);
  path.setAttribute("stroke-width", "2"); path.setAttribute("stroke-linecap", "round"); path.setAttribute("stroke-linejoin", "round");
  svg.append(path);
  return svg;
}
const signed = (v, d = 2) => `${v > 0 ? "▲" : v < 0 ? "▼" : ""} ${Math.abs(v).toFixed(d)} %`;
function change(v) { return h("span", { class: "chg " + (v >= 0 ? "up" : "down"), text: signed(v) }); }
function ticker(name) { return h("span", { class: "tk" }, h("i", { text: String(name).replace(/[^A-Za-z0-9]/g, "").slice(0, 3).toUpperCase() }), name); }

/* Sample data: made up here, in the browser, to show what the screens look like.
   It is NOT market data and NOT a result of the system. It is always labelled. */
function sampleOverview() {
  let seed = 7; const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const series = []; let eq = 100000, peak = eq; const start = new Date(Date.UTC(2026, 0, 5));
  for (let i = 0; i < 120; i++) {
    const d = new Date(start.getTime() + i * 86400000); if (d.getUTCDay() === 0 || d.getUTCDay() === 6) continue;
    eq *= 1 + (rnd() - 0.46) * 0.012; peak = Math.max(peak, eq);
    series.push({ date: d.toISOString().slice(0, 10), equity: eq, cash: eq * 0.38, drawdown_pct: ((peak - eq) / peak) * 100 });
  }
  const day = (back) => series[series.length - 1 - back].date;
  return {
    currency: "USD", mode: "paper", pause: null, config_error: null, change_control: { status: "ok", detail: "" }, env: { BROKER_API_KEY: "present", BROKER_API_SECRET: "present" },
    state: { queued_orders: 1 }, series,
    positions: [
      { component: "core", ticker: "SPY", shares: 42, entry_price: 512.4, stop_price: 489.1, status: "open" },
      { component: "dip_buy", ticker: "QQQ", shares: 18.5, entry_price: 441.9, stop_price: 420.3, status: "open" },
      { component: "breakout", ticker: "IWM", shares: 60, entry_price: 208.7, stop_price: 199.5, status: "open" },
    ],
    strategies: [{ component: "core", type: "core", state: "active" }, { component: "dip_buy", type: "dip_buy", state: "active" }, { component: "breakout", type: "breakout", state: "candidate" }],
    trades: [
      { session_date: day(2), ticker: "IWM", kind: "entry", side: "buy", qty: 60, fill_price: 208.7, ref_price: 208.55, component: "breakout" },
      { session_date: day(9), ticker: "QQQ", kind: "entry", side: "buy", qty: 18.5, fill_price: 441.9, ref_price: 441.7, component: "dip_buy" },
      { session_date: day(18), ticker: "XLF", kind: "stop", side: "sell", qty: 30, fill_price: 41.2, ref_price: 41.35, component: "dip_buy" },
    ],
    events: [],
  };
}
function inRange(series, range) {
  const n = { "1W": 5, "1M": 22, "3M": 66, ALL: series.length }[range] || series.length;
  return series.slice(-Math.max(2, n));
}

/* ------------------------------------------------------------------ mode switch: PAPER TRADING / GO LIVE */
function modeSwitch() {
  const live = state.mode === "live";
  return h("div", { class: "modeswitch", role: "group", "aria-label": "Trading mode" },
    h("button", { class: "seg paper" + (live ? "" : " on"), "aria-pressed": String(!live), text: "PAPER TRADING", onclick: () => chooseMode("paper") }),
    h("button", { class: "seg live" + (live ? " on" : ""), "aria-pressed": String(live), text: "GO LIVE", onclick: () => chooseMode("live") }));
}
async function chooseMode(target) {
  if (target === state.mode) return;
  if (target === "paper") {
    try { await api("/api/mode", { body: { action: "paper" } }); toast("Back to paper trading."); } catch (err) { toast(err.message, true); }
    return render();
  }
  let info;
  try { info = await api("/api/mode"); } catch (err) { toast(err.message, true); return; }
  const accept = h("input", { type: "checkbox", id: "live-accept" });
  const phrase = h("input", { type: "text", autocomplete: "off", spellcheck: "false", maxlength: "80", placeholder: info.phrase });
  const conds = h("ul", { class: "conds" }, info.conditions.map((c) => h("li", { class: c.ok ? "ok" : "bad" }, h("b", { text: (c.ok ? "OK  " : "MISSING  ") + c.label }), h("span", { class: "muted", text: ` ${c.detail}` }))));
  const body = h("div", {},
    h("pre", { class: "disclaimer", tabindex: "0", text: info.disclaimer.text }),
    h("div", { class: "help", text: info.live_limit_factor ? `In live mode every risk limit is multiplied by ${info.live_limit_factor}.` : "" }),
    conds,
    h("label", { class: "check", for: "live-accept" }, accept, " I have read the disclaimer and I accept it."),
    h("label", { text: `Type exactly: ${info.phrase}` }), phrase);
  modal({ title: "Switch to LIVE trading", body, confirmLabel: "Switch to LIVE", danger: true,
    onConfirm: async () => {
      try { await api("/api/mode", { body: { action: "live", accepted: accept.checked, phrase: phrase.value } }); }
      catch (err) { toast(err.message, true); return false; }
      toast("LIVE mode is ON. Orders will use real money.", true);
      render();
    } });
}

/* ------------------------------------------------------------------ pages */
function banner(kind, title, text) {
  return h("div", { class: "banner " + kind }, h("div", {}, h("b", { text: title }), text));
}
function renderOverview(o) {
  const cur = o.currency;
  const out = h("div", { class: "stack" });
  if (o.sample) out.append(h("div", { class: "sample-bar" }, h("span", {}, h("b", { text: "SAMPLE DATA" }), " Made-up numbers to show how the screens look. They are not market data and not a result of this system."),
    h("button", { class: "btn small", text: "Back to my data", onclick: () => { state.sample = false; render(); } })));
  if (o.config_error) out.append(banner("bad", "The configuration has a problem", o.config_error));
  if (o.pause) out.append(banner("bad", "The system is PAUSED", `${dash(o.pause.reason)} (${dash(o.pause.origin)}, ${dash(o.pause.time_utc)}). Only exits are built until you resume from the Run page.`));
  if (o.change_control.status === "drift") out.append(banner("bad", "Configuration changed outside the change log", o.change_control.detail + ". The evening cycle only allows exits."));

  const s = o.series, last = s[s.length - 1];
  if (!s.length) {
    out.append(h("div", { class: "stage" },
      h("div", { class: "eyebrow", text: "Paper account · waiting for the first cycle" }),
      h("h2", { text: "Your trading system is installed. Now let it work." }),
      h("p", { text: "Charts, positions and executions fill this screen after the first evening and morning cycles on your paper account. Nothing is sent anywhere until you connect a broker, and even then it is a simulated account." }),
      h("div", { class: "row" }, h("button", { class: "btn primary", text: "Open the Run page", onclick: () => go("run") }),
        h("button", { class: "btn", text: "Preview with sample data", onclick: () => { state.sample = true; render(); } })),
      h("div", { class: "feats" },
        h("div", { class: "feat" }, h("b", { text: "Your strategies" }), "Drop a strategy folder in, press Load, backtest it from the interface."),
        h("div", { class: "feat" }, h("b", { text: "Built-in safety" }), "Risk limits that only reduce, a pause switch and a change log you cannot bypass by accident."),
        h("div", { class: "feat" }, h("b", { text: "Paper first" }), "Every session starts in paper trading. Live needs a disclaimer, separate keys and a fresh preflight."))));
  } else {
    const view = inRange(s, state.range), first = view[0].equity, now = view[view.length - 1].equity;
    const gain = ((now / first) - 1) * 100, ddVals = view.map((p) => p.drawdown_pct);
    const ranges = h("div", { class: "ranges", role: "group", "aria-label": "Range" }, ["1W", "1M", "3M", "ALL"].map((r) => h("button", { class: state.range === r ? "on" : "", text: r, onclick: () => { state.range = r; render(); } })));
    const hero = h("div", { class: "card" },
      h("div", { class: "hero-top" },
        h("div", {}, h("div", { class: "eyebrow", text: o.sample ? "Sample equity" : "Paper account equity" }),
          h("div", { style: "display:flex;align-items:center;gap:12px;flex-wrap:wrap" }, h("div", { class: "bignum", text: money(last.equity, cur) }), change(gain))),
        ranges),
      lineChart(view.map((p) => ({ x: p.date, y: p.equity })), { color: gain >= 0 ? "#16c784" : "#ea3943", fmt: (v) => num(v, 0), label: "Account equity over time", height: 270 }),
      h("p", { class: "hint", text: o.sample ? "Made-up numbers for illustration." : `Paper money, not real. ${s[0].date} to ${last.date}. A short history says little.` }));
    const exposure = o.positions.length;
    const minis = h("div", { class: "minis" },
      h("div", { class: "card mini" }, h("div", { class: "label", text: "Drawdown" }), h("div", { class: "val " + (last.drawdown_pct > 0 ? "down" : ""), text: pct(last.drawdown_pct) }), sparkline(ddVals.map((v) => -v), "#ea3943")),
      h("div", { class: "card mini" }, h("div", { class: "label", text: "Cash" }), h("div", { class: "val", text: money(last.cash, cur) }), sparkline(view.map((p) => p.cash), "#3861fb")),
      h("div", { class: "card mini" }, h("div", { class: "label", text: "Open positions" }), h("div", { class: "val", text: `${exposure}` }), h("span", { class: "muted", style: "grid-column:2;grid-row:1 / span 2;font-size:12.5px", text: `${o.state.queued_orders} queued` })),
      h("div", { class: "card promo" }, h("h3", { text: `Built with «${BOOK.title}»` }),
        h("p", { text: `Every module you see here is built step by step in the book «${BOOK.title}», with prompts you copy into Claude. Paper trading first, always.` }),
        BOOK.url ? h("a", { class: "btn light", href: BOOK.url, target: "_blank", rel: "noopener noreferrer", text: "Get the book" }) : ""));
    out.append(h("div", { class: "dash" }, hero, minis));
  }

  out.append(h("div", { class: "cols" },
    h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Open positions" })),
      table([{ key: "component", label: "Part" }, { key: "ticker", label: "Ticker", render: (v) => ticker(v) }, { key: "shares", label: "Shares", num: true, render: (v) => num(v, 4) },
        { key: "entry_price", label: "Entry", num: true, render: (v) => num(v) }, { key: "stop_price", label: "Stop", num: true, render: (v) => num(v) },
        { key: "stop_price", label: "To stop", num: true, render: (v, r) => r.entry_price ? h("span", { class: "down", text: `${(((v / r.entry_price) - 1) * 100).toFixed(1)} %` }) : "—" },
        { key: "status", label: "Status", render: (v) => v ? tag(v, v === "open" ? "ok" : "warn") : "—" }], o.positions, "No open position", "The system holds nothing right now.")),
    h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Strategies" })),
      table([{ key: "component", label: "Component" }, { key: "type", label: "Type" },
        { key: "state", label: "State", render: (v) => tag(dash(v), v === "active" ? "ok" : v === "out" || v === "review" ? "bad" : "warn") }], o.strategies, "No strategy loaded", "Check config/strategies.yaml."))));

  out.append(h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Latest executions" }), h("span", { class: "muted", text: "newest first" })),
    table([{ key: "session_date", label: "Date" }, { key: "ticker", label: "Ticker", render: (v) => ticker(v) }, { key: "kind", label: "Kind", render: (v) => v ? tag(v, v === "stop" ? "bad" : "") : "—" },
      { key: "side", label: "Side", render: (v) => v ? h("span", { class: String(v).toLowerCase() === "buy" ? "up" : "down", text: String(v).toUpperCase() }) : "—" }, { key: "qty", label: "Shares", num: true, render: (v) => num(v, 4) }, { key: "fill_price", label: "Fill price", num: true, render: (v) => num(v) },
      { key: "ref_price", label: "Reference", num: true, render: (v) => num(v) }, { key: "component", label: "Part" }], o.trades, "No execution yet", "Fills appear here after the first morning check.")));

  out.append(h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Warnings and problems" }), h("span", { class: "muted", text: "last 7 days" })),
    table([{ key: "time_utc", label: "Time (UTC)" }, { key: "level", label: "Level", render: (v) => tag(dash(v), v === "CRITICAL" ? "bad" : "warn") }, { key: "code", label: "Code" }, { key: "message", label: "Message" }],
      o.events, "All quiet", "No WARNING or CRITICAL event in the last 7 days.")));
  out.append(h("p", { class: "muted", text: "Nothing here is a forecast, a promise of return or financial advice." }));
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
        h("div", { class: "row" }, h("h3", { text: state.mode === "live" && c.level === "paper" ? c.label.replace("(paper)", "(LIVE)") : c.label }), c.level === "paper" ? tag(state.mode === "live" ? "LIVE account" : "paper account", state.mode === "live" ? "bad" : "warn") : c.level === "write" ? tag("writes files", "") : tag("read only", "ok")),
        h("p", { text: c.description }),
        h("div", { class: "row" }, h("span", {}), h("button", { class: "btn primary small", text: "Run", onclick: () => askRun(c) })))))));
  }
  return out;
}
function askRun(c) {
  const fields = {};
  const realMoney = c.level === "paper" && state.mode === "live";
  const body = h("div", {}, realMoney ? h("p", { class: "danger-text", text: "LIVE MODE: this sends REAL orders with REAL money to your real account. The script refuses to run if it is not the right moment or if a safety check fails. Continue?" }) : c.confirm ? h("p", { text: c.confirm }) : h("p", { text: c.description }));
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
  modal({ title: c.label, body, confirmLabel: realMoney ? "Run with REAL money" : c.level === "paper" ? "Run on paper account" : "Run", danger: c.level === "paper", onConfirm: go2 });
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
    else if (state.page === "strategies" && !state.job.refreshed) { state.job.refreshed = true; render(); }   // once: shows the new state of the cards
  } catch (err) { toast(err.message, true); }
}

function renderStrategies(s) {
  const out = h("div", { class: "stack" });
  out.append(banner("info", "How it works",
    "Each strategy is a folder inside strategies/ with a card.yaml and a strategy.py (see docs/strategy_format.md; the book «" + BOOK.title + "» shows how to ask Claude to write them). "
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
      stepsLine(i),
      registryLine(i),
      h("div", { class: "row" }, h("span", { class: "mono muted", text: i.fingerprint ? `fingerprint ${i.fingerprint.slice(0, 12)}` : "" }),
        h("span", { class: "btns" },
          !i.registry ? h("button", { class: "btn small", text: "Add to registry", disabled: !i.loadable, onclick: () => askCommand("strategy_adopt", i, "Add to the registry: " + i.name, "Add as candidate") }) : "",
          i.registry && i.registry.in_sync ? h("button", { class: "btn small", text: "Validation funnel", onclick: () => askCommand("strategy_funnel", i, "Validation funnel: " + i.name, "Run the funnel") }) : "",
          canTrial(i) ? h("button", { class: "btn small", text: "Put on paper trial", onclick: () => askCommand("strategy_trial", i, "Put on paper trial: " + i.name, "Start the trial") }) : "",
          onTrial(i) ? h("button", { class: "btn small", text: "Stop trial", onclick: () => askCommand("strategy_trial_stop", i, "Stop the trial: " + i.name, "Stop the trial") }) : "",
          i.chart ? h("a", { class: "btn small", href: `/reports/${encodeURIComponent(i.chart)}`, target: "_blank", rel: "noopener", text: "Chart: entries and exits" }) : "",
          h("button", { class: "btn primary small", text: "Backtest", disabled: !i.loadable, onclick: () => askBacktest(i) }))));
  })));
  return out;
}
function onTrial(i) { const r = i.registry; return !!(r && r.in_sync && r.enabled && r.state === "observation"); }
function canTrial(i) { const r = i.registry; return !!(r && r.in_sync && !r.enabled && r.state === "candidate" && i.funnel && i.funnel.admitted); }
function stepsLine(i) {
  const r = i.registry, f = i.funnel;
  const steps = [["Loaded", i.loadable ? "ok" : "bad"], ["In registry", r ? (r.in_sync ? "ok" : "bad") : "todo"],
    ["Funnel", f ? (f.admitted ? "ok" : "bad") : "todo"], ["On paper trial", onTrial(i) ? "ok" : "todo"]];
  const mark = { ok: "✓", bad: "✗", todo: "·" };
  const next = !i.loadable ? "Fix the problems listed above."
    : !r ? "Next: press «Add to registry»."
    : !r.in_sync ? "The files changed: copy the folder under a new id."
    : !f ? "Next: press «Validation funnel»."
    : !f.admitted ? "The funnel did not admit it. Do not tune it on the results: write a new idea with a new name."
    : onTrial(i) ? "On trial: it trades on the PAPER account with play money. LIVE needs the full road (locked window)."
    : r.state === "candidate" ? "Next: press «Put on paper trial»." : "";
  return h("div", { class: "steps" }, h("div", { class: "muted meta" }, steps.map(([n, k]) => `${mark[k]} ${n}`).join("   →   ")),
    next ? h("div", { class: "meta", text: next }) : "");
}
function registryLine(i) {
  const r = i.registry;
  if (!r) return h("div", { class: "muted meta", text: "Registry: not added. It cannot enter the account until you add it and it passes the validation." });
  if (!r.in_sync) return h("div", { class: "meta danger-text", text: `Registry: ${r.state}. The files changed after they were added: it will be refused if switched on. A change of rules is a NEW strategy: copy the folder under a new id.` });
  const on = r.enabled && ["active", "observation", "review"].includes(r.state);
  return h("div", { class: "muted meta", text: `Registry: ${r.state}, ${on ? "switched ON (it trades in the account)" : "switched off (it does not trade)"}. To put it on the paper account: validation funnel, then «Put on paper trial». For LIVE the full road is needed (docs/strategy_format.md).` });
}
function askCommand(commandId, i, title, label) {
  const info = (state.commands || []).find((c) => c.id === commandId);
  modal({ title, confirmLabel: label, body: h("p", { text: info ? info.confirm : "Continue?" }),
    onConfirm: async () => { try { await startJob({ id: commandId }, { id: i.id }); } catch (err) { toast(err.message, true); return false; } } });
}
function askBacktest(i) {
  modal({ title: `Backtest: ${i.name}`, confirmLabel: "Run backtest",
    body: h("p", { text: "This simulates the strategy on the selection window, with costs, and records one attempt in docs/experiments.csv. The locked window is not read and the strategy stays a candidate. A result here proves nothing yet." }),
    onConfirm: async () => { try { await startJob({ id: "strategy_backtest" }, { id: i.id }); } catch (err) { toast(err.message, true); return false; } } });
}

const CATEGORY_LABELS = { trend: "Trend", oscillator: "Oscillators", volatility: "Volatility and bands", volume: "Volume", other: "Other" };
function renderIndicators(d) {
  const out = h("div", { class: "stack" });
  out.append(banner("info", "How it works",
    "A strategy imports the built-in indicators directly, and calls the ones of your indicators/ folder with indicator(\"name\", df). "
    + "Ask Claude to write a new indicator (the book «" + BOOK.title + "» has the prompt), copy its folder into indicators/ and press «Load / refresh»: it appears here, and strategies can use it. "
    + "An indicator that is accepted is NOT validated: it only reads the prices and it makes no decision."));
  out.append(h("p", { class: "muted", text: `${d.count} indicators: ${d.builtin.length} built in, ${d.custom.length} in your folder (${d.custom_loadable} accepted).` }));
  out.append(h("h2", { text: "Your indicators" }));
  if (!d.custom.length) out.append(empty("No indicator in your folder", "Copy an indicator folder into indicators/ and press Load / refresh."));
  else out.append(h("div", { class: "cmd-grid" }, d.custom.map((i) => {
    const params = Object.entries(i.params || {}).map(([k, v]) => `${k} = ${v}`).join(" · ") || "no parameters";
    return h("div", { class: "cmd" },
      h("div", { class: "row" }, h("h3", { text: i.name }), h("span", {}, tag(i.kind === "demo" ? "demo" : "yours", ""), " ", i.loadable ? tag("accepted", "ok") : tag("rejected", "bad"))),
      h("p", { text: i.description }),
      h("div", { class: "mono muted meta", text: `id: ${i.id} · ${CATEGORY_LABELS[i.category] || i.category}` }),
      h("div", { class: "muted meta", text: `Parameters: ${params}` }),
      h("div", { class: "muted meta", text: `Columns: ${(i.outputs || []).join(", ") || "one series"}` }),
      h("div", { class: "muted meta", text: `Used by: ${(i.used_by || []).join(", ") || "no strategy yet"}` }),
      i.problems.length ? h("ul", { class: "problems" }, i.problems.map((x) => h("li", { text: x }))) : "",
      h("div", { class: "mono muted", text: i.fingerprint ? `fingerprint ${i.fingerprint.slice(0, 12)}` : "" }));
  })));
  out.append(h("h2", { text: "Built into the kit" }));
  const cats = ["trend", "oscillator", "volatility", "volume", "other"];
  cats.forEach((c) => {
    const items = d.builtin.filter((i) => i.category === c);
    if (!items.length) return;
    out.append(h("h3", { class: "muted", text: `${CATEGORY_LABELS[c]} (${items.length})` }));
    out.append(h("div", { class: "cmd-grid" }, items.map((i) => {
      const params = Object.entries(i.params || {}).map(([k, v]) => (v === null ? `${k} (you choose it)` : `${k} = ${v}`)).join(" · ") || "no parameters";
      return h("div", { class: "cmd" },
        h("div", { class: "row" }, h("h3", { text: i.name }), tag("built in", "")),
        h("p", { text: i.description }),
        h("div", { class: "muted meta", text: `Needs: ${(i.inputs || []).join(", ")}` }),
        h("div", { class: "muted meta", text: `Parameters: ${params}` }),
        h("div", { class: "mono muted meta", text: i.import }));
    })));
  });
  return out;
}

function renderBroker(b) {
  const out = h("div", { class: "stack" });
  out.append(banner("info", "Paper trading is the default",
    "The system starts in PAPER trading: the SIMULATED account of Alpaca, no real money. Live trading needs the LIVE keys below and the GO LIVE switch at the top, which asks you to accept a disclaimer. "
    + "Your keys are written to the .env file on this computer, are never shown again and each kind is sent only to its own Alpaca address."));
  const kv = h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Connection" }),
    b.ready ? tag("keys present", "ok") : tag("keys missing", "warn")),
    h("div", { class: "muted meta", text: `Provider: ${b.provider}   ·   Mode: ${b.mode}   ·   Address: ${b.endpoint || "—"}   ·   .env file: ${b.env_file ? "found" : "not created yet"}` }));
  out.append(kv);
  const inputs = {};
  const form = h("div", { class: "card" }, h("div", { class: "card-head" }, h("h2", { text: "Paper keys" })));
  const liveForm = h("div", { class: "card live-card" }, h("div", { class: "card-head" }, h("h2", { text: "Live keys (real money)" })),
    h("div", { class: "help", text: "Optional. Fill them in only if you plan to use GO LIVE. They are separate from the paper keys, so one kind can never be used by mistake in place of the other." }));
  const names = { present: "saved", missing: "missing", "to fill in": "to fill in", "no .env file": "missing" };
  for (const f of b.fields) {
    const input = h("input", { type: "password", autocomplete: "off", spellcheck: "false", maxlength: "200", placeholder: f.status === "present" ? "saved: leave empty to keep it" : "paste here" });
    inputs[f.key] = input;
    (f.group === "live" ? liveForm : form).append(h("div", { class: "row" }, h("label", { text: f.label }), tag(names[f.status] || f.status, f.status === "present" ? "ok" : f.required ? "warn" : "")),
      h("div", { class: "help", text: f.help }), input);
  }
  const save = h("button", { class: "btn primary", text: "Save keys", onclick: async () => {
    const changes = {};
    for (const [k, el] of Object.entries(inputs)) if (el.value.trim()) changes[k] = el.value;
    try {
      const res = await api("/api/broker", { body: { changes } });
      for (const el of Object.values(inputs)) el.value = "";
      toast(`Saved: ${res.saved.join(", ")}`);
      render();
    } catch (err) { toast(err.message, true); }
  } });
  liveForm.append(h("div", { class: "row gap-top" }, h("span", { class: "muted", text: "Empty fields are left as they are." }), save));
  out.append(form, liveForm);
  out.append(h("div", { class: "card console-card", id: "console-card" }, h("div", { class: "card-head" }, h("h2", { text: "Test" }), h("span", { id: "job-chip" })),
    h("pre", { class: "console", id: "console", text: "Press a button: the result appears here. Neither test shows a key and neither sends an order." }),
    h("div", { class: "row gap-top" }, h("span", {}), h("span", {},
      h("button", { class: "btn small", text: "Check the keys file", onclick: () => startJob({ id: "check_env" }, {}).catch((e) => toast(e.message, true)) }), " ",
      h("button", { class: "btn small primary", text: "Test the connection", onclick: () => startJob({ id: "check_broker" }, {}).catch((e) => toast(e.message, true)) })))));
  return out;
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
        li("Add your keys", "Create the .env file as the book «" + BOOK.title + "» explains, then press “Check the keys file”. Only “present” or “missing” is shown, never a value."),
        li("Check the paper broker", "Press “Check the paper broker connection”. It reads equity, cash and the market clock of your SIMULATED account."),
        li("Run the daily cycles", "Evening cycle after the close, morning check after the open. Use the dry-run versions first."))),
    h("div", { class: "card" }, h("h2", { text: "Safety notes" }),
      h("ul", {}, [
        "Paper trading is the default and every start of this page goes back to it. Live trading (real money) needs the live keys, a recent full preflight, the disclaimer and a typed phrase.",
        "This page works only on this computer. Nobody on your network or on the internet can open it.",
        "Your keys are never shown here: only whether each one is present.",
        "The settings file is read only once change control is active: changes go through the change log, not through a form.",
        "Nothing on this page is a forecast, a promise of return or financial advice.",
      ].map((t) => h("li", { text: t })))));
}

/* ------------------------------------------------------------------ shell and routing */
function shell() {
  const nav = h("nav", { class: "nav", "aria-label": "Main" }, PAGES.map((p) => h("button", { "data-page": p.id, onclick: () => go(p.id) }, h("span", { html: ICONS[p.id] }), h("span", { class: "lbl", text: p.label }))));
  const side = h("header", { class: "side" }, h("div", { class: "brand" }, h("div", { class: "brand-mark", text: "TS" }), h("div", {}, h("div", { class: "brand-name", text: BOOK.title }), h("div", { class: "brand-sub", text: "by " + BOOK.author + " · companion trading system" }))), nav,
    h("div", { class: "tools", id: "tools" }));
  const strip = h("div", { class: "ticker", id: "ticker" });
  const cta = BOOK.url ? h("div", { class: "cta-bar" }, h("span", { class: "cta-text" }, h("b", { text: "This system is built step by step in the book " }), h("b", { text: "«" + BOOK.title + "»" }), " by " + BOOK.author + ": every prompt, every setting, from an empty folder to paper trading."), bookLink("btn light small", "Get the book on Amazon")) : null;
  const main = h("main", { class: "main", id: "main" });
  const foot = h("footer", { class: "side-foot" }, h("b", { text: "Local only. " }), "This page runs on your computer and talks to nothing else. Your keys are never shown. Nothing here is a forecast, a promise of return or financial advice.", BOOK.url ? [" ", bookLink("foot-link", "Get the book «" + BOOK.title + "» on Amazon")] : null);
  document.getElementById("app").replaceChildren(h("div", { class: "shell" }, side, strip, cta, main, foot));
}
function paintTools(o) {
  if (o && o.sample) o = null; // sample numbers never go in the top strip
  const themeBtn = h("button", { class: "iconbtn", title: "Light / dark", "aria-label": "Switch light or dark theme", html: ICONS.sun, onclick: () => { applyTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light"); } });
  document.getElementById("tools").replaceChildren(bookLink("btn primary small book-btn", "Get the book"), modeSwitch(), themeBtn);
  const strip = document.getElementById("ticker");
  const last = o && o.series && o.series.length ? o.series[o.series.length - 1] : null;
  const item = (label, value, cls) => [h("span", {}, label, h("b", { class: cls || "", text: value })), h("i", { class: "sep" })];
  const cells = [item("Mode", String(state.mode).toUpperCase(), state.mode === "live" ? "down" : "up")];
  if (o) {
    cells.push(item("Status", o.pause ? "PAUSED" : "Running", o.pause ? "down" : "up"));
    cells.push(item("Equity", last ? money(last.equity, o.currency) : "—"));
    cells.push(item("Drawdown", last ? pct(last.drawdown_pct) : "—", last && last.drawdown_pct > 0 ? "down" : ""));
    cells.push(item("Positions", String((o.positions || []).length)));
    cells.push(item("Queued orders", String((o.state || {}).queued_orders ?? "—")));
  }
  strip.replaceChildren(...cells.flat().slice(0, -1));
}
function go(page) { location.hash = page; }
async function render() {
  ccStop();
  const page = PAGES.find((p) => p.id === state.page) || PAGES[0];
  document.querySelectorAll(".nav button").forEach((b) => b.classList.toggle("active", b.dataset.page === page.id));
  const main = document.getElementById("main");
  const refreshBtn = h("button", { class: "btn small", html: ICONS.refresh + " Refresh", onclick: () => refresh(false) });
  try { state.modeInfo = await api("/api/mode"); state.mode = state.modeInfo.mode; } catch (err) { state.mode = "paper"; }
  paintTools(state.overview);
  const head = h("div", { class: "top" }, h("div", {}, h("h1", { text: page.title }), h("div", { class: "sub", text: page.sub })), h("div", { class: "acts" }, page.id === "overview" || page.id === "reports" ? refreshBtn : page.id === "strategies" || page.id === "indicators" ? h("button", { class: "btn small", html: ICONS.refresh + " Load / refresh", onclick: () => refresh(false) }) : ""));
  const liveBar = state.mode === "live" ? banner("bad", "LIVE MODE: REAL MONEY", "Orders sent from this system now use your real account, with tighter limits. Press PAPER TRADING to go back.") : "";
  main.replaceChildren(head, liveBar, h("div", { class: "muted", text: "Loading…" }));
  try {
    let content;
    if (page.id === "overview" || page.id === "reports") { state.overview = state.sample && page.id === "overview" ? Object.assign(sampleOverview(), { sample: true, mode: state.mode }) : await api("/api/overview"); paintTools(state.overview); content = page.id === "overview" ? renderOverview(state.overview) : renderReports(state.overview); }
    else if (page.id === "command") { paintTools(state.overview); content = renderCommand(await api("/api/command")); }
    else if (page.id === "run") { paintTools(state.overview); if (!state.commands) state.commands = (await api("/api/commands")).commands; content = renderRun(); }
    else if (page.id === "strategies") { if (!state.commands) state.commands = (await api("/api/commands")).commands; state.strategies = await api("/api/strategies"); content = renderStrategies(state.strategies); }
    else if (page.id === "indicators") { content = renderIndicators(await api("/api/indicators")); }
    else if (page.id === "broker") { content = renderBroker(await api("/api/broker")); }
    else if (page.id === "settings") { state.settings = await api("/api/settings").catch((e) => ({ error: e.message })); content = state.settings.error ? banner("bad", "Settings not available", state.settings.error) : renderSettings(state.settings); }
    else content = renderHelp();
    main.replaceChildren(head, liveBar, content);
    if ((page.id === "run" || page.id === "strategies" || page.id === "broker") && state.job) { state.jobOffset = 0; document.getElementById("console").textContent = ""; pollJob(); }
  } catch (err) {
    main.replaceChildren(head, liveBar, banner("bad", "Could not load this page", err.message));
  }
}
async function loadSettings() { if (state.page === "settings") await render(); }
function refresh(quiet) { if (quiet && state.page !== "overview") return; render(); }
window.addEventListener("hashchange", () => { state.page = location.hash.replace("#", "") || "overview"; render(); });
shell();
state.page = location.hash.replace("#", "") || "overview";
render();
setInterval(() => { if (document.visibilityState === "visible" && state.page === "overview" && !document.querySelector(".overlay")) render(); }, 60000);
