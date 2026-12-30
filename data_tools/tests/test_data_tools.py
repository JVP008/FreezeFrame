"""Regression and invariant tests for FreezeFrame data_tools."""
from __future__ import annotations

import codecs
import csv
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

import pytest

from data_tools.generator import (
    generate_bundle,
    generate_fast_settling_merchant,
    generate_legitimate_merchant,
    generate_mule_relay,
    main as generator_main,
)
from data_tools.validator import (
    ALLOWED_COLUMNS,
    MAX_AMOUNT_PAISE,
    REQUIRED_COLUMNS,
    main as validator_main,
    validate_csv,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_CSV = REPO_ROOT / "contracts" / "transfers.csv"
HDR = "transfer_id,sender_id,receiver_id,occurred_at,amount_paise,currency,observed_at\n"


def _read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _write_raw(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8", newline="\n")
    return path


def _parse_utc(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _check_non_negative_balances(rows: list[dict[str, str]], tracked_accounts: set[str]) -> dict[str, int]:
    """Recompute balances chronologically assuming 0 opening balance for tracked accounts."""
    ordered = sorted(rows, key=lambda r: (_parse_utc(r["occurred_at"]), r["transfer_id"]))
    bal: dict[str, int] = defaultdict(int)
    for row in ordered:
        amt = int(row["amount_paise"])
        sender, receiver = row["sender_id"], row["receiver_id"]
        if sender in tracked_accounts:
            bal[sender] -= amt
            assert bal[sender] >= 0, f"Account {sender} went negative ({bal[sender]}) on {row['transfer_id']}"
        if receiver in tracked_accounts:
            bal[receiver] += amt
    return dict(bal)


# ---------------------------------------------------------------------------
# Contract & generator bundle checks
# ---------------------------------------------------------------------------


def test_contract_transfers_csv_valid():
    result = validate_csv(CONTRACT_CSV)
    assert result.valid is True
    assert result.accepted_count == 8
    assert result.duplicate_count == 0
    assert result.rejected_count == 0
    assert result.total_amount_paise == 3_100_000
    assert result.window_start == "2026-01-01T09:00:00Z"
    assert result.window_end == "2026-01-01T09:12:00Z"
    assert result.availability_window_end == "2026-01-01T09:12:00Z"
    assert result.errors == []
    assert result.warnings == []


def test_generator_is_deterministic_and_disjoint_across_seeds(tmp_path: Path):
    salt_file = tmp_path / "id_salt.key"
    out_a = generate_bundle(tmp_path / "a_in", tmp_path / "a_exp.json", seed=42, salt_file=salt_file)
    out_b = generate_bundle(tmp_path / "b_in", tmp_path / "b_exp.json", seed=42, salt_file=salt_file)
    out_c = generate_bundle(tmp_path / "c_in", tmp_path / "c_exp.json", seed=99, salt_file=salt_file)

    for key in out_a:
        assert out_a[key].read_text(encoding="utf-8") == out_b[key].read_text(encoding="utf-8")

    # H-3: accounts and transfer IDs must be disjoint across different seeds as well.
    def collect_ids(bundle: dict[str, Path]) -> tuple[set[str], set[str]]:
        accts: set[str] = set()
        txs: set[str] = set()
        for k in ("legitimate_merchant_csv", "fast_settling_merchant_csv", "mule_relay_csv"):
            _, rows = _read_csv_rows(bundle[k])
            for r in rows:
                accts.update((r["sender_id"], r["receiver_id"]))
                txs.add(r["transfer_id"])
        return accts, txs

    accts_42, txs_42 = collect_ids(out_a)
    accts_99, txs_99 = collect_ids(out_c)
    assert accts_42.isdisjoint(accts_99)
    assert txs_42.isdisjoint(txs_99)


def test_h3_salt_prevents_seed_inversion_and_preserves_reproducibility(tmp_path: Path):
    import hmac

    salt_a = tmp_path / "salt_a.key"
    salt_b = tmp_path / "salt_b.key"
    out_a1 = generate_bundle(tmp_path / "a1_in", tmp_path / "a1_exp.json", seed=42, salt_file=salt_a)
    out_a2 = generate_bundle(tmp_path / "a2_in", tmp_path / "a2_exp.json", seed=42, salt_file=salt_a)
    out_b = generate_bundle(tmp_path / "b_in", tmp_path / "b_exp.json", seed=42, salt_file=salt_b)

    # Same seed + same external salt -> byte-identical outputs.
    for key in out_a1:
        assert out_a1[key].read_text(encoding="utf-8") == out_a2[key].read_text(encoding="utf-8")

    # Same seed + different external salt -> completely different account & transfer IDs.
    _, rows_a = _read_csv_rows(out_a1["mule_relay_csv"])
    _, rows_b = _read_csv_rows(out_b["mule_relay_csv"])
    accts_a = {r["sender_id"] for r in rows_a} | {r["receiver_id"] for r in rows_a}
    accts_b = {r["sender_id"] for r in rows_b} | {r["receiver_id"] for r in rows_b}
    txs_a = {r["transfer_id"] for r in rows_a}
    txs_b = {r["transfer_id"] for r in rows_b}
    assert accts_a.isdisjoint(accts_b)
    assert txs_a.isdisjoint(txs_b)

    # Brute-forcing seed alone (old unkeyed SHA-256 or wrong HMAC salt) must fail.
    wrong_key = bytes.fromhex(salt_b.read_text(encoding="utf-8").strip())
    for s in range(0, 500):
        for ns in (1, 2, 3):
            for slot in range(0, 20):
                unkeyed_d = hashlib.sha256(f"acct:{s}:{ns}:{slot}".encode("utf-8")).digest()
                unkeyed_acct = f"00{int.from_bytes(unkeyed_d[:4], 'big') % 90_000_000 + 10_000_000:08d}"
                assert unkeyed_acct not in accts_a
                wrong_d = hmac.new(wrong_key, f"acct:{s}:{ns}:{slot}".encode("utf-8"), hashlib.sha256).digest()
                wrong_acct = f"00{int.from_bytes(wrong_d[:4], 'big') % 90_000_000 + 10_000_000:08d}"
                assert wrong_acct not in accts_a
            for seq in range(1, 10):
                unkeyed_tx = "TX" + hashlib.sha256(f"tx:{s}:{ns}:{seq}".encode("utf-8")).hexdigest()[:10].upper()
                assert unkeyed_tx not in txs_a
                wrong_tx = "TX" + hmac.new(wrong_key, f"tx:{s}:{ns}:{seq}".encode("utf-8"), hashlib.sha256).hexdigest()[:10].upper()
                assert wrong_tx not in txs_a

    # Secret salt value must never leak into expected_behavior.json.
    secret_hex = salt_a.read_text(encoding="utf-8").strip()
    assert secret_hex not in out_a1["expected_behavior_json"].read_text(encoding="utf-8")

    # Salt file inside repository or too short must be rejected.
    inside_salt = REPO_ROOT / "data_tools" / "_bad_salt.key"
    with pytest.raises(ValueError, match="outside the repository"):
        generate_bundle(tmp_path / "x_in", tmp_path / "x_exp.json", seed=42, salt_file=inside_salt)
    assert not inside_salt.exists()

    weak_salt = tmp_path / "weak.key"
    weak_salt.write_text("00112233\n", encoding="utf-8")
    with pytest.raises(ValueError, match="at least 16 bytes"):
        generate_bundle(tmp_path / "w_in", tmp_path / "w_exp.json", seed=42, salt_file=weak_salt)


def test_generated_inputs_are_label_free_opaque_and_outside_demo(tmp_path: Path):
    outputs = generate_bundle(tmp_path / "inputs", tmp_path / "expected.json", seed=7)
    _, demo_rows = _read_csv_rows(CONTRACT_CSV)
    demo_accounts = {r["sender_id"] for r in demo_rows} | {r["receiver_id"] for r in demo_rows}
    leaky_tokens = ("MERCH", "CUST", "RELAY", "PAYER", "EXIT", "MULE", "FRAUD")

    all_accounts: list[set[str]] = []
    for key in ("legitimate_merchant_csv", "fast_settling_merchant_csv", "mule_relay_csv"):
        header, rows = _read_csv_rows(outputs[key])
        assert tuple(header) == ALLOWED_COLUMNS
        accts = {r["sender_id"] for r in rows} | {r["receiver_id"] for r in rows}
        all_accounts.append(accts)
        assert accts.isdisjoint(demo_accounts)
        # Leading-zero numeric account IDs & opaque transfer IDs (H-3, L-5).
        assert all(a.isdigit() and a.startswith("00") for a in accts)
        assert all(r["transfer_id"].startswith("TX") for r in rows)
        for token in leaky_tokens:
            assert all(token not in a.upper() for a in accts)
            assert all(token not in r["transfer_id"].upper() for r in rows)

    assert all_accounts[0].isdisjoint(all_accounts[1])
    assert all_accounts[0].isdisjoint(all_accounts[2])
    assert all_accounts[1].isdisjoint(all_accounts[2])


def test_generator_refuses_expected_inside_repo(tmp_path: Path):
    inside_repo = REPO_ROOT / "data_tools" / "_should_not_exist.json"
    with pytest.raises(ValueError, match="outside the repository"):
        generate_bundle(tmp_path / "inputs", inside_repo, seed=42)
    assert not inside_repo.exists()


def test_independent_recomputation_of_all_three_scenarios(tmp_path: Path):
    """H-5: Recompute every invariant directly from the CSV rows, never trusting JSON alone."""
    outputs = generate_bundle(tmp_path / "inputs", tmp_path / "expected.json", seed=42)
    expected = json.loads(outputs["expected_behavior_json"].read_text(encoding="utf-8"))

    # 1. Legitimate busy merchant
    m_path = outputs["legitimate_merchant_csv"]
    _, m_rows = _read_csv_rows(m_path)
    m_exp = expected["scenarios"]["legitimate_merchant"]
    assert m_exp["sha256"] == _sha256(m_path)
    assert m_exp["row_count"] == len(m_rows)
    assert m_exp["total_amount_paise"] == sum(int(r["amount_paise"]) for r in m_rows)
    merch = m_exp["merchant_account"]
    m_in = [r for r in m_rows if r["receiver_id"] == merch]
    m_out = [r for r in m_rows if r["sender_id"] == merch]
    assert len(m_in) == len(m_rows)
    assert len(m_out) == 0
    assert len({r["sender_id"] for r in m_in}) == m_exp["distinct_senders"]
    assert sum(int(r["amount_paise"]) for r in m_in) == m_exp["total_inflow_paise"]
    by_id = {r["transfer_id"]: r for r in m_rows}
    t1, t2 = m_exp["equal_amount_distinct_id_pair"]
    assert t1 != t2 and by_id[t1]["amount_paise"] == by_id[t2]["amount_paise"]
    assert m_exp["expected_relay_alert"] is False

    # 2. Fast-settling legitimate merchant (hard negative: 1 rapid hop only)
    f_path = outputs["fast_settling_merchant_csv"]
    _, f_rows = _read_csv_rows(f_path)
    f_exp = expected["scenarios"]["fast_settling_merchant"]
    assert f_exp["sha256"] == _sha256(f_path)
    assert f_exp["row_count"] == len(f_rows)
    assert f_exp["total_amount_paise"] == sum(int(r["amount_paise"]) for r in f_rows)
    f_merch = f_exp["merchant_account"]
    f_settle = f_exp["settlement_account"]
    f_in = [r for r in f_rows if r["receiver_id"] == f_merch]
    f_out = [r for r in f_rows if r["sender_id"] == f_merch]
    assert len(f_out) == 1
    assert f_out[0]["receiver_id"] == f_settle
    assert f_out[0]["transfer_id"] == f_exp["settlement_transfer_id"]
    # Settlement account never forwards onward (no 2-hop relay).
    assert [r for r in f_rows if r["sender_id"] == f_settle] == []
    total_f_in = sum(int(r["amount_paise"]) for r in f_in)
    total_f_out = int(f_out[0]["amount_paise"])
    assert total_f_in == f_exp["total_inflow_paise"]
    assert total_f_out == f_exp["total_outflow_paise"]
    frac_f = Fraction(total_f_out, total_f_in)
    assert f_exp["settlement_ratio_fraction"] == f"{frac_f.numerator}/{frac_f.denominator}"
    assert Fraction(4, 5) <= frac_f <= Fraction(95, 100)
    last_in_t = max(_parse_utc(r["occurred_at"]) for r in f_in)
    settle_t = _parse_utc(f_out[0]["occurred_at"])
    assert int((settle_t - last_in_t).total_seconds()) == f_exp["settlement_delay_seconds"]
    assert 120 <= f_exp["settlement_delay_seconds"] <= 300
    _check_non_negative_balances(f_rows, {f_merch, f_settle})
    assert f_exp["expected_relay_alert"] is False
    assert f_exp["expected_single_hop_rapid_settlement"] is True

    # 3. Two-hop mule relay + later closing loop
    r_path = outputs["mule_relay_csv"]
    _, r_rows = _read_csv_rows(r_path)
    r_exp = expected["scenarios"]["mule_relay"]
    assert r_exp["sha256"] == _sha256(r_path)
    assert r_exp["row_count"] == len(r_rows)
    assert r_exp["total_amount_paise"] == sum(int(r["amount_paise"]) for r in r_rows)
    anchor_a, anchor_b, node_c = r_exp["core_accounts"]
    _check_non_negative_balances(r_rows, {anchor_a, anchor_b, node_c})

    alert_t = _parse_utc(r_exp["first_alert_at"])
    visible_at_alert = [r for r in r_rows if _parse_utc(r["occurred_at"]) <= alert_t]
    later_rows = [r for r in r_rows if _parse_utc(r["occurred_at"]) > alert_t]
    assert sorted(r["transfer_id"] for r in visible_at_alert) == sorted(r_exp["first_alert_evidence_ids"])
    assert sorted(r["transfer_id"] for r in later_rows) == sorted(r_exp["later_evidence_ids"])

    in_a = [r for r in visible_at_alert if r["receiver_id"] == anchor_a]
    out_a = [r for r in visible_at_alert if r["sender_id"] == anchor_a and r["receiver_id"] == anchor_b]
    out_b = [r for r in visible_at_alert if r["sender_id"] == anchor_b and r["receiver_id"] == node_c]
    assert len(out_a) == 1 and len(out_b) == 1
    sum_in_a = sum(int(r["amount_paise"]) for r in in_a)
    hop1_amt = int(out_a[0]["amount_paise"])
    hop2_amt = int(out_b[0]["amount_paise"])
    assert sum_in_a == r_exp["total_inflow_to_anchor_a_paise"]
    assert hop1_amt == r_exp["hop1_paise"]
    assert hop2_amt == r_exp["hop2_paise"]

    ratio_a = Fraction(hop1_amt, sum_in_a)
    ratio_b = Fraction(hop2_amt, hop1_amt)
    assert r_exp["forwarding_ratios"][anchor_a] == f"{ratio_a.numerator}/{ratio_a.denominator}"
    assert r_exp["forwarding_ratios"][anchor_b] == f"{ratio_b.numerator}/{ratio_b.denominator}"
    assert Fraction(1, 2) <= ratio_a <= Fraction(5, 4)
    assert Fraction(1, 2) <= ratio_b <= Fraction(5, 4)

    first_in_t = min(_parse_utc(r["occurred_at"]) for r in in_a)
    last_in_t = max(_parse_utc(r["occurred_at"]) for r in in_a)
    hop1_t = _parse_utc(out_a[0]["occurred_at"])
    hop2_t = _parse_utc(out_b[0]["occurred_at"])
    assert hop1_t > last_in_t and hop2_t > hop1_t
    assert (hop2_t - first_in_t).total_seconds() <= 15 * 60
    assert int((hop1_t - last_in_t).total_seconds()) == r_exp["elapsed_hop1_seconds"]
    assert int((hop2_t - hop1_t).total_seconds()) == r_exp["elapsed_hop2_seconds"]

    loop_edge = next(r for r in later_rows if r["transfer_id"] == r_exp["loop"]["closing_transfer_id"])
    assert loop_edge["sender_id"] == node_c and loop_edge["receiver_id"] == anchor_a
    assert _parse_utc(loop_edge["occurred_at"]) > alert_t


def test_generator_no_loop_and_input_validation(tmp_path: Path):
    outputs = generate_bundle(
        tmp_path / "inputs", tmp_path / "expected.json", seed=12, include_later_loop=False
    )
    expected = json.loads(outputs["expected_behavior_json"].read_text(encoding="utf-8"))
    assert expected["scenarios"]["mule_relay"]["expected_loop"] is False
    assert expected["scenarios"]["mule_relay"]["later_evidence_ids"] == []
    assert expected["scenarios"]["mule_relay"]["loop"] is None

    # M-5: invalid parameters raise ValueError instead of crashing or creating bogus IDs.
    with pytest.raises(ValueError, match="non-negative"):
        generate_mule_relay(seed=-1)
    with pytest.raises(ValueError, match="payer_count"):
        generate_mule_relay(seed=1, payer_count=0)
    with pytest.raises(ValueError, match="customer_count"):
        generate_legitimate_merchant(seed=1, customer_count=1)
    with pytest.raises(ValueError, match="customer_count"):
        generate_fast_settling_merchant(seed=1, customer_count=1)
    with pytest.raises(ValueError, match="timezone-aware"):
        generate_mule_relay(seed=1, base_time=datetime(2026, 1, 2, 10, 0, 0))


# ---------------------------------------------------------------------------
# Validator regression tests (C-1, C-2, H-1, H-2, M-1, M-2, BOM, CLI)
# ---------------------------------------------------------------------------


def test_validator_rejects_duplicate_headers_c1(tmp_path: Path):
    csv_file = _write_raw(
        tmp_path / "dup_hdr.csv",
        "transfer_id,sender_id,receiver_id,occurred_at,amount_paise,currency,amount_paise\n"
        "T01,A,B,2026-01-01T09:00:00Z,100,INR,999\n",
    )
    res = validate_csv(csv_file)
    assert res.valid is False
    assert res.accepted_count == 0
    assert any("duplicate column names" in e.message for e in res.errors)


def test_validator_preserves_subsecond_precision_c2(tmp_path: Path):
    conflict = _write_raw(
        tmp_path / "subsec_conflict.csv",
        HDR
        + "T01,A,B,2026-01-01T09:00:00.123Z,100,INR,2026-01-01T09:00:00.123Z\n"
        + "T01,A,B,2026-01-01T09:00:00.999Z,100,INR,2026-01-01T09:00:00.999Z\n",
    )
    c_res = validate_csv(conflict)
    assert c_res.valid is False
    assert c_res.accepted_count == 0
    assert any("conflicting duplicate" in e.message for e in c_res.errors)

    ordered = _write_raw(
        tmp_path / "subsec_ok.csv",
        HDR
        + "T01,A,B,2026-01-01T09:00:00.100Z,100,INR,2026-01-01T09:00:00.100Z\n"
        + "T02,B,C,2026-01-01T09:00:00.900Z,100,INR,2026-01-01T09:00:00.900Z\n",
    )
    o_res = validate_csv(ordered)
    assert o_res.valid is True
    assert o_res.rows[0].occurred_at == "2026-01-01T09:00:00.1Z"
    assert o_res.rows[1].occurred_at == "2026-01-01T09:00:00.9Z"


def test_validator_rejects_int64_overflow_h1(tmp_path: Path):
    csv_file = _write_raw(
        tmp_path / "overflow.csv",
        HDR
        + f"T01,A,B,2026-01-01T09:00:00Z,{MAX_AMOUNT_PAISE + 1},INR,2026-01-01T09:00:00Z\n",
    )
    res = validate_csv(csv_file)
    assert res.valid is False
    assert any("BIGINT" in e.message for e in res.errors)

    ok_file = _write_raw(
        tmp_path / "max_ok.csv",
        HDR
        + f"T01,A,B,2026-01-01T09:00:00Z,{MAX_AMOUNT_PAISE},INR,2026-01-01T09:00:00Z\n",
    )
    assert validate_csv(ok_file).valid is True


def test_validator_no_partial_acceptance_and_poisoned_ids_h2(tmp_path: Path):
    conflict = _write_raw(
        tmp_path / "conflict.csv",
        HDR
        + "T01,A,B,2026-01-01T09:00:00Z,50000,INR,2026-01-01T09:00:00Z\n"
        + "T01,A,B,2026-01-01T09:00:00Z,60000,INR,2026-01-01T09:00:00Z\n",
    )
    res = validate_csv(conflict)
    assert res.valid is False
    assert res.accepted_count == 0
    assert res.total_amount_paise == 0
    assert res.rows == []
    assert res.rejected_count == 1
    assert any("conflicting duplicate" in e.message for e in res.errors)

    poisoned = _write_raw(
        tmp_path / "poisoned.csv",
        HDR
        + "T01,A,B,2026-01-01T09:00:00Z,BAD,INR,2026-01-01T09:00:00Z\n"
        + "T01,A,B,2026-01-01T09:00:00Z,50000,INR,2026-01-01T09:00:00Z\n",
    )
    p_res = validate_csv(poisoned)
    assert p_res.valid is False
    assert p_res.accepted_count == 0
    assert p_res.rejected_count == 2
    assert any("previously failed validation" in e.message for e in p_res.errors)


def test_validator_whitespace_rules_m1(tmp_path: Path):
    csv_file = _write_raw(
        tmp_path / "ws.csv",
        HDR
        + "   ,A,B,2026-01-01T09:00:00Z,100,INR,2026-01-01T09:00:00Z\n"
        + "T02 ,A,B,2026-01-01T09:00:00Z,100,INR,2026-01-01T09:00:00Z\n"
        + "T03,A,B,2026-01-01T09:00:00Z, 100 ,INR,2026-01-01T09:00:00Z\n"
        + "T04,A,B,2026-01-01T09:00:00Z,100, INR ,2026-01-01T09:00:00Z\n"
        + "T05,A,B,2026-01-01T09:00:00Z,100,INR,   \n",
    )
    res = validate_csv(csv_file)
    assert res.valid is False
    assert res.rejected_count == 5
    msgs = {(e.row_number, e.field): e.message for e in res.errors}
    assert "whitespace-only" in msgs[(2, "transfer_id")]
    assert "leading/trailing whitespace" in msgs[(3, "transfer_id")]
    assert "leading/trailing whitespace" in msgs[(4, "amount_paise")]
    assert "leading/trailing whitespace" in msgs[(5, "currency")]
    assert "whitespace-only" in msgs[(6, "observed_at")]


def test_validator_rejects_observation_before_occurrence(tmp_path: Path):
    csv_file = _write_raw(
        tmp_path / "skew.csv",
        HDR + "T01,A,B,2026-01-01T09:05:00Z,100,INR,2026-01-01T09:00:00Z\n"
        "T02,A,B,2026-01-01T09:00:00.001Z,100,INR,2026-01-01T14:30:00+05:30\n"
        "T01,A,B,2026-01-01T09:05:00Z,100,INR,2026-01-01T09:06:00Z\n",
    )
    res = validate_csv(csv_file)
    assert not res.valid
    assert res.accepted_count == 0 and res.rejected_count == 3
    assert [(e.row_number, e.field) for e in res.errors] == [
        (2, "observed_at"), (3, "observed_at"), (4, "transfer_id")
    ]
    assert "previously failed" in res.errors[-1].message


def test_validator_accepts_equal_and_later_observations(tmp_path: Path):

    late = _write_raw(
        tmp_path / "late.csv",
        HDR + "T01,A,B,2026-01-01T09:00:00Z,100,INR,2026-01-01T10:00:00Z\n"
        "T02,A,B,2026-01-01T09:00:00Z,100,INR,2026-01-01T14:30:00.001+05:30\n"
        "T03,A,B,2026-01-01T09:00:00Z,100,INR,2026-01-01T14:30:00+05:30\n",
    )
    l_res = validate_csv(late)
    assert l_res.valid is True
    assert l_res.accepted_count == 3 and l_res.warnings == []
    assert l_res.window_end == "2026-01-01T09:00:00Z"
    assert l_res.availability_window_end == "2026-01-01T10:00:00Z"


def test_validator_utf8_bom_and_blank_line_numbers(tmp_path: Path):
    bom_file = tmp_path / "bom.csv"
    bom_file.write_bytes(
        codecs.BOM_UTF8 + (HDR + "0001,0010,0020,2026-01-01T14:30:00+05:30,1500,INR,\n").encode("utf-8")
    )
    res = validate_csv(bom_file)
    assert res.valid is True
    assert res.accepted_count == 1
    assert any("UTF-8 BOM" in a for a in res.assumptions)
    assert res.rows[0].transfer_id == "0001"
    assert res.rows[0].occurred_at == "2026-01-01T09:00:00Z"

    drift_file = _write_raw(
        tmp_path / "drift.csv",
        HDR + "\n\nT01,A,B,BAD,100,INR,2026-01-01T09:00:00Z\n",
    )
    d_res = validate_csv(drift_file)
    assert d_res.valid is False
    assert d_res.errors[0].row_number == 4
    assert len([w for w in d_res.warnings if "blank line" in w]) == 2


def test_validator_optional_observed_at_duplicates_and_bad_rows(tmp_path: Path):
    no_obs = _write_raw(
        tmp_path / "no_observed.csv",
        ",".join(REQUIRED_COLUMNS) + "\n0001,0010,0020,2026-01-01T14:30:00+05:30,150000,INR\n",
    )
    n_res = validate_csv(no_obs)
    assert n_res.valid is True
    assert n_res.rows[0].occurred_at == "2026-01-01T09:00:00Z"
    assert n_res.rows[0].observed_at == "2026-01-01T09:00:00Z"
    assert any("observed_at column absent" in a for a in n_res.assumptions)

    dupes = _write_raw(
        tmp_path / "dupes.csv",
        HDR
        + "T01,A,B,2026-01-01T09:00:00Z,50000,INR,2026-01-01T09:00:00Z\n"
        + "T01,A,B,2026-01-01T09:00:00Z,50000,INR,2026-01-01T09:00:00Z\n"
        + "T02,A,B,2026-01-01T09:00:00Z,50000,INR,2026-01-01T09:00:00Z\n",
    )
    d_res = validate_csv(dupes)
    assert d_res.valid is True
    assert d_res.accepted_count == 2
    assert d_res.duplicate_count == 1
    assert d_res.total_amount_paise == 100000

    bad = _write_raw(
        tmp_path / "bad.csv",
        HDR
        + "T01,A,B,2026-01-01T09:00:00,1000,INR,2026-01-01T09:00:00Z\n"
        + "T02,A,B,2026-01-01T09:00:00Z,10.50,INR,2026-01-01T09:00:00Z\n"
        + "T03,A,B,2026-01-01T09:00:00Z,0,USD,2026-01-01T09:00:00Z\n"
        + "T04,A,B\n",
    )
    b_res = validate_csv(bad)
    assert b_res.valid is False
    assert b_res.rejected_count == 4
    fields = {(e.row_number, e.field) for e in b_res.errors}
    assert (2, "occurred_at") in fields
    assert (3, "amount_paise") in fields
    assert (4, "amount_paise") in fields
    assert (4, "currency") in fields
    assert (5, "row") in fields


def test_validator_deduplicates_exact_duplicate_rows(tmp_path: Path):
    csv_file = _write_raw(
        tmp_path / "exact_duplicates.csv",
        HDR
        + "T01,A,B,2026-01-01T09:00:00Z,50000,INR,2026-01-01T09:00:00Z\n"
        + "T01,A,B,2026-01-01T09:00:00Z,50000,INR,2026-01-01T09:00:00Z\n",
    )

    result = validate_csv(csv_file)

    assert result.valid is True
    assert result.accepted_count == 1
    assert result.duplicate_count == 1
    assert result.rejected_count == 0
    assert result.total_amount_paise == 50000
    assert [row.transfer_id for row in result.rows] == ["T01"]
    assert result.errors == []


def test_validator_rejects_same_transfer_id_with_different_amount(tmp_path: Path):
    csv_file = _write_raw(
        tmp_path / "conflicting_amount.csv",
        HDR
        + "T01,A,B,2026-01-01T09:00:00Z,50000,INR,2026-01-01T09:00:00Z\n"
        + "T01,A,B,2026-01-01T09:00:00Z,60000,INR,2026-01-01T09:00:00Z\n",
    )

    result = validate_csv(csv_file)

    assert result.valid is False
    assert result.accepted_count == 0
    assert result.rejected_count == 1
    assert result.rows == []
    assert result.total_amount_paise == 0
    assert len(result.errors) == 1
    assert (result.errors[0].row_number, result.errors[0].field) == (3, "transfer_id")
    assert "conflicting duplicate" in result.errors[0].message
    assert result.errors[0].transfer_id == "T01"


def test_validator_rejects_negative_amount_with_row_error(tmp_path: Path):
    csv_file = _write_raw(
        tmp_path / "negative_amount.csv",
        HDR + "T01,A,B,2026-01-01T09:00:00Z,-100,INR,2026-01-01T09:00:00Z\n",
    )

    result = validate_csv(csv_file)

    assert result.valid is False
    assert result.accepted_count == 0
    assert result.rejected_count == 1
    assert len(result.errors) == 1
    error = result.errors[0]
    assert (error.row_number, error.field, error.transfer_id) == (2, "amount_paise", "T01")
    assert "positive integer" in error.message


def test_validator_rejects_missing_required_column(tmp_path: Path):
    csv_file = _write_raw(
        tmp_path / "missing_currency.csv",
        "transfer_id,sender_id,receiver_id,occurred_at,amount_paise,observed_at\n"
        + "T01,A,B,2026-01-01T09:00:00Z,50000,2026-01-01T09:00:00Z\n",
    )

    result = validate_csv(csv_file)

    assert result.valid is False
    assert result.accepted_count == 0
    assert result.rejected_count == 0
    assert result.rows == []
    assert len(result.errors) == 1
    error = result.errors[0]
    assert (error.row_number, error.field) == (1, "header")
    assert "missing required columns: currency" == error.message


def test_validator_rejects_extra_label_column(tmp_path: Path):
    labeled = _write_raw(
        tmp_path / "labeled.csv",
        HDR.rstrip("\n") + ",label\nT01,A,B,2026-01-01T09:00:00Z,1000,INR,2026-01-01T09:00:00Z,mule\n",
    )
    assert validate_csv(labeled).valid is False


def test_cli_entrypoints(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    exp_path = tmp_path / "exp.json"
    in_dir = tmp_path / "inputs"
    assert generator_main(["--seed", "11", "--out-dir", str(in_dir), "--expected-out", str(exp_path)]) == 0
    gen_out = capsys.readouterr().out
    assert "fast_settling_merchant_csv" in gen_out

    assert validator_main([str(in_dir / "mule_relay.csv"), "--json"]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["valid"] is True
    assert "warnings" in summary
    assert "availability_window_end" in summary
