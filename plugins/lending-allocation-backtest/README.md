# lending-allocation-backtest

A Claude skill that backtests where to put stablecoins across DeFi lending markets, and whether moving between them beats just holding one.

## What it tests

- **Strategies:** hold one market; equal weight with monthly rebalancing; chase the best trailing APY, switching only past a bps threshold; and a perfect-foresight oracle as the ceiling.
- **Realism:**
  - No look-ahead: each day's allocation is decided on the previous day's data.
  - Gas per deposit and withdrawal.
  - Position caps as a share of each market's TVL, with overflow sent to the benchmark.
  - Withdrawals limited by available liquidity, so an exit can get stuck at 100% utilization.
- **Robustness:**
  - A 14-day block bootstrap of excess return, against the benchmark and against the best single market.
  - First half against second half.
  - A 5×5 grid of lookback and threshold.
  - A walk-forward test: pick parameters on the first half, run them on the second.

## Use it

Ask Claude things like:

1. "Would rotating USDC between Aave and Morpho vaults have beaten just holding Aave? Use the bundled data."
2. "How much capital could this allocation rule take before the edge disappears?"
3. "This vault says it earns 1.5% more than Aave. Here's its rate history. Is that switching skill or just a riskier market?"

Real data for Aave v3 USDC and four Morpho USDC vaults on Ethereum, May 2024 to December 2026, is in `examples/`. The full worked results are in `skills/lending-allocation-backtest/references/results.md`. The short version:
- With two markets, switching adds a steady 15–35 bps.
- Across five markets at $1M, the 145 bps "edge" over Aave is just holding the highest-yield vault.
- The edge shrinks from 145 to 30 bps as capital grows from $1M to $50M.
- Aave USDC had zero withdrawable liquidity for several days in April 2026.

Run it yourself:

```bash
python skills/lending-allocation-backtest/scripts/backtest_lending.py examples/usdc_lending_ethereum.csv \
    --start 2025-12-04 --benchmark aave_v3_usdc --liquidity-markets aave_v3_usdc
```

## What it runs

- `scripts/backtest_lending.py` reads one CSV and prints a report. It works fully offline and uses only the Python standard library.
- `scripts/fetch_defillama.py` downloads daily pool history from DefiLlama's public yields API when you want fresh or different markets. It's the only part that uses the network. It sends one request per pool, to `yields.llama.fi` only, with no key.
- The plugin has no hooks, no MCP servers and no background processes. It never signs or sends transactions.

## Privacy and support

- Privacy policy: [PRIVACY.md](PRIVACY.md). Nothing is sent to the author.
- Support: open an issue at https://github.com/chrisamz/crypto-skills/issues

## Not investment advice

This is an analysis tool. Higher yield usually pays for more risk, such as collateral quality, curator decisions and liquidity, and a yield series doesn't show that risk.
