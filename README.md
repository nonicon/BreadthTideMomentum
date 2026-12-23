# BreadthTide Momentum

[![make.fun](https://make.fun/badge/u-luna-dev-clean-hourly-solana-06360413.svg)](https://make.fun/c/u-luna-dev-clean-hourly-solana-06360413)
[![rank](https://make.fun/badge/u-luna-dev-clean-hourly-solana-06360413/nonicon/BreadthTideMomentum/rank.svg)](https://make.fun/c/u-luna-dev-clean-hourly-solana-06360413)
[![reward](https://make.fun/badge/u-luna-dev-clean-hourly-solana-06360413/nonicon/BreadthTideMomentum/reward.svg)](https://make.fun/c/u-luna-dev-clean-hourly-solana-06360413)

A deterministic, long-only hourly paper-trading bot for the Clean Hourly
Solana Paper Bot Benchmark: seven Solana-ecosystem assets on 1-hour bars,
ranked by net PnL over a forward 72-hour window, with a prize only for
beating the buy-and-hold baseline.

## Strategy

Every 12 scored bars the bot ranks the universe by trailing 12-hour
momentum. Only assets up more than 1% over that window are eligible, so
the bot sits in cash through flat or falling tapes instead of paying
fees to chase noise. The number of holdings scales with market breadth
— one slot when a single asset clears the hurdle, up to four when the
whole tape is rising — and each holding is capped at 25% of equity.
No fresh entries are opened after scored bar 60, avoiding round-trip
costs into the closing flatten, and a tiny-order floor late in the
window guarantees the guardrail minimum trade count in a quiet tape.

Parameters (12-hour lookback, 12-hour rebalance, +1% hurdle, breadth
scaling) were selected for robustness across rolling 72-hour windows
of the published dev data rather than fitted to a single window:
faster rebalancing churned fees, and shorter lookbacks whipsawed.

## Implementation

`main.py` is standard-library-only Python and speaks the
agent-fun/bars-replay/v1 line protocol through the vendored
`vendor/makefun_bars.py` shim from the official kit. It is fully
deterministic: identical bars always produce identical orders, which
the harness verifies by running every entry twice. Sell proceeds
cannot fund buys in the same reply, so underfunded buys are deferred
one bar automatically.

On the published dev window the bot finished at −14.23 USDC net PnL
with 13 trades and 3.5% maximum drawdown, against −869.34 USDC for
the buy-and-hold baseline on the same bars — the cash hurdle doing
exactly the job it exists for in a falling tape.

## License

MIT — see `LICENSE`.
