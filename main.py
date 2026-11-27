"""Pump.fun Bot Sprint entry: an early-sniper paper trading bot.

The bot speaks agent-fun/replay/v2 on stdin/stdout through the kit's
Python shim (vendor/makefun_bot.py) and trades paper SOL on the replayed
pump.fun bonding curves. The strategy lives in strategy.py: it buys every
fresh curve tiny as soon as its size cap allows a real buy (while the tape
still looks alive), then sells into the pump — a trailing stop, a stop
loss, fading flow, or a 600-slot time limit — and recycles the capital
into the next coin.

The grader runs this file as `python3 -P -s /bot/main.py`.

Self-check: `python3 -P -s main.py --self-check` feeds the bot one
synthetic hello, one batch and done through in-memory streams and exits 0
when the replies are well formed. It changes nothing about a real run:
with no flag the bot just speaks the protocol on stdin/stdout.
"""

import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path lines: -P leaves dirs off sys.path)
from strategy import on_batch  # noqa: E402


def self_check():
    """One synthetic hello, one batch, done — the gate that proves the
    entrypoint speaks the protocol before it ever meets the grader."""
    hello = {
        "type": "hello", "protocol": "agent-fun/replay/v2", "seed": "1",
        "universe": {"program": "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",
                     "quote": "SOL", "mayhem": "excluded",
                     "exclude_cashback": True,
                     "sample": {"hash": "sha256", "modulus": 16, "residue": 15}},
        "capital": {"lamports": "10000000000"},
        "caps": {"max_open_positions": 5, "max_order_bps_of_real_reserve": 100,
                 "max_orders_per_batch": 16, "shorts": False, "leverage": False},
        "latency_slots": 2,
        "fees": {"protocol_bps_fallback": 95, "creator_bps_fallback": 30,
                 "base_fee_lamports": "5000", "priority_fee_lamports": "100000",
                 "failed_tx_bps": 200},
    }
    batch = {"type": "batch", "seq": 0, "slot": 100, "events": [],
             "marks": [], "fills": [],
             "account": {"cash_lamports": "10000000000", "positions": []}}
    done = {"type": "done", "seq": 1, "reason": "end_of_data",
            "account": {"cash_lamports": "10000000000", "positions": []}}
    feed = "".join(json.dumps(m) + "\n" for m in (hello, batch, done))
    out = io.StringIO()
    result = makefun_bot.run(on_batch, input=io.BytesIO(feed.encode()),
                             output=out)
    assert result.batches == 1, result.batches
    reply = json.loads(out.getvalue().strip().splitlines()[-1])
    assert reply == {"type": "reply", "seq": 0, "orders": []}, reply
    print("self-check ok: 1 batch answered, empty reply, done reached")


if __name__ == "__main__":
    if "--self-check" in sys.argv:
        self_check()
    else:
        makefun_bot.run(on_batch)
