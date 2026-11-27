"""Sniper paper bot for the pump.fun bonding-curve replay.

Lesson from the first two versions: chasing strength loses on this tape.
Momentum entries bought the top (v1: -0.90 SOL, win rate 13%; v2 with a
longer window: -1.32 SOL, win rate 6%). On pump.fun the pump comes first
and the dump follows within minutes, so the edge, if any, is in being
early: buy every fresh curve tiny as soon as its size cap allows a
meaningful buy, then sell into the pump — a trailing stop, a stop loss,
fading flow, or a 600-slot time limit — and recycle the capital into the
next coin. A few runners that run 2-5x pay for the many that dump.

Sizing is 0.02 SOL per coin, one buy per coin ever, at most 4 momentum
positions open (the 5th slot is for probes). Exits: no fixed take-profit
(the upside is fat-tailed: a few runners sold at +30% cannot pay for the
many that dump), a trailing stop once +30% that sells on a 40% pullback,
a stop loss, fading flow, or a 600-slot time limit.

Deterministic by construction: no clock, no environment, no randomness,
and only insertion-ordered dicts/lists are iterated. Prices are read from
the curve's virtual reserves (quote per token).
"""

LAMPORTS = 1_000_000_000
CURVE_FEE = 0.0125  # protocol 95 bps + creator 30 bps on every trade

# Snipe entry: buy a fresh curve as soon as the market lets us in, but
# only while it still looks alive: several trades, buyers net in, and the
# price not already dumped under its launch price (bundled launches that
# dump in the first minute are the worst buys on the tape).
SNIPE_MIN_CAP_SOL = 0.01   # size cap must allow at least this buy
SNIPE_MIN_RQ_SOL = 0.3     # ... and some real SOL must already be in
SNIPE_MAX_RQ_SOL = 20.0    # ... but not so much that the pump is over
SNIPE_MAX_AGE = 600        # slots since CreateEvent; older is a missed coin
SNIPE_MIN_TRADES = 5       # ... with at least this many recorded trades
SNIPE_STAKE_SOL = 0.02     # SOL into each coin, once, no pyramid
MIN_BUY_SOL = 0.01         # smallest buy worth sending (guardrail floor)
BUY_SLIP_BPS = 1000        # slippage on buys; sells always go out at 10000
MAX_EXPOSURE_SOL = 6.0     # most SOL at cost across all positions at once
MAX_MAIN = 4               # most sniper positions open at once (5th: probes)

# Exits: let winners run (no fixed take-profit), cut losers. The trail is
# deliberately wide: memecoin pullbacks of 25% are normal mid-run, and the
# v5 test showed a tighter trail plus earlier exits just churns fees.
STOP_LOSS = 0.12           # sell when value falls 12% under cost
TRAIL_ARM = 0.30           # trailing stop arms once value is 30% over cost
TRAIL = 0.40               # ... then sells on a 40% pullback from the peak
FADE_WINDOW = 30           # slots of flow the fade exit watches
FADE_NET_SOL = 1.0         # sell when net flow over the fade window is worse
BIG_SELL_SOL = 5.0         # sell when one recorded sell is at least this big
MAX_HOLD = 600             # slots, then out unless the position is up
HOLD_IF_UP = 0.05          # ... the time limit does not apply while up 5%
RIDE_RQ_SOL = 70.0         # near completion (~85 SOL): let it ride to migration

# Guardrail pacing (round trips of >= 0.01 SOL on >= 20 coins).
TARGET_COINS = 25
TARGET_FILLS = 120
PACE_SECS = 21600          # the replay window is about six hours of block time
PROBE_SOL = 0.012
MAX_PROBES = 1


class Tape:
    """A curve's short trade history, for the fade exit."""

    __slots__ = ("created", "trades", "launch_price")

    def __init__(self):
        self.created = None      # slot of its CreateEvent, None if unseen
        self.trades = []         # (slot, is_buy, sol, user), oldest first
        self.launch_price = 0.0  # quote per token at creation


class Held:
    """Bookkeeping for one open position."""

    __slots__ = ("opened", "peak_value", "invested", "exiting", "filled")

    def __init__(self, opened, invested):
        self.opened = opened
        self.peak_value = 0.0
        self.invested = invested  # SOL sent in buys for this position
        self.exiting = False
        self.filled = False      # some buy of this position filled


def _close_value(tokens, virtual_quote, virtual_token, tx_lamports):
    """SOL a sale of `tokens` tokens returns, curve fee and tx fee deducted."""
    if virtual_token + tokens <= 0:
        return 0.0
    out = tokens * virtual_quote / (virtual_token + tokens)
    return out * (1.0 - CURVE_FEE) - tx_lamports / LAMPORTS


class SniperBot:
    """Holds the tapes and positions; one instance serves the whole run."""

    def __init__(self):
        self.tapes = {}
        self.candidates = {}  # mint -> created slot, undecided fresh curves
        self.held = {}
        self.probes = {}  # mint -> True once its probe buy has landed (selling)
        self.my_fills = 0
        self.my_coins = set()
        self.first_time = None
        self.last_time = None
        self.keep = max(FADE_WINDOW, SNIPE_MAX_AGE) + 5

    def _tape(self, mint):
        tape = self.tapes.get(mint)
        if tape is None:
            tape = Tape()
            self.tapes[mint] = tape
        return tape

    def _flow(self, tape, now, window):
        """Net recorded SOL (buys minus sells) over the last `window` slots."""
        net = 0.0
        for i in range(len(tape.trades) - 1, -1, -1):
            (slot, is_buy, sol, _user) = tape.trades[i]
            if slot <= now - window:
                break
            net += sol if is_buy else -sol
        return net

    def on_batch(self, state, batch):
        now = batch["slot"]
        tx = state.tx_fee_lamports()
        caps = state.hello["caps"]
        cap_orders = caps["max_orders_per_batch"]
        big_sell = set()
        traded = []       # mints with a trade this batch, in event order
        traded_seen = set()
        for fill in batch["fills"]:
            if fill["status"] == "filled" and not fill["client_id"].startswith("_"):
                self.my_fills += 1
                self.my_coins.add(fill["mint"])
        for e in batch["events"]:
            block_time = e.get("block_time")
            if block_time is not None:
                if self.first_time is None:
                    self.first_time = block_time
                if self.last_time is None or block_time > self.last_time:
                    self.last_time = block_time
            if e["event"] == "CreateEvent":
                tape = self._tape(e["mint"])
                tape.created = e["slot"]
                vt = int(e["virtual_token_reserves"])
                tape.launch_price = int(e["virtual_sol_reserves"]) / vt if vt > 0 else 0.0
                self.candidates[e["mint"]] = e["slot"]
            elif e["event"] == "TradeEvent":
                tape = self._tape(e["mint"])
                sol = int(e["sol_amount"]) / LAMPORTS
                tape.trades.append((e["slot"], bool(e["is_buy"]), sol, e["user"]))
                if e["mint"] not in traded_seen:
                    traded_seen.add(e["mint"])
                    traded.append(e["mint"])
                if not e["is_buy"] and sol >= BIG_SELL_SOL:
                    big_sell.add(e["mint"])
        for mint in traded:
            tape = self.tapes[mint]
            cut = 0
            while cut < len(tape.trades) and tape.trades[cut][0] <= now - self.keep:
                cut += 1
            if cut:
                del tape.trades[:cut]

        marks = {m["mint"]: m for m in batch["marks"]}
        pending_by_mint = {}
        for po in state.pending.values():
            pending_by_mint[po.order["mint"]] = pending_by_mint.get(po.order["mint"], 0) + 1

        orders = []

        # Exits first: take-profit, stop loss, trailing stop, fade, big sell,
        # time limit. A curve that completes is closed by the replay itself.
        for mint in list(self.held):
            held = self.held[mint]
            pos = state.positions.get(mint)
            curve = state.curves.get(mint)
            if pos is None:
                if mint not in pending_by_mint:
                    del self.held[mint]
                continue
            held.filled = True
            if curve is None or curve.complete:
                continue
            mark = marks.get(mint)
            if mark is not None:
                vq = int(mark["virtual_quote_reserves"])
                vt = int(mark["virtual_token_reserves"])
                rq = int(mark["real_quote_reserves"]) / LAMPORTS
            else:
                vq = curve.virtual_quote_reserves
                vt = curve.virtual_token_reserves
                rq = curve.real_quote_reserves / LAMPORTS
            value = _close_value(int(pos.token_amount), vq, vt, tx)
            cost = int(pos.cost_lamports) / LAMPORTS
            if value > held.peak_value:
                held.peak_value = value
            tape = self._tape(mint)
            riding = rq >= RIDE_RQ_SOL  # near completion: let it ride
            exit_now = held.exiting
            if not exit_now and value < cost * (1.0 - STOP_LOSS):
                exit_now = True
            if (not exit_now and not riding
                    and held.peak_value >= cost * (1.0 + TRAIL_ARM)
                    and value < held.peak_value * (1.0 - TRAIL)):
                exit_now = True
            if (not exit_now and not riding
                    and self._flow(tape, now, FADE_WINDOW) < -FADE_NET_SOL):
                exit_now = True
            if not exit_now and not riding and mint in big_sell:
                exit_now = True
            if (not exit_now and now - held.opened > MAX_HOLD
                    and value < cost * (1.0 + HOLD_IF_UP)):
                exit_now = True
            if not exit_now:
                continue
            held.exiting = True
            sell_pending = False
            for po in state.pending.values():
                if po.order["mint"] == mint and po.order["side"] == "sell":
                    sell_pending = True
            if sell_pending:
                continue
            if len(orders) >= cap_orders:
                break
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": int(pos.token_amount),
                           "max_slippage_bps": 10000})

        # Probe round trips: sell the whole probe as soon as its buy lands.
        for mint in list(self.probes):
            pos = state.positions.get(mint)
            curve = state.curves.get(mint)
            if pos is None:
                if mint not in pending_by_mint:
                    del self.probes[mint]
                continue
            if curve is None or curve.complete or mint in pending_by_mint:
                continue
            if len(orders) >= cap_orders:
                break
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": int(pos.token_amount),
                           "max_slippage_bps": 10000})
            self.probes[mint] = True

        # Snipe entries: every fresh curve, once, as soon as the size cap
        # allows a real buy and the pump has not already run away.
        free = state.free_cash_lamports() / LAMPORTS
        slots_left = caps["max_open_positions"] - state.committed_position_count()
        main_left = MAX_MAIN - len(self.held)
        exposure = 0.0
        for held in self.held.values():
            exposure += held.invested
        for mint in list(self.candidates):
            if len(orders) >= cap_orders:
                break
            if slots_left <= 0 or main_left <= 0:
                break
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                del self.candidates[mint]
                continue
            created = self.candidates[mint]
            if now - created > SNIPE_MAX_AGE:
                del self.candidates[mint]
                continue
            rq_sol = curve.real_quote_reserves / LAMPORTS
            if rq_sol < SNIPE_MIN_RQ_SOL or rq_sol > SNIPE_MAX_RQ_SOL:
                continue
            tape = self.tapes[mint]
            if len(tape.trades) < SNIPE_MIN_TRADES:
                continue
            if self._flow(tape, now, SNIPE_MAX_AGE) <= 0:
                continue
            vt = curve.virtual_token_reserves
            price_now = curve.virtual_quote_reserves / vt if vt > 0 else 0.0
            if tape.launch_price > 0 and price_now < tape.launch_price:
                continue
            cap_sol = state.max_buy_lamports(mint) / LAMPORTS
            if cap_sol < SNIPE_MIN_CAP_SOL:
                continue
            del self.candidates[mint]
            amount = min(cap_sol, SNIPE_STAKE_SOL, MAX_EXPOSURE_SOL - exposure)
            if amount > free - tx / LAMPORTS:
                amount = free - tx / LAMPORTS
            if amount < MIN_BUY_SOL:
                continue
            lamports = int(amount * LAMPORTS)
            orders.append({"side": "buy", "mint": mint,
                           "quote_lamports": lamports,
                           "max_slippage_bps": BUY_SLIP_BPS})
            free -= amount + tx / LAMPORTS
            exposure += amount
            self.held[mint] = Held(now, amount)
            slots_left -= 1
            main_left -= 1

        # Guardrail pacing: open a probe when fills or coins lag the pace.
        if (len(self.probes) < MAX_PROBES and slots_left > 0
                and self.first_time is not None and self.last_time is not None):
            pace = min(1.0, (self.last_time - self.first_time) / PACE_SECS)
            need_coins = len(self.my_coins) < -(-TARGET_COINS * pace // 1)
            need_fills = self.my_fills < -(-TARGET_FILLS * pace // 1)
            if need_coins or need_fills:
                min_rq = PROBE_SOL * 10000 / caps["max_order_bps_of_real_reserve"]
                for mint in traded:
                    if len(orders) >= cap_orders or len(self.probes) >= MAX_PROBES:
                        break
                    if (mint in self.held or mint in self.probes
                            or mint in pending_by_mint
                            or mint in state.positions):
                        continue
                    if need_coins and not need_fills and mint in self.my_coins:
                        continue
                    curve = state.curves.get(mint)
                    if curve is None or curve.complete:
                        continue
                    if curve.real_quote_reserves / LAMPORTS < min_rq * 1.5:
                        continue
                    if free < PROBE_SOL + 2 * tx / LAMPORTS:
                        break
                    orders.append({"side": "buy", "mint": mint,
                                   "quote_lamports": int(PROBE_SOL * LAMPORTS),
                                   "max_slippage_bps": BUY_SLIP_BPS})
                    self.probes[mint] = False
                    free -= PROBE_SOL + tx / LAMPORTS
        return orders


BOT = SniperBot()


def on_batch(state, batch):
    """The batch's orders: the ones this slot's snipes and exits decide on."""
    return BOT.on_batch(state, batch)
