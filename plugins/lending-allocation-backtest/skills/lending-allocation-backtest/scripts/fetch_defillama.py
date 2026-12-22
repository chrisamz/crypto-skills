"""Download daily lending-market history from DefiLlama's yields API into backtest_lending.py's CSV.

Standard library only. This is the only part of the plugin that uses the network, and it talks to
one host: yields.llama.fi (public, no key). It sends one request per pool to /chart/<pool-id>.

    python fetch_defillama.py --out rates.csv \
        aave_v3_usdc=aa70268e-4b52-42bf-a116-608b370f9501 \
        morpho_steakhouse_usdc=b55f43a8-f444-4cd8-a3a4-0a4e786ba566

Find pool ids at https://defillama.com/yields (the id is in each pool's URL) or in the JSON from
https://yields.llama.fi/pools. One row per pool per UTC day is kept (the last snapshot that day).
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request

HOST = "https://yields.llama.fi"


def to_rows(market: str, chart: dict) -> list[tuple[str, str, str, str, str]]:
    """DefiLlama /chart reply -> (date, market, apy_base, apy_reward, tvl_usd), last snapshot per day."""
    by_day: dict[str, dict] = {}
    for r in chart.get("data") or []:
        by_day[str(r["timestamp"])[:10]] = r
    out = []
    for day in sorted(by_day):
        r = by_day[day]
        if r.get("apyBase") is None:
            continue
        rew = r.get("apyReward")
        out.append((day, market, f"{float(r['apyBase']):.5f}",
                    "" if rew in (None, 0) else f"{float(rew):.5f}", f"{float(r.get('tvlUsd') or 0):.0f}"))
    return out


def fetch(pool: str, timeout: float) -> dict:
    url = f"{HOST}/chart/{pool}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}),
                                    timeout=timeout) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        sys.exit(f"{url}: HTTP {e.code}")
    except urllib.error.URLError as e:
        sys.exit(f"could not reach {HOST}: {e.reason}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Download DefiLlama pool history for backtest_lending.py.")
    ap.add_argument("pools", nargs="+", help="name=pool-id pairs")
    ap.add_argument("--out", required=True)
    ap.add_argument("--timeout", type=float, default=30.0)
    args = ap.parse_args()
    rows = []
    for pair in args.pools:
        name, _, pool = pair.partition("=")
        if not name or not pool:
            sys.exit(f"expected name=pool-id, got {pair!r}")
        got = to_rows(name, fetch(pool, args.timeout))
        print(f"{name}: {len(got)} days" + (f" ({got[0][0]} to {got[-1][0]})" if got else ""))
        rows += got
    rows.sort()
    with open(args.out, "w", encoding="utf-8") as f:
        f.write("date,market,apy_base,apy_reward,tvl_usd\n")
        f.writelines(",".join(r) + "\n" for r in rows)
    print(f"wrote {len(rows)} rows to {args.out}")


if __name__ == "__main__":
    main()
