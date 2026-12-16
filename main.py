"""Regime-tilted momentum rotation for hourly Solana bars.

The scored window is a forward 72 hours, so the bot trades a robust
trend/breadth regime rather than a fitted pattern: gross exposure follows
market breadth and major-asset momentum, capital concentrates in the
strongest few assets (volatility-scaled, capped per name), and trailing
stops plus a drawdown brake cut exposure when the tape turns. Orders are
decided on one bar and fill at the next bar's open, so rebalancing is
throttled to every few bars with a no-trade band to keep fees small.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

HIST = {}
PEAK = {}
COOLDOWN = {}
STATE = {"orders": 0, "peak_equity": 0, "last_rebalance": -99, "pending": False}


def clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


def mom(closes, hours):
    if len(closes) < 2:
        return 0.0
    back = closes[-1 - hours] if len(closes) > hours else closes[0]
    return math.log(closes[-1] / back)


def ema(closes, span):
    k = 2.0 / (span + 1.0)
    value = closes[0]
    for price in closes[1:]:
        value += k * (price - value)
    return value


def hourly_vol(closes, window=24):
    rets = [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]
    rets = rets[-window:]
    if len(rets) < 4:
        return 0.006
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return clamp(math.sqrt(var), 0.0015, 0.05)


def features(symbol):
    closes = HIST[symbol][-72:]
    vol = hourly_vol(closes)
    # Trend strength per horizon: return in units of its own noise.
    t6 = mom(closes, 6) / (vol * math.sqrt(6))
    t12 = mom(closes, 12) / (vol * math.sqrt(12))
    t24 = mom(closes, 24) / (vol * math.sqrt(24))
    gap = math.log(ema(closes, 10) / ema(closes, 30)) / (vol * math.sqrt(10))
    score = (
        0.30 * math.tanh(t6)
        + 0.35 * math.tanh(t12)
        + 0.35 * math.tanh(t24)
        + 0.45 * math.tanh(gap)
    )
    return {
        "score": score,
        "vol": vol,
        "mom6": mom(closes, 6),
        "mom12": mom(closes, 12),
        "mom24": mom(closes, 24),
        "above_trend": closes[-1] > ema(closes, 24),
        "close": closes[-1],
    }


def median(values):
    ordered = sorted(values)
    n = len(ordered)
    return ordered[n // 2] if n % 2 else 0.5 * (ordered[n // 2 - 1] + ordered[n // 2])


def target_weights(feats, equity):
    symbols = sorted(feats)
    breadth24 = sum(1 for s in symbols if feats[s]["mom24"] > 0) / len(symbols)
    breadth_trend = sum(1 for s in symbols if feats[s]["above_trend"]) / len(symbols)
    majors = [s for s in ("SOL", "WETH", "JITOSOL") if s in feats]
    major_mom = median([feats[s]["mom12"] for s in majors]) if majors else 0.0
    med_vol = median([feats[s]["vol"] for s in symbols])
    regime = (
        1.6 * (breadth24 - 0.5)
        + 1.2 * (breadth_trend - 0.5)
        + 14.0 * major_mom
        + 0.7 * median([feats[s]["score"] for s in symbols])
    )
    gross = clamp(0.50 + 0.48 * math.tanh(1.9 * regime), 0.03, 0.97)
    if med_vol > 0.011:
        gross *= clamp(0.011 / med_vol, 0.55, 1.0)
    # Drawdown brake: protect the 25% guardrail and stop pressing a loser.
    peak = max(STATE["peak_equity"], equity)
    STATE["peak_equity"] = peak
    drawdown = 1.0 - equity / peak if peak else 0.0
    if drawdown > 0.14:
        gross *= 0.25
    elif drawdown > 0.09:
        gross *= 0.45
    elif drawdown > 0.055:
        gross *= 0.70
    ranked = sorted(symbols, key=lambda s: (-feats[s]["score"], s))
    floor = -0.05 if gross > 0.75 else 0.30 if gross > 0.40 else 0.55
    picks = [s for s in ranked if feats[s]["score"] > floor][:4]
    if not picks:
        picks = ranked[:1]
        gross = min(gross, 0.10)
    # Majors carry a stability prior; memecoins must earn their weight with
    # trend, and a vertical 6h spike is treated as exhaustion, not strength.
    prior = {"SOL": 1.30, "WETH": 1.25, "JITOSOL": 1.20, "RAY": 1.0}
    raw = {}
    for s in picks:
        vol_factor = clamp(math.sqrt(0.005 / feats[s]["vol"]), 0.45, 1.45)
        spike = feats[s]["mom6"] / (feats[s]["vol"] * math.sqrt(6))
        exhaustion = 0.55 if spike > 2.2 else 1.0
        raw[s] = (
            math.exp(1.1 * feats[s]["score"])
            * vol_factor
            * prior.get(s, 0.78)
            * exhaustion
        )
    weights = {s: 0.0 for s in symbols}
    remaining = gross
    pool = list(picks)
    while pool and remaining > 0.001:
        total = sum(raw[s] for s in pool)
        capped = []
        for s in pool:
            share = remaining * raw[s] / total
            if share >= 0.245:
                weights[s] = 0.245
                capped.append(s)
        if not capped:
            for s in pool:
                weights[s] = remaining * raw[s] / total
            break
        for s in capped:
            remaining -= 0.245
            pool.remove(s)
    return weights, gross


def on_batch(state, batch):
    for bar in batch["bars"]:
        HIST.setdefault(bar["symbol"], []).append(float(bar["c"]))
    if state.warming_up:
        return []
    scored = state.seq - state.warmup_bars
    equity = state.equity
    if equity <= 0:
        return []
    feats = {s: features(s) for s in sorted(HIST) if len(HIST[s]) >= 8}
    if not feats:
        return []
    weights, gross = target_weights(feats, equity)
    # Trailing stops and hard trend breaks act every bar, not on schedule.
    urgent = False
    for symbol, holding in sorted(state.positions.items()):
        if symbol not in feats or holding.qty <= 0:
            continue
        close = feats[symbol]["close"]
        PEAK[symbol] = max(PEAK.get(symbol, close), close)
        stop = max(0.038, 4.0 * feats[symbol]["vol"])
        if close < PEAK[symbol] * (1.0 - stop) and feats[symbol]["mom6"] < 0:
            weights[symbol] = 0.0
            COOLDOWN[symbol] = scored + 6
            urgent = True
        elif feats[symbol]["score"] < -0.85:
            weights[symbol] = 0.0
            urgent = True
    for symbol in list(weights):
        if COOLDOWN.get(symbol, -1) > scored:
            weights[symbol] = 0.0
    if scored >= 69:  # late buys pay two-sided costs for one bar of exposure
        for symbol in weights:
            held = state.positions.get(symbol)
            weights[symbol] = min(
                weights[symbol],
                state.value(symbol, held.qty) / equity if held else 0.0,
            )
    due = scored - STATE["last_rebalance"] >= 4
    if not (due or urgent or STATE["pending"] or scored == 0):
        return []
    band = 0.035 if STATE["orders"] >= 12 or scored < 52 else 0.018
    sells = []
    buys = []
    for symbol in sorted(weights):
        held = state.positions.get(symbol)
        current = state.value(symbol, held.qty) if held else 0
        target = weights[symbol] * equity
        diff = target - current
        if diff < -band * equity and held and held.qty > 0:
            if target <= 0.01 * equity:
                qty = held.qty
            else:
                qty = int(held.qty * (-diff) / current)
            if qty > 0:
                sells.append(
                    {"side": "sell", "symbol": symbol, "qty": qty,
                     "max_slippage_bps": 200}
                )
        elif diff > band * equity and scored < 69:
            buys.append((symbol, int(diff)))
    # A sell's proceeds cannot fund a buy in the same reply.
    cash = int(state.cash * 0.985)
    orders = list(sells)
    spent = 0
    for symbol, notional in buys:
        room = min(state.weight_room(symbol), cash - spent)
        amount = min(notional, room)
        if amount >= 2_000_000:
            orders.append(
                {"side": "buy", "symbol": symbol,
                 "notional_quote_units": amount, "max_slippage_bps": 140}
            )
            spent += amount
    STATE["pending"] = spent < sum(n for _, n in buys) * 0.7 and scored < 66
    if orders:
        STATE["orders"] += len(orders)
        STATE["last_rebalance"] = scored
        for order in orders:
            if order["side"] == "buy":
                PEAK[order["symbol"]] = feats[order["symbol"]]["close"]
    return orders[:16]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
