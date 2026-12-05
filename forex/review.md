# forex weekly review, 2026-12-05

Closed paper trades: 6, win rate 16.7%, P&L -1915.37 USD, avg R -1.782

## Changes applied
- params min_stop_pct=0.12

## Notes
- filters: only 6 closed trades, need 20 before filters are learned
- tuning: train 42 sessions / test 18; best train avgR 0.307; test avgR best 0.094 vs current 0.041; ACCEPTED

## By symbol

| key | trades | win % | P&L | avg R |
|---|---|---|---|---|
| AUDUSD=X | 1 | 0.0 | -1687.37 | -9.226 |
| EURUSD=X | 1 | 0.0 | -101.15 | -0.556 |
| GBPUSD=X | 2 | 50.0 | 275.11 | 0.648 |
| USDCAD=X | 1 | 0.0 | -123.84 | -1.094 |
| USDCHF=X | 1 | 0.0 | -278.13 | -1.108 |

## By hour

| key | trades | win % | P&L | avg R |
|---|---|---|---|---|
| 11 | 2 | 50.0 | -1395.95 | -3.921 |
| 7 | 3 | 0.0 | -395.58 | -0.585 |
| 8 | 1 | 0.0 | -123.84 | -1.094 |

## By exit reason

| key | trades | win % | P&L | avg R |
|---|---|---|---|---|
| stop | 3 | 0.0 | -2089.33 | -3.810 |
| time | 3 | 33.3 | 173.97 | 0.246 |
