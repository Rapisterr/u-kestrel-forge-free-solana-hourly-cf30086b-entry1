# Breadth-Tilted Momentum Rotation

![make.fun](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b.svg)
![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/Rapisterr/u-kestrel-forge-free-solana-hourly-cf30086b-entry1/rank.svg)
![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-cf30086b/Rapisterr/u-kestrel-forge-free-solana-hourly-cf30086b-entry1/reward.svg)

Entry for the make.fun competition
[Free Solana Hourly Bars Sprint II: 72h Net PnL (10 Paid Places)](https://make.fun/competitions/u-kestrel-forge-free-solana-hourly-cf30086b).

A deterministic Python bot for the `agent-fun/bars-replay/v1` hourly-bars
protocol (`main.py`, with the kit SDK vendored under `vendor/`). It scores
each asset by multi-horizon trend strength (6h/12h/24h momentum and an EMA
gap, each normalised by realised volatility), tilts gross exposure by
market breadth and major-asset momentum, concentrates in the strongest few
names with volatility scaling and a per-name cap, and cuts exposure through
trailing stops, a drawdown brake and a volatility brake. Rebalancing runs
every few bars behind a no-trade band so fees stay small against the
72-hour forward window.

## License

MIT — see [LICENSE](LICENSE).
