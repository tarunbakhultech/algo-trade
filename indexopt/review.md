# indexopt weekly review, 2026-12-19

Closed paper trades: 11, win rate 27.3%, P&L -5259.58 INR, avg R -0.336

## No changes applied

## Notes
- filters: only 11 closed trades, need 20 before filters are learned
- tuning: train 21 sessions / test 9; best train avgR -0.018; test avgR best -0.374 vs current -0.064; rejected (did not beat current out-of-sample)

## By symbol

| key | trades | win % | P&L | avg R |
|---|---|---|---|---|
| BANKNIFTY | 4 | 0.0 | -3617.15 | -0.758 |
| NIFTY | 4 | 50.0 | 80.99 | 0.252 |
| SENSEX | 3 | 33.3 | -1723.42 | -0.557 |

## By hour

| key | trades | win % | P&L | avg R |
|---|---|---|---|---|
| 10 | 1 | 0.0 | -510.63 | -0.339 |
| 11 | 1 | 0.0 | -2163.36 | -1.338 |
| 12 | 3 | 0.0 | -2159.48 | -0.768 |
| 13 | 3 | 66.7 | 1325.62 | 0.395 |
| 9 | 3 | 33.3 | -1751.75 | -0.301 |

## By exit reason

| key | trades | win % | P&L | avg R |
|---|---|---|---|---|
| stop | 8 | 12.5 | -7035.70 | -0.730 |
| target | 3 | 66.7 | 1776.12 | 0.714 |
