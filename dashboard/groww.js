// The Groww tab: money, holdings, picks, approvals and the Auto switches of the Auto Investor (invest/).
// A switch opens a GitHub issue with the title filled in; submitting it is the command. The bot obeys only
// issues that the owner submitted himself, so a stranger can look here but not change anything.
const G = { d: null, issues: [], wait: null };
const rs = (v, d = 0) => v == null ? "–" : money(v, "INR", d);
const KIND = { leader: "Leader", dip: "Dip", penny: "Penny", dividend: "Dividend", quick: "Short MTF" };

async function growwLoad() {
  try {
    const r = await fetch(`https://raw.githubusercontent.com/${LREPO}/${window.LIVE_AT || "live"}/invest.json`, { cache: "no-store" });
    if (r.ok) G.d = await r.json();
    const g = (G.d || {}).suggest, id = g && `${g.symbol} ${G.d.plan.for}`;
    if (g && store("gsuggest") !== id) { store("gsuggest", id); ping(`Tarun, ${rs(g.amount)} daalo`, `${g.symbol} lena hai: ${g.why}`, "good"); }
  } catch (e) { /* keep the last copy */ }
  if (TAB === "groww") growwDraw();
}
// GitHub allows 60 anonymous reads an hour: on opening, on coming back to the page and every 5 minutes
async function growwIssues() {
  const owner = LREPO.split("/")[0];
  try {
    const r = await fetch(`https://api.github.com/repos/${LREPO}/issues?state=all&sort=created&direction=desc&per_page=100&creator=${owner}`, { cache: "no-store" });
    if (r.ok) G.issues = (await r.json()).filter(i => i.user && i.user.login === owner && !i.performed_via_github_app && !i.pull_request)
      .map(i => [i.number, i.title.trim().split(/\s+/)]).filter(i => i[1][0] === "bot").reverse();
    if (G.wait && G.issues.some(i => i[1].join(" ") === G.wait.cmd && i[0] > G.wait.after)) { toast("Bot ko mil gaya", "good"); G.wait = null; }
  } catch (e) { /* the bot reads them anyway */ }
  if (TAB === "groww") growwDraw();
}
const gLink = cmd => `https://github.com/${LREPO}/issues/new?title=${encodeURIComponent(cmd)}&body=${encodeURIComponent("Bas neeche hara button (Create) dabao. Kuch likhna nahi hai.")}`;
function gSend(cmd) {
  G.wait = { cmd, after: Math.max(0, ...G.issues.map(i => i[0])) };
  window.open(gLink(cmd), "_blank", "noopener");
  growwDraw();
}
// what the bot knows, plus the commands it has not read yet
function eff(k) {
  const c = (G.d || {}).control || {};
  let v = c[k];
  for (const [n, t] of G.issues) if (n > (c.seen || 0) && t[1] === k) v = t[2] === "on";
  return v;
}
const gFold = f => { const m = {}; for (const [, t] of G.issues) f(m, t); return m; };
const gDecisions = () => gFold((m, t) => { if (t[1] === "yes" || t[1] === "no") m[t[2]] = t[1]; });
const gGmps = () => gFold((m, t) => { if (t[1] === "gmp") m[t[2]] = t[3]; });
const gSwitch = k => gSend(`bot ${k} ${eff(k) ? "off" : "on"}`), gAnswer = (id, a) => gSend(`bot ${a} ${id}`);
function gFund(amount) {
  const v = Math.round(Number(amount || document.getElementById("gfund").value)); if (!(v > 0 && v < 1e7)) return toast("Sahi amount likho.", "error");
  gSend(`bot fund ${v}`);
}
function gGmp(id) { const v = Number(document.getElementById("gmp-" + id).value); if (!isNaN(v) && Math.abs(v) < 1e5) gSend(`bot gmp ${id} ${v}`); }

function gSwitchRow(k, name, on, off) {
  const v = !!eff(k);
  return `<div class="gsw"><div><b>${name}</b><div class="tiny">${v ? on : off}</div></div><button role="switch" aria-checked="${v}" aria-label="${name}" class="sw ${k === "stop_all" ? "red" : ""}" onclick="gSwitch('${k}')"><i></i></button></div>`;
}
function gCards(d) {
  const mine = gDecisions(), open = (d.cards || []).filter(c => c.status === "open");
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
  const pnl = d.equity - d.put_in;
  const money_ = `<div class="card"><div class="sec-title"><h2>Fund</h2><span class="chip wait">${d.mode === "paper" ? "Paper: nakli paisa" : "Asli paisa"}</span></div><div class="stats">
    ${stat("Kul value", rs(d.equity), `aapne dala ${rs(d.put_in)}`)}${stat("Profit / loss", (pnl > 0 ? "+" : "") + rs(pnl), pct(d.return_pct) + " return", cls(pnl))}
    ${stat("Khali cash", rs(Math.max(0, d.cash)), "charges ke liye thoda bachta hai")}${stat("Stocks mein", rs(d.invested), pos.length + " stock")}
    ${stat("MTF udhaar", rs(d.loan), d.loan ? `byaj ${rs(d.interest_day, 2)} roz` : "abhi kuch nahi")}${stat("MTF limit baaki", rs(d.mtf_left), d.mtf_rule ? `apne paise ka ${Math.round(d.mtf_rule.frac * 100)}% tak` : "MTF band hai")}
    ${stat("Charges ab tak", rs(d.charges), "brokerage, tax, byaj")}</div>
    ${(d.curve || []).length > 1 ? `<div style="margin-top:12px">${lineChart(d.curve.map(x => ({ t: x[0], equity: x[2] })), "INR", 200, "Groww account ki value")}</div>` : ""}</div>`;
  const g = d.suggest, paper = d.mode === "paper", mr = d.mtf_rule;
  const fund_ = g ? `<div class="card gask"><h2>Tarun, ${rs(g.amount)} daalo, ${esc(g.symbol)} lena hai</h2>
    <p class="small" style="margin:0 0 8px"><b>Kyun:</b> ${g.good_news ? "Khabar achhi hai. " : g.checked ? "Khabar mein kuch bura nahi. " : "Khabar abhi check nahi hui. "}${esc(g.why)}${g.risk ? ` <span class="muted">Dhyan: ${esc(g.risk)}</span>` : ""}</p>
    <div class="stats">${stat("Kitna lega", g.qty + " share", `${rs(g.value)}, bhaav ${rs(g.price, 2)}${g.value > g.amount ? ". Baaki paisa bot ke cash se" : ""}`)}${stat("Stop loss", rs(g.stop, 2), `nuksaan ${rs(g.qty * (g.price - g.stop))}`)}${g.target ? stat("Target", rs(g.target, 2), `fayda ${rs(g.qty * (g.target - g.price))}`) : ""}</div>
    ${paper ? `<p class="small" style="margin:10px 0 8px">Bot abhi nakli paise par hai aur Groww ka asli fund nahi dekh sakta. Isliye paisa yahan jodo:</p><button class="btn" onclick="gFund(${Number(g.amount)})">${rs(g.amount)} nakli fund jodo</button>` : `<p class="small" style="margin:10px 0 0">Groww mein paisa daalo, bot khud dekh kar khareed lega.</p>`}</div>` : "";
  const wait_ = G.wait ? `<p class="small"><span class="chip wait">Baaki hai</span> <a href="${esc(gLink(G.wait.cmd))}" target="_blank" rel="noopener">GitHub par Create dabao</a>, phir yahan wapas aao.</p>` : "";
  const auto = eff("auto_buy") && eff("auto_sell") && !eff("stop_all");
  const ctl = `<div class="card"><div class="sec-title"><h2>Auto</h2><span class="chip ${auto ? "go" : "wait"}">${auto ? "Sab khud chal raha hai" : "Kuch band hai"}</span></div>
    <p class="small">Khareedna, bechna, stop loss aur MTF bot khud karta hai. Aapko kuch dabana nahi hai.</p>${wait_}
    <div class="gsw"><div><b>MTF: bot khud</b><div class="tiny">${mr ? `Sirf tez stock mein, jab market upar ho aur khabar buri na ho. Udhaar apne paise ka max ${Math.round(mr.frac * 100)}%, ${mr.hold} din mein khud band.` : "Backtest mein fayda nahi mila, isliye bot nahi leta."}</div>
      ${mr ? `<div class="small" style="margin-top:4px">${pos.some(p => p.kind === "quick") ? "Abhi MTF mein: " + pos.filter(p => p.kind === "quick").map(p => esc(p.symbol)).join(", ") : (pl.quick || []).some(p => (d.orders || {})[p.symbol]) ? "Agla MTF: " + pl.quick.filter(p => (d.orders || {})[p.symbol]).map(p => esc(p.symbol)).join(", ") : esc(pl.quick_why || "Abhi MTF ki zaroorat nahi")}</div>` : ""}</div></div>
    <details><summary>Bot ko rokna ya poochne par lagana ho</summary><p class="tiny" style="margin:6px 0 0">Button dabane par GitHub khulega, wahan hara Create button dabao.</p>
    ${gSwitchRow("auto_buy", "Auto Buy", "Bot khud khareedega", "Pehle aapse poochega")}${gSwitchRow("auto_sell", "Auto Sell", "Bot khud bechega", "Pehle aapse poochega. Stop loss tab bhi khud lagega")}${gSwitchRow("stop_all", "STOP", "Naye order band hain. Stop loss chalu hai", "Sab chalu")}
    ${paper ? `<div class="gsw"><div><b>Fund jodo</b><div class="tiny">Nakli paisa</div></div><div style="display:flex;gap:6px"><input id="gfund" class="gin" type="number" inputmode="numeric" min="1" placeholder="5000" aria-label="Amount"><button class="btn ghost" onclick="gFund()">Jodo</button></div></div>` : ""}</details></div>`;
  const hold = `<div class="card"><h2>Holdings</h2>${table(["Stock", "Share", "Kharid", "Abhi", "Value", "Profit / loss", "Stop loss", "Target"], pos.map(p => { const g = p.qty * (p.last - p.entry); return [
    `<b>${esc(p.symbol)}</b> <span class="chip idle">${esc(KIND[p.kind] || p.kind)}</span>${p.mtf ? ` <span class="chip wait">MTF</span>` : ""}`, p.qty, rs(p.entry, 2), rs(p.last, 2), rs(p.qty * p.last),
    `<span class="${cls(g)}">${g > 0 ? "+" : ""}${rs(g)} (${pct((p.last / p.entry - 1) * 100)})</span>`, rs(p.stop, 2), p.target ? rs(p.target, 2) : "trailing"]; }), "Abhi koi stock nahi hai.")}</div>`;
  const ord = d.orders || {}, day = pl.for ? istDay(pl.for + "T06:00:00Z") : "agle din";
  const pick = p => {
    const o = ord[p.symbol], sl = p.close * (1 - p.stop_pct / 100), tg = p.target_pct ? p.close * (1 + p.target_pct / 100) : null;
    return `<li><div class="sec-title" style="margin:0"><b>${esc(p.symbol)} <span class="tiny">${esc(p.name)}</span></b><span><span class="chip idle">${esc(KIND[p.kind] || p.kind)}</span> <b>${p.score.toFixed(0)}</b><span class="tiny">/100</span></span></div>
    <div class="stats" style="margin:8px 0">${stat("Kharid bhaav", rs(p.close, 2), "pichhla close, asli bhaav us waqt ka")}${o ? stat("Kitna lena hai", o.qty + " share", `${rs(o.value)} lagega${o.mtf ? ", MTF" : ""}`) : ""}
      ${stat("Stop loss", rs(sl, 2), `${p.stop_pct}% niche${o ? `, nuksaan ${rs(o.qty * (p.close - sl))}` : ""}`)}${tg ? stat("Target", rs(tg, 2), `${Math.round(p.target_pct)}% upar, tab tak SL bhi upar aata rahega${o ? `, fayda ${rs(o.qty * (tg - p.close))}` : ""}`) : stat("Target", "Fix nahi", "bhaav badhega to SL bhi upar aayega")}</div>
    <div><b>Kyun:</b> ${esc(p.why)}${p.risk ? ` <span class="muted">Dhyan: ${esc(p.risk)}</span>` : ""}</div>
    <details><summary class="tiny">Poori wajah</summary><p class="tiny" style="margin:6px 0">Chart ${p.chart}/50 · company ${p.company.points == null ? "data nahi" : p.company.points + "/30"} · news ${p.news_points}/20</p><ul class="small">${p.chart_facts.map(x => `<li>${esc(x)}</li>`).join("")}${p.company.facts.map(x => `<li>${esc(x)}</li>`).join("")}${(p.news || []).slice(0, 3).map(n => `<li>${/^https:\/\//.test(n.link || "") ? `<a href="${esc(n.link)}" target="_blank" rel="noopener">${esc(n.title)}</a>` : esc(n.title)}</li>`).join("")}</ul></details></li>`;
  };
  const now_ = [...(pl.buy || []).filter(p => ord[p.symbol] && !ord[p.symbol].mtf), ...(pl.quick || []).filter(p => ord[p.symbol] && ord[p.symbol].mtf)], next = (pl.buy || []).filter(p => !ord[p.symbol] && !pos.some(x => x.symbol === p.symbol)), sum = now_.reduce((a, p) => a + ord[p.symbol].value, 0);
  const picks = `<div class="card"><div class="sec-title"><h2>Kya lena hai</h2><span class="tiny">${pl.made ? `${ist(pl.made)} ka scan, ${(pl.read || 0).toLocaleString("en-IN")} stocks padhe` : ""}</span></div>
    ${bad.length ? `<p class="small"><span class="chip wait">Adhoora</span> ${bad.map(([k]) => ({ company: "company ke numbers", news: "news", ai: "AI ki rai", mtf: "MTF list" }[k])).join(", ")} abhi nahi mil rahe. Bina unke score beech ka maana hai.</p>` : ""}
    ${pl.calm === false ? `<p class="small"><span class="chip stop">Ruka hai</span> Market 200 DMA ke niche hai, naya khareed band.</p>` : ""}
    ${now_.length ? `<h3>${esc(day)} ko ye lena hai: ${now_.length} stock, ${rs(sum)}</h3><ul class="clog">${now_.map(pick).join("")}</ul>` : `<div class="empty">${pos.length ? "Paisa lag chuka hai, abhi naya kuch nahi lena." : "Abhi kuch nahi lena."}</div>`}
    ${next.length ? `<details style="margin-top:8px"><summary>Line mein (${next.length})</summary><p class="tiny" style="margin:6px 0 0">Paisa upar wale stocks mein lag jayega. Jagah ya naya fund aate hi inka number.</p><ul class="clog">${next.map(pick).join("")}</ul></details>` : ""}
    ${(pl.watch || []).length ? `<details style="margin-top:8px"><summary>Sirf nazar mein (${pl.watch.length}): dip, dividend aur baaki</summary><p class="tiny" style="margin:6px 0 0">Bot inhe khud nahi khareedta. Dip wala tareeka backtest mein nuksaan mein tha, dividend ka purana data nahi hai isliye test nahi hua.</p><ul class="clog">${pl.watch.map(pick).join("")}</ul></details>` : ""}</div>`;
  const gm = gGmps(), all = d.ipos || [], ipos = all.filter(x => x.close), later = all.filter(x => !x.close), V = { apply: ["go", "apply karo"], watch: ["wait", "dekho"], skip: ["idle", "chhodo"] };
  const ipo = `<div class="card"><h2>IPO</h2><p class="small muted">Rule: GMP 15%+ aur subscription 30x+. GMP unofficial hota hai, isliye aap khud daalo.</p>${d.ipo_error ? `<p class="small"><span class="chip wait">Data nahi</span> ${esc(d.ipo_error)}</p>` : ""}${table(["IPO", "Price", "Ek lot", "Band hoga", "Subscription", "GMP ₹", "Faisla"], ipos.map(x => [
    `<b>${esc(x.name)}</b>${x.type === "sme" ? ` <span class="chip idle">SME</span>` : ""}`, rs(x.price), rs(x.lot_cost), esc(x.close || "–"), x.subscription == null ? "–" : x.subscription + "x",
    `<input id="gmp-${esc(x.id)}" class="gin" style="width:72px" type="number" aria-label="GMP" value="${esc(gm[x.id] ?? "")}" onchange="gGmp('${esc(x.id)}')">`, `<span class="chip ${V[x.verdict][0]}">${V[x.verdict][1]}</span>`]), "Abhi koi IPO khula nahi hai.")}${later.length ? `<p class="tiny" style="margin:8px 0 0">Aane wale (date nahi aayi): ${later.map(x => esc(x.name.replace(/ IPO$/, ""))).join(", ")}</p>` : ""}</div>`;
  const tr = `<div class="card"><h2>Band hui trades</h2>${table(["Stock", "Kharid", "Becha", "Profit / loss", "Wajah", "Kab"], [...(d.trades || [])].reverse().slice(0, 20).map(t => [esc(t.symbol), rs(t.entry, 2), rs(t.exit, 2),
    `<span class="${cls(t.pnl)}">${t.pnl > 0 ? "+" : ""}${rs(t.pnl)} (${pct(t.pct)})</span>`, esc({ stop: "stop loss", target: "target", plan: "plan se bahar", margin: "margin kam" }[t.why] || t.why), istDay(t.out)]), "Abhi koi trade band nahi hui.")}
    ${(d.log || []).length ? `<h3 style="margin-top:12px">Bot ne kya kiya</h3><ul class="clog">${[...d.log].reverse().slice(0, 10).map(l => `<li><span class="tiny">${ist(l.t)}</span> ${esc(l.text)}</li>`).join("")}</ul>` : ""}</div>`;
  return gCards(d) + fund_ + `<div class="grid2">${money_}${ctl}</div>` + hold + picks + ipo + (s ? growwStudy(s) : "") + tr;
}
const GV = { helps: ["go", "paas"], "failed exam": ["wait", "exam mein fail"], hurts: ["stop", "nuksaan"], "no steady help": ["idle", "fayda pakka nahi"] };
function growwStudy(s) {
  const rb = s.robust;
  const e = v => v == null ? "–" : `<span class="${cls(v)}">${v > 0 ? "+" : ""}${v.toFixed(2)}%</span>`, r = x => [e(x.cagr), "−" + x.max_dd.toFixed(0) + "%", x.trades || "–", x.pf || "–"];
  return `<div class="card"><h2>Backtest: kya sach mein kaam karta hai?</h2><p class="small muted">${s.stocks.toLocaleString("en-IN")} NSE stocks, ${esc(s.from)} se ${esc(s.to)}. ₹20,000 se shuru, har mahine ₹7,500, Groww ke saare charges ke saath. ${esc(s.exam_from)} ke baad ka hissa "exam" hai, use dekh kar koi rule nahi chuna.</p>
    ${rb ? `<p class="small muted">Har tareeka ${rb.tries} baar chalaya, har baar kuch alag stocks hata kar. Neeche beech ka result hai, bracket mein kharab se achha.</p>
    <div class="tw">${table(["Tareeka", "Pehle: saalana", "Sabse badi giravat", "Exam: saalana", "Giravat"], [["Bot, bina MTF", "no MTF"], ["Bot, khud MTF (abhi ye)", "MTF near high 0.5x 20d 2R"], ["Poora account 2x MTF", "MTF whole account 2x"]].map(([n, k]) => { const x = rb.rows[k]; return [n, e(x.past.cagr), "−" + x.past.max_dd.toFixed(0) + "%", `${e(x.exam.cagr)} <span class="tiny">(${x.exam.low} se ${x.exam.high})</span>`, "−" + x.exam.max_dd.toFixed(0) + "%"]; }).concat([["Nifty 500 index", ...r(s.index.past).slice(0, 2), ...r(s.index.exam).slice(0, 2)]]), "")}</div>` : ""}
    <p class="tiny" style="margin:8px 0 0">Jo companies band ho chuki hain unka data nahi milta, isliye asli result isse kam hota.</p>
    <details style="margin-top:10px"><summary>Har pattern ka result (SMC bhi)</summary><p class="small muted" style="margin-top:6px">Pattern dikhne ke baad 20 din mein stock baaki stocks se kitna aage ya peeche raha.</p><div class="ideas">${table(["Pattern", "Purane saal", "Beech ke saal", "Exam", "Faisla"], s.ideas.map(i => { const [c, t] = GV[i.verdict]; return [esc(i.name), e(i.learn), e(i.check), e(i.exam), `<span class="chip ${c}">${t}</span>`]; }), "")}</div></details></div>`;
}
function growwDraw() {
  const v = document.getElementById("view"), a = document.activeElement;
  if (a && a.classList.contains("gin") && v.contains(a)) return;   // do not wipe what is being typed
  const open = [...v.querySelectorAll("details")].map(x => x.open), html = growwView();
  v.innerHTML = `<div id="groww" class="stack">${html}</div>`;
  v.querySelectorAll("details").forEach((x, i) => { x.open = !!open[i]; });
}
setTimeout(() => { growwLoad(); growwIssues(); }, 1500); setInterval(growwLoad, 60000); setInterval(growwIssues, 300000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) growwIssues(); });
