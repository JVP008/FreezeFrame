"""Tests for FreezeFrame data_tools generator and validator."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from data_tools.generator import generate_bundle
from data_tools.validator import ALLOWED_COLUMNS, REQUIRED_COLUMNS, validate_csv

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_CSV = REPO_ROOT / "contracts" / "transfers.csv"


def _read_csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _write_raw(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8", newline="\n")
    return path


def test_contract_transfers_csv_valid():
    result = validate_csv(CONTRACT_CSV)
    assert result.valid is True
    assert result.accepted_count == 8
    assert result.duplicate_count == 0
    assert result.rejected_count == 0
    assert result.total_amount_paise == 3_100_000
    assert result.window_start == "2026-01-01T09:00:00Z"
    assert result.window_end == "2026-01-01T09:12:00Z"
    assert result.errors == []


def test_generator_is_deterministic_and_seed_sensitive(tmp_path: Path):
    out_a = generate_bundle(tmp_path / "run_a", seed=42)
    out_b = generate_bundle(tmp_path / "run_b", seed=42)
    out_c = generate_bundle(tmp_path / "run_c", seed=99)

    for key in out_a:
        assert out_a[key].read_text(encoding="utf-8") == out_b[key].read_text(encoding="utf-8")

    assert out_a["mule_relay_csv"].read_text(encoding="utf-8") != out_c[
        "mule_relay_csv"
    ].read_text(encoding="utf-8")
    assert out_a["legitimate_merchant_csv"].read_text(encoding="utf-8") != out_c[
        "legitimate_merchant_csv"
    ].read_text(encoding="utf-8")


def test_generated_inputs_are_label_free_and_disjoint(tmp_path: Path):
    outputs = generate_bundle(tmp_path / "bundle", seed=7)

    m_header, m_rows = _read_csv_rows(outputs["legitimate_merchant_csv"])
    r_header, r_rows = _read_csv_rows(outputs["mule_relay_csv"])
    assert tuple(m_header) == ALLOWED_COLUMNS
    assert tuple(r_header) == ALLOWED_COLUMNS

    # No labels or expected outcomes inside input CSVs.
    forbidden = {"label", "is_fraud", "scenario", "expected", "ring_id", "case_id"}
    assert forbidden.isdisjoint(set(m_header))
    assert forbidden.isdisjoint(set(r_header))

    # Expected behaviour lives in a separate directory from inputs.
    assert outputs["expected_behavior_json"].parent != outputs["legitimate_merchant_csv"].parent
    assert outputs["expected_behavior_json"].parent != outputs["mule_relay_csv"].parent

    # Account IDs are disjoint across merchant, relay, and demo fixture.
    merchant_accounts = {r["sender_id"] for r in m_rows} | {r["receiver_id"] for r in m_rows}
    relay_accounts = {r["sender_id"] for r in r_rows} | {r["receiver_id"] for r in r_rows}
    _, demo_rows = _read_csv_rows(CONTRACT_CSV)
    demo_accounts = {r["sender_id"] for r in demo_rows} | {r["receiver_id"] for r in demo_rows}

    assert merchant_accounts.isdisjoint(relay_accounts)
    assert merchant_accounts.isdisjoint(demo_accounts)
    assert relay_accounts.isdisjoint(demo_accounts)


def test_generated_scenario_invariants(tmp_path: Path):
    outputs = generate_bundle(tmp_path / "bundle", seed=42, include_later_loop=True)
    expected = json.loads(outputs["expected_behavior_json"].read_text(encoding="utf-8"))

    # Merchant checks
    m_res = validate_csv(outputs["legitimate_merchant_csv"])
    assert m_res.valid is True
    m_exp = expected["scenarios"]["legitimate_merchant"]
    assert m_exp["expected_relay_alert"] is False
    assert m_exp["total_outflow_paise"] == 0
    assert m_res.total_amount_paise == m_exp["total_inflow_paise"]
    merchant_senders = {r.sender_id for r in m_res.rows}
    assert len(merchant_senders) == m_exp["distinct_senders"]
    assert m_exp["merchant_account"] not in merchant_senders

    # Relay checks
    r_res = validate_csv(outputs["mule_relay_csv"])
    assert r_res.valid is True
    r_exp = expected["scenarios"]["mule_relay"]
    assert r_exp["expected_relay_alert"] is True
    assert r_exp["expected_loop"] is True
    ratio_a = r_exp["forwarding_ratios"]["RELAY_A"]
    ratio_b = r_exp["forwarding_ratios"]["RELAY_B"]
    assert 0.50 <= ratio_a <= 1.25
    assert 0.50 <= ratio_b <= 1.25
    assert r_exp["elapsed_hop1_minutes"] + r_exp["elapsed_hop2_minutes"] <= 15

    # Closing loop edge occurs strictly after first_alert_at.
    assert r_exp["loop"]["closed_at"] > r_exp["first_alert_at"]
    assert r_exp["loop"]["closing_transfer_id"] not in r_exp["first_alert_evidence_ids"]
    assert r_exp["loop"]["closing_transfer_id"] in r_exp["later_evidence_ids"]


def test_generator_no_loop_option(tmp_path: Path):
    outputs = generate_bundle(tmp_path / "bundle", seed=12, include_later_loop=False)
    expected = json.loads(outputs["expected_behavior_json"].read_text(encoding="utf-8"))
    r_exp = expected["scenarios"]["mule_relay"]
    assert r_exp["expected_loop"] is False
    assert r_exp["later_evidence_ids"] == []
    assert r_exp["loop"] is None


def test_validator_optional_observed_at_and_offset_normalization(tmp_path: Path):
    csv_file = _write_raw(
        tmp_path / "no_observed.csv",
        ",".join(REQUIRED_COLUMNS)
        + "\n"
        + "0001,0010,0020,2026-01-01T14:30:00+05:30,150000,INR\n",
    )
    res = validate_csv(csv_file)
    assert res.valid is True
    assert res.accepted_count == 1
    assert res.rows[0].transfer_id == "0001"
    assert res.rows[0].sender_id == "0010"
    assert res.rows[0].receiver_id == "0020"
    assert res.rows[0].occurred_at == "2026-01-01T09:00:00Z"
    assert res.rows[0].observed_at == "2026-01-01T09:00:00Z"
    assert any("observed_at column absent" in a for a in res.assumptions)


def test_validator_duplicates_conflicts_and_equal_payments(tmp_path: Path):
    csv_file = _write_raw(
        tmp_path / "dupes.csv",
        "transfer_id,sender_id,receiver_id,occurred_at,amount_paise,currency,observed_at\n"
        "T01,A,B,2026-01-01T09:00:00Z,50000,INR,2026-01-01T09:00:00Z\n"
        "T01,A,B,2026-01-01T09:00:00Z,50000,INR,2026-01-01T09:00:00Z\n"
        "T02,A,B,2026-01-01T09:00:00Z,50000,INR,2026-01-01T09:00:00Z\n",
    )
    res = validate_csv(csv_file)
    assert res.valid is True
    assert res.accepted_count == 2
    assert res.duplicate_count == 1
    assert res.total_amount_paise == 100000

    conflict_file = _write_raw(
        tmp_path / "conflict.csv",
        "transfer_id,sender_id,receiver_id,occurred_at,amount_paise,currency,observed_at\n"
        "T01,A,B,2026-01-01T09:00:00Z,50000,INR,2026-01-01T09:00:00Z\n"
        "T01,A,B,2026-01-01T09:00:00Z,60000,INR,2026-01-01T09:00:00Z\n",
    )
    conflict_res = validate_csv(conflict_file)
    assert conflict_res.valid is False
    assert conflict_res.rejected_count == 1
    assert any("conflicting duplicate" in e.message for e in conflict_res.errors)


def test_validator_rejects_bad_fields(tmp_path: Path):
    csv_file = _write_raw(
        tmp_path / "bad.csv",
        "transfer_id,sender_id,receiver_id,occurred_at,amount_paise,currency,observed_at\n"
        "T01,A,B,2026-01-01T09:00:00,1000,INR,2026-01-01T09:00:00Z\n"
        "T02,A,B,2026-01-01T09:00:00Z,10.50,INR,2026-01-01T09:00:00Z\n"
        "T03,A,B,2026-01-01T09:00:00Z,0,USD,2026-01-01T09:00:00Z\n",
    )
    res = validate_csv(csv_file)
    assert res.valid is False
    assert res.accepted_count == 0
    assert res.rejected_count == 3
    fields = {(e.row_number, e.field) for e in res.errors}
    assert (2, "occurred_at") in fields
    assert (3, "amount_paise") in fields
    assert (4, "amount_paise") in fields
    assert (4, "currency") in fields


def test_validator_rejects_extra_label_column(tmp_path: Path):
    csv_file = _write_raw(
        tmp_path / "labeled.csv",
        "transfer_id,sender_id,receiver_id,occurred_at,amount_paise,currency,observed_at,label\n"
        "T01,A,B,2026-01-01T09:00:00Z,1000,INR,2026-01-01T09:00:00Z,mule\n",
    )
    res = validate_csv(csv_file)
    assert res.valid is False
    assert any("unexpected columns" in e.message for e in res.errors)
