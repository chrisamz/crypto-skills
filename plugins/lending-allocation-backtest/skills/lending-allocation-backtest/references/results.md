# Worked example: Aave v3 vs Morpho USDC vaults on Ethereum

Data: `examples/usdc_lending_ethereum.csv`, daily DefiLlama snapshots retrieved 2026-12-22. All runs use base APY only (no reward tokens), $20 gas per transaction, a 10% cap on each Morpho vault's TVL, Aave as both benchmark and overflow, and Aave withdrawals limited by its available liquidity. Chase is `lookback 7 days, threshold 50 bps` unless noted. Every number below comes from `backtest_lending.py`; rerun the commands to reproduce.

## 1. Long window, two markets (2024-06-27 to 2026-12-22, 909 days, $1M)

```bash
python scripts/backtest_lending.py examples/usdc_lending_ethereum.csv \
    --markets aave_v3_usdc,morpho_steakhouse_usdc --benchmark aave_v3_usdc --liquidity-markets aave_v3_usdc
```

| strategy | annualized | vs Aave |
|---|---|---|
| hold Aave v3 USDC | 4.42% | |
| hold Morpho Steakhouse USDC | 4.62% | +20 bps |
| equal weight, monthly | 4.52% | +10 bps |
| chase (45 transactions, $900 gas) | 4.77% | +36 bps |
| oracle (look-ahead, no gas) | 5.08% | +66 bps |

- Chase spent 72% of the time in Steakhouse and 28% in Aave.
- Against Aave, the 14-day block bootstrap gives P(chase wins) = 1.000, with a 5th–95th percentile of 22–47 bps/yr.
- Against simply holding Steakhouse it's thinner: P = 0.969 and +2 to +31 bps. Most of the edge over Aave is being in Steakhouse at all.
- Chase wins in both halves: 5.74% vs 5.28%, then 3.82% vs 3.57%.
- The grid cell picked on the first half (7 days, 25 bps) ranked 5 of 25 on the second.
- Chase captured 54% of the oracle's spread.

**Reading:** with two markets the switching rule adds a small but steady 15–35 bps. It's real, but small enough that the gas, monitoring and operational risk of an active strategy decide whether it's worth running.

## 2. Recent window, five markets (2025-12-04 to 2026-12-22, 384 days)

```bash
python scripts/backtest_lending.py examples/usdc_lending_ethereum.csv --start 2025-12-04 \
    --benchmark aave_v3_usdc --liquidity-markets aave_v3_usdc [--capital N]
```

| strategy | $1M | $10M | $50M |
|---|---|---|---|
| hold Aave v3 USDC | 3.49% | 3.49% | 3.49% |
| hold Morpho BBQ USDC (overflow to Aave) | 4.96% | 3.98% | 3.60% |
| equal weight | 4.02% | 3.90% | 3.71% |
| chase | 4.93% | 4.23% | 3.78% |
| oracle (look-ahead, no gas) | 5.33% | 4.50% | 3.90% |
| **chase vs Aave** | **+145 bps** | **+75 bps** | **+30 bps** |
| chase vs best single market, P(win) | −2 bps, 0.40 | +25 bps, 1.00 | +19 bps, 1.00 |

Three findings that a single "beats Aave" number hides:

1. **At $1M the edge is market selection, not switching.** Chase sat in Morpho BBQ USDC 80% of the time. Holding BBQ and sending the overflow to Aave did the same (−2 bps, bootstrap P = 0.40). BBQ paid more all year, and the backtest can't say whether that premium was worth BBQ's risk.
2. **Capacity is the binding constraint.** BBQ held roughly $2–50M. With a 10% cap it absorbs only a fraction of $10M, so the excess over Aave falls from 145 to 75 to 30 bps as capital grows. At $10M and above, switching among the remaining vaults starts to matter: +19 to +25 bps over the best single market, robust in the bootstrap. That's the size range where an allocator earns its fee.
3. **Liquidity can trap exits.** Aave USDC's available liquidity hit $0 for several days in April 2026, while its supply APY briefly read 12.6%. At $50M, chase hit that limit on one day. Any allocator that treats Aave as instantly withdrawable is wrong exactly when it matters.

Robustness: chase beats Aave in both halves (4.10% vs 3.36%, then 5.78% vs 3.61%) at $1M. The grid is flat on the second half: every lookback and threshold lands within ~11 bps of the others. The parameters barely matter here, which is reassuring; there's nothing to overfit.

With reward APY included (`--rewards`), each Morpho hold rises about 10 bps (9–13 bps). The conclusions don't change, and DefiLlama reports nearly the same reward rate across all four vaults.

## 3. What this example does not show

- **Whether BBQ's yield premium paid for its risk.** That needs collateral composition and bad-debt history, not a yield series.
- **Rate impact.** A $50M deposit into a $100M vault would itself lower the rate. The 10% cap is a stand-in.
- **Long-run behaviour of the newer vaults.** Three of the five have only about a year of history: one rate regime, maybe two.
