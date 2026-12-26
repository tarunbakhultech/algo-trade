# TarunAlgo

*(repository name: algo-trade)*

Automated **paper** (demo money) day trading for India: NIFTY, BANKNIFTY and
SENSEX options plus 20 large NSE stocks. Runs on GitHub Actions with a Vercel
dashboard. Built to measure a strategy before any real money is involved.

> **Paper only.** Fills are simulated on live Upstox prices with Indian charges.
> The one piece of real-order code, `invest/groww.py`, refuses to send anything until
> it is switched on in two places and is not connected to the bot yet. Nothing here promises profit.

| market | trades | data |
|---|---|---|
| `indexopt` | ATM CE/PE on the three indices | Upstox candles, option chain and India VIX |
| `india` | 20 NSE stocks, intraday | Upstox candles |

Both share one Rs 2 lakh pool. Session: NSE 09:15-15:30 IST.

## Auto Investor (`invest/`, the "Groww" tab)

A second paper account (Rs 20,000 plus monthly top-ups) that holds NSE stocks for weeks.

* `invest.yml`, every evening: reads all ~2,450 NSE stocks, ranks them by chart, company
  numbers and news, and writes tomorrow's plan and the IPO list (`data` branch, `invest/`).
* `india.yml`, market hours: buys and sells from that plan every minute and guards the stop losses.
* MTF: the bot borrows by itself, at most half of the own money, for a strong share while the
  market is above its 200-day average, and closes it after 20 sessions (`rules.quick`; null = never).
* When a good share does not fit in the money, the tab says how much to add for it.
* Auto Buy / Auto Sell ON: no question asked. OFF: a card in the Groww tab waits for a yes.
  Stop losses always work. A tap opens a prefilled GitHub issue
  ("bot auto_buy off"); the bot obeys only issues the owner submitted himself (`invest/control.py`).
* `invest-research.yml` (`study`): the 11-year backtest the rules in `config/invest.json` come from.

## Layout

```
core/            market-agnostic engine (stdlib Python, no pip installs)
  strategy.py    entries: opening-range breakout, Donchian breakout (long + optional short)
  exits.py       stop, target, trailing stop, max hold, end-of-day flatten
  risk.py        position sizing + daily loss limit, max positions, losing-streak halt
  timemachine.py Monte Carlo odds of target-before-stop (logged on every trade)
  engine.py      one tick: exits bar by bar, new entries, mark to market, journal
  backtest.py    same rules replayed over history
  learn.py       weekly review: filters + parameter tuning, applied only if out-of-sample better
  smc.py         BOS/CHoCH, order blocks, fair value gaps, liquidity, premium/discount
  features.py    every chart fact at the moment of a signal (same code in study and live)
  history.py     5-minute candles since 2022 (Actions cache only, never in the repo)
  study.py       every setup on all history, and the yearly replay of the real book
  proof.py       which setups and ideas really held up (learn / check / exam years)
  playbook.py    turns a passed study into live paper rules
  team.py        the "team" view on the dashboard
  store.py       JSON state + trade journal per market
  summary.py     stats for the dashboard
markets/india, markets/indexopt   Upstox data + simulated fills
config/markets/  symbols, capital, strategy params per market
dashboard/       Vercel site: equity curve, P&L, win rate, trades per market
scripts/run.py   tick | loop | review | backtest | verify | study | book
vendor/day-trader-skill/  the original 11 Claude skills (MIT), unchanged
```

## How it runs (laptop off)

* `india.yml`: the whole session, options every minute, stocks after every 5-minute candle.
* `lab.yml`: after each close, the walk-forward Strategy Lab and the nightly audit.
* `study.yml`: Saturday 13:30 IST, the trainer (below).
* `review.yml`: Saturday 09:30 IST, the learning review. `verify.yml`: keys and data before the open.
* State and the journal live on the **`data` branch**; the dashboard reads `india.json`, `session.json` and `train.json` from the **`live` branch** (one commit, replaced every minute). `dashboard/data/india.json` is a daily backup.

## The trainer and the playbook

Every Saturday each setup is replayed on all 5-minute candles since 2022 with
charges, slippage and time decay. The last 12 months are the exam and are not used
for choosing. Ideas (SMC, trend, time of day, candle quality...) that helped in
every earlier year become the confluence list; a setup trades only when enough of
them agree. The whole book is then replayed in rupees, and the playbook goes live
on paper only if every condition in `core/playbook.py: approve` holds. The size is
the largest whose worst earlier year stayed within 15%. An approval older than 16
days, drops the bot back to the
Strategy Lab. If no setup at all survived (the 20 stocks, Dec 2026: 8 lakh signals, none), the market only watches.

Known limits: option prices in the study are modelled from India VIX, and the exit
plan and the size ladder were designed while looking at these same years, so
expect less than the replay shows.

Risk order, strongest first: hard stop at 12% below the best level (only the owner
restarts it, by setting `all_time_peak` in both state files to the current equity), circuit breaker at 6%,
daily loss limit 2%, news pause, Claude's veto, then the strategy.

## The TarunAlgo brain (`core/brain.py`)

Every run, before looking for entries, the bot:

1. **Reads the mood** of each symbol from its last ~2 hours of 5-minute bars:
   *trend* (efficiency ratio >= 0.35), *range*, *volatile* (candles 1.8x their
   usual size) or *choppy* (efficiency ratio < 0.12). The majority is the
   market's mood, shown on the dashboard.
2. **Adapts the plan**: choppy = no trade; trend = 3R target + trailing stop
   (let winners run); range = 1.5R target, no trail (quick profit); volatile =
   half risk, wider stop.
3. **Sizes risk dynamically**, only ever downwards from 0.5% per trade: x0.5
   after a weak last 10 trades, x0.5 / x0.25 at 5% / 10% drawdown, x0.5 once
   the weekly goal is reached.
4. **Manages the day**: normal day stops new entries at +1% ("profit done");
   a trend day keeps going but stops if it gives back half of the day's peak;
   every day stops at -2%.
5. **Keeps stops sensible**: a minimum stop distance (% of price and a
   multiple of the spread) so spread and charges stay a small part of the risk.

The **weekly goal** (`brain.weekly_goal_pct`, 10% by default as requested) is
tracked and shown, but it can only make the bot more careful. It never
raises risk to catch up; that is how accounts get wiped out.

The weekly review (`core/learn.py`) also learns per mood and direction:
it can switch off a mood or the short side if that keeps losing, and tunes
the stop settings, applying a change only when it also wins out-of-sample.

## AI brain (`core/claude_brain.py`)

The AI is Claude when `ANTHROPIC_API_KEY` is set, else Gemini's free tier with
`GEMINI_API_KEY` (also the stand-in when Claude has no credit). It sits on top of
the rules above and can only make the bot more careful:

| when | model | what it may do |
|---|---|---|
| before the open | Sonnet | day plan: normal, half risk, or no trade |
| big headline, index shock, VIX jump | Haiku | pause new entries for up to 60 min |
| just before a trade the rules already approved | Sonnet | take or skip; stop and target inside fixed limits (stop at least 1 ATR, target 1.2R-3R) |
| after the close | Sonnet | review, notes, up to 3 experiments for the backtest |

It cannot open a trade the rules did not find, raise risk, or bypass the loss
limits, circuit breaker or Strategy Lab. `config/claude.json` holds the caps
(22 live + 3 nightly calls a day, Rs 1,400 a month by our own estimate). Without a key, or when
a cap is hit, the rules run alone.

Keys are read only from the environment: add the repository secret
`GEMINI_API_KEY` or `ANTHROPIC_API_KEY` (Settings > Secrets and variables > Actions). Never commit it.

`core/nightly.py` backtests experiments every night and adopts one only if it
helped in at least 2 of 3 older time blocks and in the newest one, at most once
in 5 days. `core/traffic.py` is the red / yellow / green signal: green needs
100+ paper trades, profit factor above 1.5, drawdown under 5% and a passed
walk-forward test, and it falls back when results get worse. It is advice only;
there is no real-money order path.

## The learning loop

Every closed trade is logged with its features (setup, side, hour, volume
multiple, ATR %, gap, RSI, trend, distance from VWAP, Time Machine odds).
Every Saturday `learn.py`:

1. Looks for symbols, hours and volume thresholds that lost money in the
   oldest 70% of trades, and applies a filter **only if it also lost** in the
   newest 30%.
2. Backtests a small grid of parameters on older sessions and applies the
   winner **only if it also beats the current parameters on newer sessions**.

Accepted changes go to `data/<market>/params.json` with a version number;
everything is logged in `learning_log.jsonl`, `review.md` and the dashboard.

## Keys

The Upstox key (and an old, unused Alpaca key) is committed in `config/keys.json` on the owner's
request. **The repository is public now, so treat those keys as exposed**:
rotate them, put the new ones in GitHub Actions secrets with the same names
(`UPSTOX_ACCESS_TOKEN`; secrets win over the file) and empty the file. The Upstox extended token only reads market data.

The dashboard reads the private `data` branch with a read-only GitHub token
set as `GITHUB_TOKEN` in the Vercel project's environment variables.

## Local use

```bash
cp .env.example .env   # fill in, then: set -a; . ./.env; set +a
python3 scripts/run.py verify all
python3 scripts/run.py tick india
python3 scripts/run.py backtest indexopt --days 20
python3 scripts/run.py review india
cd tests && python3 -m unittest -v test_core test_claude test_playbook
```

## Credits

Adapted from [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill)
by Jake Schincariol (MIT). See `NOTICE.md` and `LICENSE`.
