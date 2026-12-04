#!/usr/bin/env python3
"""BTC Ledger bot: slow-trend follower with a wide trailing stop.

Strategy (see STRATEGY.md for the full write-up):
  * Long-only in ETH / SOL / RAY quoted in BTC; cash is BTC itself.
  * Enter one asset at a time, 33% of total holdings each, when its 8-candle
    (2h) log-return tops +1.2%, its 32-candle (8h) log-return is positive,
    and its close sits above its 24-candle simple moving average.
  * Exit the whole position when the 32-candle log-return turns below -1%
    or the close falls 5% under the highest close since entry (trailing stop).
  * Never trade on noise: no signal, no trade. A late-window fallback makes
    one small (20%) trade if nothing has filled by step 240, so the entry
    always clears the competition's minimum-trade bar.

Protocol: one JSON candle line in per line on stdin, exactly one JSON
decision line out per line on stdout, flushed at once. Standard library
only, fully deterministic (no randomness, no clock, fixed asset order).
Balances are tracked with the same integer arithmetic the grader uses, so
a buy is only sent when the BTC balance can cover it.
"""

import json
import math
import sys

STEP_MS = 15 * 60_000
PBTC = 10 ** 12

FAST_N = 8        # 2h momentum window (candles)
SLOW_N = 32       # 8h momentum window (candles)
SMA_N = 24        # 6h moving-average window (candles)
ENTER_FAST = 0.012    # fast log-return must top +1.2%
EXIT_SLOW = -0.01     # slow log-return below -1% exits
TRAIL = 0.05          # 5% trailing stop under the peak close since entry
BUY_PCT = 33
FALLBACK_STEP = 240   # step index after which the min-trade fallback may fire
FALLBACK_PCT = 20
FALLBACK_FAST = 0.003

ASSETS = ("ETH", "SOL", "RAY")
HOLD = {"action": "hold"}


class AssetState:
    __slots__ = ("closes", "logs", "held", "pending", "peak", "trades")

    def __init__(self):
        self.closes = []   # int closes, pBTC per unit
        self.logs = []     # log closes (float, deterministic)
        self.held = False
        self.pending = None  # (side, t) of the order decided on the last line
        self.peak = 0.0      # highest log close since entry
        self.trades = 0      # filled trades counted for this asset


class Bot:
    def __init__(self):
        self.assets = {a: AssetState() for a in ASSETS}
        self.btc = PBTC            # BTC balance, pBTC
        self.qty = {a: 0 for a in ASSETS}   # holdings, 1e-12 units
        self.latest = {}           # asset -> latest int close
        self.waiting_buys = []     # (asset, spend_pbtc, t) not yet filled
        self.waiting_sells = []    # (asset, qty, t) not yet filled
        self.step = 0              # steps seen (counted on ETH lines)
        self.filled_trades = 0

    def equity(self):
        e = self.btc
        for a in ASSETS:
            q = self.qty[a]
            if q:
                e += (q * self.latest[a]) // PBTC
        return e

    def _fill_pending(self, asset, t, open_price):
        """Orders decided on this asset's previous line fill at this candle's
        open, but only when this line is exactly one step later."""
        remaining_buys = []
        for (a, spend, pt) in self.waiting_buys:
            if a != asset:
                remaining_buys.append((a, spend, pt))
                continue
            if t != pt + STEP_MS:
                # No candle at the next step: the order was rejected.
                continue
            q = ((spend * 9970 // 10000) * PBTC) // open_price
            if q:
                self.btc -= spend
                self.qty[a] += q
                self.filled_trades += 1
                self.assets[a].trades += 1
        self.waiting_buys = remaining_buys
        remaining_sells = []
        for (a, q, pt) in self.waiting_sells:
            if a != asset:
                remaining_sells.append((a, q, pt))
                continue
            if t != pt + STEP_MS:
                # No candle at the next step: the order was rejected.
                continue
            gross = (q * open_price) // PBTC
            self.btc += gross * 9970 // 10000
            self.qty[a] -= q
            self.filled_trades += 1
            self.assets[a].trades += 1
        self.waiting_sells = remaining_sells

    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t, open_s, close_s = c.get("asset"), c.get("t"), c.get("open"), c.get("close")
        if asset not in self.assets or type(t) is not int:
            return HOLD
        if not (isinstance(open_s, str) and open_s.isascii() and open_s.isdigit()
                and isinstance(close_s, str) and close_s.isascii() and close_s.isdigit()):
            return HOLD
        if len(open_s) > 20 or len(close_s) > 20:
            return HOLD
        open_price, close_price = int(open_s), int(close_s)
        if open_price <= 0 or close_price <= 0:
            return HOLD

        st = self.assets[asset]
        if asset == "ETH":
            self.step += 1
        # A pending order from this asset's last line fills at this open.
        if st.pending is not None:
            if t == st.pending[1] + STEP_MS:
                st.held = st.pending[0] == "buy"
                if st.held:
                    st.peak = math.log(close_price)
            st.pending = None
        self._fill_pending(asset, t, open_price)
        self.latest[asset] = close_price
        st.closes.append(close_price)
        log_close = math.log(close_price)
        st.logs.append(log_close)
        if st.held and log_close > st.peak:
            st.peak = log_close

        logs = st.logs
        if len(logs) <= SLOW_N:
            return HOLD
        fast_ret = logs[-1] - logs[-1 - FAST_N]
        slow_ret = logs[-1] - logs[-1 - SLOW_N]
        closes = st.closes
        sma = sum(closes[-SMA_N:]) / SMA_N

        if not st.held:
            if fast_ret > ENTER_FAST and slow_ret > 0 and close_price > sma:
                return self._buy(asset, t, BUY_PCT)
            # Min-trade fallback: late in the window, still no filled trade
            # anywhere, and this asset is at least mildly up: take a small
            # position so the entry clears the one-trade bar.
            if (self.filled_trades == 0 and self.step >= FALLBACK_STEP
                    and fast_ret > FALLBACK_FAST and slow_ret > 0):
                return self._buy(asset, t, FALLBACK_PCT)
            return HOLD
        # Held: exit on trend reversal or on the trailing stop.
        if slow_ret < EXIT_SLOW or log_close < st.peak - TRAIL:
            return self._sell(asset, t)
        return HOLD

    def _buy(self, asset, t, pct):
        st = self.assets[asset]
        waiting = sum(spend for (_, spend, _) in self.waiting_buys)
        room = self.btc - waiting
        want = (self.equity() * pct) // 100
        if want <= 0 or want > room:
            # A smaller trade may still fit: fall back to the 20% minimum
            # rather than skipping the signal entirely.
            if pct == BUY_PCT:
                small = (self.equity() * 20) // 100
                if small > 0 and small <= room:
                    return self._buy(asset, t, 20)
            return HOLD
        st.pending = ("buy", t)
        self.waiting_buys.append((asset, want, t))
        return {"action": "buy", "pct": pct}

    def _sell(self, asset, t):
        st = self.assets[asset]
        selling = sum(q for (a, q, _) in self.waiting_sells if a == asset)
        left = self.qty[asset] - selling
        if left <= 0:
            # Position not filled yet (buy still waiting): nothing to sell,
            # but mark the intent so a later fill does not strand us long.
            # We simply hold; the trailing-stop check will fire again next
            # candle, after the buy has filled.
            return HOLD
        st.pending = ("sell", t)
        want = (self.equity() * 100) // 100
        q = (want * PBTC) // self.latest[asset]
        self.waiting_sells.append((asset, min(q, left), t))
        return {"action": "sell", "pct": 100}


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


main()
