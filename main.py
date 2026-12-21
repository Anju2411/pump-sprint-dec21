"""Pump.fun 6H Paper Sprint bot: early-momentum entries, hard risk caps.

Strategy (deterministic, paper money only, agent-fun/replay/v2):
  * Watch every bonding curve's price (virtual quote / virtual token reserves)
    and real SOL reserves as batches stream in, keeping a short price history
    per coin.
  * Buy only coins that are already proving demand: real reserves between
    1 and 20 SOL (so the 1%-of-reserve order cap still allows a meaningful
    >= 0.012 SOL order), at least 3 trades, price up 4%-35% over roughly the
    last 1000 slots, and real reserves still rising versus ~300 slots ago.
    A coin that already multiplied in that window is a blow-off top, not an
    entry, so it is skipped.
  * One shot per coin, ever: after a sell the coin is blacklisted, which
    forces breadth across many coins instead of averaging into a loser.
  * Position size is capped three ways: at most STAKE_LAMPORTS per coin, at
    most the harness size cap, and at most 5 open positions (harness cap),
    so worst-case exposure stays a small slice of the 10 SOL paper capital.
  * Exits are mechanical: stop-loss at -15% versus entry price, take-profit
    at +80%, a trailing stop once a position has been up 35% (sell if it
    falls 25% from its peak), a stall exit, and a hard time stop so a dead
    coin never squats on a position slot.

No clock, no environment, no randomness: the same batches always produce the
same orders, byte for byte.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script dir off sys.path)

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry filters -----------------------------------------------------------
MIN_REAL_LAMPORTS = SOL  # 1 SOL already in the curve
MAX_REAL_LAMPORTS = 20 * SOL # past this the easy multiple is gone
MIN_TRADES = 3  # some proven demand, not one wallet
MOMENTUM_WINDOW_SLOTS = 1000  # ~7 minutes of slots: slow momentum, not a spike
MIN_MOMENTUM = 1.04  # price up at least 4% in the window
MAX_MOMENTUM = 1.35 # ...but not already vertical
FLOW_WINDOW_SLOTS = 300 # real reserves must be rising

# --- sizing / risk caps ------------------------------------------------------
STAKE_LAMPORTS = 6 * SOL // 100  # 0.06 SOL max per coin (0.6% of capital)
MIN_ORDER_LAMPORTS = 12 * SOL // 1000  # 0.012 SOL: over the 0.01 round-trip bar
BUY_SLIPPAGE_BPS = 1000 
SELL_SLIPPAGE_BPS = 2000 

# --- exit rules --------------------------------------------------------------
STOP_LOSS_RATIO = 0.85  # -15% versus entry
TAKE_PROFIT_RATIO = 1.8  # +80% versus entry
TRAIL_ARM_RATIO = 1.35  # trailing stop arms after +35%
TRAIL_GIVEBACK = 0.75  # sell 25% below the peak
STALL_SLOTS = 800  # held this long and not green: out
STALL_RATIO = 1.0 
TIME_STOP_SLOTS = 1500  # held this long without +5%: out
TIME_STOP_RATIO = 1.05 
HARD_TIME_STOP_SLOTS = 4000 # absolute cap on holding time

HISTORY_SLOTS = 3_000                     # price history kept per coin


class Coin:
    """Per-coin bookkeeping the shim does not keep for us."""

    __slots__ = ("history", "entered_slot", "peak_ratio", "done")

    def __init__(self):
        self.history = deque()            # (slot, price, real_lamports), oldest first
        self.entered_slot = None          # slot our buy was decided on
        self.peak_ratio = 1.0             # best price/entry ratio seen while held
        self.done = False                 # traded already: never touch again


coins = {}


def price_of(curve):
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def record(state, batch):
    """Fold this batch's events into per-coin price history."""
    slot = state.slot
    for event in batch["events"]:
        mint = event["mint"]
        coin = coins.get(mint)
        if coin is None:
            coin = coins[mint] = Coin()
        curve = state.curves.get(mint)
        if curve is None:
            continue
        price = price_of(curve)
        if price <= 0:
            continue
        history = coin.history
        if history and history[-1][0] == slot:
            history[-1] = (slot, price, curve.real_quote_reserves)
        else:
            history.append((slot, price, curve.real_quote_reserves))
        cutoff = slot - HISTORY_SLOTS
        while history and history[0][0] < cutoff:
            history.popleft()


def lookback(coin, slot, window):
    """Oldest history point at or before slot-window, or None if too young."""
    target = slot - window
    best = None
    for point in coin.history:
        if point[0] > target:
            break
        best = point
    return best


def entry_score(state, mint, coin):
    """Momentum score if this coin is a buy right now, else None."""
    curve = state.curves.get(mint)
    if curve is None or curve.complete or coin.done:
        return None
    if mint in state.positions:
        return None
    if any(p.order["side"] == "buy" and p.order["mint"] == mint for p in state.pending.values()):
        return None
    real = curve.real_quote_reserves
    if real < MIN_REAL_LAMPORTS or real > MAX_REAL_LAMPORTS:
        return None
    if curve.trades < MIN_TRADES:
        return None
    if state.max_buy_lamports(mint) < MIN_ORDER_LAMPORTS:
        return None
    price = price_of(curve)
    if price <= 0:
        return None
    past = lookback(coin, state.slot, MOMENTUM_WINDOW_SLOTS)
    if past is None or past[1] <= 0:
        return None
    momentum = price / past[1]
    if momentum < MIN_MOMENTUM or momentum > MAX_MOMENTUM:
        return None
    flow = lookback(coin, state.slot, FLOW_WINDOW_SLOTS)
    if flow is None or real <= flow[2]:
        return None
    # Prefer strong-but-not-vertical momentum on a curve with real depth.
    return momentum * (1.0 + min(real, 10 * SOL) / (20 * SOL))


def exit_orders(state):
    """Mechanical exits for everything currently held."""
    orders = []
    for mint in sorted(state.positions):
        holding = state.positions[mint]
        coin = coins.get(mint)
        curve = state.curves.get(mint)
        if coin is None or curve is None or holding.token_amount <= 0:
            continue
        if curve.complete:
            coin.done = True
            continue
        entry_price = holding.cost_lamports / holding.token_amount
        price = price_of(curve)
        if entry_price <= 0 or price <= 0:
            continue
        ratio = price / entry_price
        if ratio > coin.peak_ratio:
            coin.peak_ratio = ratio
        held = state.slot - coin.entered_slot if coin.entered_slot is not None else 0
        reason = (
            ratio <= STOP_LOSS_RATIO
            or ratio >= TAKE_PROFIT_RATIO
            or (coin.peak_ratio >= TRAIL_ARM_RATIO and ratio <= coin.peak_ratio * TRAIL_GIVEBACK)
            or (held >= STALL_SLOTS and ratio < STALL_RATIO)
            or (held >= TIME_STOP_SLOTS and ratio < TIME_STOP_RATIO)
            or held >= HARD_TIME_STOP_SLOTS
        )
        if reason:
            coin.done = True
            orders.append(
                {
                    "side": "sell",
                    "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                }
            )
    return orders


def on_batch(state, batch):
    record(state, batch)
    caps = state.hello["caps"]
    orders = exit_orders(state)

    # A coin whose buy is still in flight counts against the position cap.
    committed = state.committed_position_count()
    selling = {o["mint"] for o in orders}
    slots_free = caps["max_open_positions"] - committed + len(selling)
    if slots_free <= 0:
        return orders[: caps["max_orders_per_batch"]]

    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    candidates = []
    seen = set()
    for event in batch["events"]:
        mint = event["mint"]
        if mint in seen or mint in selling:
            continue
        seen.add(mint)
        coin = coins.get(mint)
        if coin is None:
            continue
        score = entry_score(state, mint, coin)
        if score is not None:
            candidates.append((score, mint))
    # Deterministic: best score first, mint address breaks ties.
    candidates.sort(key=lambda item: (-item[0], item[1]))

    for _score, mint in candidates:
        if slots_free <= 0 or len(orders) >= caps["max_orders_per_batch"]:
            break
        amount = min(STAKE_LAMPORTS, state.max_buy_lamports(mint))
        if amount < MIN_ORDER_LAMPORTS or free < amount + tx:
            continue
        coin = coins[mint]
        coin.entered_slot = state.slot
        coin.peak_ratio = 1.0
        # Not done yet: if the buy is rejected the coin may be retried later;
        # the sell decision is what blacklists it for good.
        orders.append(
            {
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            }
        )
        free -= amount + tx
        slots_free -= 1
    return orders[: caps["max_orders_per_batch"]]


if __name__ == "__main__":
    makefun_bot.run(on_batch)
