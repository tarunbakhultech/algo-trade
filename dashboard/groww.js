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
    if (g && store("gsuggest") !== id) { store("gsuggest", id); ping(`Tarun, please add ${rs(g.amount)}`, `To buy ${g.symbol}: ${g.why}`, "good"); }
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
    if (G.wait && G.issues.some(i => i[1].join(" ") === G.wait.cmd && i[0] > G.wait.after)) { toast("The bot got it", "good"); G.wait = null; }
  } catch (e) { /* the bot reads them anyway */ }
  if (TAB === "groww") growwDraw();
}
const gLink = cmd => `https://github.com/${LREPO}/issues/new?title=${encodeURIComponent(cmd)}&body=${encodeURIComponent("Just press the green button (Create) below. Nothing to write.")}`;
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
  const v = Math.round(Number(amount || document.getElementById("gfund").value)); if (!(v > 0 && v < 1e7)) return toast("Enter a valid amount.", "error");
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
  return `<div class="card gask"><h2>Your yes is needed (${open.length})</h2>${open.map(c => `<div class="gcard"><div class="sec-title"><h3>${c.side === "buy" ? "Buy" : "Sell"}: ${esc(c.symbol)}</h3><span class="chip wait">${esc(c.side === "buy" ? KIND[c.kind] || c.kind : c.why)}</span></div>
    <div class="stats">${stat(c.side === "buy" ? "Money" : "Shares", c.side === "buy" ? rs(c.value) : c.qty, `${c.qty} shares × ${rs(c.price, 2)}${c.mtf ? ", MTF" : ""}`)}${c.side === "buy" ? stat("Stop loss", rs(c.stop, 2), c.target ? "target " + rs(c.target, 2) : "the SL trails as it rises") : stat("So far", rs(c.pnl), "", cls(c.pnl))}</div>
    ${c.side === "buy" ? `<p class="small" style="margin:8px 0 0">${esc(c.why)}</p>${c.risk ? `<p class="small muted">Note: ${esc(c.risk)}</p>` : ""}` : ""}
    <div style="display:flex;gap:8px;margin-top:8px">${mine[c.id] ? `<span class="chip ${mine[c.id] === "yes" ? "go" : "idle"}">${mine[c.id] === "yes" ? "Yes sent" : "No sent"}</span>` : `<button class="btn" onclick="gAnswer('${esc(c.id)}','yes')">Approve</button><button class="btn ghost" onclick="gAnswer('${esc(c.id)}','no')">Reject</button>`}</div></div>`).join("")}
    <p class="tiny" style="margin:8px 0 0">This card is valid until the close today. If the price rises more than 1%, the bot asks again.</p></div>`;
}
function growwView() {
  const d = G.d;
  if (!d) return `<div class="card"><h2>Groww Auto Investor</h2><div class="empty">The fund, holdings and picks appear here after the bot's first scan.</div></div>`;
  const pos = d.positions || [], pl = d.plan || {}, h = pl.health || {}, s = d.study, bad = Object.entries(h).filter(([, v]) => v);
  const pnl = d.equity - d.put_in;
  const money_ = `<div class="card"><div class="sec-title"><h2>Fund</h2><span class="chip wait">${d.mode === "paper" ? "Paper money" : "Real money"}</span></div><div class="stats">
    ${stat("Total value", rs(d.equity), `you put in ${rs(d.put_in)}`)}${stat("Profit / loss", (pnl > 0 ? "+" : "") + rs(pnl), pct(d.return_pct) + " return", cls(pnl))}
    ${stat("Free cash", rs(Math.max(0, d.cash)), "a little is kept for charges")}${stat("In stocks", rs(d.invested), pos.length + " stocks")}
    ${stat("MTF loan", rs(d.loan), d.loan ? `interest ${rs(d.interest_day, 2)} a day` : "nothing now")}${stat("MTF limit left", rs(d.mtf_left), d.mtf_rule ? `up to ${Math.round(d.mtf_rule.frac * 100)}% of your own money` : "MTF is off")}
    ${stat("Charges so far", rs(d.charges), "brokerage, tax, interest")}</div>
    ${(d.curve || []).length > 1 ? `<div style="margin-top:12px">${lineChart(d.curve.map(x => ({ t: x[0], equity: x[2] })), "INR", 200, "Groww account value")}</div>` : ""}</div>`;
  const g = d.suggest, paper = d.mode === "paper", mr = d.mtf_rule;
  const fund_ = g ? `<div class="card gask"><h2>Tarun, please add ${rs(g.amount)} to buy ${esc(g.symbol)}</h2>
    <p class="small" style="margin:0 0 8px"><b>Why:</b> ${g.good_news ? "The news is good. " : g.checked ? "Nothing bad in the news. " : "The news is not checked yet. "}${esc(g.why)}${g.risk ? ` <span class="muted">Note: ${esc(g.risk)}</span>` : ""}</p>
    <div class="stats">${stat("How many", g.qty + " shares", `${rs(g.value)}, price ${rs(g.price, 2)}${g.value > g.amount ? ". The rest comes from the bot's cash" : ""}`)}${stat("Stop loss", rs(g.stop, 2), `loss ${rs(g.qty * (g.price - g.stop))}`)}${g.target ? stat("Target", rs(g.target, 2), `gain ${rs(g.qty * (g.target - g.price))}`) : ""}</div>
    ${paper ? `<p class="small" style="margin:10px 0 8px">The bot runs on paper money and cannot see the real Groww fund, so add the money here:</p><button class="btn" onclick="gFund(${Number(g.amount)})">Add ${rs(g.amount)} of paper money</button>` : `<p class="small" style="margin:10px 0 0">Add money in Groww. The bot sees it and buys by itself.</p>`}</div>` : "";
  const wait_ = G.wait ? `<p class="small"><span class="chip wait">Pending</span> <a href="${esc(gLink(G.wait.cmd))}" target="_blank" rel="noopener">Press Create on GitHub</a>, then come back here.</p>` : "";
  const auto = eff("auto_buy") && eff("auto_sell") && !eff("stop_all");
  const ctl = `<div class="card"><div class="sec-title"><h2>Auto</h2><span class="chip ${auto ? "go" : "wait"}">${auto ? "Everything is automatic" : "Something is off"}</span></div>
    <p class="small">The bot buys, sells, sets stops and uses MTF by itself. You do not have to press anything.</p>${wait_}
    <div class="gsw"><div><b>MTF: automatic</b><div class="tiny">${mr ? `Only in fast stocks, when the market is up and the news is not bad. Loan at most ${Math.round(mr.frac * 100)}% of your own money, closed after ${mr.hold} days.` : "It did not help in the backtest, so the bot does not use it."}</div>
      ${mr ? `<div class="small" style="margin-top:4px">${pos.some(p => p.kind === "quick") ? "In MTF now: " + pos.filter(p => p.kind === "quick").map(p => esc(p.symbol)).join(", ") : (pl.quick || []).some(p => (d.orders || {})[p.symbol]) ? "Next MTF: " + pl.quick.filter(p => (d.orders || {})[p.symbol]).map(p => esc(p.symbol)).join(", ") : esc(pl.quick_why || "No MTF needed right now")}</div>` : ""}</div></div>
    <details><summary>Stop the bot, or make it ask first</summary><p class="tiny" style="margin:6px 0 0">A button opens GitHub. Press the green Create button there.</p>
    ${gSwitchRow("auto_buy", "Auto Buy", "The bot buys by itself", "Asks you first")}${gSwitchRow("auto_sell", "Auto Sell", "The bot sells by itself", "Asks you first. Stop losses still work by themselves")}${gSwitchRow("stop_all", "STOP", "No new orders. Stop losses still work", "Everything is running")}
    ${paper ? `<div class="gsw"><div><b>Add fund</b><div class="tiny">Paper money</div></div><div style="display:flex;gap:6px"><input id="gfund" class="gin" type="number" inputmode="numeric" min="1" placeholder="5000" aria-label="Amount"><button class="btn ghost" onclick="gFund()">Add</button></div></div>` : ""}</details></div>`;
  const hold = `<div class="card"><h2>Holdings</h2>${table(["Stock", "Shares", "Bought at", "Now", "Value", "Profit / loss", "Stop loss", "Target"], pos.map(p => { const g = p.qty * (p.last - p.entry); return [
    `<b>${esc(p.symbol)}</b> <span class="chip idle">${esc(KIND[p.kind] || p.kind)}</span>${p.mtf ? ` <span class="chip wait">MTF</span>` : ""}`, p.qty, rs(p.entry, 2), rs(p.last, 2), rs(p.qty * p.last),
    `<span class="${cls(g)}">${g > 0 ? "+" : ""}${rs(g)} (${pct((p.last / p.entry - 1) * 100)})</span>`, rs(p.stop, 2), p.target ? rs(p.target, 2) : "trailing"]; }), "No stocks right now.")}</div>`;
  const ord = d.orders || {}, day = pl.for ? istDay(pl.for + "T06:00:00Z") : "the next day";
  const pick = p => {
    const o = ord[p.symbol], sl = p.close * (1 - p.stop_pct / 100), tg = p.target_pct ? p.close * (1 + p.target_pct / 100) : null;
    return `<li><div class="sec-title" style="margin:0"><b>${esc(p.symbol)} <span class="tiny">${esc(p.name)}</span></b><span><span class="chip idle">${esc(KIND[p.kind] || p.kind)}</span> <b>${p.score.toFixed(0)}</b><span class="tiny">/100</span></span></div>
    <div class="stats" style="margin:8px 0">${stat("Buy price", rs(p.close, 2), "last close; the real price is the one at that time")}${o ? stat("How many", o.qty + " shares", `needs ${rs(o.value)}${o.mtf ? ", MTF" : ""}`) : ""}
      ${stat("Stop loss", rs(sl, 2), `${p.stop_pct}% below${o ? `, loss ${rs(o.qty * (p.close - sl))}` : ""}`)}${tg ? stat("Target", rs(tg, 2), `${Math.round(p.target_pct)}% above; the SL trails up until then${o ? `, gain ${rs(o.qty * (tg - p.close))}` : ""}`) : stat("Target", "Not fixed", "the SL trails up as the price rises")}</div>
    <div><b>Why:</b> ${esc(p.why)}${p.risk ? ` <span class="muted">Note: ${esc(p.risk)}</span>` : ""}</div>
    <details><summary class="tiny">Full reasons</summary><p class="tiny" style="margin:6px 0">Chart ${p.chart}/50 · company ${p.company.points == null ? "no data" : p.company.points + "/30"} · news ${p.news_points}/20</p><ul class="small">${p.chart_facts.map(x => `<li>${esc(x)}</li>`).join("")}${p.company.facts.map(x => `<li>${esc(x)}</li>`).join("")}${(p.news || []).slice(0, 3).map(n => `<li>${/^https:\/\//.test(n.link || "") ? `<a href="${esc(n.link)}" target="_blank" rel="noopener">${esc(n.title)}</a>` : esc(n.title)}</li>`).join("")}</ul></details></li>`;
  };
  const now_ = [...(pl.buy || []).filter(p => ord[p.symbol] && !ord[p.symbol].mtf), ...(pl.quick || []).filter(p => ord[p.symbol] && ord[p.symbol].mtf)], next = (pl.buy || []).filter(p => !ord[p.symbol] && !pos.some(x => x.symbol === p.symbol)), sum = now_.reduce((a, p) => a + ord[p.symbol].value, 0);
  const picks = `<div class="card"><div class="sec-title"><h2>What to buy</h2><span class="tiny">${pl.made ? `${ist(pl.made)} scan, ${(pl.read || 0).toLocaleString("en-IN")} stocks read` : ""}</span></div>
    ${bad.length ? `<p class="small"><span class="chip wait">Incomplete</span> ${bad.map(([k]) => ({ company: "company numbers", news: "news", ai: "AI opinion", mtf: "MTF list" }[k])).join(", ")} not available right now. Without them the score counts as average.</p>` : ""}
    ${pl.calm === false ? `<p class="small"><span class="chip stop">Paused</span> The market is below its 200 DMA, no new buying.</p>` : ""}
    ${now_.length ? `<h3>To buy on ${esc(day)}: ${now_.length} stocks, ${rs(sum)}</h3><ul class="clog">${now_.map(pick).join("")}</ul>` : `<div class="empty">${pos.length ? "The money is invested, nothing new to buy now." : "Nothing to buy now."}</div>`}
    ${next.length ? `<details style="margin-top:8px"><summary>Next in line (${next.length})</summary><p class="tiny" style="margin:6px 0 0">The money goes into the stocks above. These follow when there is room or new funds.</p><ul class="clog">${next.map(pick).join("")}</ul></details>` : ""}
    ${(pl.watch || []).length ? `<details style="margin-top:8px"><summary>Watch only (${pl.watch.length}): dip, dividend and others</summary><p class="tiny" style="margin:6px 0 0">The bot does not buy these. Dip buying lost money in the backtest; dividends could not be tested because there is no old data.</p><ul class="clog">${pl.watch.map(pick).join("")}</ul></details>` : ""}</div>`;
  const gm = gGmps(), all = d.ipos || [], ipos = all.filter(x => x.close), later = all.filter(x => !x.close), V = { apply: ["go", "apply"], watch: ["wait", "watch"], skip: ["idle", "skip"] };
  const ipo = `<div class="card"><h2>IPO</h2><p class="small muted">Rule: GMP 15%+ and subscription 30x+. GMP is unofficial, so please enter it yourself.</p>${d.ipo_error ? `<p class="small"><span class="chip wait">No data</span> ${esc(d.ipo_error)}</p>` : ""}${table(["IPO", "Price", "One lot", "Closes", "Subscription", "GMP ₹", "Verdict"], ipos.map(x => [
    `<b>${esc(x.name)}</b>${x.type === "sme" ? ` <span class="chip idle">SME</span>` : ""}`, rs(x.price), rs(x.lot_cost), esc(x.close || "–"), x.subscription == null ? "–" : x.subscription + "x",
    `<input id="gmp-${esc(x.id)}" class="gin" style="width:72px" type="number" aria-label="GMP" value="${esc(gm[x.id] ?? "")}" onchange="gGmp('${esc(x.id)}')">`, `<span class="chip ${V[x.verdict][0]}">${V[x.verdict][1]}</span>`]), "No IPO is open right now.")}${later.length ? `<p class="tiny" style="margin:8px 0 0">Coming (no date yet): ${later.map(x => esc(x.name.replace(/ IPO$/, ""))).join(", ")}</p>` : ""}</div>`;
  const tr = `<div class="card"><h2>Closed trades</h2>${table(["Stock", "Bought", "Sold", "Profit / loss", "Reason", "When"], [...(d.trades || [])].reverse().slice(0, 20).map(t => [esc(t.symbol), rs(t.entry, 2), rs(t.exit, 2),
    `<span class="${cls(t.pnl)}">${t.pnl > 0 ? "+" : ""}${rs(t.pnl)} (${pct(t.pct)})</span>`, esc({ stop: "stop loss", target: "target", plan: "no longer in the plan", margin: "margin too low" }[t.why] || t.why), istDay(t.out)]), "No closed trades yet.")}
    ${(d.log || []).length ? `<h3 style="margin-top:12px">What the bot did</h3><ul class="clog">${[...d.log].reverse().slice(0, 10).map(l => `<li><span class="tiny">${ist(l.t)}</span> ${esc(l.text)}</li>`).join("")}</ul>` : ""}</div>`;
  return gCards(d) + fund_ + `<div class="grid2">${money_}${ctl}</div>` + hold + picks + ipo + (s ? growwStudy(s) : "") + tr;
}
const GV = { helps: ["go", "passed"], "failed exam": ["wait", "failed the exam"], hurts: ["stop", "hurts"], "no steady help": ["idle", "no steady help"] };
function growwStudy(s) {
  const rb = s.robust;
  const e = v => v == null ? "–" : `<span class="${cls(v)}">${v > 0 ? "+" : ""}${v.toFixed(2)}%</span>`, r = x => [e(x.cagr), "−" + x.max_dd.toFixed(0) + "%", x.trades || "–", x.pf || "–"];
  return `<div class="card"><h2>Backtest: does it really work?</h2><p class="small muted">${s.stocks.toLocaleString("en-IN")} NSE stocks, ${esc(s.from)} to ${esc(s.to)}. Starts with ₹20,000, adds ₹7,500 a month, all Groww charges included. The part after ${esc(s.exam_from)} is the "exam": no rule was chosen by looking at it.</p>
    ${rb ? `<p class="small muted">Each method ran ${rb.tries} times, each time without some of the stocks. The middle result is shown, with worst to best in brackets.</p>
    <div class="tw">${table(["Method", "Before: per year", "Biggest drop", "Exam: per year", "Drop"], [["Bot without MTF", "no MTF"], ["Bot with automatic MTF (current)", "MTF near high 0.5x 20d 2R"], ["Whole account on 2x MTF", "MTF whole account 2x"]].map(([n, k]) => { const x = rb.rows[k]; return [n, e(x.past.cagr), "−" + x.past.max_dd.toFixed(0) + "%", `${e(x.exam.cagr)} <span class="tiny">(${x.exam.low} to ${x.exam.high})</span>`, "−" + x.exam.max_dd.toFixed(0) + "%"]; }).concat([["Nifty 500 index", ...r(s.index.past).slice(0, 2), ...r(s.index.exam).slice(0, 2)]]), "")}</div>` : ""}
    <p class="tiny" style="margin:8px 0 0">Companies that no longer exist are missing from the data, so the real result would have been lower.</p>
    <details style="margin-top:10px"><summary>Result of every pattern (SMC too)</summary><p class="small muted" style="margin-top:6px">How far the stock beat or trailed the others in the 20 days after the pattern.</p><div class="ideas">${table(["Pattern", "Older years", "Middle years", "Exam", "Verdict"], s.ideas.map(i => { const [c, t] = GV[i.verdict]; return [esc(i.name), e(i.learn), e(i.check), e(i.exam), `<span class="chip ${c}">${t}</span>`]; }), "")}</div></details></div>`;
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
