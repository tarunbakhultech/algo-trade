# algo-trade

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

* `.github/workflows/india.yml`, `us.yml`, `forex.yml`: every 30 min during the
  session a job starts that ticks **once a minute** for ~34 min. Exits walk
  every 5-minute bar, so a late run still exits at the real stop/target price.
* `review.yml`: Saturday 09:30 IST, the learning review for each market.
* `verify.yml`: each weekday before the NSE open, checks keys and data.
* State and the trade journal live on the **`data` branch** (one folder per
  market: `state.json`, `trades.jsonl`, `equity.jsonl`, `params.json`,
  `summary.json`, `review.md`). The dashboard reads `summary.json` from there.

Public repo = unlimited free Actions minutes. (Private repos get 2,000
min/month, which is not enough for minute ticks; switch the crons to a single
`tick` every 15 min if you ever make it private.)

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

## Secrets (never in the repo)

Repository secrets: `UPSTOX_ACCESS_TOKEN`, `ALPACA_API_KEY`,
`ALPACA_API_SECRET`. See `.env.example`. The Upstox extended token is read-only
market data, which is all this repo needs.

## Local use

```bash
cp .env.example .env   # fill in, then: set -a; . ./.env; set +a
python3 scripts/run.py verify all
python3 scripts/run.py tick india
python3 scripts/run.py backtest us --days 20
python3 scripts/run.py review forex
cd tests && python3 -m unittest -v test_core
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
