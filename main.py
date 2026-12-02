"""BTC scalp race bot: a trend engine for profit plus a pace scalper that
keeps the fill count on schedule, sharing one drawdown breaker.

The race only ranks bots with at least 20 fills on the window, and every
fill pays fees, slippage and pool impact, so frequency and cost pull in
opposite directions. The trend engine trades rarely and only on a real
signal; the pace scalper trades minimum-size dips, and only while the
fill count is behind the pace line. Cash is the default state.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars as bars

MIN_BUY = 100_000_000  # 100 USDC in raw quote units: the venue minimum
SLIP_CAP = 1500  # bps; fills worse than this from the last close are refused

# trend engine constants
FAST, SLOW = 10, 40
MOM_BARS, MOM_MIN = 20, 0.0030
BACK_BARS = 120  # trailing two hours must not be falling
TREND_WEIGHT = 60  # percent of equity per trend entry
TRAIL_STOP, HARD_STOP = 0.0035, 0.0030
COOLDOWN = 25

# pace scalper constants
PACE_FILLS, PACE_BY = 20, 240  # fills owed by this scored bar
DIP_BASE = 0.0015  # one-bar drop that counts as a dip when on pace
SCALP_TAKE, SCALP_STOP, SCALP_HOLD = 0.0020, 0.0030, 10

BREAKER = 0.06  # equity 6% under its peak: flatten and park

SYM = None
closes = []
ema_fast = None
ema_slow = None
fills_seen = 0

trend_qty = 0
trend_ref = 0.0
trend_peak = 0.0
cool_until = -1

scalp_qty = 0
scalp_ref = 0.0
scalp_age = 0

peak_equity = 0
parked = False
pending = None  # engine whose buy is in flight: "trend" or "scalp"
prev_held = 0


def _held(state):
    h = state.positions.get(SYM)
    return h.qty if h else 0


def _sync(state):
    """Reconcile the two engines' books with the position actually held."""
    global trend_qty, scalp_qty, pending, prev_held
    held = _held(state)
    if pending is not None:
        delta = held - prev_held
        if delta > 0:
            if pending == "trend":
                trend_qty = delta
            else:
                scalp_qty = delta
        pending = None
    if held == 0:
        trend_qty = 0
        scalp_qty = 0
    elif held > trend_qty + scalp_qty:
        # a rejected exit left stock behind, or a fill came in over book:
        # adopt the residual into the trend book so exits keep working
        trend_qty += held - trend_qty - scalp_qty
    elif held < trend_qty + scalp_qty:
        excess = trend_qty + scalp_qty - held
        cut = min(scalp_qty, excess)
        scalp_qty -= cut
        trend_qty -= excess - cut
    prev_held = held


def _buy(state, notional):
    return {"side": "buy", "symbol": SYM, "notional_quote_units": int(notional),
            "max_slippage_bps": SLIP_CAP}


def _sell(state, qty):
    return {"side": "sell", "symbol": SYM, "qty": int(qty),
            "max_slippage_bps": SLIP_CAP}


def _count_fills(batch):
    global fills_seen
    for f in batch.get("fills", []):
        if f.get("status") == "filled":
            fills_seen += 1


def _trend_signal(price):
    if ema_fast is None or ema_slow is None or len(closes) <= BACK_BARS:
        return False
    if ema_fast <= ema_slow:
        return False
    if price / closes[-MOM_BARS - 1] - 1.0 < MOM_MIN:
        return False
    return price >= closes[-BACK_BARS - 1]


def _dip_threshold(bar_no):
    """How deep a one-bar dip must be: looser the further behind pace."""
    owed = PACE_FILLS * (bar_no + 1) / PACE_BY
    deficit = owed - fills_seen
    if deficit <= 0:
        return None  # on pace: the scalper rests
    dip = DIP_BASE - 0.0004 * deficit
    if bar_no > 200:
        dip = min(dip, 0.0005)
    return max(dip, 0.0)


def on_batch(state, batch):
    global ema_fast, ema_slow, trend_qty, trend_ref, trend_peak, cool_until
    global scalp_qty, scalp_ref, scalp_age, peak_equity, parked, pending

    _count_fills(batch)
    price = state.close(SYM)
    if price is None:
        return []
    price = float(price)
    closes.append(price)
    k_fast = 2.0 / (FAST + 1)
    k_slow = 2.0 / (SLOW + 1)
    ema_fast = price if ema_fast is None else ema_fast + k_fast * (price - ema_fast)
    ema_slow = price if ema_slow is None else ema_slow + k_slow * (price - ema_slow)

    if state.warming_up:
        return []

    bar_no = state.seq - state.warmup_bars
    _sync(state)
    if scalp_qty:
        scalp_age += 1
    peak_equity = max(peak_equity, state.equity)

    orders = []

    # shared breaker: flatten everything and park for the rest of the run
    if not parked and peak_equity and state.equity < peak_equity * (1.0 - BREAKER):
        parked = True
        if _held(state):
            orders.append(_sell(state, _held(state)))
            trend_qty = 0
            scalp_qty = 0
        return orders
    if parked:
        return orders

    # trend exit comes before any entry logic
    if trend_qty:
        trend_peak = max(trend_peak, price)
        if price <= trend_peak * (1.0 - TRAIL_STOP) or price <= trend_ref * (1.0 - HARD_STOP):
            orders.append(_sell(state, trend_qty))
            trend_qty = 0
            cool_until = bar_no + COOLDOWN
            return orders

    # scalp exit: bounce taken, stop hit, or the hold ran out
    if scalp_qty:
        if (price >= scalp_ref * (1.0 + SCALP_TAKE)
                or price <= scalp_ref * (1.0 - SCALP_STOP)
                or scalp_age >= SCALP_HOLD):
            orders.append(_sell(state, scalp_qty))
            scalp_qty = 0
            scalp_age = 0
            return orders

    # trend entry: 60% of equity behind a confirmed signal
    if not trend_qty and bar_no > cool_until and bar_no < 228 and _trend_signal(price):
        notional = min(state.equity * TREND_WEIGHT // 100, state.cash,
                       state.weight_room(SYM))
        if notional >= MIN_BUY:
            orders.append(_buy(state, notional))
            pending = "trend"  # _sync books the filled size next bar
            trend_ref = price
            trend_peak = price
            return orders

    # pace scalp entry: minimum size into a one-bar dip, only when behind
    if not scalp_qty and bar_no < 224 and len(closes) > 1:
        dip_need = _dip_threshold(bar_no)
        if dip_need is not None and state.cash >= MIN_BUY:
            if price / closes[-2] - 1.0 <= -dip_need:
                orders.append(_buy(state, MIN_BUY))
                pending = "scalp"
                scalp_ref = price
                scalp_age = 0
                return orders

    return orders


def on_hello(state):
    global SYM, peak_equity
    SYM = next(iter(state.symbols))
    peak_equity = state.equity


if __name__ == "__main__":
    bars.run(on_batch, on_hello=on_hello)
