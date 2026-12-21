/* Command center: one canvas that draws the system at work (market flow, pipeline, account, log).
   Everything drawn comes from the kit's own files through /api/command. Where a piece of data is missing the panel
   shows made-up DEMO DATA, always tagged. Nothing is loaded from the internet. */
"use strict";

const CC_LOOP = 14;                       // seconds of one animation loop (also the length of a recorded clip)
const CC_RANKED = 5;                      // assets listed as strongest and as weakest
const CC_COLORS = {
  cyan: [34, 230, 255], green: [61, 255, 154], magenta: [255, 61, 240], red: [255, 77, 109], amber: [255, 176, 32],
  violet: [139, 124, 255], blue: [56, 97, 251], text: [236, 242, 255], muted: [130, 146, 181],
};
const cc = { raf: 0, canvas: null, t0: 0, recording: false, social: false };

const ccCol = (c, a) => `rgba(${CC_COLORS[c][0]},${CC_COLORS[c][1]},${CC_COLORS[c][2]},${a === undefined ? 1 : a})`;
const ccClamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const ccEase = (v) => 1 - Math.pow(1 - ccClamp(v), 3);
const ccIn = (t, a, b) => ccEase((t - a) / (b - a));
const ccReduced = () => !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

/* ------------------------------------------------------------------ demo data (made up here, always labelled) */
function ccDemoFlow() {
  let seed = 11; const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const names = ["SPY", "QQQ", "IWM", "DIA", "XLK", "XLF", "XLY", "XLE", "XLV", "XLU", "GLD", "TLT", "IEF", "SHY"];
  const tickers = names.map((ticker) => {
    const drift = (rnd() - 0.5) * 0.012, vol = 0.004 + rnd() * 0.008; let price = 100; const closes = [];
    for (let i = 0; i < 61; i++) { price *= 1 + drift + (rnd() - 0.5) * 2 * vol; closes.push(price); }
    const last = closes[closes.length - 1], window = closes.slice(1);
    return { ticker, series: window.map((v) => (v / last - 1) * 100), change_1d: (last / closes[closes.length - 2] - 1) * 100,
             change_rank: (last / closes[closes.length - 21] - 1) * 100, trend: last > closes[0] ? "up" : "down" };
  });
  const ups = tickers.filter((t) => t.trend === "up").length;
  return { available: true, sessions: 60, rank_sessions: 20, breadth: Math.round((100 * ups) / tickers.length), trend_sma: 200, tickers };
}
function ccDemoAccount() {
  let seed = 5; const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  let eq = 10000; const series = [];
  for (let i = 0; i < 90; i++) { eq *= 1 + (rnd() - 0.44) * 0.011; series.push(eq); }
  return { equity: series[series.length - 1], start_equity: series[0], series };
}
function ccDemoLog() {
  const rows = [["SPY", "buy", 12, 512.4, "core"], ["QQQ", "buy", 8, 441.9, "dip_buy"], ["IWM", "sell", 30, 208.7, "breakout"], ["GLD", "buy", 15, 231.2, "core"], ["XLK", "sell", 6, 214.3, "dip_buy"]];
  return rows.map((r, i) => ({ date: `demo ${i + 1}`, ticker: r[0], side: r[1], qty: r[2], price: r[3], component: r[4] }));
}

/* What the canvas draws: the real answer of the server, with each missing piece replaced by labelled demo data. */
function ccPrepare(api) {
  const real = api || {};
  const flowReal = !!(real.flow && real.flow.available && real.flow.tickers.length >= 2);
  const accReal = !!(real.account && real.account.equity !== null && real.account.series.length >= 2);
  const logReal = !!(real.log && real.log.length);
  const flow = flowReal ? real.flow : ccDemoFlow();
  const account = accReal ? real.account : ccDemoAccount();
  return {
    currency: real.currency || "USD", mode: real.mode || "paper", flow, account, pipeline: real.pipeline || [],
    log: logReal ? real.log : ccDemoLog(), demo: { flow: !flowReal, account: !accReal, log: !logReal },
    anyDemo: !flowReal || !accReal || !logReal, asOf: flowReal ? real.flow.as_of : null,
  };
}

/* ------------------------------------------------------------------ drawing helpers */
function ccFont(ctx, weight, px, mono) {
  ctx.font = `${weight} ${Math.round(px)}px ${mono ? 'ui-monospace, "SF Mono", "Cascadia Mono", Consolas, Menlo, monospace' : 'Inter, -apple-system, "Segoe UI Variable", "Segoe UI", Roboto, Arial, sans-serif'}`;
}
function ccText(ctx, text, x, y, o) {
  ccFont(ctx, o.weight || 600, o.size, o.mono);
  ctx.fillStyle = o.color || ccCol("text"); ctx.textAlign = o.align || "left"; ctx.textBaseline = o.base || "alphabetic";
  if (o.glow) { ctx.shadowColor = o.glow; ctx.shadowBlur = o.blur || 14; }
  ctx.fillText(text, x, y); ctx.shadowBlur = 0;
}
function ccRound(ctx, x, y, w, h, r) {
  ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
}
function ccPanel(ctx, R, u, title, demo, accent) {
  ccRound(ctx, R.x, R.y, R.w, R.h, 18 * u);
  ctx.fillStyle = "rgba(8,14,32,.82)"; ctx.fill();
  ctx.strokeStyle = ccCol(accent || "cyan", 0.22); ctx.lineWidth = 1.5 * u; ctx.stroke();
  if (title) ccText(ctx, title, R.x + 18 * u, R.y + 28 * u, { size: 15 * u, weight: 700, color: ccCol("muted") });
  if (demo) {
    const w = 78 * u; ccRound(ctx, R.x + R.w - w - 14 * u, R.y + 10 * u, w, 24 * u, 12 * u);
    ctx.fillStyle = ccCol("amber", 0.18); ctx.fill(); ctx.strokeStyle = ccCol("amber", 0.7); ctx.stroke();
    ccText(ctx, "DEMO", R.x + R.w - w / 2 - 14 * u, R.y + 27 * u, { size: 13 * u, weight: 800, color: ccCol("amber"), align: "center" });
  }
}
const ccMoney = (v, cur) => new Intl.NumberFormat("en-US", { style: "currency", currency: cur, maximumFractionDigits: 2 }).format(v);

/* ------------------------------------------------------------------ the scene */
function ccLayout(W, H, social) {
  const m = social ? 36 : 28;
  if (social) return {
    u: 1, head: { x: m, y: 30, w: W - 2 * m, h: 150 }, bal: { x: m, y: 196, w: 620, h: 190 }, gauge: { x: 676, y: 196, w: W - 676 - m, h: 190 },
    tape: { x: m, y: 400, w: W - 2 * m, h: 54 }, flow: { x: m, y: 468, w: W - 2 * m, h: 760 }, pipe: { x: m, y: 1244, w: W - 2 * m, h: 200 },
    eq: { x: m, y: 1460, w: 460, h: 270 }, log: { x: 520, y: 1460, w: W - 520 - m, h: 270 }, foot: { x: m, y: 1750, w: W - 2 * m, h: 150 },
  };
  return {
    u: 0.8, head: { x: m, y: 18, w: W - 2 * m, h: 70 }, bal: { x: m, y: 100, w: 640, h: 120 }, gauge: { x: 690, y: 100, w: W - 690 - m, h: 120 },
    tape: { x: m, y: 232, w: W - 2 * m, h: 40 }, flow: { x: m, y: 284, w: W - 2 * m, h: 340 }, pipe: { x: m, y: 636, w: W - 2 * m, h: 160 },
    eq: { x: m, y: 808, w: 700, h: 142 }, log: { x: 748, y: 808, w: W - 748 - m, h: 142 }, foot: { x: m, y: 960, w: W - 2 * m, h: 24 },
  };
}

function ccDrawHead(ctx, L, D, t, social) {
  const { x, y, w } = L.head, u = L.u;
  // logo orb
  const r = (social ? 34 : 24), cx = x + r + 4, cy = y + r + 4;
  const g = ctx.createRadialGradient(cx - r / 3, cy - r / 3, 2, cx, cy, r);
  g.addColorStop(0, ccCol("text")); g.addColorStop(0.35, ccCol("cyan")); g.addColorStop(1, ccCol("violet", 0.9));
  ctx.fillStyle = g; ctx.shadowColor = ccCol("cyan"); ctx.shadowBlur = 24; ctx.beginPath(); ctx.arc(cx, cy, r, 0, 7); ctx.fill(); ctx.shadowBlur = 0;
  ccText(ctx, "Command Center", cx + r + 16, cy + 2, { size: 40 * u, weight: 800, glow: ccCol("cyan", 0.55) });
  ccFont(ctx, 800, 40 * u); const badgeX = cx + r + 16 + ctx.measureText("Command Center").width + 18;
  const badge = (label, color, bx) => {
    ccFont(ctx, 800, 15 * u); const bw = ctx.measureText(label).width + 22 * u; ccRound(ctx, bx, cy - 18 * u, bw, 26 * u, 13 * u);
    ctx.fillStyle = ccCol(color, 0.16); ctx.fill(); ctx.strokeStyle = ccCol(color, 0.8); ctx.lineWidth = 1.4; ctx.stroke();
    ccText(ctx, label, bx + bw / 2, cy - 0.5 * u, { size: 15 * u, weight: 800, color: ccCol(color), align: "center" }); return bx + bw + 8 * u;
  };
  let bx = badge(String(D.mode).toUpperCase(), D.mode === "live" ? "red" : "green", badgeX);
  if (D.anyDemo) badge(D.demo.flow && D.demo.account && D.demo.log ? "DEMO DATA" : "PARTLY DEMO", "amber", bx);
  if (social) {
    const title = "How a trading system makes a decision";
    const n = Math.floor(title.length * ccIn(t, 0.1, 2.2));
    ccText(ctx, title.slice(0, n) + (n < title.length && Math.floor(t * 4) % 2 ? "▌" : ""), x + 6, y + 126, { size: 44, weight: 800, color: ccCol("text"), glow: ccCol("magenta", 0.45), blur: 18 });
  } else ccText(ctx, D.asOf ? `market data to ${D.asOf} · daily bars` : "daily bars", x + w, cy + 2, { size: 16 * u, align: "right", color: ccCol("muted") });
}

function ccDrawBalance(ctx, L, D, t) {
  const R = L.bal, u = L.u, a = D.account;
  ccPanel(ctx, R, u, "PAPER BALANCE", D.demo.account, "cyan");
  const value = a.equity * ccIn(t, 0.2, 2.6), ret = (a.equity / a.series[0] - 1) * 100;
  ccText(ctx, ccMoney(value, D.currency), R.x + 20 * u, R.y + R.h * 0.62, { size: 66 * u, weight: 800, glow: ccCol("cyan", 0.5), blur: 20 });
  ccText(ctx, `simulated account · from ${ccMoney(a.series[0], D.currency)}`, R.x + 20 * u, R.y + R.h * 0.84, { size: 17 * u, color: ccCol("muted") });
  ccText(ctx, `${ret >= 0 ? "▲" : "▼"} ${Math.abs(ret).toFixed(2)}%`, R.x + R.w - 18 * u, R.y + R.h * 0.84, { size: 22 * u, weight: 800, align: "right", color: ccCol(ret >= 0 ? "green" : "red") });
}

function ccDrawGauge(ctx, L, D, t) {
  const R = L.gauge, u = L.u, b = D.flow.breadth;
  ccPanel(ctx, R, u, "MARKET BREADTH", D.demo.flow, "violet");
  const cx = R.x + R.w / 2, cy = R.y + R.h * 0.8, rad = Math.min(R.w * 0.36, R.h * 0.56);
  const grad = ctx.createLinearGradient(cx - rad, 0, cx + rad, 0);
  grad.addColorStop(0, ccCol("red")); grad.addColorStop(0.5, ccCol("amber")); grad.addColorStop(1, ccCol("green"));
  ctx.lineWidth = 12 * u; ctx.lineCap = "round"; ctx.strokeStyle = "rgba(255,255,255,.08)"; ctx.beginPath(); ctx.arc(cx, cy, rad, Math.PI, 2 * Math.PI); ctx.stroke();
  if (b === null || b === undefined) { ccText(ctx, "n/a", cx, cy - 6 * u, { size: 34 * u, weight: 800, align: "center", color: ccCol("muted") }); return; }
  const v = b * ccIn(t, 0.6, 3.2);
  ctx.strokeStyle = grad; ctx.shadowColor = ccCol(b >= 50 ? "green" : "red"); ctx.shadowBlur = 14;
  ctx.beginPath(); ctx.arc(cx, cy, rad, Math.PI, Math.PI + (Math.PI * v) / 100); ctx.stroke(); ctx.shadowBlur = 0;
  ccText(ctx, String(Math.round(v)), cx, cy - 4 * u, { size: 46 * u, weight: 800, align: "center", glow: ccCol(b >= 50 ? "green" : "red", 0.5) });
  ccText(ctx, `% of assets above their ${D.flow.trend_sma}-session average`, cx, R.y + R.h - 8 * u, { size: 12.5 * u, align: "center", color: ccCol("muted") });
}

function ccDrawTape(ctx, L, D, t) {
  const R = L.tape, u = L.u; ccRound(ctx, R.x, R.y, R.w, R.h, 12 * u); ctx.fillStyle = "rgba(8,14,32,.7)"; ctx.fill();
  ctx.save(); ctx.beginPath(); ctx.rect(R.x + 84 * u, R.y, R.w - 84 * u, R.h); ctx.clip();
  const items = D.flow.tickers.map((k) => ({ k, label: `${k.ticker}  ${k.change_1d >= 0 ? "▲" : "▼"} ${Math.abs(k.change_1d).toFixed(2)}%` }));
  ccFont(ctx, 700, 20 * u, true); const gap = 34 * u; const widths = items.map((i) => ctx.measureText(i.label).width + gap);
  const total = widths.reduce((s, v) => s + v, 0); const off = ccReduced() ? 0 : (t * 70 * u) % total;
  for (let rep = -1; rep < 2; rep++) { let x = R.x + 84 * u - off + rep * total; items.forEach((it, i) => {
    ccText(ctx, it.label, x + 16 * u, R.y + R.h * 0.67, { size: 20 * u, weight: 700, mono: true, color: ccCol(it.k.change_1d >= 0 ? "green" : "red") }); x += widths[i]; }); }
  ctx.restore();
  ccText(ctx, "1 DAY", R.x + 16 * u, R.y + R.h * 0.66, { size: 15 * u, weight: 800, color: ccCol("cyan") });
}

/* Lines meet at «NOW» (price in % of the latest close) and fan out towards the strongest and the weakest assets. */
function ccDrawFlow(ctx, L, D, t, reduced) {
  const R = L.flow, u = L.u, tk = D.flow.tickers.slice();
  ccPanel(ctx, R, u, `MARKET FLOW · last ${D.flow.sessions} sessions · % vs latest close`, D.demo.flow, "cyan");
  const x0 = R.x + 56 * u, xNow = R.x + R.w * 0.58, xEnd = R.x + R.w - 28 * u, yNow = R.y + R.h * 0.52;
  const ranked = tk.slice().sort((a, b) => b.change_rank - a.change_rank);
  const n = Math.min(CC_RANKED, Math.floor(ranked.length / 2));
  const strong = ranked.slice(0, n), weak = ranked.slice(ranked.length - n).reverse();
  const maxAbs = Math.max(1, ...tk.map((k) => Math.max(...k.series.map(Math.abs)))), scale = (R.h * 0.34) / maxAbs;
  const prog = ccIn(t, 0.4, 4.2);
  // axes
  ctx.setLineDash([4 * u, 6 * u]); ctx.strokeStyle = "rgba(255,255,255,.12)"; ctx.lineWidth = 1;
  ctx.beginPath(); ctx.moveTo(xNow, R.y + 44 * u); ctx.lineTo(xNow, R.y + R.h - 28 * u); ctx.moveTo(x0, yNow); ctx.lineTo(xNow, yNow); ctx.stroke(); ctx.setLineDash([]);
  ccText(ctx, "NOW", xNow, R.y + 40 * u, { size: 15 * u, weight: 800, align: "center", color: ccCol("cyan"), glow: ccCol("cyan", 0.6) });
  ccText(ctx, `-${D.flow.sessions} sessions`, x0, R.y + R.h - 10 * u, { size: 13 * u, color: ccCol("muted") });
  ccText(ctx, `-${Math.round(D.flow.sessions / 2)}`, (x0 + xNow) / 2, R.y + R.h - 10 * u, { size: 13 * u, align: "center", color: ccCol("muted") });
  const slot = (list, k, top) => { const span = R.h * 0.30, y0 = top ? R.y + R.h * 0.16 : R.y + R.h * 0.62; return y0 + (list.length > 1 ? (span * k) / (list.length - 1) : 0); };
  const draw = (k, color, width, alpha) => {
    const pts = k.series.map((v, i) => [x0 + ((xNow - x0) * i) / (k.series.length - 1), yNow - v * scale]);
    const upto = Math.max(2, Math.floor(pts.length * prog));
    ctx.strokeStyle = ccCol(color, alpha); ctx.lineWidth = width; ctx.lineJoin = "round"; ctx.beginPath();
    pts.slice(0, upto).forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]))); ctx.stroke();
    return pts;
  };
  ctx.globalCompositeOperation = "lighter";
  const colorOf = (k) => (k.change_rank >= 0 ? (strong.includes(k) ? "cyan" : "violet") : (weak.includes(k) ? "magenta" : "amber"));
  const fan = (list, top) => list.forEach((k, i) => {
    const color = colorOf(k), ty = slot(list, i, top), p = ccIn(t, 3.2 + i * 0.15, 5.2 + i * 0.15);
    if (p <= 0.001) return;
    const c1x = xNow + (xEnd - xNow) * 0.45; ctx.strokeStyle = ccCol(color, 0.9); ctx.lineWidth = 2.4 * u; ctx.beginPath(); ctx.moveTo(xNow, yNow);
    for (let s = 1; s <= 24; s++) { const q = (s / 24) * p, ix = (1 - q) ** 3 * xNow + 3 * (1 - q) ** 2 * q * c1x + 3 * (1 - q) * q * q * c1x + q ** 3 * (xEnd - 190 * u);
      const iy = (1 - q) ** 3 * yNow + 3 * (1 - q) ** 2 * q * yNow + 3 * (1 - q) * q * q * ty + q ** 3 * ty; ctx.lineTo(ix, iy); } ctx.stroke();
  });
  tk.forEach((k) => { draw(k, colorOf(k), 5 * u, 0.1); draw(k, colorOf(k), 1.7 * u, 0.85); });
  fan(strong, true); fan(weak, false);
  // particles running along the left lines
  if (!reduced) tk.forEach((k, idx) => { for (let j = 0; j < 2; j++) {
    const q = (t * 0.11 + idx * 0.13 + j * 0.5) % 1, f = q * (k.series.length - 1), i = Math.floor(f), fr = f - i;
    if (q > prog) continue; const v = k.series[i] + ((k.series[Math.min(i + 1, k.series.length - 1)] - k.series[i]) * fr);
    ctx.fillStyle = ccCol(colorOf(k), 0.95); ctx.beginPath(); ctx.arc(x0 + (xNow - x0) * q, yNow - v * scale, 2.8 * u, 0, 7); ctx.fill(); } });
  ctx.globalCompositeOperation = "source-over";
  // ranking lists
  const list = (arr, top, title, color) => {
    ccText(ctx, title, xEnd, top ? R.y + R.h * 0.07 : R.y + R.h * 0.53, { size: 13 * u, weight: 800, align: "right", color: ccCol("muted") });
    arr.forEach((k, i) => { const a = ccIn(t, 3.6 + i * 0.15, 4.6 + i * 0.15), y = slot(arr, i, top) + 5 * u; ctx.globalAlpha = a;
      ccText(ctx, k.ticker, xEnd - 100 * u, y, { size: 24 * u, weight: 800, align: "right" });
      ccText(ctx, `${k.change_rank >= 0 ? "+" : ""}${k.change_rank.toFixed(2)}%`, xEnd, y, { size: 22 * u, weight: 800, align: "right", mono: true, color: ccCol(color) });
      if ((R.h * 0.30) / Math.max(1, arr.length - 1) >= 40 * u) ccText(ctx, `#${i + 1} · ${k.trend === "up" ? "UPTREND" : k.trend === "down" ? "DOWNTREND" : "NO TREND YET"}`, xEnd - 100 * u, y + 17 * u, { size: 11 * u, align: "right", color: ccCol("muted") });
      ctx.globalAlpha = 1; });
  };
  list(strong, true, `STRONGEST · ${D.flow.rank_sessions} SESSIONS`, "green"); list(weak, false, `WEAKEST · ${D.flow.rank_sessions} SESSIONS`, "red");
}

function ccIcon(ctx, id, cx, cy, s, color) {
  ctx.strokeStyle = color; ctx.fillStyle = color; ctx.lineWidth = Math.max(1.6, s * 0.09); ctx.lineCap = "round"; ctx.lineJoin = "round"; ctx.beginPath();
  if (id === "data") { for (const k of [-0.45, 0, 0.45]) { ctx.moveTo(cx - s * 0.5, cy + k * s * 0.6); ctx.lineTo(cx + s * 0.5, cy + k * s * 0.6); } }
  else if (id === "regime") { for (let i = 0; i <= 20; i++) { const x = cx - s * 0.55 + (i / 20) * s * 1.1, y = cy + Math.sin((i / 20) * 6.28) * s * 0.3; i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); } }
  else if (id === "signal") { ctx.moveTo(cx - s * 0.55, cy + s * 0.35); ctx.lineTo(cx - s * 0.15, cy - s * 0.1); ctx.lineTo(cx + s * 0.1, cy + s * 0.15); ctx.lineTo(cx + s * 0.55, cy - s * 0.4); }
  else if (id === "sizing") { ctx.arc(cx, cy, s * 0.5, 0, 4.4); ctx.lineTo(cx, cy); ctx.closePath(); }
  else if (id === "risk") { ctx.moveTo(cx, cy - s * 0.55); ctx.lineTo(cx + s * 0.45, cy - s * 0.3); ctx.lineTo(cx + s * 0.4, cy + s * 0.2); ctx.lineTo(cx, cy + s * 0.58); ctx.lineTo(cx - s * 0.4, cy + s * 0.2); ctx.lineTo(cx - s * 0.45, cy - s * 0.3); ctx.closePath(); }
  else if (id === "orders") { ctx.moveTo(cx + s * 0.1, cy - s * 0.6); ctx.lineTo(cx - s * 0.35, cy + s * 0.1); ctx.lineTo(cx, cy + s * 0.1); ctx.lineTo(cx - s * 0.1, cy + s * 0.6); ctx.lineTo(cx + s * 0.35, cy - s * 0.1); ctx.lineTo(cx, cy - s * 0.1); ctx.closePath(); }
  else { for (const k of [-0.4, 0, 0.4]) { ctx.moveTo(cx - s * 0.5, cy + k * s * 0.7); ctx.lineTo(cx + s * (k === 0 ? 0.2 : 0.5), cy + k * s * 0.7); } }
  ctx.stroke();
}
function ccDrawPipe(ctx, L, D, t, reduced) {
  const R = L.pipe, u = L.u, P = D.pipeline.length ? D.pipeline : [];
  ccPanel(ctx, R, u, "ONE DAILY CYCLE · ONE JOB EACH · HARD HAND-OFFS", false, "magenta");
  if (!P.length) return;
  const rad0 = Math.min((R.w / P.length) * 0.27, 44 * u), colors = ["cyan", "violet", "blue", "green", "amber", "magenta", "cyan"], step = R.w / P.length, rad = Math.min(step * 0.27, 44 * u), cy = R.y + 46 * u + rad0;
  const pulse = reduced ? -1 : ((t * 0.9) % (P.length + 1.5));
  P.forEach((st, i) => {
    const cx = R.x + step * (i + 0.5), a = ccIn(t, 2.8 + i * 0.28, 3.6 + i * 0.28), c = colors[i % colors.length], lit = Math.max(0, 1 - Math.abs(pulse - i));
    if (i < P.length - 1) { ctx.strokeStyle = ccCol("text", 0.14); ctx.lineWidth = 2 * u; ctx.beginPath(); ctx.moveTo(cx + rad + 6 * u, cy); ctx.lineTo(cx + step - rad - 6 * u, cy); ctx.stroke(); }
    ctx.globalAlpha = a; ctx.shadowColor = ccCol(c); ctx.shadowBlur = (10 + lit * 26) * u; ctx.lineWidth = 3 * u; ctx.strokeStyle = ccCol(c, 0.9);
    ctx.fillStyle = ccCol(c, 0.1 + lit * 0.25); ctx.beginPath(); ctx.arc(cx, cy, rad, 0, 7); ctx.fill(); ctx.stroke(); ctx.shadowBlur = 0;
    ccIcon(ctx, st.id, cx, cy, rad * 0.9, ccCol(c));
    ccText(ctx, st.label, cx, cy + rad + 18 * u, { size: 14 * u, weight: 800, align: "center", color: ccCol("text") });
    ccText(ctx, st.value, cx, cy + rad + 38 * u, { size: 17 * u, weight: 800, align: "center", mono: true, color: ccCol(c) });
    ctx.globalAlpha = 1;
  });
}

function ccDrawEquity(ctx, L, D, t) {
  const R = L.eq, u = L.u, s = D.account.series, lo = Math.min(...s), hi = Math.max(...s), prog = ccIn(t, 3.6, 8);
  ccPanel(ctx, R, u, "EQUITY · simulated account", D.demo.account, "green");
  const x0 = R.x + 18 * u, x1 = R.x + R.w - 18 * u, y0 = R.y + R.h - 20 * u, y1 = R.y + 78 * u, up = s[s.length - 1] >= s[0], c = up ? "green" : "red";
  const P = s.map((v, i) => [x0 + ((x1 - x0) * i) / (s.length - 1), y0 - ((v - lo) / (hi - lo || 1)) * (y0 - y1)]), upto = Math.max(2, Math.floor(P.length * prog));
  const fill = ctx.createLinearGradient(0, y1, 0, y0); fill.addColorStop(0, ccCol(c, 0.32)); fill.addColorStop(1, ccCol(c, 0));
  ctx.beginPath(); P.slice(0, upto).forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]))); ctx.lineTo(P[upto - 1][0], y0); ctx.lineTo(x0, y0); ctx.closePath(); ctx.fillStyle = fill; ctx.fill();
  ctx.shadowColor = ccCol(c); ctx.shadowBlur = 12; ctx.strokeStyle = ccCol(c); ctx.lineWidth = 2.6 * u; ctx.lineJoin = "round"; ctx.beginPath();
  P.slice(0, upto).forEach((p, i) => (i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]))); ctx.stroke(); ctx.shadowBlur = 0;
  const tip = P[upto - 1]; ctx.fillStyle = ccCol("text"); ctx.beginPath(); ctx.arc(tip[0], tip[1], 4 * u, 0, 7); ctx.fill();
  const ret = (s[s.length - 1] / s[0] - 1) * 100;
  ccText(ctx, `${ret >= 0 ? "+" : ""}${ret.toFixed(2)}%`, R.x + 18 * u, R.y + 62 * u, { size: 26 * u, weight: 800, color: ccCol(c), glow: ccCol(c, 0.5), blur: 12 });
}

function ccDrawLog(ctx, L, D, t) {
  const R = L.log, u = L.u; ccPanel(ctx, R, u, "FILLS LOG · $ tail -f fills", D.demo.log, "cyan");
  const rows = D.log.slice(0, Math.max(3, Math.floor((R.h - 56 * u) / (24 * u)))).reverse(), line = 24 * u, shown = Math.floor(rows.length * ccIn(t, 5.5, 11));
  rows.forEach((r, i) => { if (i > shown) return; const buy = String(r.side).toLowerCase() === "buy";
    const text = `${buy ? "BUY " : "SELL"} ${r.qty} ${r.ticker} @ ${Number(r.price).toFixed(2)} · ${r.component}`; const n = i < shown ? text.length : Math.floor(text.length * ((t * 3) % 1));
    ccText(ctx, text.slice(0, n) + (i === shown && Math.floor(t * 3) % 2 ? "▌" : ""), R.x + 18 * u, R.y + 56 * u + i * line, { size: 15 * u, mono: true, weight: 600, color: ccCol(buy ? "green" : "red") }); });
  if (!D.log.length) ccText(ctx, "no fills yet", R.x + 18 * u, R.y + 60 * u, { size: 15 * u, mono: true, color: ccCol("muted") });
}

function ccDrawFoot(ctx, L, D, social) {
  const R = L.foot, u = L.u, W = R.x * 2 + R.w;
  if (social) {
    ccText(ctx, BOOK.title, W / 2, R.y + 54, { size: 44, weight: 800, align: "center", color: ccCol("text"), glow: ccCol("cyan", 0.5), blur: 20 });
    ccText(ctx, "by " + BOOK.author, W / 2, R.y + 92, { size: 24, align: "center", color: ccCol("cyan") });
    ccText(ctx, (D.anyDemo ? (D.demo.flow && D.demo.account && D.demo.log ? "demo data" : "partly demo data") : "paper-trading data") + " · simulated · not financial advice", W / 2, R.y + 132, { size: 20, align: "center", color: ccCol("muted") });
  } else ccText(ctx, (D.anyDemo ? "Demo data is tagged · " : "") + "simulated account · not financial advice · " + BOOK.title + " · " + BOOK.author, R.x + R.w / 2, R.y + 16, { size: 13, align: "center", color: ccCol("muted") });
}

function ccFrame(canvas, D, t, social, reduced) {
  const ctx = canvas.getContext("2d"), W = canvas.width, H = canvas.height, L = ccLayout(W, H, social);
  const bg = ctx.createLinearGradient(0, 0, 0, H); bg.addColorStop(0, "#050914"); bg.addColorStop(1, "#070b1c"); ctx.fillStyle = bg; ctx.fillRect(0, 0, W, H);
  const glow = ctx.createRadialGradient(W * 0.2, 0, 10, W * 0.2, 0, W * 0.7); glow.addColorStop(0, "rgba(34,230,255,.10)"); glow.addColorStop(1, "rgba(34,230,255,0)"); ctx.fillStyle = glow; ctx.fillRect(0, 0, W, H);
  ccDrawHead(ctx, L, D, t, social); ccDrawBalance(ctx, L, D, t); ccDrawGauge(ctx, L, D, t); ccDrawTape(ctx, L, D, t);
  ccDrawFlow(ctx, L, D, t, reduced); ccDrawPipe(ctx, L, D, t, reduced); ccDrawEquity(ctx, L, D, t); ccDrawLog(ctx, L, D, t); ccDrawFoot(ctx, L, D, social);
}

/* ------------------------------------------------------------------ page */
function ccStop() { if (cc.raf) cancelAnimationFrame(cc.raf); cc.raf = 0; }
function renderCommand(apiData) {
  ccStop();
  const D = ccPrepare(apiData), reduced = ccReduced();
  const canvas = h("canvas", { class: "cc-canvas", role: "img", "aria-label": "Animated overview of the trading system: market flow, daily cycle, account, fills log" });
  const status = h("span", { class: "cc-status", "aria-live": "polite" });
  const socialBtn = h("button", { class: "btn small", "aria-pressed": String(cc.social), text: "Social 9:16", onclick: () => { cc.social = !cc.social; setSize(); } });
  const recBtn = h("button", { class: "btn small primary", text: "Record clip", onclick: () => record() });
  if (reduced || typeof MediaRecorder === "undefined") { recBtn.disabled = true; recBtn.title = reduced ? "Turned off: your system asks for reduced motion." : "This browser cannot record the canvas."; }
  function setSize() {
    canvas.width = cc.social ? 1080 : 1600; canvas.height = cc.social ? 1920 : 1000; canvas.classList.toggle("social", cc.social);
    socialBtn.setAttribute("aria-pressed", String(cc.social)); socialBtn.classList.toggle("on", cc.social); cc.t0 = performance.now(); if (reduced) paint(CC_LOOP);
  }
  function paint(t) { ccFrame(canvas, D, t, cc.social, reduced); }
  function tick(now) {
    if (!canvas.isConnected) { cc.raf = 0; return; }
    paint(Math.min(CC_LOOP, ((now - cc.t0) / 1000) % (CC_LOOP + 3)));
    cc.raf = requestAnimationFrame(tick);
  }
  function record() {
    if (cc.recording) return; if (!cc.social) { cc.social = true; setSize(); }
    const types = ["video/webm;codecs=vp9", "video/webm;codecs=vp8", "video/webm", "video/mp4"], mime = types.find((m) => MediaRecorder.isTypeSupported(m));
    let rec; try { rec = new MediaRecorder(canvas.captureStream(30), mime ? { mimeType: mime, videoBitsPerSecond: 8000000 } : undefined); }
    catch (err) { status.textContent = "Recording is not available in this browser."; return; }
    const chunks = []; cc.recording = true; cc.t0 = performance.now(); recBtn.disabled = true;
    rec.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
    rec.onstop = () => {
      cc.recording = false; recBtn.disabled = false; const type = rec.mimeType || mime || "video/webm", ext = type.includes("mp4") ? "mp4" : "webm";
      const link = h("a", { href: URL.createObjectURL(new Blob(chunks, { type })), download: `command-center-9x16.${ext}` }); document.body.append(link); link.click(); link.remove();
      status.textContent = `Saved as command-center-9x16.${ext} in your Downloads folder.` + (ext === "webm" ? " Some social apps need MP4: convert it with a free video converter." : "");
    };
    rec.start(); const started = performance.now();
    const timer = setInterval(() => { const s = (performance.now() - started) / 1000; status.textContent = `Recording ${s.toFixed(0)} s of ${CC_LOOP} s…`; if (s >= CC_LOOP) { clearInterval(timer); rec.stop(); } }, 250);
  }
  setSize(); if (!reduced) cc.raf = requestAnimationFrame(tick);
  const note = D.anyDemo
    ? "Panels tagged DEMO show made-up numbers because your files do not have that data yet. Run the data step on the Run page to fill the market flow."
    : "Every number comes from your own files.";
  return h("div", { class: "cc" },
    h("div", { class: "cc-bar" }, socialBtn, recBtn, status, h("span", { class: "cc-note", text: note + (reduced ? " Animations are off because your system asks for reduced motion." : "") })),
    h("div", { class: "cc-stage" }, canvas));
}
