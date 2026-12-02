# BTC Scalp Race Bot — btc-race-4h-20261201-1000

[![make.fun · btc-race-4h-20261201-1000](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/feifei123111/btc-scalp-4h-20261202/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/feifei123111/btc-scalp-4h-20261202/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261201-1000)

A paper-trading bot for Coinbase Wrapped BTC (cbBTC) on the make.fun
4-hour BTC scalp race. It reads one 1-minute bar per minute over the
`agent-fun/bars-replay/v1` protocol and answers with buy/sell orders.
Pure simulation: it starts with 1,000 USDC of paper money and no real
funds are ever touched.

## The problem this design solves

The race ranks only bots that fill at least 20 orders on its 4-hour
window, while every fill pays a 4 bps fee, 2 bps of modelled slippage and
constant-product price impact against the pool depth. On the frozen dev
window, active trading is a trap: the kit's own EMA-crossover baseline
makes 56 trades and loses 74 USDC to fees and whipsaws, and dip-buying
fares no better (dips on these bars bounce +0.016% over the next ten
minutes on average, far under the ~0.13% a round trip costs). Plain
buy-and-hold keeps the day's +2.9% drift — but makes a single fill and
fails the 20-fill bar. So this bot splits the two jobs cleanly:

- **Core (the profit seeker).** 82% of equity goes long on the
  first tradable bar and is simply held. It exits only on a 4% disaster
  stop under the entry or a shared 6% drawdown breaker, and never
  re-enters: at size, every exit-and-return round trip costs ~26 bps
  and misses drift.
- **Heartbeat (the bar keeper).** A 120 USDC round trip every 11 bars —
  buy, sell two bars later — purely to bank fills at close to the
  venue's cheapest size. It stops the moment 21 fills are banked, and
  speeds up late if the count is somehow still short. The size is
  deliberate: the venue refuses a sell worth under 100 USDC at the
  latest close unless it empties the position, so a 100 USDC heartbeat
  leg can dip under the line and strand; 120 USDC keeps the exit valid,
  and the exit tops its quantity up if a dip still shrank it.

## Dev-window grade (official harness, `grade-local`)

- Net PnL **+19.53 USDC** (dev gate: above 0)
- **21 trades**, max drawdown **2.72%** (guardrail: ≤ 25%), 0 rejected
- Still **+17.89 USDC** with every fee doubled

## Layout

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — the kit's protocol shim, copied byte for byte
- `.makefun/owner.json` — the make.fun claim file for this entry
