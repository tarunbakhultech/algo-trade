// The control room: shows what core/live.py recorded, minute by minute.
const LIVE = { s: null, t: null, sym: null, pinned: false, seen: {}, err: null };
const LREPO = "tarunbakhultech/algo-trade";
const CREW = {
  chart: ["Chart analyst", "Chart padhta hai", "#4aa3ff"], news: ["News desk", "Google News search karta hai", "#f4bd50"], ai: ["AI strategist", "Plan aur aakhri rai", "#a893ff"],
  risk: ["Risk manager", "Sabko rok sakta hai", "#f2706f"], exec: ["Execution trader", "Paper order lagata hai", "#46d37a"], audit: ["Auditor", "Strategy ko live test karta hai", "#5fd4d6"],
  train: ["Trainer", "Purane data par practice", "#e59ad0"], data: ["Data engineer", "Upstox se candles laata hai", "#9fb0c3"],
};
const face = k => { const c = CREW[k][2]; return `<svg viewBox="0 0 32 32" aria-hidden="true"><rect x="3" y="7" width="26" height="21" rx="8" fill="${c}" opacity=".22"/><rect x="6.5" y="11" width="19" height="12" rx="5" fill="#0b0f14"/><circle cx="12" cy="17" r="2.2" fill="${c}"/><circle cx="20" cy="17" r="2.2" fill="${c}"/><path d="M16 7V3.5" stroke="${c}" stroke-width="2"/><circle cx="16" cy="3" r="2" fill="${c}"/></svg>`; };
const secs = t => t ? Math.max(0, (Date.now() - new Date(t)) / 1000) : Infinity;
const isLive = t => secs(t) < 240;
const hm = t => new Date(t).toLocaleTimeString("en-GB", { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit" });
const since = t => { const s = secs(t); return s < 90 ? Math.round(s) + " sec pehle" : s < 5400 ? Math.round(s / 60) + " min pehle" : ist(t); };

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
  wallDraw();
}

function candles(sym, c) {
  const el = document.querySelector("#mon-chart .cc"); if (!el) return;
  const B = c.bars, W = Math.max(320, Math.round(el.clientWidth || 640)), H = W < 500 ? 250 : 300, L = 6, R = 62, T = 14, BB = 20;
  const ref = [c.vwap, c.trade && c.trade.stop, c.trade && c.trade.entry].filter(v => v != null);
  let hi = Math.max(...B.map(b => b[2]), ...ref), lo = Math.min(...B.map(b => b[3]), ...ref); const pad = (hi - lo) * 0.07 || 1; hi += pad; lo -= pad;
  const step = (W - L - R) / B.length, x = i => L + step * (i + 0.5), y = v => T + (H - T - BB) * (1 - (v - lo) / (hi - lo)), bw = Math.max(1.5, step * 0.62);
  const f = v => v.toLocaleString("en-IN", { maximumFractionDigits: 0 });
  let g = "";
  for (let k = 0; k < 5; k++) { const v = lo + (hi - lo) * (k + 0.5) / 5; g += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="#1a232e"/>${Math.abs(y(v) - y(B[B.length - 1][4])) > 16 ? `<text x="${W - R + 6}" y="${y(v) + 4}" font-size="11" fill="#6d7f93">${f(v)}</text>` : ""}`; }
  if (c.day_start > 0) g += `<line x1="${x(c.day_start) - step / 2}" x2="${x(c.day_start) - step / 2}" y1="${T}" y2="${H - BB}" stroke="#2d3a49" stroke-dasharray="3 4"/><text x="${x(c.day_start) + 2}" y="${H - 5}" font-size="11" fill="#6d7f93">aaj</text>`;
  B.forEach((b, i) => { const up = b[4] >= b[1], col = up ? "#4aa3ff" : "#f2706f", t = y(Math.max(b[1], b[4])), h = Math.max(1, Math.abs(y(b[1]) - y(b[4])));
    g += `<line x1="${x(i)}" x2="${x(i)}" y1="${y(b[2])}" y2="${y(b[3])}" stroke="${col}"/><rect x="${x(i) - bw / 2}" y="${t}" width="${bw}" height="${h}" fill="${col}"/>`; });
  const line = (v, col, name, dash) => { if (v == null || v > hi || v < lo) return ""; return `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" stroke="${col}" stroke-width="1.4" ${dash ? `stroke-dasharray="${dash}"` : ""}/><text x="${L + 4}" y="${y(v) - 4}" font-size="11" fill="#e8eef5" paint-order="stroke" stroke="#11171f" stroke-width="3">${name}</text>`; };
  g += line(c.vwap, "#a893ff", "VWAP") + line(c.liq_up, "#f4bd50", "liquidity upar", "5 4") + line(c.liq_dn, "#f4bd50", "liquidity neeche", "5 4");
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
    <div class="grid-wall">${mon("chart", "w8")}${mon("news")}${mon("ai")}${mon("risk")}${mon("exec")}${mon("audit")}${mon("train")}${mon("data")}
    <section class="mon w12"><header><div><b>Kisne kya kiya</b><small>Sabse naya upar</small></div></header><ul class="feed" id="wall-feed"></ul></section></div></div>`;
}

function wallDraw() {
  if (!document.getElementById("wall-live")) return;
  const s = LIVE.s || {}, D = s.desks || {}, feed = s.feed || [], t = LIVE.t, on = isLive(s.at);
  const wl = document.getElementById("wall-live"); wl.className = "live" + (on ? " on" : "");
  wl.lastElementChild.textContent = !LIVE.s ? (LIVE.err ? "Live data abhi nahi mila" : "jud raha hai…") : on ? "LIVE · " + since(s.at) : "Bot abhi band. Aakhri recording " + since(s.at);
  const base = k => k.split(":")[0], last = k => feed.find(f => base(f.who) === k);
  const box = k => document.querySelector("#mon-" + k + " .body");
  const lamp = (k, yes, txt) => { const e = document.querySelector("#mon-" + k + " header .live"); e.className = "live" + (yes ? " on" : ""); e.lastElementChild.textContent = txt; };
  const say = (k, txt) => typeInto(document.querySelector("#mon-" + k + " .doing"), k, txt);
  const none = txt => `<div class="none">${txt}</div>`;
  for (const k of ["chart", "news", "ai", "risk", "exec", "audit", "data"]) { const l = last(k); lamp(k, on && k !== "ai", on ? (l ? hm(l.t) : "live") : "band"); if (l && k !== "chart") say(k, l.text); }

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
  if (!last("exec")) say("exec", on ? "Har minute stop-loss aur price dekh raha hai" : "Agle session ka intezaar");

  // auditor
  const au = Object.entries(D).filter(([k]) => k.startsWith("audit:")), nm = au.flatMap(([, v]) => v.names || []);
  box("audit").innerHTML = nm.length ? `<div class="tags">${nm.slice(0, 10).map(x => { const [a, b] = x.split("|"); return `<span>${esc((SETUP[a.replace(" +structure", "")] || a.replace(" +structure", "")) + " · " + (b || ""))}</span>`; }).join("")}</div>` : none("Abhi koi test trade nahi chal rahi.");

  // trainer
  const tl = t && isLive(t.at); lamp("train", tl, tl ? "practice chalu" : "agla: Saturday");
  if (t) { say("train", (tl ? "Abhi: " : "Pichhli baar: ") + t.who); box("train").innerHTML = `<div class="term">${t.lines.slice(-9).map(l => `<div>${esc(l[1])}</div>`).join("")}</div>`; }
  else { const st = (sum.study || {}).indexopt; box("train").innerHTML = none(st ? `Pichhli training: ${(st.signals || 0).toLocaleString("en-IN")} signals. Agli Saturday 1:30 PM.` : "Pehli training ke baad log yahan dikhega."); }

  // data engineer
  const dl = feed.filter(f => f.who === "data").slice(0, 5);
  box("data").innerHTML = dl.length ? `<div class="term">${dl.reverse().map(f => `<div>${hm(f.t)}  ${esc(f.text)}</div>`).join("")}</div>` : none("Candles ka intezaar.");

  const names = { audit: "Auditor", chart: "Chart analyst", ai: "AI strategist", data: "Data engineer", news: "News desk", risk: "Risk manager", exec: "Execution" };
  document.getElementById("wall-feed").innerHTML = feed.length ? feed.slice(0, 40).map(f => `<li><time>${hm(f.t)}</time><b>${names[base(f.who)] || esc(f.who)}</b><span class="${esc(f.tone || "")}">${esc(f.text)}</span></li>`).join("") : `<li style="display:block;color:var(--m-text3)">Bot ke chalte hi yahan har kaam likha aayega.</li>`;
}

// ---------- AI key box ----------
const KEYMSG = { password: "Password galat hai.", shape: "Yeh key sahi nahi lag rahi. Poori key paste karo.", rejected: "Key kaam nahi kar rahi. Nayi key banao ya dobara copy karo.", wait: "Bahut baar galat password. 15 minute baad try karo.",
  github: "GitHub ne save nahi hone diya. GITHUB_SECRETS_TOKEN ki permission jaancho.", provider_down: "AI company ka server jawab nahi de raha. Thodi der baad try karo.", origin: "Yeh page sahi address se nahi khula.", setup: "Setup baaki hai." };
async function keyBox() {
  const d = document.getElementById("keydlg"), body = document.getElementById("keybody");
  body.innerHTML = `<p class="small muted">Jaanch raha hoon…</p>`; d.showModal();
  let ready = false; try { ready = (await (await fetch("api/key", { cache: "no-store" })).json()).ready; } catch (e) { /* not deployed */ }
  if (!ready) { body.innerHTML = `<p class="small">Yeh box ek baar ke setup ke baad chalega. Tab tak key seedha <a href="https://github.com/${LREPO}/settings/secrets/actions" target="_blank" rel="noopener">GitHub secrets</a> mein daalo: Gemini ke liye <b>GEMINI_API_KEY</b>, Claude ke liye <b>ANTHROPIC_API_KEY</b>.</p>`; return; }
  body.innerHTML = `<form class="keyrow" autocomplete="off"><label>AI<select name="provider"><option value="claude">Claude</option><option value="gemini">Gemini (free)</option></select></label>
    <label>API key<input name="key" type="password" autocomplete="off" spellcheck="false" placeholder="Yahan paste karo"></label><label>Dashboard password<input name="password" type="password" autocomplete="current-password"></label>
    <p class="msg" role="status"></p><div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn" name="save">Jaancho aur chalu karo</button><button class="btn ghost" type="button" name="remove">Is AI ki key hatao</button></div>
    <p class="tiny" style="margin:0">Key jaanch kar GitHub ke locked secret mein jaati hai. Kahin dikhti ya likhi nahi jaati. Claude aur Gemini dono ho to Claude chalta hai.</p></form>`;
  const f = body.querySelector("form"), msg = f.querySelector(".msg");
  const send = async remove => {
    const b = { provider: f.provider.value, password: f.password.value, key: remove ? undefined : f.key.value, remove };
    f.key.value = ""; msg.textContent = "Bhej raha hoon…"; f.querySelectorAll("button").forEach(q => q.disabled = true);
    try { const r = await fetch("api/key", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }), j = await r.json();
      msg.textContent = j.ok ? (remove ? "Key hata di." : (b.provider === "claude" ? "Claude" : "Gemini") + " ki key sahi hai aur lag gayi.") + (j.restarted ? " Market khula ho to bot 5-6 minute mein ise use karega." : " Agle run se chalu hogi.") : KEYMSG[j.error] || "Nahi hua, dobara try karo."; if (j.ok) f.password.value = ""; }
    catch (e) { msg.textContent = "Internet ya server ki dikkat, dobara try karo."; }
    f.querySelectorAll("button").forEach(q => q.disabled = false);
  };
  f.onsubmit = e => { e.preventDefault(); send(false); }; f.remove.onclick = () => send(true);
}

liveLoad();
let LT = 0;
setInterval(() => { // GitHub allows 60 look-ups an hour, so once in 70 seconds, and only while the page is seen
  if (!document.hidden && Date.now() - LT > (LIVE.s && isLive(LIVE.s.at) ? 70000 : 180000)) { LT = Date.now(); liveLoad(); }
  if (TAB === "live" && LIVE.s) { const e = document.getElementById("wall-live"); if (e && isLive(LIVE.s.at)) e.lastElementChild.textContent = "LIVE · " + since(LIVE.s.at); }
}, 1000);
setInterval(() => { const k = Object.keys((LIVE.s || {}).charts || {}); if (TAB === "live" && !LIVE.pinned && k.length > 1 && !document.hidden && !document.querySelector("#mon-chart:hover")) { LIVE.sym = k[(k.indexOf(LIVE.sym) + 1) % k.length]; wallDraw(); } }, 12000);
