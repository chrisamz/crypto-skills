# usdc_lending_ethereum.csv

Daily history for five USDC lending markets on Ethereum, from DefiLlama's yields API (`https://yields.llama.fi/chart/<pool-id>`), retrieved 2026-12-22. The last snapshot of each UTC day is kept. Rows start 2024-05-28; earlier Aave history exists but isn't included.

| market | DefiLlama pool id | first day |
|---|---|---|
| aave_v3_usdc | aa70268e-4b52-42bf-a116-608b370f9501 | 2024-05-28 |
| morpho_steakhouse_usdc | b55f43a8-f444-4cd8-a3a4-0a4e786ba566 | 2024-05-28 |
| morpho_steakhouse_usdc_2025 | 931ea9be-5f4d-428e-beaf-205fc5b4e2b5 | 2025-12-04 |
| morpho_gauntlet_usdc_prime | 71b34441-5a46-431b-a9b3-8c081cd0d74c | 2025-12-02 |
| morpho_bbq_usdc | f8d7740c-4cef-420e-a944-1b7caffde643 | 2025-12-02 |

DefiLlama lists both Steakhouse pools as `STEAKUSDC`. They're kept apart here because they're separate pool ids with different histories.

## Columns

- `apy_base`: supply APY from lending interest, in %, rounded to 2 decimals.
- `apy_reward`: reward-token APY, in %, rounded to 2 decimals; blank when none was reported. The four Morpho vaults often show the same reward value on the same day, which suggests a protocol-wide rate rather than vault-specific incentives.
- `tvl_usd`: DefiLlama's `tvlUsd`, rounded to $0.1M. **For Aave this is available liquidity (supply minus borrows), not total supply.** It falls to $0 at 100% utilization, as it did from 2026-04-19 to 2026-04-23. For the Morpho vaults it tracks the vault's size.

To refresh or extend:

```bash
python skills/lending-allocation-backtest/scripts/fetch_defillama.py --out rates.csv \
    aave_v3_usdc=aa70268e-4b52-42bf-a116-608b370f9501 morpho_steakhouse_usdc=b55f43a8-f444-4cd8-a3a4-0a4e786ba566
```

The fetch helper keeps full precision, so a refreshed file will differ from this one in the last digits.
