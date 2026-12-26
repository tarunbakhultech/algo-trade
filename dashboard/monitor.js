// The control room: shows what core/live.py recorded, minute by minute.
const LIVE = { s: null, t: null, sym: null, pinned: false, seen: {}, err: null };
const LREPO = "tarunbakhultech/algo-trade";
const CREW = {
  chart: ["Chart analyst", "Chart padhta hai", "#4aa3ff"], news: ["News desk", "Google News search karta hai", "#f4bd50"], ai: ["AI strategist", "Plan aur aakhri rai", "#a893ff"],
  risk: ["Risk manager", "Sabko rok sakta hai", "#f2706f"], exec: ["Execution trader", "Paper order lagata hai", "#46d37a"], audit: ["Auditor", "Strategy ko live test karta hai", "#5fd4d6"],
  read: ["Researcher", "Kitaab aur research padhta hai", "#8fd46a"], prep: ["Agle session ka plan", "Kis level par kya dekhna hai", "#4aa3ff"],
  train: ["Trainer", "Purane data par practice", "#e59ad0"], data: ["Data engineer", "Upstox se candles laata hai", "#9fb0c3"],
};
const face = k => { const c = CREW[k][2]; return `<svg viewBox="0 0 32 32" aria-hidden="true"><rect x="3" y="7" width="26" height="21" rx="8" fill="${c}" opacity=".22"/><rect x="6.5" y="11" width="19" height="12" rx="5" fill="#0b0f14"/><circle cx="12" cy="17" r="2.2" fill="${c}"/><circle cx="20" cy="17" r="2.2" fill="${c}"/><path d="M16 7V3.5" stroke="${c}" stroke-width="2"/><circle cx="16" cy="3" r="2" fill="${c}"/></svg>`; };
const secs = t => t ? Math.max(0, (Date.now() - new Date(t)) / 1000) : Infinity;
const liveText = () => (LIVE.s.mode === "desk" ? "LIVE · market band, team taiyari kar rahi hai · " : "LIVE · ") + since(LIVE.s.at);
const isLive = t => secs(t) < 240;
const hm = t => new Date(t).toLocaleTimeString("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit" });
const since = t => { const s = secs(t); return s < 90 ? Math.round(s) + " sec pehle" : s < 5400 ? Math.round(s / 60) + " min pehle" : ist(t); };

const px0 = v => (+v).toLocaleString("en-IN", { maximumFractionDigits: 0 });
const dayName = d => new Date(d + "T12:00:00+05:30").toLocaleDateString("en-GB", { timeZone: "Asia/Kolkata", weekday: "long", day: "numeric", month: "short" });
const KNOB = { no_entries_first_min: "shuru ke itne minute entry nahi", no_entries_last_min: "aakhri itne minute entry nahi", max_hold_minutes: "trade max itne minute", partial_r: "aadha profit is R par", rsi_exhaust: "RSI thakaan filter", require_trend_agree: "trend saath ho", structure_stop: "stop structure ke peeche", liquidity_target: "target liquidity par", min_target_r: "kam se kam target R", min_stop_pct: "kam se kam stop %", opt_trail_atr: "option trailing ATR" };
const val = v => v === true ? "haan" : v === false ? "nahi" : v;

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
  g += line(c.vwap, "#a893ff", "VWAP") + line(c.liq_up, "#f4bd50", "liquidity upar", "5 4") + line(c.liq_dn, "#f4bd50", "liquidity neeche", "5 4");
  const lv = prepOf(sym); if (lv) g += line(lv.pdh, "#46d37a", "pichhle din ka high", "7 3") + line(lv.pdl, "#46d37a", "pichhle din ka low", "7 3");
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
  return `<div class="wall"><div class="bar0"><h2>Control room</h2><span class="live" id="wall-live"><i></i><em style="font-style:normal">jud raha hai…</em></span><span class="sp"></span><span class="tiny" style="color:#6d7f93">Sab asli kaam hai, har minute naya. Koi nakli animation nahi.</span></div>
    <div class="grid-wall">${mon("chart", "w8")}${mon("news")}${mon("prep", "w8")}${mon("read")}${mon("ai")}${mon("risk")}${mon("exec")}${mon("audit")}${mon("train")}${mon("data")}
    <section class="mon w12"><header><div><b>Kisne kya kiya</b><small>Sabse naya upar</small></div></header><ul class="feed" id="wall-feed"></ul></section></div></div>`;
}

function wallDraw() {
  if (!document.getElementById("wall-live")) return;
  const s = LIVE.s || {}, D = s.desks || {}, feed = s.feed || [], t = LIVE.t, on = isLive(s.at);
  const wl = document.getElementById("wall-live"); wl.className = "live" + (on ? " on" : "");
  wl.lastElementChild.textContent = !LIVE.s ? (LIVE.err ? "Live data abhi nahi mila" : "jud raha hai…") : on ? liveText() : "Bot abhi band. Aakhri recording " + since(s.at);
  const desk = s.mode === "desk", job = desk && (s.busy || {}).job, next = desk && s.next_open;
  const base = k => k.split(":")[0], last = k => feed.find(f => base(f.who) === k);
  const box = k => document.querySelector("#mon-" + k + " .body");
  const lamp = (k, yes, txt) => { const e = document.querySelector("#mon-" + k + " header .live"); e.className = "live" + (yes ? " on" : ""); e.lastElementChild.textContent = txt; };
  const say = (k, txt) => typeInto(document.querySelector("#mon-" + k + " .doing"), k, txt);
  const none = txt => `<div class="none">${txt}</div>`;
  const WORK = { chart: "prep", news: "news", audit: "test", read: "read", prep: "prep" };
  for (const k of ["chart", "news", "ai", "risk", "exec", "audit", "data", "read", "prep"]) { const l = last(k); lamp(k, on && k !== "ai", on ? (l ? hm(l.t) : "live") : "band"); if (l && k !== "chart") say(k, l.text);
    if (on && desk && k !== "ai") lamp(k, true, job && WORK[k] === job ? "abhi kaam par" : k === "risk" || k === "exec" ? "agle session ke liye taiyaar" : l ? "aakhri kaam " + hm(l.t) : "taiyaar");
    if (on && !desk && k === "read") lamp(k, false, "market ke baad"); }

  // chart analyst
  const C = s.charts || {}, syms = Object.keys(C);
  if (syms.length) {
    if (!C[LIVE.sym]) LIVE.sym = syms[0];
    const c = C[LIVE.sym], b = c.bars[c.bars.length - 1], id = c.ideas, yes = id ? id.list.filter(x => x[1]).length : 0;
    box("chart").innerHTML = `<div class="symtabs">${syms.map(k => `<button aria-pressed="${k === LIVE.sym}" data-s="${esc(k)}">${esc(k)}</button>`).join("")}<span class="px">${b[4].toLocaleString("en-IN")}</span></div><div class="cc"></div>
      ${id ? `<div class="ideas"><span style="color:var(--m-text2);padding:2px 0">${id.side === "long" ? "Upar" : "Neeche"} ki trade ke liye ${yes}/${id.list.length} ideas saath:</span>${id.list.map(([n, ok]) => `<span class="idea ${ok ? "y" : ""}">${ok ? "✓" : "–"} ${esc(n.replace(/^[^:]+: /, ""))}</span>`).join("")}</div>` : ""}`;
    box("chart").querySelectorAll("button").forEach(q => q.onclick = () => { LIVE.sym = q.dataset.s; LIVE.pinned = true; wallDraw(); });
    candles(LIVE.sym, c);
    const l = feed.find(f => f.who === "chart:" + LIVE.sym); if (l) say("chart", l.text);
  } else box("chart").innerHTML = none("Market khulne ke 15 minute baad chart yahan live dikhega.");

  // next session: the levels to wait for
  const P = s.prep, W = s.wait || [], tw = { up: "upar", down: "neeche", range: "range" }, bw = { up: "Jhukav upar", down: "Jhukav neeche", mixed: "Jhukav saaf nahi" };
  const ws = { door: "door", paas: "paas aa gaya", "toot gaya": "toot gaya", retest: "wapas test par", fail: "todkar wapas aaya" };
  if (P && (P.charts || []).length) {
    say("prep", `${dayName(P.for)} ke liye, ${ist(P.at)} ko bana.` + (desk ? " Trading day par subah 8 baje phir se taaza hota hai." : ""));
    box("prep").innerHTML = `<div class="plans">${P.charts.map(c => `<div class="plan"><div class="ph"><b>${esc(c.symbol)}</b><span class="${c.bias === "up" ? "u" : c.bias === "down" ? "d" : ""}">${bw[c.bias] || ""}</span></div>
      <div class="tfs">${["1h", "15m", "5m", "3m"].filter(k => c.structure[k]).map(k => `<span>${k} <b class="${c.structure[k] === "up" ? "u" : c.structure[k] === "down" ? "d" : ""}">${tw[c.structure[k]]}</b></span>`).join("")}</div>
      ${c.setups.map(q => { const w = W.find(x => x.symbol === c.symbol && x.side === q.side), u = q.side === "long"; return `<div class="lvl"><span class="${u ? "u" : "d"}">${u ? "▲ Upar" : "▼ Neeche"}</span><span><b>${px0(q.level)}</b> ${u ? "ke upar" : "ke neeche"} 5 min candle band ho, phir wapas test kare${q.with_trend ? "" : ` <em>(trend saath nahi)</em>`}<br><small>Galat: ${px0(q.wrong)} · Jagah: ${px0(q.goal)} tak</small></span>${w ? `<i class="st ${esc(w.state.replace(" ", "-"))}">${ws[w.state] || ""}${w.state === "door" ? " " + px0(w.gap) + " pt" : ""}</i>` : ""}</div>`; }).join("")}
      <small>Hafte ka high ${px0(c.week_high)}, low ${px0(c.week_low)} · Pivot ${px0(c.pivot)}${c.narrow ? " · pichhla din chhota tha, bada move aa sakta hai" : ""}</small></div>`).join("")}</div>
      <p class="tiny" style="color:var(--m-text3);margin:8px 0 0">Yeh nazar rakhne ki list hai. Trade tabhi hogi jab training mein pass hua setup bane aur risk manager haan kahe.</p>`;
  } else box("prep").innerHTML = none("Market band hone ke baad agle session ke levels yahan banenge.");

  // researcher
  const N = s.notes || [];
  if (N.length || !window.NOTES) window.NOTES = N;
  box("read").innerHTML = window.NOTES.length ? window.NOTES.slice(0, 2).map(x => `<div class="note"><b>${esc(x.topic)}</b><p>${esc(x.learned)}</p><small>${/^https:/.test(x.url) ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.source)}</a>` : esc(x.source)}, ${esc(x.where)}${x.test ? ` · test mein: ${esc(x.test)}` : ""}</small></div>`).join("") : none("Market ke baad har ghante kuch panne padhega aur yahan note likhega.");

  // news desk
  const n = D.news;
  box("news").innerHTML = n ? `<div class="search"><svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="#9fb0c3" stroke-width="2" aria-hidden="true"><circle cx="7" cy="7" r="5"/><path d="M11 11l4 4"/></svg><span>${esc(n.query.replace(" when:1d", ""))}</span></div><ul class="heads">${(n.items || []).slice(0, 5).map(i => `<li><span class="tone ${esc(i.tone)}">${{ bullish: "upar", bearish: "neeche" }[i.tone] || "–"}</span><span>${i.high ? `<span class="hot">Badi khabar: </span>` : ""}${esc(i.title)}</span></li>`).join("")}</ul>` : none("Session shuru hote hi khabrein yahan aayengi.");

  // AI strategist
  const m = s.meter || {}, sum = (DATA.india || {}).summary || {}, cl = sum.claude || {}, pl = cl.plan, ck = (cl.checks || [])[0], aiOn = m.status === "on";
  lamp("ai", on && aiOn, aiOn ? m.provider : "key nahi hai");
  if (!last("ai")) say("ai", aiOn ? m.provider + " taiyaar hai, agle signal ka intezaar" : "Key ka intezaar. Tab tak bot rules par chalta hai.");
  box("ai").innerHTML = `${pl ? `<p class="small" style="margin:0 0 8px">${esc(pl.summary)}</p>` : ""}${ck ? `<p class="small" style="margin:0 0 8px;color:var(--m-text2)">Aakhri rai: <b>${esc(ck.symbol)}</b> ${ck.take ? "haan" : "nahi"} (${ck.confidence}%). ${esc(ck.reason)}</p>` : ""}<div class="tags" style="margin-top:auto"><span>Aaj ${m.calls_today || 0}/${m.calls_cap || 25} calls</span><span>Mahina ₹${(m.inr_month || 0).toFixed(0)}</span></div><button class="btn ghost" style="margin-top:10px" onclick="keyBox()">${aiOn ? "AI key badlo" : "AI key daalo"}</button>`;

  // risk manager
  const rs = Object.entries(D).filter(([k]) => k.startsWith("risk:")).map(([, v]) => v);
  if (rs.length) {
    const mx = k => Math.max(...rs.map(r => r[k] || 0)), r0 = rs[0];
    const met = (l, v, lim) => { const p = Math.min(100, v / lim * 100); return `<div class="meter"><div><span>${l}</span><b>${v.toFixed(1)}% / ${lim}%</b></div><p role="img" aria-label="${l} ${v.toFixed(1)} of ${lim} percent"><i class="${p >= 100 ? "x" : p >= 60 ? "w" : ""}" style="width:${p}%"></i></p></div>`; };
    const br = rs.some(r => r.breaker), f = D["risk:F&O"] || r0;
    lamp("risk", on, br ? "breaker laga hai" : on ? "nazar rakh raha hai" : "band");
    box("risk").innerHTML = met("Aaj ka nuksaan", mx("lost"), r0.day_limit) + met("Khuli trade ka risk", mx("open_risk"), r0.day_limit) + met("Circuit breaker", mx("dd"), 6) + met("Poora band", mx("from_top"), r0.hard) + `<div class="tags"><span>Ek trade ${f.per_trade}%</span>${f.mult != null && f.mult < 1 ? `<span>abhi size x${f.mult}</span>` : ""}</div>`;
  } else box("risk").innerHTML = none("Session mein limits yahan dikhengi.");

  // execution trader
  const ps = Object.entries(D).filter(([k]) => k.startsWith("exec:")).flatMap(([, v]) => v.positions || []), tr = Object.entries(D).filter(([k]) => k.startsWith("exec:")).reduce((a, [, v]) => a + (v.trades || 0), 0);
  box("exec").innerHTML = ps.length ? ps.map(p => `<div class="ord"><span>${esc(p.name)}<br><span class="tiny" style="color:var(--m-text3)">${(+p.entry).toFixed(2)} se ${(+p.price || +p.entry).toFixed(2)}</span></span><b class="${p.pnl >= 0 ? "u" : "d"}">${p.pnl > 0 ? "+" : ""}₹${p.pnl.toLocaleString("en-IN")}</b></div>`).join("") : none(`Koi trade khuli nahi. Aaj ${tr} trade li. Risk manager ki haan ka intezaar.`);
  if (!last("exec")) say("exec", on && !desk ? "Har minute stop-loss aur price dekh raha hai" : next ? "Agla session " + ist(next) : "Agle session ka intezaar");

  // auditor
  const TB = s.tests || [];
  const au = Object.entries(D).filter(([k]) => k.startsWith("audit:")), nm = au.flatMap(([, v]) => v.names || []);
  if (desk) box("audit").innerHTML = TB.length ? `<p class="tiny" style="color:var(--m-text3);margin:0 0 6px">Alag-alag purane 3 mahine par ek-ek badlaav ka test. Kitne daur mein madad mili:</p>` + TB.slice(0, 5).map(x => `<div class="ord"><span>${esc(KNOB[x.param] || x.param)}: ${esc(String(val(x.to)))}<br><span class="tiny" style="color:var(--m-text3)">${x.market === "india" ? "Stocks" : "Index F&O"}, ${x.trades.toLocaleString("en-IN")} nakli trade</span></span><b class="${x.ready ? "u" : ""}">${x.won}/${x.rounds}</b></div>`).join("") : none("Pehla test chal raha hai. Nateeja yahan aayega.");
  else box("audit").innerHTML = nm.length ? `<div class="tags">${nm.slice(0, 10).map(x => { const [a, b] = x.split("|"); return `<span>${esc((SETUP[a.replace(" +structure", "")] || a.replace(" +structure", "")) + " · " + (b || ""))}</span>`; }).join("")}</div>` : none("Abhi koi test trade nahi chal rahi.");

  // trainer
  const tl = t && isLive(t.at); lamp("train", tl, tl ? "practice chalu" : "agla: Saturday");
  if (t) { say("train", (tl ? "Abhi: " : "Pichhli baar: ") + t.who); box("train").innerHTML = `<div class="term">${t.lines.slice(-9).map(l => `<div>${esc(l[1])}</div>`).join("")}</div>`; }
  else { const st = (sum.study || {}).indexopt; box("train").innerHTML = none(st ? `Pichhli training: ${(st.signals || 0).toLocaleString("en-IN")} signals. Agli Saturday 1:30 PM.` : "Pehli training ke baad log yahan dikhega."); }

  // data engineer
  const dl = feed.filter(f => f.who === "data").slice(0, 5);
  box("data").innerHTML = dl.length ? `<div class="term">${dl.reverse().map(f => `<div>${hm(f.t)}  ${esc(f.text)}</div>`).join("")}</div>` : none("Candles ka intezaar.");

  const names = { audit: "Auditor", chart: "Chart analyst", ai: "AI strategist", data: "Data engineer", read: "Researcher", wait: "Chart analyst", news: "News desk", risk: "Risk manager", exec: "Execution" };
  document.getElementById("wall-feed").innerHTML = feed.length ? feed.slice(0, 40).map(f => `<li><time>${hm(f.t)}</time><b>${names[base(f.who)] || esc(f.who)}</b><span class="${esc(f.tone || "")}">${esc(f.text)}</span></li>`).join("") : `<li style="display:block;color:var(--m-text3)">Bot ke chalte hi yahan har kaam likha aayega.</li>`;
}

// ---------- Gemini stopped answering ----------
function aiAsk() {
  const a = ((LIVE.s || {}).meter || {}).alert, d = document.getElementById("aidlg"), today = new Date().toLocaleDateString("en-CA", { timeZone: "Asia/Kolkata" });
  if (!a) { if (d.open) d.close(); return; }
  if (d.open || document.querySelector("dialog[open]") || secs(LIVE.s.at) > 86400 || store("aiLater") === today) return;
  const why = { "key rejected": "Google ne key nahi maani", "rate limited": "free limit khatam ho gayi", timeout: "jawab time par nahi aaya", network: "Google tak connection nahi hua" }[a.why] || a.why;
  document.getElementById("aibody").innerHTML = `<p>Gemini theek se jawab nahi de pa raha (${esc(why)}, ${ist(a.at)}).</p><p class="small">Bot ruka nahi hai: woh apne rules aur risk limits par chal raha hai, bas AI ki rai nahi mil rahi. Claude ki key lagte hi Claude kaam sambhal lega. Claude ki API paid hai.</p>`;
  document.getElementById("aiLater").onclick = () => { store("aiLater", today); d.close(); };
  document.getElementById("aiSwitch").onclick = () => { store("aiLater", today); d.close(); keyBox(); };
  d.showModal();
}

// ---------- AI key ----------
// Keys live only in GitHub secrets, so this page never sees one: it links to GitHub's own box.
function keyBox() {
  const m = (LIVE.s || {}).meter || {}, on = m.status === "on", gh = `https://github.com/${LREPO}/`;
  const add = (n, name, note) => `<div class="ord" style="align-items:center;border-color:var(--border)"><span><b>${n}</b><br><span class="tiny">${note}<br>Naam: <code>${name}</code></span></span><button class="btn" data-n="${name}">Key daalo</button></div>`;
  document.getElementById("keybody").innerHTML = `<p class="small">${on ? `Abhi <b>${esc(m.provider)}</b> chal raha hai. Aaj ${m.calls_today || 0}/${m.calls_cap} calls.` : "Abhi koi AI key nahi lagi. Bot rules par chal raha hai."}</p>
    ${add("Claude", "ANTHROPIC_API_KEY", "Lagte hi Gemini ki jagah Claude chalega.")}${add("Gemini", "GEMINI_API_KEY", "Free. Claude na ho to yeh chalta hai.")}
    <p class="tiny" role="status" id="keymsg">Button naam copy karke GitHub ka locked box kholta hai. Wahan naam aur key paste karke "Add secret" dabao.</p>
    <p class="tiny" style="margin-bottom:0">Bot nayi key ek ghante ke andar khud utha leta hai. Turant chahiye to <a href="${gh}actions/workflows/india.yml" target="_blank" rel="noopener">yahan "Run workflow"</a> dabao.</p>`;
  document.querySelectorAll("#keybody button").forEach(b => b.onclick = async () => {
    window.open(gh + "settings/secrets/actions/new", "_blank", "noopener");
    try { await navigator.clipboard.writeText(b.dataset.n); document.getElementById("keymsg").textContent = b.dataset.n + " copy ho gaya. GitHub par Name mein paste karo."; } catch (e) { /* the name is on screen */ }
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
