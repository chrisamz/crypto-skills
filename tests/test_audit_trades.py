import argparse
import json
import math
import subprocess
import sys

import pytest

from conftest import PLUGINS, load_script

A = load_script("crypto-backtest-audit", "audit_trades")
SCRIPT = PLUGINS / "crypto-backtest-audit/skills/crypto-backtest-audit/scripts/audit_trades.py"
SAMPLE = PLUGINS / "crypto-backtest-audit/examples/sample_trades.csv"


def T(pnl, size=None, asset=None, entity=None, time=None):
    t = {"pnl": pnl}
    for k, v in (("size", size), ("asset", asset), ("entity", entity), ("time", time)):
        if v is not None:
            t[k] = v
    return t


def args(**kw):
    base = dict(csv=None, pnl="pnl", size=None, asset=None, entity=None, time=None, boot=500,
                seed=1, min_entity_trades=3, period=86400.0, daily_loss_limit=None, json=None)
    base.update(kw)
    return argparse.Namespace(**base)


# ---------------------------------------------------------------- metrics


def test_basic_hand_computed():
    b = A.basic([T(10, 100), T(-5, 100), T(-5, 100), T(20, 100)])
    assert b["n"] == 4 and b["total"] == 20 and b["mean"] == 5
    assert b["win_rate"] == 0.5
    assert b["profit_factor"] == pytest.approx(30 / 10)
    assert b["return_per_dollar"] == pytest.approx(20 / 400)
    assert b["median_pct"] == pytest.approx(0.025)


def test_profit_factor_no_losses_is_inf():
    assert math.isinf(A.basic([T(1), T(2)])["profit_factor"])


def test_tail_drops_top_one_percent():
    trades = [T(-1.0)] * 199 + [T(500.0)]
    t = A.tail(trades)
    assert t["top1pct_k"] == 2  # ceil(200 * 1%)
    assert t["ex_top1pct"] == pytest.approx(-198.0)
    assert t["best_trade_share"] == pytest.approx(500 / 301)


def test_bootstrap_all_positive_groups():
    bs = A.bootstrap([1.0, 2.0, 3.0], n_boot=200, seed=0)
    assert bs["p_total_positive"] == 1.0
    assert bs["p5"] <= bs["p50"] <= bs["p95"]


def test_bootstrap_is_deterministic_for_a_seed():
    g = [5.0, -4.0, 3.0, -2.0, 1.0]
    assert A.bootstrap(g, 300, 7) == A.bootstrap(g, 300, 7)


def test_spearman_known_values():
    assert A.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert A.spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert A.spearman([1, 2], [1, 2]) is None
    assert A.spearman([1, 1, 1], [1, 2, 3]) is None  # no variance


def test_selection_test_finds_persistent_entities():
    a, b = [], []
    for e, edge in (("good1", 2), ("good2", 2), ("bad1", -2), ("bad2", -2)):
        for k in range(5):
            a.append(T(edge + (k % 2), entity=e))
            b.append(T(edge + (k % 2), entity=e))
    sel = A.selection_test(a, b, min_trades=3)
    assert sel["picked"]["entities"] == 2
    assert sel["picked"]["total"] > 0 > sel["not_picked"]["total"]


def test_clones_detects_shared_entries():
    trades = []
    for k in range(12):
        trades.append(T(1, asset=f"X{k}", entity="w1", time=float(k)))
        trades.append(T(1, asset=f"X{k}", entity="w2", time=float(k)))
        trades.append(T(1, asset=f"Y{k}", entity="w3", time=float(k)))
    pairs = A.clones(trades)
    assert [(c["a"], c["b"]) for c in pairs] == [("w1", "w2")]


def test_sequence_drawdown_and_loss_limit():
    day = 86400.0
    trades = [T(10, time=0), T(-30, time=1), T(-30, time=2), T(100, time=3),  # day 0
              T(5, time=day + 1)]
    s = A.sequence(trades, day, loss_limit=50)
    assert s["max_drawdown"] == pytest.approx(-60)
    ll = s["loss_limit"]
    assert ll["days_halted"] == 1
    assert ll["trades_taken"] == 4  # the +100 on day 0 is skipped after the halt
    assert ll["total"] == pytest.approx(10 - 30 - 30 + 5)


def test_first_entry_per_asset():
    trades = [T(-1, asset="A", time=1), T(50, asset="A", time=2), T(-1, asset="B", time=3)]
    fe = A.first_entry_per_asset(trades)
    assert fe["total"] == -2 and fe["rows_in_multi_entry_assets"] == 1


def test_flags_fire_on_tail_dependent_result():
    trades = [T(-1.0, 10, f"a{k}", "w", float(k)) for k in range(199)] + [T(500.0, 10, "z", "w", 999.0)]
    res = A.build(trades, args(size="s", asset="a", entity="e", time="t"))
    text = " ".join(res["flags"])
    assert "TAIL-DEPENDENT" in text and "ONE TRADE" in text and "FEW-ASSET DEPENDENT" in text


def test_no_tail_flag_on_steady_result():
    trades = [T(1.0, 10, f"a{k % 50}", f"w{k % 20}", float(k * 3600)) for k in range(400)]
    res = A.build(trades, args(size="s", asset="a", entity="e", time="t"))
    assert not any(f.startswith("TAIL-DEPENDENT") for f in res["flags"])


# ---------------------------------------------------------------- loading


def test_parse_time_naive_iso_is_utc(monkeypatch):
    # the same wall time with and without 'Z' must be the same instant, whatever the local zone
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    if hasattr(__import__("time"), "tzset"):
        __import__("time").tzset()
    assert A._parse_time("2026-01-01T01:00:00") - A._parse_time("2026-01-01T00:00:00Z") == 3600
    assert A._parse_time("1700000000") == 1_700_000_000
    with pytest.raises(ValueError):
        A._parse_time("")


def run_cli(path, *extra):
    return subprocess.run([sys.executable, "-I", str(SCRIPT), str(path), "--pnl", "pnl_usd", *extra],
                          capture_output=True, text=True)


def test_cli_reports_bad_rows_with_line_numbers(tmp_path):
    f = tmp_path / "t.csv"
    f.write_text("token,entry_time,pnl_usd\nA,2026-01-01T00:00:00Z,1\nB,,2\n")
    r = run_cli(f, "--asset", "token", "--time", "entry_time")
    assert r.returncode != 0 and "line 3" in r.stderr and "Traceback" not in r.stderr
    f.write_text("token,pnl_usd\nA,abc\n")
    r = run_cli(f)
    assert r.returncode != 0 and "line 2" in r.stderr and "Traceback" not in r.stderr


def test_cli_on_sample_matches_documented_findings(tmp_path):
    out = tmp_path / "r.json"
    r = run_cli(SAMPLE, "--size", "size_usd", "--asset", "token", "--entity", "wallet",
                "--time", "entry_time", "--daily-loss-limit", "60", "--json", str(out))
    assert r.returncode == 0, r.stderr
    res = json.loads(out.read_text())
    assert res["overall"]["n"] == 300
    assert any(f.startswith("FEW-ASSET DEPENDENT") for f in res["flags"])
    assert any(f.startswith("STACKED ENTRIES") for f in res["flags"])
