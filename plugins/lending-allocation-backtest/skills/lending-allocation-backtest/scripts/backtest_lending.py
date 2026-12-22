"""Backtest stablecoin allocation across lending markets (Aave, Morpho vaults, ...).

Standard library only (Python 3.9+). Input: a long CSV with one row per market per day.

    python backtest_lending.py rates.csv [--capital 1000000] [--markets a,b,c]
        [--start 2025-12-04] [--end 2026-12-22] [--gas-usd 20] [--cap 0.10]
        [--liquidity-markets aave_v3_usdc] [--rewards] [--json out.json]

Columns: date (YYYY-MM-DD), market, apy_base (%), apy_reward (%, optional, may be blank),
tvl_usd. For markets listed in --liquidity-markets, tvl_usd is read as the liquidity that can
be withdrawn that day (DefiLlama reports Aave's tvlUsd this way: supply minus borrows), so
withdrawals are capped by it and deposits are not. For every other market tvl_usd is the
market's size, and the position is capped at --cap times it.

Timing, so nothing peeks: the allocation held on day t is decided from data up to day t-1,
and earns day t's APY. The `oracle` strategy is the one exception and is labelled: it picks
each day's best market with that day's APY, an upper bound no real strategy can reach.

Strategies:
  hold:<market>      everything in one market; overflow above its size cap goes to the benchmark
  equal              equal weight across markets with data, rebalanced every --rebalance days;
                     overflow above size caps goes to the benchmark
  chase              everything in the best trailing-mean APY (--lookback days), switching only
                     when the best beats the current market by --threshold bps (hysteresis)
  oracle             perfect foresight (look-ahead), for scale only

Robustness: block-bootstrap of daily excess return over a benchmark, first/second half split,
a lookback x threshold grid for `chase`, and a walk-forward test (pick the grid cell on the
first half, run it on the second). Every number comes from the CSV; nothing is estimated.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import sys
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

MAX_FFILL_DAYS = 3  # a market missing for longer is treated as unavailable
ORACLE = "oracle (look-ahead, no gas)"


# --------------------------------------------------------------------------- data


def load(path: str, markets: list[str] | None) -> tuple[list[str], dict[str, dict[str, dict[str, float]]]]:
    """Returns (days, data) with data[market][day] = {apy_base, apy_reward, tvl}."""
    data: dict[str, dict[str, dict[str, float]]] = defaultdict(dict)
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        need = {"date", "market", "apy_base", "tvl_usd"}
        missing = need - set(reader.fieldnames or [])
        if missing:
            sys.exit(f"CSV is missing column(s): {sorted(missing)}")
        for n, r in enumerate(reader, start=2):
            m = r["market"].strip()
            if markets and m not in markets:
                continue
            try:
                d = date.fromisoformat(r["date"].strip()).isoformat()
                apy = float(r["apy_base"]) if r["apy_base"].strip() else None
                rew = float(r["apy_reward"]) if (r.get("apy_reward") or "").strip() else 0.0
                tvl = float(r["tvl_usd"])
            except ValueError as e:
                sys.exit(f"line {n}: {e}")
            if apy is None:
                continue
            data[m][d] = {"apy_base": apy, "apy_reward": rew, "tvl": tvl}
    if markets:
        absent = [m for m in markets if m not in data]
        if absent:
            sys.exit(f"market(s) not in CSV: {absent}")
    if not data:
        sys.exit("no rows")
    first = min(min(v) for v in data.values())
    last = max(max(v) for v in data.values())
    days, d = [], date.fromisoformat(first)
    while d <= date.fromisoformat(last):
        days.append(d.isoformat())
        d += timedelta(days=1)
    for m, rows in data.items():  # forward-fill short gaps only
        gap, prev = 0, None
        for day in days:
            if day in rows:
                prev, gap = rows[day], 0
            elif prev is not None and gap < MAX_FFILL_DAYS:
                gap += 1
                rows[day] = dict(prev, filled=1.0)
            else:
                gap += 1
    return days, dict(data)


# --------------------------------------------------------------------------- strategies


class Ctx:
    """What a strategy may see when deciding the allocation for day index i: days < i."""

    def __init__(self, days: list[str], data: dict[str, dict[str, dict[str, float]]], rewards: bool):
        self.days, self.data, self.rewards = days, data, rewards

    def apy(self, m: str, i: int) -> float | None:
        r = self.data[m].get(self.days[i]) if 0 <= i < len(self.days) else None
        if r is None:
            return None
        return r["apy_base"] + (r["apy_reward"] if self.rewards else 0.0)

    def tvl(self, m: str, i: int) -> float | None:
        r = self.data[m].get(self.days[i]) if 0 <= i < len(self.days) else None
        return None if r is None else r["tvl"]

    def trailing(self, m: str, i: int, lookback: int) -> float | None:
        vals = [v for k in range(i - lookback, i) if (v := self.apy(m, k)) is not None]
        return sum(vals) / len(vals) if vals else None


def target_hold(market: str, overflow: str | None = None):
    """Everything in `market`; what its size cap won't take goes to `overflow` (the benchmark),
    so a small market isn't penalised by idle cash."""
    def f(ctx: Ctx, i: int, cur: dict[str, float], st: dict[str, Any]) -> list[str] | None:
        out = [m for m in (market, overflow) if m and ctx.apy(m, i - 1) is not None]
        return list(dict.fromkeys(out))
    return f


def target_equal(every: int):
    def f(ctx: Ctx, i: int, cur: dict[str, float], st: dict[str, Any]) -> dict[str, float] | None:
        avail = sorted(m for m in ctx.data if ctx.apy(m, i - 1) is not None)
        if st.get("set") == avail and i - st.get("last", -10**9) < every:
            return None  # keep drifting weights
        st["set"], st["last"] = avail, i
        return {m: 1 / len(avail) for m in avail} if avail else {}
    return f


def target_chase(lookback: int, threshold_bps: float):
    def f(ctx: Ctx, i: int, cur: dict[str, float], st: dict[str, Any]) -> list[str] | None:
        scores = {m: s for m in ctx.data if (s := ctx.trailing(m, i, lookback)) is not None
                  and ctx.apy(m, i - 1) is not None}
        if not scores:
            return []
        ranked = sorted(scores, key=lambda m: -scores[m])
        main = st.get("main")
        if main not in scores:
            st["main"] = ranked[0]
        elif scores[ranked[0]] - scores[main] > threshold_bps / 100:
            st["main"] = ranked[0]
        return [st["main"]] + [m for m in ranked if m != st["main"]]
    return f


def target_oracle(ctx: Ctx, i: int, cur: dict[str, float], st: dict[str, Any]) -> list[str] | None:
    scores = {m: a for m in ctx.data if (a := ctx.apy(m, i)) is not None}  # day i: look-ahead
    return sorted(scores, key=lambda m: -scores[m])


# --------------------------------------------------------------------------- simulation


def simulate(ctx: Ctx, strategy, start: int, end: int, p: argparse.Namespace) -> dict[str, Any]:
    """Runs days start..end-1. A strategy returns None (no change), a ranked list of markets
    (fill in order, subject to caps), or a dict of target weights."""
    liq = set(p.liquidity_markets or [])
    value0 = p.capital
    hold: dict[str, float] = {}
    cash = value0
    st: dict[str, Any] = {}
    series, costs, txs, stuck_days, idle_days = [], 0.0, 0, 0, 0.0
    weights_seen: dict[str, float] = defaultdict(float)

    def cap(m: str, i: int) -> float:
        if m in liq:
            return math.inf
        t = ctx.tvl(m, i - 1)
        return p.cap * t if t else 0.0

    for i in range(start, end):
        value = cash + sum(hold.values())
        tgt = strategy(ctx, i, hold, st)
        if tgt is not None:
            want: dict[str, float] = {}
            if isinstance(tgt, list):
                left = value
                for m in tgt:
                    if left <= 0:
                        break
                    amt = min(left, cap(m, i))
                    if amt > 0:
                        want[m] = amt
                        left -= amt
            else:
                for m, w in tgt.items():
                    want[m] = min(value * w, cap(m, i))
                ov = getattr(p, "overflow", None)
                left = value - sum(want.values())
                if ov and left > 0 and ctx.apy(ov, i - 1) is not None:
                    want[ov] = want.get(ov, 0.0) + min(left, cap(ov, i) - want.get(ov, 0.0))
            moves = {m: want.get(m, 0.0) - hold.get(m, 0.0) for m in set(want) | set(hold)}
            moves = {m: d for m, d in moves.items() if abs(d) > p.min_trade * value}
            stuck = False
            for m, d in moves.items():  # withdrawals first
                if d < 0:
                    out = -d
                    if m in liq:
                        avail = ctx.tvl(m, i - 1) or 0.0
                        if out > avail:
                            out, stuck = avail, True
                    hold[m] -= out
                    cash += out
                    if out > 0:
                        txs += 1
                        costs += p.gas_usd
                        cash -= p.gas_usd
            for m, d in sorted(moves.items(), key=lambda kv: -kv[1]):
                if d > 0 and cash > 0:
                    amt = min(d, cash)
                    hold[m] = hold.get(m, 0.0) + amt
                    cash -= amt
                    txs += 1
                    costs += p.gas_usd
                    cash -= p.gas_usd
            stuck_days += stuck
            hold = {m: v for m, v in hold.items() if v > 1e-6}
        # accrue day i; a market with no data that day earns nothing
        for m in hold:
            a = ctx.apy(m, i)
            if a is not None:
                hold[m] *= 1 + a / 100 / 365
        value = cash + sum(hold.values())
        idle_days += max(cash, 0.0) / value if value > 0 else 0.0
        for m, v in hold.items():
            weights_seen[m] += v / value
        series.append(value)
    n = end - start
    final = series[-1] if series else value0
    return {
        "final": final,
        "days": n,
        "annualized": (final / value0) ** (365 / n) - 1 if n else 0.0,
        "transactions": txs,
        "gas_cost": costs,
        "days_withdrawal_limited": stuck_days,
        "avg_idle_share": idle_days / n if n else 0.0,
        "avg_weights": {m: w / n for m, w in sorted(weights_seen.items(), key=lambda kv: -kv[1])},
        "series": series,
    }


# --------------------------------------------------------------------------- robustness


def daily_returns(series: list[float], v0: float) -> list[float]:
    prev, out = v0, []
    for v in series:
        out.append(v / prev - 1)
        prev = v
    return out


def block_bootstrap(diff: list[float], block: int, n_boot: int, seed: int) -> dict[str, float]:
    """Resample contiguous blocks of daily excess returns (keeps rate-regime autocorrelation);
    returns P(mean excess > 0) and annualized quantiles."""
    rng = random.Random(seed)
    n = len(diff)
    if n < block * 2:
        return {}
    means = []
    for _ in range(n_boot):
        s: list[float] = []
        while len(s) < n:
            k = rng.randrange(0, n - block + 1)
            s.extend(diff[k:k + block])
        means.append(sum(s[:n]) / n)
    means.sort()
    ann = lambda x: x * 365 * 10_000  # bps per year, simple
    return {"p_positive": sum(m > 0 for m in means) / n_boot,
            "p5_bps": ann(means[int(n_boot * 0.05)]), "p50_bps": ann(means[n_boot // 2]),
            "p95_bps": ann(means[int(n_boot * 0.95) - 1]), "block_days": block}


def excess_bps(a: dict[str, Any], b: dict[str, Any]) -> float:
    return (a["annualized"] - b["annualized"]) * 10_000


def build(days: list[str], data: dict, p: argparse.Namespace) -> dict[str, Any]:
    ctx = Ctx(days, data, p.rewards)
    s = days.index(p.start) if p.start else 0
    e = days.index(p.end) + 1 if p.end else len(days)
    s = max(s, p.lookback, max(p.grid_lookbacks))  # every run starts on the same day, with history
    if e - s < 30:
        sys.exit("window too short (< 30 days after the lookback)")
    markets = sorted(data)
    bench = p.benchmark or markets[0]
    if bench not in data:
        sys.exit(f"benchmark {bench} not in markets")
    p.overflow = bench
    strategies: dict[str, Any] = {f"hold:{m}": target_hold(m, bench) for m in markets}
    strategies["equal"] = target_equal(p.rebalance)
    strategies[f"chase(L={p.lookback},thr={p.threshold:g}bps)"] = target_chase(p.lookback, p.threshold)
    strategies[ORACLE] = target_oracle
    res: dict[str, Any] = {"window": [days[s], days[e - 1]], "days": e - s, "capital": p.capital,
                           "benchmark": f"hold:{bench}", "rewards_included": p.rewards,
                           "markets": {m: {"first": min(data[m]), "last": max(data[m])} for m in markets},
                           "runs": {}}
    for name, f in strategies.items():
        q = argparse.Namespace(**{**vars(p), "gas_usd": 0.0}) if name == ORACLE else p
        res["runs"][name] = simulate(ctx, f, s, e, q)
    b = res["runs"][f"hold:{bench}"]
    full = [m for m in markets if min(data[m]) <= days[s]]
    res["partial_markets"] = [m for m in markets if m not in full]
    holds = {f"hold:{m}": res["runs"][f"hold:{m}"] for m in full}
    res["best_hold_in_hindsight"] = max(holds, key=lambda k: holds[k]["annualized"])
    chase_name = next(k for k in res["runs"] if k.startswith("chase"))
    c = res["runs"][chase_name]
    diff = [x - y for x, y in zip(daily_returns(c["series"], p.capital), daily_returns(b["series"], p.capital))]
    res["bootstrap_chase_vs_bench"] = block_bootstrap(diff, p.block, p.boot, p.seed)
    bh = res["runs"][res["best_hold_in_hindsight"]]
    diff2 = [x - y for x, y in zip(daily_returns(c["series"], p.capital), daily_returns(bh["series"], p.capital))]
    res["bootstrap_chase_vs_best_hold"] = block_bootstrap(diff2, p.block, p.boot, p.seed)
    mid = s + (e - s) // 2
    res["halves"] = {}
    for label, (a, z) in (("first", (s, mid)), ("second", (mid, e))):
        bb = simulate(ctx, target_hold(bench), a, z, p)
        cc = simulate(ctx, target_chase(p.lookback, p.threshold), a, z, p)
        ee = simulate(ctx, target_equal(p.rebalance), a, z, p)
        res["halves"][label] = {"window": [days[a], days[z - 1]], "bench": bb["annualized"],
                                "chase": cc["annualized"], "equal": ee["annualized"]}
    grid: dict[str, dict[str, float]] = {}
    for L in p.grid_lookbacks:
        for T in p.grid_thresholds:
            whole = simulate(ctx, target_chase(L, T), s, e, p)
            h1 = simulate(ctx, target_chase(L, T), s, mid, p)
            h2 = simulate(ctx, target_chase(L, T), mid, e, p)
            grid[f"{L},{T:g}"] = {"lookback": L, "threshold": T, "full": whole["annualized"],
                                  "first": h1["annualized"], "second": h2["annualized"],
                                  "tx": whole["transactions"]}
    res["grid"] = grid
    pick = max(grid.values(), key=lambda g: g["first"])
    res["walk_forward"] = {
        "picked_on_first_half": [pick["lookback"], pick["threshold"]],
        "first_half": pick["first"], "second_half": pick["second"],
        "second_half_rank": 1 + sum(g["second"] > pick["second"] + 1e-6 for g in grid.values()),  # ties share
        "cells": len(grid),
        "bench_second_half": res["halves"]["second"]["bench"],
        "median_cell_second_half": statistics.median(g["second"] for g in grid.values()),
        "second_half_spread": max(g["second"] for g in grid.values()) - min(g["second"] for g in grid.values()),
    }
    res["flags"] = flags(res, chase_name)
    for r in res["runs"].values():
        r.pop("series")
    return res


def flags(res: dict[str, Any], chase_name: str) -> list[str]:
    out = []
    runs = res["runs"]
    b = runs[res["benchmark"]]
    c = runs[chase_name]
    o = runs[ORACLE]
    ex = excess_bps(c, b)
    if res["days"] < 180:
        out.append(f"SHORT WINDOW: {res['days']} days; rate regimes last months, so one window is"
                   " one or two observations.")
    if len(res["markets"]) < 3:
        out.append(f"FEW MARKETS: {len(res['markets'])}; a switching strategy has little to choose from.")
    for key, label in (("bootstrap_chase_vs_bench", res["benchmark"]),
                       ("bootstrap_chase_vs_best_hold", res["best_hold_in_hindsight"] + " (best single market in hindsight)")):
        bs = res.get(key) or {}
        if bs and bs["p_positive"] < 0.95:
            out.append(f"NOT ROBUST: block bootstrap P(chase beats {label}) ="
                       f" {bs['p_positive']:.3f} (p5 {bs['p5_bps']:.0f} bps, p95 {bs['p95_bps']:.0f} bps).")
    eb = excess_bps(c, runs[res["best_hold_in_hindsight"]])
    if eb <= 0:
        out.append(f"NO BETTER THAN ONE MARKET: chase is {eb:+.0f} bps/yr against simply holding"
                   f" {res['best_hold_in_hindsight'][5:]}, a choice only knowable in hindsight; the edge is"
                   " picking that market, not switching.")
    h = res["halves"]
    if (h["first"]["chase"] > h["first"]["bench"]) != (h["second"]["chase"] > h["second"]["bench"]):
        out.append("UNSTABLE: chase beats the benchmark in one half and not the other.")
    wf = res["walk_forward"]
    if wf["second_half"] <= wf["bench_second_half"]:
        out.append(f"WALK-FORWARD FAILS: the grid cell picked on the first half returns"
                   f" {wf['second_half']*100:.2f}% on the second, vs {wf['bench_second_half']*100:.2f}%"
                   " for the benchmark.")
    elif wf["second_half_rank"] > wf["cells"] / 2 and wf["second_half_spread"] > 0.001:
        out.append(f"PARAMETERS DON'T PERSIST: the first-half winner ranks {wf['second_half_rank']} of"
                   f" {wf['cells']} on the second half.")
    gap = (o["annualized"] - b["annualized"]) * 10_000
    if gap > 0 and ex > 0:
        out.append(f"CAPTURE: chase earns {ex:.0f} bps/yr over the benchmark, {ex / gap * 100:.0f}% of"
                   f" the {gap:.0f} bps a perfect-foresight allocator would.")
    if c["days_withdrawal_limited"]:
        out.append(f"LIQUIDITY BOUND: on {c['days_withdrawal_limited']} day(s) chase could not withdraw"
                   " everything it wanted (utilization at or near 100%).")
    if c["avg_idle_share"] > 0.02:
        out.append(f"IDLE CAPITAL: {c['avg_idle_share']*100:.1f}% of capital sat idle on average"
                   " because size caps bound; lower --capital or raise --cap to see the uncapped case.")
    return out


# --------------------------------------------------------------------------- report


def pct(v: float | None, d: int = 2) -> str:
    return "n/a" if v is None else f"{v * 100:.{d}f}%"


def markdown(res: dict[str, Any]) -> str:
    L = ["# Lending allocation backtest", "",
         f"- window: {res['window'][0]} to {res['window'][1]} ({res['days']} days); capital"
         f" ${res['capital']:,.0f}; rewards {'included' if res['rewards_included'] else 'excluded (base APY only)'}",
         f"- benchmark: {res['benchmark']}; best single market in hindsight: {res['best_hold_in_hindsight']}",
         "", "| market | data from | to |", "|---|---|---|"]
    L += [f"| {m} | {v['first']} | {v['last']} |" for m, v in res["markets"].items()]
    if res["partial_markets"]:
        L += ["", "Markets that start after the window opens (their hold rows sit idle until then): "
              + ", ".join(res["partial_markets"])]
    L += ["", "## Strategies", "",
          "| strategy | annualized | vs benchmark | transactions | gas | days withdrawal-limited | idle |",
          "|---|---|---|---|---|---|---|"]
    b = res["runs"][res["benchmark"]]
    for k, r in res["runs"].items():
        L.append(f"| {k} | {pct(r['annualized'])} | {excess_bps(r, b):+.0f} bps | {r['transactions']} |"
                 f" ${r['gas_cost']:,.0f} | {r['days_withdrawal_limited']} | {pct(r['avg_idle_share'], 1)} |")
    chase = next(k for k in res["runs"] if k.startswith("chase"))
    L += ["", f"Average allocation of {chase}: " + ", ".join(
        f"{m} {pct(w, 0)}" for m, w in res["runs"][chase]["avg_weights"].items())]
    for key, label in (("bootstrap_chase_vs_bench", res["benchmark"]),
                       ("bootstrap_chase_vs_best_hold", res["best_hold_in_hindsight"])):
        bs = res.get(key)
        if bs:
            L += ["", f"## Block bootstrap ({bs['block_days']}-day blocks): chase minus {label}", "",
                  f"- P(excess > 0) = {bs['p_positive']:.3f}; p5 {bs['p5_bps']:.0f} bps/yr, median"
                  f" {bs['p50_bps']:.0f}, p95 {bs['p95_bps']:.0f}"]
    L += ["", "## Halves", "", "| half | window | benchmark | chase | equal |", "|---|---|---|---|---|"]
    for k, h in res["halves"].items():
        L.append(f"| {k} | {h['window'][0]} to {h['window'][1]} | {pct(h['bench'])} | {pct(h['chase'])} |"
                 f" {pct(h['equal'])} |")
    g = res["grid"]
    Ls = sorted({v["lookback"] for v in g.values()})
    Ts = sorted({v["threshold"] for v in g.values()})
    L += ["", "## Chase parameter grid (annualized, full window): rows lookback days, columns threshold bps", "",
          "| L \\ thr | " + " | ".join(f"{t:g}" for t in Ts) + " |", "|---" * (len(Ts) + 1) + "|"]
    for lb in Ls:
        L.append(f"| {lb} | " + " | ".join(pct(g[f'{lb},{t:g}']['full']) for t in Ts) + " |")
    wf = res["walk_forward"]
    L += ["", "## Walk-forward", "",
          f"- picked on the first half: lookback {wf['picked_on_first_half'][0]}, threshold"
          f" {wf['picked_on_first_half'][1]:g} bps ({pct(wf['first_half'])} in sample)",
          f"- on the second half: {pct(wf['second_half'])}, rank {wf['second_half_rank']} of {wf['cells']};"
          f" benchmark {pct(wf['bench_second_half'])}; median grid cell {pct(wf['median_cell_second_half'])}"]
    L += ["", "## Flags", ""] + ([f"- {f}" for f in res["flags"]] or ["- none fired"])
    return "\n".join(L) + "\n"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("csv")
    ap.add_argument("--markets", type=lambda s: s.split(","))
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--capital", type=float, default=1_000_000)
    ap.add_argument("--benchmark", help="market for the hold benchmark (default: first alphabetically)")
    ap.add_argument("--cap", type=float, default=0.10, help="max share of a market's TVL (default 0.10)")
    ap.add_argument("--liquidity-markets", type=lambda s: s.split(","), default=None,
                    help="markets whose tvl_usd is withdrawable liquidity (e.g. aave_v3_usdc)")
    ap.add_argument("--gas-usd", type=float, default=20.0, help="cost per deposit or withdrawal")
    ap.add_argument("--min-trade", type=float, default=0.01, help="ignore moves under this share of value")
    ap.add_argument("--rewards", action="store_true", help="add apy_reward to apy_base")
    ap.add_argument("--rebalance", type=int, default=30, help="equal-weight rebalance period, days")
    ap.add_argument("--lookback", type=int, default=7)
    ap.add_argument("--threshold", type=float, default=50.0, help="bps")
    ap.add_argument("--grid-lookbacks", type=lambda s: [int(x) for x in s.split(",")], default=[1, 3, 7, 14, 30])
    ap.add_argument("--grid-thresholds", type=lambda s: [float(x) for x in s.split(",")], default=[0, 25, 50, 100, 200])
    ap.add_argument("--block", type=int, default=14, help="bootstrap block length, days")
    ap.add_argument("--boot", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=41)
    ap.add_argument("--json")
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    p = parse_args(argv)
    days, data = load(p.csv, p.markets)
    for d in (p.start, p.end):
        if d and d not in days:
            sys.exit(f"date {d} is outside the data ({days[0]} to {days[-1]})")
    res = build(days, data, p)
    sys.stdout.reconfigure(encoding="utf-8")
    print(markdown(res))
    if p.json:
        with open(p.json, "w", encoding="utf-8") as f:
            json.dump(res, f, indent=2)


if __name__ == "__main__":
    main()
