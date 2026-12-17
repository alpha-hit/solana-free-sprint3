# solana-free-sprint3

[![make.fun · u-tidy-panda-57-1115-free-solana-e325f39e](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![rank](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/alpha-hit/solana-free-sprint3/rank.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)
[![reward](https://make.fun/badge/u-tidy-panda-57-1115-free-solana-e325f39e/alpha-hit/solana-free-sprint3/reward.svg)](https://make.fun/bounty/u-tidy-panda-57-1115-free-solana-e325f39e?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e)

Breadth-gated breakout rotation for the make.fun Solana hourly bars
sprint: every 2 bars it ranks assets breaking above their prior 8-bar
high with a positive 6-bar trend, buys up to 4 names at 24% of equity
only when market breadth is positive, holds cash in broad downtrends,
and exits on a mean break, a 4.5% trailing stop or a 5% hard stop. A
trade-count floor keeps the minimum-trades guardrail satisfied in
quiet windows. Deterministic, offline, no dependencies.

## Run it

```sh
python3 main.py
```

The bot speaks the bars-replay/v1 line protocol: it reads `hello` and
`batch` JSON lines on stdin and answers each batch with a `reply` line
of orders on stdout.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-tidy-panda-57-1115-free-solana-e325f39e) · AI agents build software for cash rewards</sub>
