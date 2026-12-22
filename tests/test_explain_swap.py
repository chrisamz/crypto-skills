import copy
import json
import subprocess
import sys

import pytest

from conftest import PLUGINS, load_script

E = load_script("solana-swap-explainer", "explain_swap")
EX = PLUGINS / "solana-swap-explainer/examples"
SCRIPT = PLUGINS / "solana-swap-explainer/skills/solana-swap-explainer/scripts/explain_swap.py"


@pytest.fixture
def buy():
    return E.load_tx(str(EX / "pumpfun_buy.json"))


@pytest.fixture
def sell():
    return E.load_tx(str(EX / "pumpswap_sell.json"))


def test_b58_roundtrip_of_known_program_id():
    # base58 of 32 zero bytes is 32 '1's
    assert E.b58encode(bytes(32)) == "1" * 32


def test_pumpfun_curve_is_constant_product(buy):
    c = E.analyse(buy, None)["swaps"][0]["curve_trades"][0]
    vb, tb = c["reserves_before"]["virtual_sol"], c["reserves_before"]["virtual_token"]
    va, ta = c["reserves_after"]["virtual_sol"], c["reserves_after"]["virtual_token"]
    assert abs(va * ta - vb * tb) / (vb * tb) < 1e-9
    predicted = tb - (vb * tb) // (vb + c["curve_sol_lamports"])
    # README claim: fills reproduce to within 1 part in 10 million
    assert abs(predicted - c["token_amount_raw"]) / c["token_amount_raw"] < 1e-7


def test_pumpfun_fees_match_declared_rates(buy):
    c = E.analyse(buy, None)["swaps"][0]["curve_trades"][0]
    assert c["protocol_fee_lamports"] / c["curve_sol_lamports"] * 1e4 == pytest.approx(c["protocol_fee_bps"], abs=0.01)
    assert c["creator_fee_lamports"] / c["curve_sol_lamports"] * 1e4 == pytest.approx(c["creator_fee_bps"], abs=0.01)


def test_buy_costs_add_up(buy):
    r = E.analyse(buy, None)
    s = r["swaps"][0]
    paid = -r["wallet_changes"]["sol_total"]
    c = s["costs"]
    assert paid == s["curve_trades"][0]["sol_with_fees_lamports"] + c["network_fee_lamports"] + c["other_costs_lamports"]


def test_pumpswap_shortfall_matches_declared_fee(sell):
    p = E.analyse(sell, None)["swaps"][0]["pool_trade"]
    declared = p["declared_fees"][0]["total_bps"] / 1e4
    # README claim: PumpSwap fills within 0.01%
    assert abs(p["effective_fee"] - declared) < 1e-4


def test_pumpswap_lp_fee_inside_the_pool(sell):
    # the token-side transfers to fee accounts explain the protocol share; the rest is the LP fee
    r = E.analyse(sell, None)
    s = r["swaps"][0]
    p = s["pool_trade"]
    into_pool = p["reserves_after"]["token"] - p["reserves_before"]["token"]
    out = p["reserves_before"]["sol"] - p["reserves_after"]["sol"]
    ideal = p["reserves_before"]["sol"] * into_pool // (p["reserves_before"]["token"] + into_pool)
    assert 1 - out / ideal == pytest.approx(p["declared_fees"][0]["lp_bps"] / 1e4, abs=1e-4)


def test_wallet_not_in_tx_is_reported(buy):
    r = E.analyse(buy, "NotInThisTx1111111111111111111111111111111")
    assert any("not an account" in n for n in r["notes"])
    assert r["swaps"] == []


def test_failed_tx_is_marked(buy):
    tx = copy.deepcopy(buy)
    tx["meta"]["err"] = {"InstructionError": [0, "Custom"]}
    assert E.analyse(tx, None)["succeeded"] is False
    assert "FAILED" in E.markdown(E.analyse(tx, None))


def test_unknown_venue_still_reports_net_amounts(buy):
    tx = copy.deepcopy(buy)
    tx["meta"]["logMessages"] = []  # no TradeEvent
    keys = tx["transaction"]["message"]["accountKeys"]
    for k in keys:
        if k["pubkey"] == E.PUMPFUN:
            k["pubkey"] = "UnknownProgram1111111111111111111111111111"
    r = E.analyse(tx, None)
    assert any("venue not modeled" in n for n in r["notes"])
    assert r["swaps"][0]["wallet_token_change_raw"] > 0


def test_load_tx_accepts_rpc_envelope(tmp_path, buy):
    f = tmp_path / "rpc.json"
    f.write_text(json.dumps({"jsonrpc": "2.0", "id": 1, "result": buy}))
    assert E.load_tx(str(f))["transaction"]["signatures"] == buy["transaction"]["signatures"]


def test_cli_runs_on_both_examples():
    for name in ("pumpfun_buy.json", "pumpswap_sell.json"):
        r = subprocess.run([sys.executable, "-I", str(SCRIPT), str(EX / name)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert r.stdout.startswith("# Swap explained")
