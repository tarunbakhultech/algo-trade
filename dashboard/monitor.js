// The control room: shows what core/live.py recorded, minute by minute.
const LIVE = { s: null, t: null, sym: null, pinned: false, seen: {}, err: null };
const LREPO = "tarunbakhultech/algo-trade";
const CREW = {
  chart: ["Chart analyst", "Reads the charts", "#4aa3ff"], news: ["News desk", "Searches Google News", "#f4bd50"], ai: ["AI strategist", "Plan and final opinion", "#a893ff"],
  risk: ["Risk manager", "Can stop everyone", "#f2706f"], exec: ["Execution trader", "Places paper orders", "#46d37a"], audit: ["Auditor", "Tests strategies live", "#5fd4d6"],
  read: ["Researcher", "Reads books and research", "#8fd46a"], prep: ["Next session plan", "Which levels to watch, and why", "#4aa3ff"],
  brief: ["Next-day brief", "Written by the AI after the close", "#a893ff"], world: ["World markets", "Live quotes from abroad", "#5fd4d6"], whatif: ["What-if check", "What if we had taken every signal?", "#f4bd50"],
  train: ["Trainer", "Practises on past data", "#e59ad0"], data: ["Data engineer", "Brings candles from Upstox", "#9fb0c3"],
};
const face = k => { const c = CREW[k][2]; return `<svg viewBox="0 0 32 32" aria-hidden="true"><rect x="3" y="7" width="26" height="21" rx="8" fill="${c}" opacity=".22"/><rect x="6.5" y="11" width="19" height="12" rx="5" fill="#0b0f14"/><circle cx="12" cy="17" r="2.2" fill="${c}"/><circle cx="20" cy="17" r="2.2" fill="${c}"/><path d="M16 7V3.5" stroke="${c}" stroke-width="2"/><circle cx="16" cy="3" r="2" fill="${c}"/></svg>`; };
const secs = t => t ? Math.max(0, (Date.now() - new Date(t)) / 1000) : Infinity;
const liveText = () => (LIVE.s.mode === "desk" ? "LIVE · market closed, team is preparing · " : "LIVE · ") + since(LIVE.s.at);
const isLive = t => secs(t) < 240;
const hm = t => new Date(t).toLocaleTimeString("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit" });
const since = t => { const s = secs(t); return s < 90 ? Math.round(s) + " sec ago" : s < 5400 ? Math.round(s / 60) + " min ago" : ist(t); };

const px0 = v => (+v).toLocaleString("en-IN", { maximumFractionDigits: 0 });
const dayName = d => new Date(d + "T12:00:00+05:30").toLocaleDateString("en-GB", { timeZone: "Asia/Kolkata", weekday: "long", day: "numeric", month: "short" });
const KNOB = { no_entries_first_min: "no entries in the first minutes", no_entries_last_min: "no entries in the last minutes", max_hold_minutes: "longest trade, minutes", partial_r: "book half at R", rsi_exhaust: "RSI exhaustion filter", require_trend_agree: "trend must agree", structure_stop: "stop behind structure", liquidity_target: "target at liquidity", min_target_r: "minimum target R", min_stop_pct: "minimum stop %", opt_trail_atr: "option trailing ATR" };
const val = v => v === true ? "on" : v === false ? "off" : v;

async function liveLoad() {
  const raw = `https://raw.githubusercontent.com/${LREPO}/`;
  let at = "live"; // without the exact commit GitHub may serve a copy up to 5 minutes old
  try {
    const r = await fetch(`https://api.github.com/repos/${LREPO}/commits/live`, { headers: { Accept: "application/vnd.github.sha" }, cache: "no-store" });
    if (r.ok) { const h = (await r.text()).trim(); if (/^[0-9a-f]{40}$/.test(h)) { at = h; const first = !window.LIVE_AT; window.LIVE_AT = h; if (first) load(); } }
  } catch (e) { /* fall back to the branch name */ }
  const get = async f => { try { const r = await fetch(raw + at + "/" + f); return r.ok ? await r.json() : null; } catch (e) { return null; } };
  const [s, t] = await Promise.all([get("session.json"), get("train.json")]);
  const newer = (a, b) => !a ? b : !b || new Date(a.at) >= new Date(b.at) ? a : b;
  LIVE.s = newer(s, LIVE.s); LIVE.t = newer(t, LIVE.t); LIVE.err = !s && !LIVE.s;
  if (LIVE.s) { window.LIVE_POS = { at: LIVE.s.at, rows: Object.entries(LIVE.s.desks || {}).filter(([k]) => k.startsWith("exec:")).flatMap(([, v]) => v.positions || []) };
    if (TAB === "aaj" || TAB === "trades") render(); }
  wallDraw(); aiAsk();
}

const prepOf = sym => (((LIVE.s || {}).prep || {}).charts || []).find(x => x.symbol === sym);

function candles(sym, c) {
  const el = document.querySelector("#mon-chart .cc"); if (!el) return;
  const B = c.bars, W = Math.max(320, Math.round(el.clientWidth || 640)), H = W < 500 ? 250 : 300, L = 6, R = 62, T = 14, BB = 20;
  const ref = [c.vwap, c.trade && c.trade.stop, c.trade && c.trade.entry].filter(v => v != null);
  let hi = Math.max(...B.map(b => b[2]), ...ref), lo = Math.min(...B.map(b => b[3]), ...ref); const pad = (hi - lo) * 0.07 || 1; hi += pad; lo -= pad;
  const step = (W - L - R) / B.length, x = i => L + step * (i + 0.5), y = v => T + (H - T - BB) * (1 - (v - lo) / (hi - lo)), bw = Math.max(1.5, step * 0.62);
  const f = v => v.toLocaleString("en-IN", { maximumFractionDigits: 0 });
  let g = "";
  for (let k = 0; k < 5; k++) { const v = lo + (hi - lo) * (k + 0.5) / 5; g += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="#1a232e"/>${Math.abs(y(v) - y(B[B.length - 1][4])) > 16 ? `<text x="${W - R + 6}" y="${y(v) + 4}" font-size="11" fill="#6d7f93">${f(v)}</text>` : ""}`; }
  if (c.day_start > 0) g += `<line x1="${x(c.day_start) - step / 2}" x2="${x(c.day_start) - step / 2}" y1="${T}" y2="${H - BB}" stroke="#2d3a49" stroke-dasharray="3 4"/><text x="${x(c.day_start) + 2}" y="${H - 5}" font-size="11" fill="#6d7f93">${new Date(B[c.day_start][0] * 1000).toLocaleDateString("en-GB", { timeZone: "Asia/Kolkata", day: "numeric", month: "short" })}</text>`;
  B.forEach((b, i) => { const up = b[4] >= b[1], col = up ? "#4aa3ff" : "#f2706f", t = y(Math.max(b[1], b[4])), h = Math.max(1, Math.abs(y(b[1]) - y(b[4])));
    g += `<line x1="${x(i)}" x2="${x(i)}" y1="${y(b[2])}" y2="${y(b[3])}" stroke="${col}"/><rect x="${x(i) - bw / 2}" y="${t}" width="${bw}" height="${h}" fill="${col}"/>`; });
  const line = (v, col, name, dash) => { if (v == null || v > hi || v < lo) return ""; return `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="${col}" stroke-width="1.4" ${dash ? `stroke-dasharray="${dash}"` : ""}/><text x="${L + 4}" y="${y(v) - 4}" font-size="11" fill="#e8eef5" paint-order="stroke" stroke="#11171f" stroke-width="3">${name}</text>`; };
  g += line(c.vwap, "#a893ff", "VWAP") + line(c.liq_up, "#f4bd50", "liquidity above", "5 4") + line(c.liq_dn, "#f4bd50", "liquidity below", "5 4");
  const lv = prepOf(sym); if (lv) g += line(lv.pdh, "#46d37a", "previous day high", "7 3") + line(lv.pdl, "#46d37a", "previous day low", "7 3");
  if (c.trade) g += line(c.trade.entry, "#e8eef5", "entry", "2 3") + line(c.trade.stop, "#f2706f", "stop-loss", "2 3");
  (c.events || []).slice(-3).forEach(e => { const up = e.dir > 0, yy = y(up ? B[e.i][3] : B[e.i][2]) + (up ? 16 : -8), lab = e.kind === "choch" ? "CHoCH" : "BOS";
    g += `<text x="${Math.min(W - R - 24, Math.max(24, x(e.i)))}" y="${Math.min(H - BB - 2, Math.max(T + 8, yy))}" text-anchor="middle" font-size="11" font-weight="700" fill="#e8eef5" paint-order="stroke" stroke="#11171f" stroke-width="3">${up ? "▲" : "▼"} ${lab}</text>`; });
  const last = B[B.length - 1], yl = y(last[4]);
  g += `<rect x="${W - R + 2}" y="${yl - 9}" width="${R - 4}" height="18" rx="4" fill="${last[4] >= last[1] ? "#1d5fa3" : "#a33f3f"}"/><text x="${W - R + 7}" y="${yl + 4}" font-size="11.5" font-weight="700" fill="#fff">${f(last[4])}</text>`;
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(sym)} 5 minute candles">${g}<line class="xh" y1="${T}" y2="${H - BB}" stroke="#6d7f93" stroke-dasharray="3 3" visibility="hidden"/></svg><div class="tip"></div>`;
  const svg = el.querySelector("svg"), tip = el.querySelector(".tip"), xh = el.querySelector(".xh");
  svg.onpointermove = ev => { const r = svg.getBoundingClientRect(), i = Math.max(0, Math.min(B.length - 1, Math.round(((ev.clientX - r.left) * W / r.width - L) / step - 0.5))), b = B[i];
    xh.setAttribute("x1", x(i)); xh.setAttribute("x2", x(i)); xh.setAttribute("visibility", "visible");
    tip.innerHTML = `<b>${ist(b[0] * 1000)}</b><br>Open ${f(b[1])} · High ${f(b[2])}<br>Low ${f(b[3])} · Close ${f(b[4])}`; tip.style.display = "block";
    tip.style.left = Math.min(r.width - tip.offsetWidth, Math.max(0, x(i) * r.width / W - tip.offsetWidth / 2)) + "px"; tip.style.top = "4px"; };
  svg.onpointerleave = () => { tip.style.display = "none"; xh.setAttribute("visibility", "hidden"); };
}

function typeInto(el, key, text) { // types a line once, when it is new
  if (!el) return;
  if (LIVE.seen[key] === text || !("requestAnimationFrame" in window) || matchMedia("(prefers-reduced-motion: reduce)").matches) { if (el.dataset.k !== text) el.textContent = text; el.dataset.k = text; LIVE.seen[key] = text; return; }
  LIVE.seen[key] = text; el.dataset.k = text; el.classList.add("type"); let i = 0;
  const go = () => { if (!el.isConnected || el.dataset.k !== text) return; i += 2; el.textContent = text.slice(0, i); if (i < text.length) setTimeout(go, 22); else el.classList.remove("type"); }; go();
}

function wallView() {
  const mon = (id, size) => { const [n, j] = CREW[id]; return `<section class="mon ${size || ""}" id="mon-${id}"><header>${face(id)}<div><b>${n}</b><small>${j}</small></div><span class="live"><i></i><em style="font-style:normal"></em></span></header><p class="doing"></p><div class="body" style="flex:1;display:flex;flex-direction:column;min-width:0"></div></section>`; };
  setTimeout(wallDraw, 0);
  return `<div class="wall"><div class="bar0"><h2>Control room</h2><span class="live" id="wall-live"><i></i><em style="font-style:normal">connecting…</em></span><span class="sp"></span><span class="tiny" style="color:#6d7f93">All real work, refreshed every minute. No fake animation.</span></div>
    <div class="grid-wall">${mon("chart", "w8")}${mon("news")}${mon("brief", "w8")}${mon("world")}${mon("prep", "w8")}${mon("read")}${mon("whatif", "w12")}${mon("ai")}${mon("risk")}${mon("exec")}${mon("audit")}${mon("train")}${mon("data")}
    <section class="mon w12"><header><div><b>Who did what</b><small>Newest first</small></div></header><ul class="feed" id="wall-feed"></ul></section></div></div>`;
}

function wallDraw() {
  if (!document.getElementById("wall-live")) return;
  const s = LIVE.s || {}, D = s.desks || {}, feed = s.feed || [], t = LIVE.t, on = isLive(s.at);
  const wl = document.getElementById("wall-live"); wl.className = "live" + (on ? " on" : "");
  wl.lastElementChild.textContent = !LIVE.s ? (LIVE.err ? "No live data right now" : "connecting…") : on ? liveText() : "Bot is offline. Last recording " + since(s.at);
  const desk = s.mode === "desk", job = desk && (s.busy || {}).job, next = desk && s.next_open;
  const base = k => k.split(":")[0], last = k => feed.find(f => base(f.who) === k);
  const box = k => document.querySelector("#mon-" + k + " .body");
  const lamp = (k, yes, txt) => { const e = document.querySelector("#mon-" + k + " header .live"); e.className = "live" + (yes ? " on" : ""); e.lastElementChild.textContent = txt; };
  const say = (k, txt) => typeInto(document.querySelector("#mon-" + k + " .doing"), k, txt);
  const none = txt => `<div class="none">${txt}</div>`;
  const WORK = { chart: "prep", news: "news", audit: "test", read: "read", prep: "prep", ai: "brief" };
  for (const k of ["chart", "news", "ai", "risk", "exec", "audit", "data", "read", "prep"]) { const l = last(k); lamp(k, on && k !== "ai", on ? (l ? hm(l.t) : "live") : "offline"); if (l && k !== "chart") say(k, l.text);
    if (on && desk && k !== "ai") lamp(k, true, job && WORK[k] === job ? "working now" : k === "risk" || k === "exec" ? "ready for next session" : l ? "last job " + hm(l.t) : "ready");
    if (on && !desk && k === "read") lamp(k, false, "after the close"); }

  // chart analyst
  const C = s.charts || {}, syms = Object.keys(C);
  if (syms.length) {
    if (!C[LIVE.sym]) LIVE.sym = syms[0];
    const c = C[LIVE.sym], b = c.bars[c.bars.length - 1], id = c.ideas, yes = id ? id.list.filter(x => x[1]).length : 0;
    box("chart").innerHTML = `<div class="symtabs">${syms.map(k => `<button aria-pressed="${k === LIVE.sym}" data-s="${esc(k)}">${esc(k)}</button>`).join("")}<span class="px">${b[4].toLocaleString("en-IN")}</span></div><div class="cc"></div>
      ${id ? `<div class="ideas"><span style="color:var(--m-text2);padding:2px 0">${id.side === "long" ? "Long" : "Short"} trade: ${yes}/${id.list.length} ideas agree:</span>${id.list.map(([n, ok]) => `<span class="idea ${ok ? "y" : ""}">${ok ? "✓" : "–"} ${esc(n.replace(/^[^:]+: /, ""))}</span>`).join("")}</div>` : ""}`;
    box("chart").querySelectorAll("button").forEach(q => q.onclick = () => { LIVE.sym = q.dataset.s; LIVE.pinned = true; wallDraw(); });
    candles(LIVE.sym, c);
    const l = feed.find(f => f.who === "chart:" + LIVE.sym); if (l) say("chart", l.text);
  } else box("chart").innerHTML = none("The live chart appears 15 minutes after the market opens.");

  // next session: the levels to wait for
  const P = s.prep, W = s.wait || [], tw = { up: "up", down: "down", range: "range" }, bw = { up: "Bias up", down: "Bias down", mixed: "Bias unclear" };
  const ws = { far: "away", near: "getting close", broken: "broken", retest: "being retested", failed: "broke, then came back" };
  if (P && (P.charts || []).length) {
    say("prep", `For ${dayName(P.for)}, made ${ist(P.at)}.` + (desk ? " Refreshed at 8:00 AM on every trading day." : ""));
    box("prep").innerHTML = `<div class="plans">${P.charts.map(c => `<div class="plan"><div class="ph"><b>${esc(c.symbol)}</b><span class="${c.bias === "up" ? "u" : c.bias === "down" ? "d" : ""}">${bw[c.bias] || ""}</span></div>
      <div class="tfs">${["1h", "15m", "5m", "3m"].filter(k => c.structure[k]).map(k => `<span>${k} <b class="${c.structure[k] === "up" ? "u" : c.structure[k] === "down" ? "d" : ""}">${tw[c.structure[k]]}</b></span>`).join("")}</div>
      ${c.setups.map(q => { const w = W.find(x => x.symbol === c.symbol && x.side === q.side), u = q.side === "long"; return `<div class="lvl"><span class="${u ? "u" : "d"}">${u ? "▲ Above" : "▼ Below"}</span><span><b>${px0(q.level)}</b> 5 min candle closes ${u ? "above" : "below"} it, then retests${q.with_trend ? "" : ` <em>(against the trend)</em>`}<br><small>Wrong at ${px0(q.wrong)} · Room to ${px0(q.goal)}</small></span>${w ? `<i class="st ${esc(w.state)}">${ws[w.state] || ""}${w.state === "far" ? " " + px0(w.gap) + " pt" : ""}</i>` : ""}</div>`; }).join("")}
      <small>Week high ${px0(c.week_high)}, low ${px0(c.week_low)} · Pivot ${px0(c.pivot)}${c.narrow ? " · narrow last day, a big move can follow" : ""}</small></div>`).join("")}</div>
      <p class="tiny" style="color:var(--m-text3);margin:8px 0 0">This is a watch list. A trade needs a setup that passed training, and a yes from the risk manager.</p>`;
  } else box("prep").innerHTML = none("Levels for the next session appear here after the close.");

  // the AI's brief, world markets, what-if
  const F = s.brief, G = s.cues, X = s.whatif, rupee = v => `<b class="${v > 0 ? "u" : v < 0 ? "d" : ""}">${v > 0 ? "+" : v < 0 ? "-" : ""}₹${px0(Math.abs(v))}</b>`;
  lamp("brief", on && job === "brief", F ? "written " + ist(F.at) : "after the close");
  if (F) { say("brief", F.headline); const lean = { up: ["▲ Up", "u"], down: ["▼ Down", "d"], wait: ["Wait", ""] };
    box("brief").innerHTML = `<p class="small" style="margin:0 0 8px;color:var(--m-text2)">For ${dayName(F.for)} · outlook ${esc(F.outlook)}. ${esc(F.world)}</p>${F.indices.map(i => { const [w, c] = lean[i.lean] || ["", ""]; return `<div class="lvl wide"><span><b>${esc(i.symbol)}</b><br><span class="${c}">${w}</span></span><span>${esc(i.watch)}</span></div>`; }).join("")}
      <ul class="heads" style="margin-top:8px">${F.risks.map(r => `<li><span class="tone">Risk</span><span>${esc(r)}</span></li>`).join("")}</ul>${F.lesson ? `<p class="tiny" style="color:var(--m-text3);margin:8px 0 0">${esc(F.lesson)}</p>` : ""}`;
  } else box("brief").innerHTML = none("After the close the AI reads the levels, the news, world markets and the what-if check, and writes tomorrow's brief here.");
  lamp("world", G && secs(G.at) < 1800, G ? "checked " + since(G.at) : "after the close");
  box("world").innerHTML = G ? G.items.map(q => `<div class="ord slim" title="${ist(q.t)}"><span>${esc(q.name)} <span class="tiny" style="color:var(--m-text3)">${q.price.toLocaleString("en-IN")}</span></span><b class="${q.chg_pct > 0 ? "u" : q.chg_pct < 0 ? "d" : ""}">${q.chg_pct > 0 ? "+" : ""}${q.chg_pct.toFixed(2)}%</b></div>`).join("") : none("US futures, Asia, oil, gold and the dollar appear here after the close.");
  lamp("whatif", on && job === "whatif", X ? "for " + dayName(X.date) : "after the close");
  if (X) { const A = X.total, d = X.day.all, line = (n, q) => `<div class="ord"><span>${n}<br><span class="tiny" style="color:var(--m-text3)">${q.n} trades, ${q.won} won</span></span>${rupee(q.pnl)}</div>`;
    say("whatif", d.n ? `${dayName(X.date)}: ${d.n} trade${d.n > 1 ? "s" : ""} of one lot would have ${d.pnl < 0 ? "lost" : "made"} ₹${px0(Math.abs(d.pnl))}.` : `${dayName(X.date)}: no signal to replay.`);
    box("whatif").innerHTML = `<div class="plans"><div><p class="tiny" style="color:var(--m-text3);margin:0">Last ${X.sessions} sessions</p>${line("First signal in each index, one lot", A.all)}${line("Only what the risk limit allows", A.rules)}</div><div style="grid-column:span 2;min-width:0">${X.rows.map(r => `<div class="ord"><span>${hm(r.t)} ${esc(r.option || r.symbol)} <span class="tiny">${esc(SETUP[r.setup] || r.setup || "")}</span><br><span class="tiny" style="color:var(--m-text3)">${r.taken ? "Taken" : r.why ? "Skipped: " + esc(r.why) : X.logged ? "Not seen live" : "Replay only"}${r.pnl == null ? "" : r.counts ? "" : " · not counted, each index trades once a day"}</span></span>${r.pnl == null ? "<b>no result</b>" : rupee(r.pnl)}</div>`).join("") || none("No signal that day.")}</div></div>
      <p class="tiny" style="color:var(--m-text3);margin:8px 0 0">A replay with one lot and today's rules, charges included. Option prices are modelled, and ${X.sessions} days prove little. It changes no rule.</p>`;
  } else box("whatif").innerHTML = none("After each close every signal is replayed here, also the skipped ones.");

  // researcher
  const N = s.notes || [];
  if (N.length || !window.NOTES) window.NOTES = N;
  box("read").innerHTML = window.NOTES.length ? window.NOTES.slice(0, 2).map(x => `<div class="note"><b>${esc(x.topic)}</b><p>${esc(x.learned)}</p><small>${/^https:/.test(x.url) ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.source)}</a>` : esc(x.source)}, ${esc(x.where)}${x.test ? ` · queued for a test: ${esc(x.test)}` : ""}</small></div>`).join("") : none("Reads a few pages every hour after the close and writes notes here.");

  // news desk
  const n = D.news;
  box("news").innerHTML = n ? `<div class="search"><svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="#9fb0c3" stroke-width="2" aria-hidden="true"><circle cx="7" cy="7" r="5"/><path d="M11 11l4 4"/></svg><span>${esc(n.query.replace(" when:1d", ""))}</span></div><ul class="heads">${(n.items || []).slice(0, 5).map(i => `<li><span class="tone ${esc(i.tone)}">${{ bullish: "up", bearish: "down" }[i.tone] || "–"}</span><span>${i.high ? `<span class="hot">Big news: </span>` : ""}${esc(i.title)}</span></li>`).join("")}</ul>` : none("Headlines appear here when the session starts.");

  // AI strategist
  const m = s.meter || {}, sum = (DATA.india || {}).summary || {}, cl = sum.claude || {}, pl = cl.plan, ck = (cl.checks || [])[0], aiOn = m.status === "on";
  lamp("ai", on && aiOn, aiOn ? m.provider : "no key");
  if (!last("ai")) say("ai", aiOn ? m.provider + " is ready, waiting for the next signal" : "Waiting for a key. The bot runs on its rules until then.");
  box("ai").innerHTML = `${pl ? `<p class="small" style="margin:0 0 8px">${esc(pl.summary)}</p>` : ""}${ck ? `<p class="small" style="margin:0 0 8px;color:var(--m-text2)">Last opinion: <b>${esc(ck.symbol)}</b> ${ck.take ? "yes" : "no"} (${ck.confidence}%). ${esc(ck.reason)}</p>` : ""}<div class="tags" style="margin-top:auto"><span>Today ${m.calls_today || 0}/${m.calls_cap || 25} calls</span><span>Month ₹${(m.inr_month || 0).toFixed(0)}</span></div><button class="btn ghost" style="margin-top:10px" onclick="keyBox()">${aiOn ? "Change AI key" : "Add AI key"}</button>`;

  // risk manager
  const rs = Object.entries(D).filter(([k]) => k.startsWith("risk:")).map(([, v]) => v);
  if (rs.length) {
    const mx = k => Math.max(...rs.map(r => r[k] || 0)), r0 = rs[0];
    const met = (l, v, lim) => { const p = Math.min(100, v / lim * 100); return `<div class="meter"><div><span>${l}</span><b>${v.toFixed(1)}% / ${lim}%</b></div><p role="img" aria-label="${l} ${v.toFixed(1)} of ${lim} percent"><i class="${p >= 100 ? "x" : p >= 60 ? "w" : ""}" style="width:${p}%"></i></p></div>`; };
    const br = rs.some(r => r.breaker), f = D["risk:F&O"] || r0;
    lamp("risk", on, br ? "breaker is on" : on ? "watching" : "offline");
    box("risk").innerHTML = met("Loss today", mx("lost"), r0.day_limit) + met("Risk in open trades", mx("open_risk"), r0.day_limit) + met("Circuit breaker", mx("dd"), 6) + met("Full stop", mx("from_top"), r0.hard) + `<div class="tags"><span>Per trade ${f.per_trade}%</span>${f.mult != null && f.mult < 1 ? `<span>size now x${f.mult}</span>` : ""}</div>`;
  } else box("risk").innerHTML = none("Limits appear here during the session.");

  // execution trader
  const ps = Object.entries(D).filter(([k]) => k.startsWith("exec:")).flatMap(([, v]) => v.positions || []), tr = Object.entries(D).filter(([k]) => k.startsWith("exec:")).reduce((a, [, v]) => a + (v.trades || 0), 0);
  box("exec").innerHTML = ps.length ? ps.map(p => `<div class="ord"><span>${esc(p.name)}<br><span class="tiny" style="color:var(--m-text3)">${(+p.entry).toFixed(2)} to ${(+p.price || +p.entry).toFixed(2)}</span></span><b class="${p.pnl >= 0 ? "u" : "d"}">${p.pnl > 0 ? "+" : ""}₹${p.pnl.toLocaleString("en-IN")}</b></div>`).join("") : none(`No open trade. ${tr} taken today. Waiting for a yes from the risk manager.`);
  if (!last("exec")) say("exec", on && !desk ? "Checking stops and prices every minute" : next ? "Next session " + ist(next) : "Waiting for the next session");

  // auditor
  const TB = s.tests || [];
  const au = Object.entries(D).filter(([k]) => k.startsWith("audit:")), nm = au.flatMap(([, v]) => v.names || []);
  if (desk) box("audit").innerHTML = TB.length ? `<p class="tiny" style="color:var(--m-text3);margin:0 0 6px">One change at a time, tested on different past quarters. Quarters where it helped:</p>` + TB.slice(0, 5).map(x => `<div class="ord"><span>${esc(KNOB[x.param] || x.param)}: ${esc(String(val(x.to)))}<br><span class="tiny" style="color:var(--m-text3)">${x.market === "india" ? "Stocks" : "Index F&O"}, ${x.trades.toLocaleString("en-IN")} test trades</span></span><b class="${x.ready ? "u" : ""}">${x.won}/${x.rounds}</b></div>`).join("") : none("The first test is running. Its result appears here.");
  else box("audit").innerHTML = nm.length ? `<div class="tags">${nm.slice(0, 10).map(x => { const [a, b] = x.split("|"); return `<span>${esc((SETUP[a.replace(" +structure", "")] || a.replace(" +structure", "")) + " · " + (b || ""))}</span>`; }).join("")}</div>` : none("No test trades are running right now.");

  // trainer
  const tl = t && isLive(t.at); lamp("train", tl, tl ? "training now" : "next: Saturday");
  if (t) { say("train", (tl ? "Now: " : "Last time: ") + t.who); box("train").innerHTML = `<div class="term">${t.lines.slice(-9).map(l => `<div>${esc(l[1])}</div>`).join("")}</div>`; }
  else { const st = (sum.study || {}).indexopt; box("train").innerHTML = none(st ? `Last training: ${(st.signals || 0).toLocaleString("en-IN")} signals. Next: Saturday afternoon.` : "The log appears here after the first training."); }

  // data engineer
  const dl = feed.filter(f => f.who === "data").slice(0, 5);
  box("data").innerHTML = dl.length ? `<div class="term">${dl.reverse().map(f => `<div>${hm(f.t)}  ${esc(f.text)}</div>`).join("")}</div>` : none("Waiting for candles.");

  const names = { audit: "Auditor", chart: "Chart analyst", ai: "AI strategist", data: "Data engineer", read: "Researcher", wait: "Chart analyst", news: "News desk", risk: "Risk manager", exec: "Execution" };
  document.getElementById("wall-feed").innerHTML = feed.length ? feed.slice(0, 40).map(f => `<li><time>${hm(f.t)}</time><b>${names[base(f.who)] || esc(f.who)}</b><span class="${esc(f.tone || "")}">${esc(f.text)}</span></li>`).join("") : `<li style="display:block;color:var(--m-text3)">Every job is written here once the bot runs.</li>`;
}

// ---------- Gemini stopped answering ----------
function aiAsk() {
  const a = ((LIVE.s || {}).meter || {}).alert, d = document.getElementById("aidlg"), today = new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
  if (!a) { if (d.open) d.close(); return; }
  if (d.open || document.querySelector("dialog[open]") || secs(LIVE.s.at) > 86400 || store("aiLater") === today) return;
  const why = { "key rejected": "Google rejected the key", "rate limited": "the free limit is used up", timeout: "the answer did not come in time", network: "no connection to Google" }[a.why] || a.why;
  document.getElementById("aibody").innerHTML = `<p>Gemini is not answering properly (${esc(why)}, ${ist(a.at)}).</p><p class="small">The bot has not stopped: it keeps running on its rules and risk limits, only without an AI opinion. Claude takes over as soon as its key is added. The Claude API is paid.</p>`;
  document.getElementById("aiLater").onclick = () => { store("aiLater", today); d.close(); };
  document.getElementById("aiSwitch").onclick = () => { store("aiLater", today); d.close(); keyBox(); };
  d.showModal();
}

// ---------- AI key ----------
// Keys live only in GitHub secrets, so this page never sees one: it links to GitHub's own box.
function keyBox() {
  const m = (LIVE.s || {}).meter || {}, on = m.status === "on", gh = `https://github.com/${LREPO}/`;
  const add = (n, name, note) => `<div class="ord" style="align-items:center;border-color:var(--border)"><span><b>${n}</b><br><span class="tiny">${note}<br>Name: <code>${name}</code></span></span><button class="btn" data-n="${name}">Add key</button></div>`;
  document.getElementById("keybody").innerHTML = `<p class="small">${on ? `<b>${esc(m.provider)}</b> is running now. ${m.calls_today || 0}/${m.calls_cap} calls today.` : "No AI key yet. The bot runs on its rules."}</p>
    ${add("Claude", "ANTHROPIC_API_KEY", "Claude replaces Gemini as soon as this is added.")}${add("Gemini", "GEMINI_API_KEY", "Free. Used when there is no Claude key.")}
    <p class="tiny" role="status" id="keymsg">The button copies the name and opens GitHub's locked form. Paste the name and the key there, then press "Add secret".</p>
    <p class="tiny" style="margin-bottom:0">The bot picks up a new key within an hour. To use it right away, open <a href="${gh}actions/workflows/india.yml" target="_blank" rel="noopener">this page</a> and press "Run workflow".</p>`;
  document.querySelectorAll("#keybody button").forEach(b => b.onclick = async () => {
    window.open(gh + "settings/secrets/actions/new", "_blank", "noopener");
    try { await navigator.clipboard.writeText(b.dataset.n); document.getElementById("keymsg").textContent = b.dataset.n + " copied. Paste it under Name on GitHub."; } catch (e) { /* the name is on screen */ }
  });
  document.getElementById("keydlg").showModal();
}

liveLoad();
let LT = 0;
setInterval(() => { // GitHub allows 60 look-ups an hour, so once in 70 seconds, and only while the page is seen
  if (!document.hidden && Date.now() - LT > (LIVE.s && isLive(LIVE.s.at) ? 70000 : 180000)) { LT = Date.now(); liveLoad(); }
  if (TAB === "live" && LIVE.s) { const e = document.getElementById("wall-live"); if (e && isLive(LIVE.s.at)) e.lastElementChild.textContent = liveText(); }
}, 1000);
setInterval(() => { const k = Object.keys((LIVE.s || {}).charts || {}); if (TAB === "live" && !LIVE.pinned && k.length > 1 && !document.hidden && !document.querySelector("#mon-chart:hover")) { LIVE.sym = k[(k.indexOf(LIVE.sym) + 1) % k.length]; wallDraw(); } }, 12000);
