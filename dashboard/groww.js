// The Groww tab: money, holdings, picks, approvals and the Auto switches of the Auto Investor (invest/).
// Everyone may read the paper account. Switches and approvals are written to a private repository with a
// token that only this phone holds, so a stranger who opens the page can look but not press anything.
const G = { d: null, c: null, sha: null, err: null, busy: false };
const GCTL = "tarunbakhultech/algo-control", GKEY = "groww_token";
const rs = (v, d = 0) => v == null ? "–" : money(v, "INR", d);
const gtoken = () => { try { return localStorage.getItem(GKEY) || ""; } catch (e) { return ""; } };
const KIND = { leader: "Leader", dip: "Dip", penny: "Penny", dividend: "Dividend" };

async function growwLoad() {
  try {
    const r = await fetch(`https://raw.githubusercontent.com/${LREPO}/${window.LIVE_AT || "live"}/invest.json`, { cache: "no-store" });
    if (r.ok) G.d = await r.json();
  } catch (e) { /* keep the last copy */ }
  if (gtoken() && !G.busy) await ctlRead();
  if (TAB === "groww") growwDraw();
}
async function ctlCall(method, body) {
  return fetch(`https://api.github.com/repos/${GCTL}/contents/control.json`, { method, cache: "no-store", body: body && JSON.stringify(body),
    headers: { Authorization: "Bearer " + gtoken(), Accept: "application/vnd.github+json" } });
}
async function ctlRead() {
  try {
    const r = await ctlCall("GET");
    if (r.status === 404) { G.c = {}; G.sha = null; G.err = "control.json abhi nahi hai, pehla switch dabate hi ban jayega."; return; }
    if (!r.ok) { G.c = null; G.err = r.status === 401 ? "Token galat hai ya expire ho gaya." : "GitHub ne mana kiya (" + r.status + ")."; return; }
    const j = await r.json(); G.sha = j.sha; G.c = JSON.parse(decodeURIComponent(escape(atob(j.content.replace(/\s/g, ""))))); G.err = null;
  } catch (e) { G.err = "Internet ki dikkat, thodi der mein phir try hoga."; }
}
// change(control) edits the newest copy; if someone else wrote in between, GitHub refuses and it is tried again
async function ctlWrite(change, done) {
  if (!gtoken()) return growwKeyBox();
  if (G.busy) return; G.busy = true;
  try {
    for (let i = 0; i < 3; i++) {
      await ctlRead(); if (!G.c) break;
      const c = JSON.parse(JSON.stringify(G.c)); change(c); c.at = new Date().toISOString();
      const r = await ctlCall("PUT", { message: "control", sha: G.sha || undefined, content: btoa(unescape(encodeURIComponent(JSON.stringify(c, null, 1)))) });
      if (r.ok) { G.c = c; G.sha = (await r.json()).content.sha; G.err = null; toast(done, "good"); return; }
      if (r.status !== 409 && r.status !== 422) { G.err = "Save nahi hua (" + r.status + ")."; break; }
    }
    toast(esc(G.err || "Save nahi hua, dobara dabao."), "error");
  } catch (e) { toast("Save nahi hua, internet dekho.", "error"); } finally { G.busy = false; growwDraw(); }
}
const eff = k => (G.c && G.c[k] !== undefined) ? G.c[k] : ((G.d || {}).control || {})[k];
function gSwitch(k) { const to = !eff(k), n = { auto_buy: "Auto Buy", auto_sell: "Auto Sell", stop_all: "STOP" }[k]; ctlWrite(c => { c[k] = to; }, `${n} ${to ? "ON" : "OFF"} ho gaya`); }
function gDial(n) { ctlWrite(c => { c.mtf = n; }, n === 1 ? "MTF band" : `MTF ${n}x ho gaya`); }
function gAnswer(id, a) { ctlWrite(c => { c.decisions = Object.assign({}, c.decisions, { [id]: a }); const ks = Object.keys(c.decisions); while (ks.length > 60) delete c.decisions[ks.shift()]; }, a === "yes" ? "Haan bhej diya, bot 1-2 minute mein karega" : "Na bhej diya"); }
function gFund() {
  const v = Number(document.getElementById("gfund").value); if (!(v > 0 && v <= 1e7)) return toast("Sahi amount likho.", "error");
  ctlWrite(c => { c.deposits = (c.deposits || []).concat({ id: "d" + Date.now(), amount: v }); }, `${rs(v)} jod diya`);
}
function gGmp(id) { const v = Number(document.getElementById("gmp-" + id).value); if (isNaN(v)) return; ctlWrite(c => { c.gmp = Object.assign({}, c.gmp, { [id]: v }); }, "GMP save ho gaya"); }
function growwKeyBox() {
  document.getElementById("dlgBody").innerHTML = `<h2>Phone ko jodo</h2><p class="small">Ek baar karna hai. Token sirf isi phone mein rahega.</p><ol class="small">
    <li><a href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noopener">GitHub par naya token</a> banao. Repository access: <b>Only select repositories</b>, sirf <b>algo-control</b>.</li>
    <li>Permissions mein <b>Contents: Read and write</b>.</li><li>Token yahan paste karo.</li></ol>
    <input id="gtok" type="password" autocomplete="off" aria-label="GitHub token" placeholder="github_pat_..." class="gin" style="width:100%">
    <div style="display:flex;gap:8px;margin-top:10px"><button class="btn" id="gsave">Jodo</button>${gtoken() ? `<button class="btn ghost" id="gdrop">Token hatao</button>` : ""}</div>`;
  document.getElementById("dlgMute").style.display = "none"; document.getElementById("dlg").showModal();
  document.getElementById("gsave").onclick = async () => { const t = document.getElementById("gtok").value.trim(); if (!t) return; localStorage.setItem(GKEY, t); await ctlRead();
    if (!G.c) { localStorage.removeItem(GKEY); toast(esc(G.err), "error"); return; } document.getElementById("dlg").close(); toast("Phone jud gaya", "good"); growwDraw(); };
  const x = document.getElementById("gdrop"); if (x) x.onclick = () => { localStorage.removeItem(GKEY); G.c = null; document.getElementById("dlg").close(); growwDraw(); };
}

function gSwitchRow(k, name, on, off) {
  const v = !!eff(k);
  return `<div class="gsw"><div><b>${name}</b><div class="tiny">${v ? on : off}</div></div><button role="switch" aria-checked="${v}" aria-label="${name}" class="sw ${k === "stop_all" ? "red" : ""}" onclick="gSwitch('${k}')"><i></i></button></div>`;
}
function gCards(d) {
  const mine = (G.c || {}).decisions || {}, open = (d.cards || []).filter(c => c.status === "open");
  if (!open.length) return "";
  return `<div class="card gask"><h2>Aapki haan chahiye (${open.length})</h2>${open.map(c => `<div class="gcard"><div class="sec-title"><h3>${c.side === "buy" ? "Khareedo" : "Becho"}: ${esc(c.symbol)}</h3><span class="chip wait">${esc(c.side === "buy" ? KIND[c.kind] || c.kind : c.why)}</span></div>
    <div class="stats">${stat(c.side === "buy" ? "Paisa" : "Share", c.side === "buy" ? rs(c.value) : c.qty, `${c.qty} share × ${rs(c.price, 2)}${c.mtf ? ", MTF" : ""}`)}${c.side === "buy" ? stat("Stop loss", rs(c.stop, 2), c.target ? "target " + rs(c.target, 2) : "upar jaane par SL peeche chalega") : stat("Abhi tak", rs(c.pnl), "", cls(c.pnl))}</div>
    ${c.side === "buy" ? `<p class="small" style="margin:8px 0 0">${esc(c.why)}</p>${c.risk ? `<p class="small muted">Dhyan: ${esc(c.risk)}</p>` : ""}` : ""}
    <div style="display:flex;gap:8px;margin-top:8px">${mine[c.id] ? `<span class="chip ${mine[c.id] === "yes" ? "go" : "idle"}">${mine[c.id] === "yes" ? "Haan bhej diya" : "Na bhej diya"}</span>` : `<button class="btn" onclick="gAnswer('${esc(c.id)}','yes')">Approve</button><button class="btn ghost" onclick="gAnswer('${esc(c.id)}','no')">Reject</button>`}</div></div>`).join("")}
    <p class="tiny" style="margin:8px 0 0">Card aaj market band hone tak hai. Bhaav 1% se zyada badh gaya to bot dobara poochega.</p></div>`;
}
function growwView() {
  const d = G.d;
  if (!d) return `<div class="card"><h2>Groww Auto Investor</h2><div class="empty">Bot ka pehla scan aate hi yahan fund, holdings aur picks dikhenge.</div></div>`;
  const pos = d.positions || [], pl = d.plan || {}, h = pl.health || {}, s = d.study, bad = Object.entries(h).filter(([, v]) => v);
  const pnl = d.equity - d.put_in, on = !!gtoken() && !!G.c;
  const money_ = `<div class="card"><div class="sec-title"><h2>Fund</h2><span class="chip wait">${d.mode === "paper" ? "Paper: nakli paisa" : "Asli paisa"}</span></div><div class="stats">
    ${stat("Kul value", rs(d.equity), `aapne dala ${rs(d.put_in)}`)}${stat("Profit / loss", (pnl > 0 ? "+" : "") + rs(pnl), pct(d.return_pct) + " return", cls(pnl))}
    ${stat("Khali cash", rs(Math.max(0, d.cash)), "charges ke liye thoda bachta hai")}${stat("Stocks mein", rs(d.invested), pos.length + " stock")}
    ${stat("MTF udhaar", rs(d.loan), d.loan ? `byaj ${rs(d.interest_day, 2)} roz` : "abhi kuch nahi")}${stat("MTF limit baaki", rs(d.mtf_left), `dial ${d.control.mtf}x par`)}
    ${stat("Charges ab tak", rs(d.charges), "brokerage, tax, byaj")}</div>
    ${(d.curve || []).length > 1 ? `<div style="margin-top:12px">${lineChart(d.curve.map(x => ({ t: x[0], equity: x[2] })), "INR", 200, "Groww account ki value")}</div>` : ""}</div>`;
  const ctl = `<div class="card"><div class="sec-title"><h2>Auto</h2><button class="hchip ${on ? "ok" : "warn"}" onclick="growwKeyBox()"><span class="dot"></span>${on ? "Phone juda hai" : "Phone jodo"}</button></div>
    ${G.err && gtoken() ? `<p class="small neg">${esc(G.err)}</p>` : ""}${on ? "" : `<p class="small muted">Switch dabane ke liye pehle phone jodo.</p>`}
    ${gSwitchRow("auto_buy", "Auto Buy", "Bot khud khareedega", "Pehle aapse poochega")}${gSwitchRow("auto_sell", "Auto Sell", "Bot khud bechega", "Pehle aapse poochega. Stop loss tab bhi khud lagega")}${gSwitchRow("stop_all", "STOP", "Naye order band hain. Stop loss chalu hai", "Sab chalu")}
    <div class="gsw"><div><b>MTF</b><div class="tiny">1x = sirf apna paisa</div></div><div class="seg" role="group" aria-label="MTF dial">${[1, 2, 3, 4].map(n => `<button aria-pressed="${eff("mtf") === n}" onclick="gDial(${n})">${n}x</button>`).join("")}</div></div>
    ${d.mode === "paper" ? `<div class="gsw"><div><b>Fund jodo</b><div class="tiny">Har mahine ka top-up</div></div><div style="display:flex;gap:6px"><input id="gfund" class="gin" type="number" inputmode="numeric" min="1" placeholder="5000" aria-label="Amount"><button class="btn ghost" onclick="gFund()">Jodo</button></div></div>` : ""}</div>`;
  const hold = `<div class="card"><h2>Holdings</h2>${table(["Stock", "Share", "Kharid", "Abhi", "Value", "Profit / loss", "Stop loss", "Target"], pos.map(p => { const g = p.qty * (p.last - p.entry); return [
    `<b>${esc(p.symbol)}</b> <span class="chip idle">${esc(KIND[p.kind] || p.kind)}</span>${p.mtf ? ` <span class="chip wait">MTF</span>` : ""}`, p.qty, rs(p.entry, 2), rs(p.last, 2), rs(p.qty * p.last),
    `<span class="${cls(g)}">${g > 0 ? "+" : ""}${rs(g)} (${pct((p.last / p.entry - 1) * 100)})</span>`, rs(p.stop, 2), p.target ? rs(p.target, 2) : "trailing"]; }), "Abhi koi stock nahi hai.")}</div>`;
  const pick = p => `<li><div class="sec-title" style="margin:0"><b>${esc(p.symbol)} <span class="tiny">${esc(p.name)}</span></b><span><span class="chip idle">${esc(KIND[p.kind] || p.kind)}</span> <b>${p.score.toFixed(0)}</b><span class="tiny">/100</span></span></div>
    <div class="tiny">${rs(p.close, 2)} · SL ${p.stop_pct}% niche · chart ${p.chart}/50 · company ${p.company.points == null ? "data nahi" : p.company.points + "/30"} · news ${p.news_points}/20</div>
    <div>${esc(p.why)}${p.risk ? ` <span class="muted">Dhyan: ${esc(p.risk)}</span>` : ""}</div>
    <details><summary class="tiny">Poori wajah</summary><ul class="small">${p.chart_facts.map(x => `<li>${esc(x)}</li>`).join("")}${p.company.facts.map(x => `<li>${esc(x)}</li>`).join("")}${(p.news || []).slice(0, 3).map(n => `<li>${/^https:\/\//.test(n.link || "") ? `<a href="${esc(n.link)}" target="_blank" rel="noopener">${esc(n.title)}</a>` : esc(n.title)}</li>`).join("")}</ul></details></li>`;
  const picks = `<div class="card"><div class="sec-title"><h2>Agle picks</h2><span class="tiny">${pl.made ? `${ist(pl.made)} ka scan, ${(pl.read || 0).toLocaleString("en-IN")} stocks padhe` : ""}</span></div>
    ${bad.length ? `<p class="small"><span class="chip wait">Adhoora</span> ${bad.map(([k]) => ({ company: "company ke numbers", news: "news", ai: "AI ki rai", mtf: "MTF list" }[k])).join(", ")} abhi nahi mil rahe. Bina unke score beech ka maana hai.</p>` : ""}
    ${pl.calm === false ? `<p class="small"><span class="chip stop">Ruka hai</span> Market 200 DMA ke niche hai, naya khareed band.</p>` : ""}
    ${(pl.buy || []).length ? `<ul class="clog">${pl.buy.slice(0, 8).map(pick).join("")}</ul>` : `<div class="empty">Abhi koi pick nahi.</div>`}
    ${(pl.watch || []).length ? `<details style="margin-top:8px"><summary>Sirf nazar mein (${pl.watch.length}): dip, dividend aur baaki</summary><p class="tiny" style="margin:6px 0 0">Bot inhe khud nahi khareedta. Dip wala tareeka backtest mein nuksaan mein tha, dividend ka purana data nahi hai isliye test nahi hua.</p><ul class="clog">${pl.watch.map(pick).join("")}</ul></details>` : ""}</div>`;
  const all = d.ipos || [], ipos = all.filter(x => x.close), later = all.filter(x => !x.close), V = { apply: ["go", "apply karo"], watch: ["wait", "dekho"], skip: ["idle", "chhodo"] };
  const ipo = `<div class="card"><h2>IPO</h2><p class="small muted">Rule: GMP 15%+ aur subscription 30x+. GMP unofficial hota hai, isliye aap khud daalo.</p>${d.ipo_error ? `<p class="small"><span class="chip wait">Data nahi</span> ${esc(d.ipo_error)}</p>` : ""}${table(["IPO", "Price", "Ek lot", "Band hoga", "Subscription", "GMP ₹", "Faisla"], ipos.map(x => [
    `<b>${esc(x.name)}</b>${x.type === "sme" ? ` <span class="chip idle">SME</span>` : ""}`, rs(x.price), rs(x.lot_cost), esc(x.close || "–"), x.subscription == null ? "–" : x.subscription + "x",
    `<input id="gmp-${esc(x.id)}" class="gin" style="width:72px" type="number" aria-label="GMP" value="${esc(((G.c || {}).gmp || {})[x.id] ?? "")}" onchange="gGmp('${esc(x.id)}')">`, `<span class="chip ${V[x.verdict][0]}">${V[x.verdict][1]}</span>`]), "Abhi koi IPO khula nahi hai.")}${later.length ? `<p class="tiny" style="margin:8px 0 0">Aane wale (date nahi aayi): ${later.map(x => esc(x.name.replace(/ IPO$/, ""))).join(", ")}</p>` : ""}</div>`;
  const tr = `<div class="card"><h2>Band hui trades</h2>${table(["Stock", "Kharid", "Becha", "Profit / loss", "Wajah", "Kab"], [...(d.trades || [])].reverse().slice(0, 20).map(t => [esc(t.symbol), rs(t.entry, 2), rs(t.exit, 2),
    `<span class="${cls(t.pnl)}">${t.pnl > 0 ? "+" : ""}${rs(t.pnl)} (${pct(t.pct)})</span>`, esc({ stop: "stop loss", target: "target", plan: "plan se bahar", margin: "margin kam" }[t.why] || t.why), istDay(t.out)]), "Abhi koi trade band nahi hui.")}
    ${(d.log || []).length ? `<h3 style="margin-top:12px">Bot ne kya kiya</h3><ul class="clog">${[...d.log].reverse().slice(0, 10).map(l => `<li><span class="tiny">${ist(l.t)}</span> ${esc(l.text)}</li>`).join("")}</ul>` : ""}</div>`;
  return gCards(d) + `<div class="grid2">${money_}${ctl}</div>` + hold + picks + ipo + (s ? growwStudy(s) : "") + tr;
}
const GV = { helps: ["go", "paas"], "failed exam": ["wait", "exam mein fail"], hurts: ["stop", "nuksaan"], "no steady help": ["idle", "fayda pakka nahi"] };
function growwStudy(s) {
  const e = v => v == null ? "–" : `<span class="${cls(v)}">${v > 0 ? "+" : ""}${v.toFixed(2)}%</span>`, r = x => [e(x.cagr), "−" + x.max_dd.toFixed(0) + "%", x.trades || "–", x.pf || "–"];
  return `<div class="card"><h2>Backtest: kya sach mein kaam karta hai?</h2><p class="small muted">${s.stocks.toLocaleString("en-IN")} NSE stocks, ${esc(s.from)} se ${esc(s.to)}. ₹20,000 se shuru, har mahine ₹7,500, Groww ke saare charges ke saath. ${esc(s.exam_from)} ke baad ka hissa "exam" hai, use dekh kar koi rule nahi chuna.</p>
    <div class="tw">${table(["Account", "Pehle: saalana", "Sabse badi giravat", "Exam: saalana", "Giravat", "Exam trades"], [...["1", "2", "3", "4"].map(k => { const x = s.dial[k]; return [`MTF ${k}x`, ...r(x.past).slice(0, 2), ...r(x.exam).slice(0, 2), x.exam.trades]; }), ["Nifty 500 index", ...r(s.index.past).slice(0, 2), ...r(s.index.exam).slice(0, 2), "–"]], "")}</div>
    <p class="tiny" style="margin:8px 0 0">Jo companies band ho chuki hain unka data nahi milta, isliye asli result isse kam hota. ${s.tried} settings mein se ek chuni gayi hai.</p>
    <details style="margin-top:10px"><summary>Har pattern ka result (SMC bhi)</summary><p class="small muted" style="margin-top:6px">Pattern dikhne ke baad 20 din mein stock baaki stocks se kitna aage ya peeche raha.</p><div class="ideas">${table(["Pattern", "Purane saal", "Beech ke saal", "Exam", "Faisla"], s.ideas.map(i => { const [c, t] = GV[i.verdict]; return [esc(i.name), e(i.learn), e(i.check), e(i.exam), `<span class="chip ${c}">${t}</span>`]; }), "")}</div></details></div>`;
}
function growwDraw() {
  const v = document.getElementById("view"), a = document.activeElement;
  if (a && a.classList.contains("gin") && v.contains(a)) return;   // do not wipe what is being typed
  const open = [...v.querySelectorAll("details")].map(x => x.open), html = growwView();
  v.innerHTML = `<div id="groww" class="stack">${html}</div>`;
  v.querySelectorAll("details").forEach((x, i) => { x.open = !!open[i]; });
}
setTimeout(growwLoad, 1500); setInterval(growwLoad, 60000);
