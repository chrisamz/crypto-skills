import json
import subprocess
import sys
from datetime import date, timedelta

import pytest

from conftest import PLUGINS, load_script

B = load_script("lending-allocation-backtest", "backtest_lending")
SCRIPT = PLUGINS / "lending-allocation-backtest/skills/lending-allocation-backtest/scripts/backtest_lending.py"
DATA = PLUGINS / "lending-allocation-backtest/examples/usdc_lending_ethereum.csv"


def write_csv(path, series):
    """series: {market: [(apy, tvl) or None per day]} starting 2026-01-01."""
    d0 = date(2026, 1, 1)
    lines = ["date,market,apy_base,apy_reward,tvl_usd"]
    for m, rows in series.items():
        for k, r in enumerate(rows):
            if r is not None:
                lines.append(f"{(d0 + timedelta(k)).isoformat()},{m},{r[0]},,{r[1]}")
    path.write_text("\n".join(lines) + "\n")
    return path


def params(**kw):
    p = B.parse_args(["x.csv"])
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def run(tmp_path, series, strategy, start=1, **kw):
    f = write_csv(tmp_path / "r.csv", series)
    days, data = B.load(str(f), None)
    p = params(**kw)
    ctx = B.Ctx(days, data, p.rewards)
    return B.simulate(ctx, strategy, start, len(days), p), days, data


def test_hold_accrues_daily_compounded_apy(tmp_path):
    r, _, _ = run(tmp_path, {"a": [(3.65, 1e12)] * 366}, B.target_hold("a"), gas_usd=0, capital=1_000_000)
    assert r["final"] == pytest.approx(1_000_000 * (1 + 0.0365 / 365) ** 365)
    assert r["annualized"] == pytest.approx((1 + 0.0365 / 365) ** 365 - 1)


def test_gas_is_charged_per_transaction(tmp_path):
    r, _, _ = run(tmp_path, {"a": [(0, 1e12)] * 40}, B.target_hold("a"), gas_usd=25, capital=1_000_000)
    assert r["transactions"] == 1 and r["gas_cost"] == 25
    assert r["final"] == pytest.approx(1_000_000 - 25)


def test_forward_fill_short_gaps_only(tmp_path):
    rows = [(5, 1e9)] * 5 + [None] * 3 + [(5, 1e9)] * 2 + [None] * 4 + [(5, 1e9)]
    days, data = B.load(str(write_csv(tmp_path / "r.csv", {"a": rows})), None)
    have = [d in data["a"] for d in days]
    assert have[5:8] == [True, True, True]          # 3-day gap filled
    assert have[10:13] == [True, True, True]        # first 3 days of the 4-day gap filled
    assert have[13] is False                        # 4th missing day is not


def test_chase_does_not_see_the_day_it_trades(tmp_path):
    # b spikes to 100% for exactly one day (day 10). A look-ahead-free strategy can only react on
    # day 11; the oracle, which peeks, collects the spike.
    a = [(5, 1e12)] * 20
    b = [(1, 1e12)] * 20
    b[10] = (100, 1e12)
    s = {"a": a, "b": b}
    chase, _, _ = run(tmp_path, s, B.target_chase(1, 0), gas_usd=0, cap=1.0)
    oracle, _, _ = run(tmp_path, s, B.target_oracle, gas_usd=0, cap=1.0)
    hold_a, _, _ = run(tmp_path, s, B.target_hold("a"), gas_usd=0, cap=1.0)
    assert oracle["final"] > hold_a["final"] * 1.002   # one day at 100% APY ~ +0.26%
    assert chase["final"] < hold_a["final"]            # chased the spike a day late, earned 1%


def test_hysteresis_blocks_small_advantages(tmp_path):
    # a leads for 10 days, then b leads by 30 bps for 30 days
    s = {"a": [(5.3, 1e12)] * 10 + [(5.0, 1e12)] * 30, "b": [(5.0, 1e12)] * 10 + [(5.3, 1e12)] * 30}
    lazy, _, _ = run(tmp_path, s, B.target_chase(3, 50), start=4, gas_usd=0, cap=1.0)
    eager, _, _ = run(tmp_path, s, B.target_chase(3, 10), start=4, gas_usd=0, cap=1.0)
    assert lazy["avg_weights"] == {"a": pytest.approx(1.0)}   # 30 bps < 50 bps threshold: stays
    assert eager["avg_weights"]["b"] > 0.6 and eager["transactions"] == 3  # in a, out, into b


def test_size_cap_and_overflow_to_benchmark(tmp_path):
    s = {"big": [(3, 1e12)] * 30, "small": [(9, 1_000_000)] * 30}
    r, _, _ = run(tmp_path, s, B.target_hold("small", "big"), gas_usd=0, cap=0.10, capital=1_000_000)
    assert r["avg_weights"]["small"] == pytest.approx(0.10, abs=0.01)
    assert r["avg_weights"]["big"] == pytest.approx(0.90, abs=0.01)
    assert r["avg_idle_share"] < 0.001


def test_withdrawals_capped_by_liquidity(tmp_path):
    # 'pool' is a liquidity market: tvl_usd is withdrawable cash. On days 5-7 it is zero, so a
    # strategy that wants out is stuck there, as in Aave's April 2026 100%-utilization episode.
    pool = [(10, 5e6)] * 5 + [(12, 0)] * 3 + [(2, 5e6)] * 12
    other = [(3, 1e12)] * 20
    s = {"other": other, "pool": pool}
    r, days, data = run(tmp_path, s, B.target_chase(1, 0), gas_usd=0, cap=1.0,
                        liquidity_markets=["pool"], capital=1_000_000)
    assert r["days_withdrawal_limited"] == 0  # chase stays in pool while it pays the most
    pool2 = [(10, 5e6)] * 5 + [(1, 0)] * 3 + [(1, 5e6)] * 12  # now it wants out while stuck
    r2, _, _ = run(tmp_path, {"other": other, "pool": pool2}, B.target_chase(1, 0), gas_usd=0,
                   cap=1.0, liquidity_markets=["pool"], capital=1_000_000)
    assert r2["days_withdrawal_limited"] >= 2


def test_equal_weight_rebalances_on_schedule(tmp_path):
    s = {"a": [(10, 1e12)] * 70, "b": [(0, 1e12)] * 70}
    r, _, _ = run(tmp_path, s, B.target_equal(30), gas_usd=1, cap=1.0, min_trade=0.0)
    # initial deposit into 2 markets, then rebalances at day 31 and 61 touching both
    assert r["transactions"] == 6


def test_cli_on_real_data(tmp_path):
    out = tmp_path / "r.json"
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), str(DATA), "--start", "2025-12-04",
                        "--benchmark", "aave_v3_usdc", "--liquidity-markets", "aave_v3_usdc",
                        "--json", str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    res = json.loads(out.read_text())
    assert res["days"] >= 360 and len(res["markets"]) == 5
    names = res["runs"].keys()
    assert any(k.startswith("chase") for k in names) and B.ORACLE in names
    o, c = res["runs"][B.ORACLE], next(v for k, v in res["runs"].items() if k.startswith("chase"))
    assert o["annualized"] >= c["annualized"]  # nothing beats perfect foresight without costs
    assert len(res["grid"]) == 25


def test_cli_rejects_unknown_market():
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), str(DATA), "--markets", "nope"],
                       capture_output=True, text=True)
    assert r.returncode != 0 and "not in CSV" in r.stderr


F = load_script("lending-allocation-backtest", "fetch_defillama")


def test_fetch_helper_converts_chart_reply():
    chart = {"status": "success", "data": [
        {"timestamp": "2026-01-01T03:00:00.000Z", "apyBase": 3.1, "apyReward": None, "tvlUsd": 100.4},
        {"timestamp": "2026-01-01T23:00:00.000Z", "apyBase": 3.2, "apyReward": 0.5, "tvlUsd": 200.6},
        {"timestamp": "2026-01-02T23:00:00.000Z", "apyBase": None, "apyReward": None, "tvlUsd": 1},
        {"timestamp": "2026-01-03T23:00:00.000Z", "apyBase": 2.0, "apyReward": 0, "tvlUsd": 5},
    ]}
    rows = F.to_rows("m", chart)
    assert rows == [("2026-01-01", "m", "3.20000", "0.50000", "201"),  # last snapshot of the day
                    ("2026-01-03", "m", "2.00000", "", "5")]           # null APY dropped
