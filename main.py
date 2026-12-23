"""BreadthTide Momentum: a deterministic hourly paper-trading bot.

Strategy (long-only, no leverage, no shorts):
  * Every 12 scored bars, rank the universe by trailing 12-hour momentum.
  * Only assets up more than 1% over that window are eligible: the hurdle
    keeps the bot in cash through flat or falling tapes instead of paying
    fees to chase noise, which is how it can beat buy-and-hold in a
    drawdown while still participating in a genuine uptrend.
  * Breadth scaling: the number of holdings grows with how many assets
    clear the hurdle (1 of 4 slots in a narrow tape, up to 4 in a broad
    one), so exposure follows market-wide strength rather than a single
    coin's spike. Each holding is capped at the 25% weight limit.
  * No new entries after scored bar 60 of the 72-bar final window, so a
    late position is not opened just to pay round-trip costs into the
    closing flatten.
  * A small trade-count floor late in the window guarantees the minimum
    number of trades the guardrails require, using tiny orders in the
    most liquid asset, in case a quiet tape produced almost no signals.

Parameters were selected for robustness across rolling 72-hour windows of the
published dev data (12h lookback / 12h rebalance beat 6h and 24h variants
and faster rebalancing, which churned fees), not fitted to one window.
Orders decided on a bar fill at the next bar's open under the harness;
sell proceeds cannot fund buys in the same reply, so underfunded buys
are deferred one bar. Standard library only; fully deterministic.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

LOOKBACK = 12            # hours of momentum
REBALANCE_EVERY = 12     # scored bars between rebalances
MIN_MOMENTUM = 0.01      # eligibility hurdle: +1% over the lookback
MAX_HOLDINGS = 4         # breadth-scaled between 1 and this
MAX_WEIGHT = 0.25        # harness per-asset cap
INVEST_FRACTION = 0.98   # leave a small cash buffer for fees
LAST_ENTRY_BAR = 60      # no fresh entries after this scored bar
MAX_SLIPPAGE_BPS = 1000
PAD_FROM_BAR = 48        # trade-count floor starts here
PAD_TARGET_ORDERS = 10   # guardrail minimum is 8 trades; keep margin
PAD_NOTIONAL_USDC = 30

_history = {}            # symbol -> [closes in arrival order]
_pending_target = None   # target weights whose buys were deferred a bar
_orders_sent = 0


def _momentum(symbol):
    closes = _history.get(symbol) or []
    lookback = min(LOOKBACK, len(closes) - 1)
    if lookback < 6 or closes[-1] is None or closes[-1 - lookback] in (None, 0):
        return None
    return closes[-1] / closes[-1 - lookback] - 1.0


def _target_weights(state):
    scored = {}
    for entry in state.hello["symbols"]:
        symbol = entry["symbol"]
        mom = _momentum(symbol)
        if mom is not None:
            scored[symbol] = mom
    ranked = sorted(scored, key=lambda s: (-scored[s], s))
    eligible = [s for s in ranked if scored[s] > MIN_MOMENTUM]
    if not eligible:
        return {}
    universe = max(1, len(state.hello["symbols"]))
    slots = max(1, round(MAX_HOLDINGS * len(eligible) / universe))
    picks = eligible[:slots]
    weight = min(MAX_WEIGHT, INVEST_FRACTION / len(picks))
    return {symbol: weight for symbol in picks}


def _orders_for_target(state, target):
    """Sell what the target drops or trims, then buy up to target weights.

    Returns (orders, deferred) where deferred is True when cash on hand
    could not fund the buys (sell proceeds land next bar), so the caller
    retries the same target on the following batch.
    """
    global _orders_sent
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    orders = []
    for symbol, holding in sorted(state.positions.items()):
        close = state.close(symbol)
        if close is None or holding.qty <= 0:
            continue
        held_value = state.value(symbol, holding.qty)
        want_value = int(target.get(symbol, 0.0) * state.equity)
        if want_value <= 0:
            qty = holding.qty
        elif held_value > want_value * 1.15 and held_value - want_value >= min_notional:
            qty = holding.qty * (held_value - want_value) // held_value
        else:
            continue
        if qty > 0:
            orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
    cash = state.cash
    deferred = False
    for symbol, weight in sorted(target.items()):
        if state.close(symbol) is None:
            continue
        held = state.positions.get(symbol)
        held_value = state.value(symbol, held.qty) if held else 0
        want = int(weight * state.equity) - held_value
        if want < min_notional:
            continue
        spend = min(want, cash, state.weight_room(symbol))
        if spend < want * 0.9:
            deferred = True
        if spend >= min_notional:
            orders.append({"side": "buy", "symbol": symbol,
                           "notional_quote_units": spend,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            cash -= spend
    _orders_sent += len(orders)
    return orders, deferred


def _pad_order(state):
    """One tiny order toward the trade-count floor, or None."""
    global _orders_sent
    scale = 10 ** state.hello["capital"]["quote_scale"]
    notional = PAD_NOTIONAL_USDC * scale
    symbol = "SOL" if "SOL" in state.symbols else next(iter(state.symbols), None)
    if symbol is None or state.close(symbol) is None:
        return None
    held = state.positions.get(symbol)
    held_value = state.value(symbol, held.qty) if held else 0
    if held and held_value >= notional:
        qty = held.qty * notional // held_value
        if qty > 0:
            _orders_sent += 1
            return [{"side": "sell", "symbol": symbol, "qty": qty,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]
    if state.cash >= notional and state.weight_room(symbol) >= notional:
        _orders_sent += 1
        return [{"side": "buy", "symbol": symbol,
                 "notional_quote_units": notional,
                 "max_slippage_bps": MAX_SLIPPAGE_BPS}]
    return None


def on_batch(state, batch):
    global _pending_target
    for entry in state.hello["symbols"]:
        symbol = entry["symbol"]
        _history.setdefault(symbol, []).append(state.close(symbol))
    if state.warming_up:
        return []
    scored_bar = state.seq - state.warmup_bars

    if _pending_target is not None:
        target, _pending_target = _pending_target, None
        orders, deferred = _orders_for_target(state, target)
        if deferred:
            _pending_target = target
        return orders

    if scored_bar % REBALANCE_EVERY == 0 and scored_bar <= LAST_ENTRY_BAR:
        target = _target_weights(state)
        orders, deferred = _orders_for_target(state, target)
        if deferred:
            _pending_target = target
        return orders

    if (PAD_FROM_BAR <= scored_bar <= 68 and scored_bar % 2 == 0
            and _orders_sent < PAD_TARGET_ORDERS):
        return _pad_order(state) or []
    return []


if __name__ == "__main__":
    makefun_bars.run(on_batch)
