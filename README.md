# crypto-skills

Claude skills for crypto research that's honest about the numbers.

## crypto-backtest-audit

Hand Claude a crypto or memecoin backtest, a trade log, a copy-trading result or a "this wallet is printing" claim. It checks for the traps that make losing strategies look profitable:

- **Look-ahead selection:** wallets or parameters chosen with data from the test period.
- **Survivorship:** hit rates that leave out the duds.
- **Tail dependence:** results that vanish without the top 1% of trades or the best few tokens.
- **Robustness:** a bootstrap by asset, not by trade, plus a first-half / second-half split.
- **Fill realism:** latency, pool reserves, price impact.
- **Costs:** venue fees, priority fees and tips.
- **Data errors:** dust pools, decimals, wicks.

You get back a verdict with the numbers behind it.

It ships a standard-library Python script that runs the quantitative checks on any trade CSV:

```bash
python scripts/audit_trades.py trades.csv --pnl pnl_usd --size size_usd \
    --asset mint --entity wallet --time entry_time --daily-loss-limit 60
```

It reports what's left without the top 1% of trades and the best few tokens, a bootstrap that resamples whole tokens, first-half vs second-half results, a pick-on-A / trade-on-B test for wallets, cost sensitivity, drawdown, a daily-loss-limit simulation, and wallets that look like the same operator.

The checks come from a real Solana copy-trading project in which a +10% backtest turned out to have no out-of-sample edge. The worked example is in `references/case-study.md`.

## solana-swap-explainer

Give Claude a Solana transaction signature or its JSON and it accounts for every lamport of a swap:

- **pump.fun bonding curve:** SOL into the curve, protocol and creator fees (the rates differ per token), reserves, price before and after, price impact.
- **PumpSwap:** pool reserves, fill price, price impact, the fee rates the pool declared, and how far the fill fell short of a no-fee fill.
- **Any venue:** network fee split into base and priority, exact rent, a list of who received SOL and tokens (pool, fee accounts, tips, a router taking a cut), and an all-in price against the pool price before the trade.

The decoder works offline on a transaction file. A separate helper downloads a transaction from the RPC address you give it; there is no built-in endpoint.

```bash
python scripts/explain_swap.py examples/pumpfun_buy.json
```

Checked against recorded mainnet transactions: pump.fun fills reproduce to within 1 part in 10 million, PumpSwap fills to within 0.01%.

## lending-allocation-backtest

Ask Claude where to put stablecoins across DeFi lending markets, or whether a vault's "we beat Aave" is real. It backtests hold, equal-weight and yield-chasing strategies on daily rate history:

- **No look-ahead:** each day's allocation is decided on the previous day's data. A perfect-foresight oracle is reported separately as the ceiling.
- **Real frictions:** gas per transaction, position caps as a share of each market's TVL, and withdrawals limited by available liquidity, so exits get stuck at 100% utilization.
- **The comparisons that matter:** against the best single market, not just the benchmark, plus a 14-day block bootstrap, a half-by-half split, a parameter grid, a walk-forward test, and capacity at several capital sizes.

It ships real DefiLlama history for Aave v3 USDC and four Morpho USDC vaults on Ethereum, May 2024 to December 2026, and a helper to fetch any other pool.

```bash
python scripts/backtest_lending.py examples/usdc_lending_ethereum.csv --start 2025-12-04 \
    --benchmark aave_v3_usdc --liquidity-markets aave_v3_usdc --capital 10000000
```

On that data:
- With two markets, switching adds a steady 15–35 bps over Aave.
- Across five markets at $1M, the 145 bps edge over Aave is just holding the highest-yield vault.
- At $10M+ switching does add ~20 bps over the best single market, robust in the bootstrap, while the excess over Aave shrinks from 145 to 30 bps between $1M and $50M.

The worked example is in `references/results.md`.

## Install (Claude Code)

```
/plugin marketplace add chrisamz/crypto-skills
/plugin install crypto-backtest-audit@crypto-skills
/plugin install solana-swap-explainer@crypto-skills
/plugin install lending-allocation-backtest@crypto-skills
```

Then just ask, for example: "here's my bot's trade log, is the edge real?"

To use a skill in claude.ai, download its `.skill` file from the [releases page](https://github.com/chrisamz/crypto-skills/releases) and upload it under Settings, Skills.

## Tests

```bash
pip install pytest
pytest -q tests
```

The tests use hand-computed cases and the bundled examples:
- the audit metrics and flags;
- the swap decoder's README accuracy claims, checked against the recorded mainnet transactions;
- the backtest's timing, which proves a strategy can't trade on the day it observes;
- daily compounding, gas, size caps, liquidity-limited withdrawals and hysteresis.

CI runs them on Python 3.10, 3.12 and 3.13. The scripts themselves need only Python 3.8+.

## Privacy and support

No plugin sends anything to the author:
- `crypto-backtest-audit` and the lending backtest work fully offline.
- `solana-swap-explainer` only contacts the RPC you choose.
- The lending fetch helper only contacts DefiLlama's public yields API. See each plugin's `PRIVACY.md`. For help or to report a problem, open an [issue](https://github.com/chrisamz/crypto-skills/issues).

## Disclaimer

These are analysis tools, not investment advice. A skill that says a backtest "survives the checks" is telling you the evidence is consistent with an edge, not that you will make money. Paper-trade forward before risking capital.

## License

MIT
