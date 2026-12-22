---
name: lending-allocation-backtest
description: Backtests how to allocate stablecoins across DeFi lending markets (Aave, Morpho vaults, Spark, Compound, Euler and similar) from daily rate history, and says honestly whether a rebalancing rule beats just holding one market. Simulates hold, equal-weight, trailing-yield "chase" with hysteresis, and a perfect-foresight ceiling, with no look-ahead, gas per transaction, size caps as a share of each market's TVL, and withdrawals limited by available liquidity when utilization hits 100%. Reports block-bootstrap confidence, half-by-half stability, a parameter grid and a walk-forward test. Use this whenever someone asks which lending market or vault to put USDC/USDT/DAI in, whether a yield aggregator or vault strategy really adds yield, wants to compare Aave and Morpho rates over time, design or review an allocation or rebalancing rule, size how much capital a lending strategy can absorb, or check a "we earn X% more than Aave" claim, even if they don't say "backtest".
---

# Lending allocation backtest

A stablecoin allocator looks good when you compare it with the wrong thing. "Beats Aave by 145 bps" can mean "held the riskiest vault and switched nothing." "Our rule earns 5%" can mean "at $1M; at $50M the small vaults are full." This skill runs the comparison properly and says which of those it is.

`references/results.md` is a worked example on real DefiLlama data for Aave v3 and four Morpho USDC vaults on Ethereum. Read it to see what each check catches.

## Workflow

### 1. Get daily rate history

The script reads a long CSV: `date,market,apy_base,apy_reward,tvl_usd`, one row per market per day.

- **Bundled data:** `examples/usdc_lending_ethereum.csv` has Aave v3 USDC and four Morpho USDC vaults on Ethereum (May 2024 to Dec 2026). `examples/README.md` gives the pool ids and what each column means.
- **Fresh or other markets:** `scripts/fetch_defillama.py name=pool-id ... --out rates.csv` downloads from DefiLlama's public yields API. Pool ids are in each pool's URL at defillama.com/yields. It's the only part that uses the network, and it contacts only yields.llama.fi.
- **The user's own data:** any source works if it's reshaped to those columns. Say what you did to reshape it.

Before running, check what `tvl_usd` means for each market, because it changes the model:
- For Aave, DefiLlama's `tvlUsd` is **available liquidity** (supply minus borrows). It drops to 0 when utilization hits 100%. Pass those markets in `--liquidity-markets`, so withdrawals are capped by it and deposits are not.
- For Morpho vaults it behaves like the vault's size. The position is capped at `--cap` (default 10%) of it.

### 2. Run it

```bash
python <skill-dir>/scripts/backtest_lending.py rates.csv --benchmark aave_v3_usdc \
    --liquidity-markets aave_v3_usdc [--markets a,b,c] [--start YYYY-MM-DD] [--end YYYY-MM-DD] \
    [--capital 1000000] [--cap 0.10] [--gas-usd 20] [--rewards] [--lookback 7] [--threshold 50] \
    [--json out.json]
```

Standard library only. Choose the window deliberately. Markets that start later are allowed, but their hold rows sit in the benchmark until their data begins, and the report lists them. Usually run two windows:
- the longest window where the main markets all exist;
- a recent window that includes every market.

Always run at least three capital sizes (e.g. $1M, $10M, $50M). Capacity is usually the real finding.

| option | what it does |
|---|---|
| `--benchmark` | the market the "hold" baseline uses, and where overflow above size caps goes |
| `--liquidity-markets` | markets whose `tvl_usd` is withdrawable cash, so exits can get stuck |
| `--cap` | max share of a market's TVL the position may take |
| `--gas-usd` | cost per deposit or withdrawal. Ethereum mainnet is roughly $2–50; L2s are cents |
| `--rewards` | add `apy_reward` to `apy_base`. Off by default, because reward tokens must be claimed and sold, and DefiLlama often reports one generic reward rate across vaults |
| `--lookback`, `--threshold` | the chase rule: trailing mean over N days, and switch only when the best beats the current market by M bps |

### 3. Read the result: the comparisons that matter

The report flags each of these. Interpret them; don't just paste them.

1. **Against the best single market, not just the benchmark.** If chase beats Aave but ties with holding the highest-yield vault, the edge is market selection, and the switching adds nothing. Market selection may be fine, but it's a different claim: it's a bet on that vault's curator and collateral. Higher yield usually pays for more risk.
2. **Against the oracle.** The oracle sees each day's rates in advance and pays no gas: it's the ceiling. "Captures 54% of the available spread" is more informative than a raw bps number.
3. **Block bootstrap, not i.i.d.** Daily rates are autocorrelated for weeks, so the bootstrap resamples 14-day blocks of excess returns. P(excess > 0) below 0.95 means the edge isn't established.
4. **Halves and walk-forward.** Does chase win in both halves? Does the grid cell picked on the first half still do well on the second? Ties share a rank, and the persistence flag only fires when the grid's results actually spread by more than 10 bps.
5. **Capacity.** As capital grows, small vaults hit their cap and the excess shrinks toward zero. Report the size at which the strategy stops being worth running.
6. **Liquidity.** Count the days a strategy wanted out of a market at 100% utilization and couldn't leave. In the bundled data this happened to Aave USDC in April 2026.

### 4. Say what the model leaves out

The model leaves these out. Name each one that matters for the user's question:
- **Rate impact of our own deposit.** A large deposit lowers utilization and the rate; the size cap is a stand-in, not a rate model.
- **Snapshot APYs.** DefiLlama gives one APY snapshot per day. The model accrues that rate for the whole day, and single-day spikes are often snapshot noise.
- **Credit and curator risk.** Bad debt, oracle failures and vault losses aren't in a yield series.
- **Withdrawal queues.** For Morpho vaults, withdrawable liquidity depends on the underlying markets, which this data doesn't have.

### 5. Verdict

Lead with one sentence, for example: "Switching adds ~15 bps over holding the best market, robust in both halves, up to ~$10M; above that the small vaults are full." Then give the table of strategies, the flags that matter, and the caveats from step 4. If the user is choosing where to deposit, describe the trade-off. Don't recommend a vault: this is analysis, not investment advice.
