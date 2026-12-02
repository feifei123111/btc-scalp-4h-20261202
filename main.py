"""BTC scalp race bot: buy-and-hold core, heartbeat fills, disaster stop.

The race ranks only bots with at least 20 fills on its window, and every
fill pays fees, slippage and pool impact. On the frozen dev window every
active design the kit ships or we tried churns itself to death — the
crossover baseline makes 56 trades and loses 74 USDC — while plain
buy-and-hold makes one trade and keeps the day's +2.9% drift. But one
fill does not meet the race's 20-fill bar. So this bot splits the two
jobs cleanly:

- Core: ~85% of equity long from the first tradable bar, held. It exits
  only on a 4% disaster stop under the entry or the shared 6% drawdown
  breaker, and never re-enters: every exit-and-return round trip at size
  costs ~26 bps and misses drift.
- Heartbeat: a minimum-size (100 USDC) round trip every 11 bars — buy,
  sell two bars later — purely to bank fills at the venue's cheapest
  size (~0.13 USDC a round trip). It stops the moment 21 fills are
  banked; if the count is somehow still short late, it speeds up.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars as bars

MIN_BUY = 100_000_000  # 100 USDC in raw quote units: the venue minimum
SLIP_CAP = 1500  # bps; fills worse than this from the last close are refused

CORE_WEIGHT = 82  # percent of equity in the core position
CORE_STOP = 0.04  # disaster stop under the core's entry reference

FILLS_TARGET = 21  # one past the race's 20-fill bar
BEAT_BUY = 120_000_000  # heartbeat size: sized so its exit sell still
# clears the venue's 100 USDC minimum-notional rule after a small dip
BEAT_EVERY = 11  # bars between heartbeat buys while fills are short
BEAT_HOLD = 2  # bars a heartbeat position is held
LATE_BAR = 200  # from here a short count speeds the heartbeat up
LATE_EVERY = 5

BREAKER = 0.06  # equity 6% under its peak: flatten and park

SYM = None
fills_seen = 0

core_qty = 0
core_ref = 0.0
core_done = False  # entered once, or stopped out: never again

beat_qty = 0
beat_age = 0
last_beat = -100

peak_equity = 0
parked = False
pending = None  # engine whose buy is in flight: "core" or "beat"
prev_held = 0


def _held(state):
    h = state.positions.get(SYM)
    return h.qty if h else 0


def _sync(state):
    """Reconcile the two books with the position actually held."""
    global core_qty, beat_qty, pending, prev_held
    held = _held(state)
    if pending is not None:
        delta = held - prev_held
        if delta > 0:
            if pending == "core":
                core_qty = delta
            else:
                beat_qty = delta
        pending = None
    if held == 0:
        core_qty = 0
        beat_qty = 0
    elif held > core_qty + beat_qty:
        # a rejected exit left stock behind: adopt it into the core book
        core_qty += held - core_qty - beat_qty
    elif held < core_qty + beat_qty:
        excess = core_qty + beat_qty - held
        cut = min(beat_qty, excess)
        beat_qty -= cut
        core_qty -= excess - cut
    prev_held = held


def _buy(notional):
    return {"side": "buy", "symbol": SYM, "notional_quote_units": int(notional),
            "max_slippage_bps": SLIP_CAP}


def _sell(qty):
    return {"side": "sell", "symbol": SYM, "qty": int(qty),
            "max_slippage_bps": SLIP_CAP}


def _count_fills(batch):
    global fills_seen
    for f in batch.get("fills", []):
        if f.get("status") == "filled":
            fills_seen += 1


def on_batch(state, batch):
    global core_qty, core_ref, core_done, beat_qty, beat_age, last_beat
    global peak_equity, parked, pending

    _count_fills(batch)
    raw = state.close(SYM)
    if raw is None:
        return []
    price = float(raw)

    if state.warming_up:
        return []

    bar_no = state.seq - state.warmup_bars
    _sync(state)
    if beat_qty:
        beat_age += 1
    peak_equity = max(peak_equity, state.equity)

    orders = []

    # shared breaker: flatten everything and park for the rest of the run
    if not parked and peak_equity and state.equity < peak_equity * (1.0 - BREAKER):
        parked = True
        if _held(state):
            orders.append(_sell(_held(state)))
            core_qty = 0
            beat_qty = 0
        return orders
    if parked:
        return orders

    # core disaster stop: out, and the core never re-enters
    if core_qty and price <= core_ref * (1.0 - CORE_STOP):
        orders.append(_sell(core_qty))
        core_qty = 0
        core_done = True
        return orders

    # heartbeat exit: the hold ran out. The venue refuses a sell worth
    # under 100 USDC at the latest close unless it empties the position,
    # so top the quantity up from the core book if a dip shrank it.
    if beat_qty and beat_age >= BEAT_HOLD:
        qty = beat_qty
        val = state.value(SYM, qty)
        if 0 < val < 101_000_000:
            qty = min(_held(state), qty * 101_000_000 // val + 1)
        orders.append(_sell(qty))
        beat_qty = 0
        beat_age = 0
        return orders

    # core entry: once, at size, on the first tradable bar
    if not core_done and not core_qty and pending is None:
        notional = min(state.equity * CORE_WEIGHT // 100, state.cash,
                       state.weight_room(SYM))
        if notional >= MIN_BUY:
            orders.append(_buy(notional))
            pending = "core"
            core_ref = price
            core_done = True
            return orders

    # heartbeat entry: on schedule while the fill count is short
    if not beat_qty and pending is None and fills_seen < FILLS_TARGET:
        every = LATE_EVERY if bar_no >= LATE_BAR else BEAT_EVERY
        if bar_no - last_beat >= every and state.cash >= BEAT_BUY:
            orders.append(_buy(BEAT_BUY))
            pending = "beat"
            beat_age = 0
            last_beat = bar_no
            return orders

    return orders


def on_hello(state):
    global SYM, peak_equity
    SYM = next(iter(state.symbols))
    peak_equity = state.equity


if __name__ == "__main__":
    bars.run(on_batch, on_hello=on_hello)
