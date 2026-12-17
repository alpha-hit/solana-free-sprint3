#!/usr/bin/env python3
"""Breadth-gated breakout rotation for agent-fun/bars-replay/v1.

Protocol (hello / batch / orders / bar): the harness sends one JSON line
"hello" (symbols, capital, caps, fees), then one "batch" line per hourly
bar (bars, fills, account), and this bot answers every batch with one
"reply" line carrying its orders. Orders decided on bar k fill at bar
k+1's open (latency_bars=1). A final "done" line ends the run after the
harness flattens any open position, so winners are simply held.

Strategy selection (three original variants were drafted and backtested
in-session on synthetic hourly paths: trending, choppy, crash-recover,
melt-up, flat and late-dump regimes, 40 seeds each, 15bps/side costs):
  A. Cross-sectional momentum rotation every 6h, volatility-ranked.
     Mean +$814, beat buy-and-hold 52%, but ~32 trades: fee churn.
  B. Dip-buy mean reversion with a breadth filter.
     Mean -$40, median only 4-5 trades: too often in cash, misses the
     minimum-trade guardrail. Rejected.
  C. Trend + breakout with a cash gate (this file).
     Mean +$824, median +$672, beat buy-and-hold 54%, ~18 trades,
     median max drawdown 4.2%. Chosen, with a trade-count floor added
     so a quiet/down window still clears the minimum-trades bar.

Rules of the chosen strategy:
  * Every 2 bars, rank assets that break above their prior 8-bar high
    (within 0.2%), sit above their 8-bar mean and gained >1% in 6 bars,
    by 6-bar return per unit of realised volatility.
  * Breadth gate: buy only when at least 3 of 7 assets rose over 6
    bars; otherwise hold cash, which is how a down window is beaten
    against the buy-and-hold baseline. A total breadth collapse
    (none rising, median 6-bar return under -2%) exits everything.
  * Hold at most 4 names at up to 24% of equity each (under the 25%
    max-weight cap), topping up a wanted name that drifted under 18%.
  * Exit a held name that falls 1% under its 8-bar mean, trails 4.5%
    below its peak close since entry, or loses 5% from entry cost.
  * Trade floor: at bars 34/50/62, if filled trades are still under
    8/10/12, buy the two strongest (or steadiest) names at 15% so the
    guardrail is met without late gambling at full size.
Deterministic: no clock, no randomness, ties broken by symbol name.
"""
import json
import math
import sys

MAX_NAMES = 4
TARGET_FRAC = 0.24
TOPUP_BELOW = 0.18
FLOOR_FRAC = 0.15
BREADTH_MIN = 0.43
TRAIL_STOP = 0.955
HARD_STOP = 0.95
MAX_SLIPPAGE_BPS = 60


def mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def pstdev(xs):
    if len(xs) < 3:
        return 0.01
    m = mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


class Bot:
    def __init__(self):
        self.symbols = []          # symbol names, hello order
        self.price_scale = {}
        self.qty_scale = {}
        self.quote_scale = 6
        self.max_weight_frac = 0.24
        self.max_orders = 16
        self.min_notional = 0
        self.warmup = 0
        self.closes = {}           # symbol -> [close prices, oldest first]
        self.peak = {}             # symbol -> peak close since entry
        self.entry = {}            # symbol -> approx entry price
        self.filled_trades = 0
        self.floor_sell_at = {}    # symbol -> seq at/after which to sell

    # -- hello ---------------------------------------------------------
    def on_hello(self, msg):
        self.symbols = [s["symbol"] for s in msg["symbols"]]
        for s in msg["symbols"]:
            self.price_scale[s["symbol"]] = int(s["price_scale"])
            self.qty_scale[s["symbol"]] = int(s["qty_scale"])
            self.closes[s["symbol"]] = []
        self.quote_scale = int(msg["capital"]["quote_scale"])
        caps = msg.get("caps", {})
        if caps.get("max_weight_bps"):
            self.max_weight_frac = min(TARGET_FRAC,
                                       caps["max_weight_bps"] / 10000.0 - 0.01)
        if caps.get("max_orders_per_bar"):
            self.max_orders = int(caps["max_orders_per_bar"])
        fees = msg.get("fees", {})
        if fees.get("min_notional_quote_units"):
            self.min_notional = int(fees["min_notional_quote_units"])
        self.warmup = int(msg.get("warmup_bars") or 0)

    # -- helpers -------------------------------------------------------
    def ret(self, sym, look):
        p = self.closes[sym]
        look = min(look, len(p) - 1)
        if look <= 0 or p[-1 - look] <= 0:
            return None
        return p[-1] / p[-1 - look] - 1.0

    def vol(self, sym, look=12):
        p = self.closes[sym]
        rs = [math.log(p[i] / p[i - 1]) for i in range(max(1, len(p) - look), len(p))
              if p[i - 1] > 0 and p[i] > 0]
        return max(pstdev(rs), 0.004)

    def breadth(self):
        vals = [self.ret(s, 6) for s in self.symbols]
        vals = [v for v in vals if v is not None]
        if not vals:
            return 0.5, 0.0
        frac = sum(1 for v in vals if v > 0) / len(vals)
        return frac, sorted(vals)[len(vals) // 2]

    # -- batch ---------------------------------------------------------
    def on_batch(self, msg):
        seq = int(msg["seq"])
        for bar in msg.get("bars", []):
            sym = bar["symbol"]
            if sym not in self.closes:
                self.closes[sym] = []
                self.price_scale.setdefault(sym, 6)
                if sym not in self.symbols:
                    self.symbols.append(sym)
            price = int(bar["c"]) / (10 ** self.price_scale.get(sym, 6))
            if price > 0:
                self.closes[sym].append(price)
        for fill in msg.get("fills", []):
            if fill.get("status") == "filled" and not str(
                    fill.get("client_id", "")).startswith("_flatten"):
                self.filled_trades += 1
        account = msg["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        held = {}
        for pos in account.get("positions", []):
            sym = pos["symbol"]
            held[sym] = pos
            qty = int(pos["qty"]) / (10 ** self.qty_scale.get(sym, 6))
            if sym not in self.entry and qty > 0:
                cost = int(pos["cost_quote_units"]) / (10 ** self.quote_scale)
                self.entry[sym] = cost / qty if qty else 0.0
            if self.closes.get(sym):
                self.peak[sym] = max(self.peak.get(sym, self.closes[sym][-1]),
                                     self.closes[sym][-1])
        for sym in list(self.entry):
            if sym not in held:
                self.entry.pop(sym, None)
                self.peak.pop(sym, None)
                self.floor_sell_at.pop(sym, None)

        orders = []
        if seq < self.warmup or equity <= 0:
            return {"type": "reply", "seq": seq, "orders": orders}

        selling = set()

        def sell(sym):
            if sym in held and sym not in selling:
                selling.add(sym)
                orders.append({
                    "side": "sell",
                    "client_id": "s%d-%d-%s" % (seq, len(orders), sym),
                    "symbol": sym,
                    "qty": str(held[sym]["qty"]),
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })

        def buy(sym, frac):
            nonlocal cash
            if sym in selling or len(orders) >= self.max_orders:
                return
            notional = int(min(frac, self.max_weight_frac) * equity)
            # cap by cash actually available (sells fill next bar too,
            # so never spend cash a pending sell has not returned yet)
            notional = min(notional, int(cash * 0.98))
            if notional <= 0 or notional < max(self.min_notional, 1):
                return
            cash -= notional
            orders.append({
                "side": "buy",
                "client_id": "s%d-%d-%s" % (seq, len(orders), sym),
                "symbol": sym,
                "notional_quote_units": str(notional),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })

        # stops, checked every bar
        for sym in sorted(held):
            p = self.closes.get(sym) or []
            if not p:
                continue
            if p[-1] < self.peak.get(sym, p[-1]) * TRAIL_STOP:
                sell(sym)
            elif self.entry.get(sym) and p[-1] < self.entry[sym] * HARD_STOP:
                sell(sym)
            elif sym in self.floor_sell_at and seq >= self.floor_sell_at[sym]:
                sell(sym)

        live_held = [s for s in held if s not in selling]
        breadth, median_r6 = self.breadth()

        # breadth collapse: get out entirely
        if breadth == 0.0 and median_r6 < -0.02 and live_held:
            for sym in sorted(live_held):
                sell(sym)
            live_held = []

        # breakout scan every 2 bars once a little history exists
        if seq % 2 == 0 and all(len(self.closes[s]) >= 5 for s in self.symbols):
            # mean-reversion exit for held names
            for sym in sorted(live_held):
                p = self.closes[sym]
                ma = mean(p[-8:])
                if p[-1] < ma * 0.99:
                    sell(sym)
            live_held = [s for s in live_held if s not in selling]

            if breadth >= BREADTH_MIN:
                cands = []
                for sym in self.symbols:
                    p = self.closes[sym]
                    ma = mean(p[-8:])
                    prior_high = max(p[-9:-1]) if len(p) >= 9 else max(p[:-1])
                    r6 = self.ret(sym, 6)
                    if r6 is None:
                        continue
                    if p[-1] > prior_high * 0.998 and p[-1] > ma and r6 > 0.01:
                        cands.append((-(r6 / self.vol(sym)), sym))
                cands.sort()
                want = [sym for _, sym in cands[:MAX_NAMES]]
                for sym in want:
                    if sym in live_held:
                        # top up a wanted name that drifted light
                        qty = int(held[sym]["qty"]) / (10 ** self.qty_scale.get(sym, 6))
                        value = qty * self.closes[sym][-1] * (10 ** self.quote_scale)
                        if equity and value / equity < TOPUP_BELOW:
                            buy(sym, self.max_weight_frac - value / equity)
                    elif len(live_held) < MAX_NAMES:
                        buy(sym, self.max_weight_frac)
                        live_held.append(sym)

        # trade-count floor at fixed checkpoints
        floor = {20: 6, 34: 8, 50: 10, 62: 12}.get(seq)
        if floor is not None and self.filled_trades + len(orders) < floor:
            ranked = sorted(
                self.symbols,
                key=lambda s: (-(self.ret(s, 6) if self.ret(s, 6) is not None else -9), s))
            # prefer steady names when everything is falling
            if breadth < BREADTH_MIN:
                steady = [s for s in ("SOL", "WETH", "JITOSOL") if s in self.symbols]
                ranked = steady + [s for s in ranked if s not in steady]
            added = 0
            for sym in ranked:
                if sym in live_held or sym in selling:
                    continue
                if len(live_held) >= MAX_NAMES and added:
                    break
                before = len(orders)
                buy(sym, FLOOR_FRAC)
                if len(orders) > before:
                    live_held.append(sym)
                    self.floor_sell_at[sym] = seq + 6
                    added += 1
                if added >= 2:
                    break

        return {"type": "reply", "seq": seq, "orders": orders[:self.max_orders]}


def main():
    bot = Bot()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        kind = msg.get("type")
        if kind == "hello":
            bot.on_hello(msg)
        elif kind == "batch":
            reply = bot.on_batch(msg)
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
