# indexopt weekly review, 2026-12-05

Closed paper trades: 16, win rate 50.0%, P&L -14038.97 INR, avg R -0.315

## No changes applied

## Notes
- filters: only 16 closed trades, need 20 before filters are learned
- tuning: train 21 sessions / test 9; best train avgR -0.047; test avgR best -0.299 vs current -0.458; rejected (did not beat current out-of-sample)

## By symbol

| key | trades | win % | P&L | avg R |
|---|---|---|---|---|
| BANKNIFTY | 5 | 20.0 | -13125.01 | -1.112 |
| NIFTY | 6 | 66.7 | 32.64 | 0.180 |
| SENSEX | 5 | 60.0 | -946.60 | -0.112 |

## By hour

| key | trades | win % | P&L | avg R |
|---|---|---|---|---|
| 10 | 3 | 0.0 | -13463.07 | -1.881 |
| 11 | 3 | 66.7 | -1454.25 | -0.394 |
| 12 | 4 | 50.0 | 46.47 | 0.081 |
| 9 | 6 | 66.7 | 831.88 | 0.243 |

## By exit reason

| key | trades | win % | P&L | avg R |
|---|---|---|---|---|
| partial | 4 | 100.0 | 2471.73 | 0.567 |
| stop | 10 | 20.0 | -20420.60 | -0.954 |
| target | 2 | 100.0 | 3909.90 | 1.117 |
