# Pump.fun Bot Sprint — Early-Momentum Paper Bot

[![make.fun](https://make.fun/badge/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed.svg)](https://make.fun/c/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed)
[![rank](https://make.fun/badge/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed/intan151/makefun-pump-bot-sprint-01/rank.svg)](https://make.fun/c/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed)
[![reward](https://make.fun/badge/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed/intan151/makefun-pump-bot-sprint-01/reward.svg)](https://make.fun/c/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed)

Entry for the [Pump.fun Bot Sprint: Make Bot And Win](https://make.fun/c/u-riidzhsn-pump-fun-bot-sprint-make-bot-and-win-cb203fed)
competition on [make.fun](https://make.fun) — a paper trading bot for pump.fun
style Solana markets, ranked on net PnL over a replay of chain data.

## Strategy

Early momentum, in one paragraph: most pump.fun curves die fast, but the
ones that attract several independent buyers and keep climbing for a short
while sometimes run a lot further. The bot buys a curve only once its tape
shows accelerating buy pressure — several distinct buyers, net SOL flowing
in, price up and still near its recent high — and only after the curve is
past its first minutes (bundled launches get dumped early). It starts tiny
(0.04 SOL), pyramids into strength up to 0.24 SOL per coin, and exits on a
stop loss, a trailing stop, fading flow, a big single sell, or a time limit,
so capital turns over fast enough to cover the guardrail of a round trip on
at least 20 coins. A small probe round trip keeps the run above the minimum
on quiet stretches.

## Layout

- `main.py` — entrypoint; speaks `agent-fun/replay/v2` on stdin/stdout.
- `strategy.py` — the strategy (tapes, entry signal, exits, probes).
- `vendor/makefun_bot.py` — the kit's Python shim, copied byte for byte.

## Run

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

Deterministic: no clock, no environment, no randomness; only
insertion-ordered dicts and lists are iterated. Paper money only — the bot
never touches a wallet, a chain, or real SOL.
