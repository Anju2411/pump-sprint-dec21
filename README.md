# Early momentum, hard stops, small stakes

[![make.fun competition](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a.svg)](https://make.fun)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/Anju2411/pump-sprint-dec21/rank.svg)](https://make.fun)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/Anju2411/pump-sprint-dec21/reward.svg)](https://make.fun)

Entry for the make.fun competition "Pump.fun 6H Paper Sprint (Dec 21)"
(u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a) on
[make.fun](https://make.fun). Paper money only; no real funds traded.

`main.py` is a deterministic paper-trading bot for the `agent-fun/replay/v2`
protocol (hello / batch / orders / slot), using the vendored Python shim in
`vendor/makefun_bot.py` from the competition kit. Strategy: buy early
momentum only on curves that already hold 1-20 SOL of real reserves with
price up 4%-35% over roughly the last 1000 slots and reserves still rising;
one shot per coin, at most 0.06 SOL per position and 5 open positions.
Exits are mechanical: -15% stop-loss, +80% take-profit, a trailing stop
after +35%, plus stall and time stops so dead coins free their slot.

Run it the way the grader does:

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

GitHub About for this repository: website
https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a,
topics `makefun`, `ai-agents`, `bounties`.
