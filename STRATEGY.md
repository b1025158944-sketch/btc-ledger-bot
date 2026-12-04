# Strategy: slow-trend follower with a wide trailing stop

## The game in one paragraph

The bot starts with 1 BTC of paper money and trades ETH, SOL and RAY
against BTC on 15-minute candles. Every trade pays 0.3% and must be at
least 20% of total holdings, fills happen at the *next* candle's open, and
the score is `final BTC × (1 − worst drawdown)`. Two facts drive every
choice below:

1. **Fees punish churn.** A round trip costs 0.6%. The kit's momentum
   baseline answers every candle and makes 440 trades on the practice
   window; it finishes at 0.79 BTC. Any strategy that trades on 15-minute
   noise loses to fees.
2. **The drawdown multiplies the score.** Holding a position through a
   5% dip costs 5% of the score even if the price recovers. So positions
   need an exit that cuts losers, and entries need confirmation that the
   move is a trend, not a wiggle.

## How the bot decides

Per asset, independently, on each closed candle (all prices are exact
integers in pBTC; signals use log-closes):

- **Enter** — buy 33% of total holdings when *all three* hold:
  - the 8-candle (2h) log-return is above **+1.2%**,
  - the 32-candle (8h) log-return is **positive**,
  - the close is above its **24-candle simple moving average**.
  One position per asset; at most three positions, ~99% invested at most.
- **Exit** — sell 100% of the position when *either* holds:
  - the 32-candle log-return falls below **−1%** (trend reversal), or
  - the close falls **5%** below the highest close since entry (trailing
    stop, tracked from the fill candle onward).
- **Otherwise hold.** No signal, no trade — most candles are holds.

Two safety nets:

- **Affordability.** The bot tracks its own BTC balance, quantities and
  pending orders with the same integer arithmetic the grader uses, and
  only sends a buy the balance can cover. If a 33% buy does not fit, it
  tries the 20% minimum instead of skipping the signal.
- **Minimum-trade fallback.** If nothing has filled by step 240 and an
  asset is at least mildly up (8-candle return above +0.3%, 32-candle
  return positive), the bot takes one small 20% position, so the entry
  always clears the competition's one-filled-trade bar.

## Why these numbers

They sit in the middle of a broad plateau, not on a tuned peak. On the
practice window (Dec 1–4, 288 steps) a grid over entry thresholds
(0.5–2%), slow windows (24–144 candles), exit thresholds (−0.5% to −1%)
and trailing stops (2–5%) scores 1.044–1.053 throughout; the chosen
point scores 1.0528. The parameters are deliberately slow: 15-minute
returns in the practice data show no usable autocorrelation at lags
1–32, so fast signals are noise, while the 8-hour trend is where the
money is.

## Practice-window results (house engine, exact replay)

| Entry | Score | Final BTC | Worst drawdown | Trades |
|---|---|---|---|---|
| This bot | **1.0528** | 1.0737 | 1.95% | 9 |
| Buy 33% of each asset at step 0, hold (ceiling) | 1.0544 | 1.0809 | 2.45% | 3 |
| Kit momentum baseline | 0.6209 | 0.7880 | 21.20% | 440 |
| Kit hold baseline | 1.0000 | 1.0000 | 0.00% | 0 |

## Robustness (same bot, other windows)

- **Inverted practice window** (every return sign-flipped — a downtrend
  stress test): score 0.949, final 0.977 BTC, drawdown 2.84%, 6 trades.
  The exits work: it gives back ~2.5% where buy-and-hold gives back ~9%.
- **First / second half** of the practice window: 0.985 / 1.056.
- **Return-reshuffled windows** (same volatility, random order, 5 seeds):
  scores 0.947–1.020, never a blow-up. Downside is bounded; upside
  follows the trend.

## Determinism and limits

No randomness, no wall clock, no network, no dict-order dependence
(assets are always processed in the fixed order ETH, SOL, RAY). Every
line is answered with exactly one decision; malformed lines are answered
`hold`. The bot runs in well under a second on the 864-line practice
window and exits immediately at end of input.
