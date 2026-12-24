# TarunAlgo

*(repository name: algo-trade)*

Fully automated **paper** (demo money) day-trading bot for three markets,
running free on GitHub Actions with a Vercel dashboard. Built to measure how
accurate a strategy is before any real money is involved.

> **Paper only.** There is no live-money order path in this repo. India and
> forex fills are simulated on live data; US orders go to the **Alpaca paper**
> account and the live Alpaca endpoint is refused in code. Paper results do
> not predict real returns, and nothing here promises profit.

| market | data | orders | session |
|---|---|---|---|
| `india` | Upstox API v3 candles (your token) | simulated, Upstox intraday charges modelled | NSE 09:15-15:30 IST |
| `us` | Alpaca IEX feed | **Alpaca paper** bracket orders (stop + target live on Alpaca) | NYSE, Alpaca calendar |
| `forex` | Yahoo Finance (EURUSD=X ...) | simulated, spread per pair modelled | 06:00-20:00 UTC Mon-Fri |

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
  store.py       JSON state + trade journal per market
  summary.py     stats for the dashboard
markets/india    Upstox data + simulated fills
markets/us       Alpaca paper broker + data (Yahoo fallback)
markets/forex    Yahoo data + simulated fills; mt5_adapter.py (optional, Windows, demo only)
config/markets/  symbols, capital, strategy params per market
dashboard/       Vercel site: equity curve, P&L, win rate, trades per market
scripts/run.py   tick | loop | review | backtest | verify
vendor/day-trader-skill/  the original 11 Claude skills (MIT), unchanged
```

## How it runs (laptop off)

* `.github/workflows/india.yml`, `us.yml`, `forex.yml`: one tick every 15 min
  during the session (forex hourly). Exits walk every 5-minute bar since the
  last run, so a late run still exits at the real stop/target price; US
  stops/targets live on Alpaca's servers.
* `review.yml`: Saturday 09:30 IST, the learning review for each market.
* `verify.yml`: each weekday before the NSE open, checks keys and data.
* State and the trade journal live on the **`data` branch** (one folder per
  market: `state.json`, `trades.jsonl`, `equity.jsonl`, `params.json`,
  `summary.json`, `review.md`). The dashboard reads `summary.json` from there.

The repo is private (keys live in `config/keys.json` on the owner's request), so each market runs one tick every 15 min (forex hourly) to stay inside the free 2,000 Actions min/month.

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

## Claude brain (India only, `core/claude_brain.py`)

Claude sits on top of the rules above and can only make the bot more careful:

| when | model | what it may do |
|---|---|---|
| before the open | Sonnet | day plan: normal, half risk, or no trade |
| big headline, index shock, VIX jump | Haiku | pause new entries for up to 60 min |
| just before a trade the rules already approved | Sonnet | take or skip; stop and target inside fixed limits (stop at least 1 ATR, target 1.2R-3R) |
| after the close | Sonnet | review, notes, up to 3 experiments for the backtest |

It cannot open a trade the rules did not find, raise risk, or bypass the loss
limits, circuit breaker or Strategy Lab. `config/claude.json` holds the caps
(25 calls a day, Rs 1,400 a month by our own estimate). Without a key, or when
a cap is hit, the rules run alone.

The key is read only from the environment: add the repository secret
`ANTHROPIC_API_KEY` (Settings > Secrets and variables > Actions). Never commit it.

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

The Upstox and Alpaca keys are committed in `config/keys.json` on the owner's
request. **The repository is public now, so treat those keys as exposed**:
rotate them, put the new ones in GitHub Actions secrets with the same names
(`UPSTOX_ACCESS_TOKEN`, `ALPACA_API_KEY`, `ALPACA_API_SECRET`; secrets win over
the file) and empty the file. The Upstox extended token only reads market data.

The dashboard reads the private `data` branch with a read-only GitHub token
set as `GITHUB_TOKEN` in the Vercel project's environment variables.

## Local use

```bash
cp .env.example .env   # fill in, then: set -a; . ./.env; set +a
python3 scripts/run.py verify all
python3 scripts/run.py tick india
python3 scripts/run.py backtest us --days 20
python3 scripts/run.py review forex
cd tests && python3 -m unittest -v test_core test_claude
```

## Forex: what about OANDA / MT5?

OANDA does not open accounts for Indian residents, so forex runs on our own
paper engine. `markets/forex/mt5_adapter.py` can later route to a free
MetaQuotes-Demo account (needs Windows + the MT5 terminal; refuses non-demo
accounts). For real-money currency trading from India the legal route is NSE
currency futures (USDINR, EURINR...) through Upstox; not wired in.

## Credits

Adapted from [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill)
by Jake Schincariol (MIT). See `NOTICE.md` and `LICENSE`.
