"""Unit tests for data_tools.phase_d_profile using tiny generic temp fixtures.

Note: Fixtures below verify training-window isolation, strict earlier-minute
causality, self-transfer exclusion, bank-ID normalization, and privacy only.
They are NOT IBM HI-Small data.
"""
from __future__ import annotations

import json
from pathlib import Path

from data_tools.phase_d_profile import (
    ACCOUNTS_FILE,
    PATTERNS_FILE,
    TRANS_FILE,
    main as phase_d_main,
    run_phase_d,
)


def _write_phase_d_fixture(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / ACCOUNTS_FILE).write_text(
        "Bank Name,Bank ID,Account Number,Entity ID,Entity Name\n"
        "Bank Alpha,1,A1,E1,Corp1\n"
        "Bank Beta,2,B1,E2,Corp2\n"
        "Bank Gamma,3,C1,E3,Corp3\n"
        "Bank Delta,4,D1,E4,Corp4\n",
        encoding="utf-8",
    )
    (root / TRANS_FILE).write_text(
        "Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,Amount Paid,Payment Currency,Payment Format,Is Laundering\n"
        # Minute 09:00 — inflow A1 -> B1 (norm bank 001->1, 002->2)
        "2022/09/01 09:00,001,A1,002,B1,100.00,US Dollar,100.00,US Dollar,ACH,1\n"
        # SAME minute 09:00 — B1 -> C1 MUST NOT see A1->B1 yet (earlier-minute rule!)
        "2022/09/01 09:00,002,B1,003,C1,90.00,US Dollar,90.00,US Dollar,ACH,1\n"
        # Minute 09:10 — B1 -> D1 (MUST see A1->B1 from 09:00: interval=10m, 2-hop ready!)
        "2022/09/01 09:10,002,B1,004,D1,80.00,US Dollar,80.00,US Dollar,ACH,1\n"
        # Minute 09:15 — self-transfer C1 -> C1 (excluded from degree/fan metrics!)
        "2022/09/01 09:15,003,C1,003,C1,50.00,US Dollar,50.00,US Dollar,Cash,0\n"
        # Minute 09:20 — normal transfer A1 -> D1
        "2022/09/01 09:20,001,A1,004,D1,25.00,Euro,25.00,Euro,Wire,0\n"
        # Validation row (Sep 07) — MUST be skipped completely!
        "2022/09/07 10:00,001,A1,004,D1,999.00,US Dollar,999.00,US Dollar,ACH,1\n"
        # Test row (Sep 09) — MUST be skipped completely!
        "2022/09/09 11:00,001,A1,004,D1,888.00,US Dollar,888.00,US Dollar,ACH,1\n",
        encoding="utf-8",
    )
    (root / PATTERNS_FILE).write_text(
        "BEGIN LAUNDERING ATTEMPT - FAN-OUT: Test\n"
        "2022/09/01 09:00,001,A1,002,B1,100.00,US Dollar,100.00,US Dollar,ACH,1\n"
        "2022/09/07 10:00,001,A1,004,D1,999.00,US Dollar,999.00,US Dollar,ACH,1\n"
        "END LAUNDERING ATTEMPT - FAN-OUT\n",
        encoding="utf-8",
    )
    return root


def test_phase_d_isolates_train_window_and_enforces_earlier_minute(tmp_path: Path):
    data_dir = _write_phase_d_fixture(tmp_path / "fx")
    rep = run_phase_d(data_dir)
    v = rep["verification"]

    # Validation (Sep 7) and Test (Sep 9) MUST be skipped
    assert v["train_rows_processed"] == 5
    assert v["rows_skipped_outside_train_window"] == 2
    assert v["train_self_transfer_rows_excluded_from_graph"] == 1
    assert v["train_non_self_graph_edges"] == 4
    assert v["train_unmatched_sender_rows_after_norm"] == 0
    assert v["train_unmatched_receiver_rows_after_norm"] == 0
    assert v["train_invalid_or_nonpos_amounts"] == 0
    assert v["train_laundering_total"] == 3
    assert v["train_laundering_pattern_assigned_sep1_6"] == 1
    assert v["train_laundering_unassigned_kept_as_pos"] == 2

    # Earlier-minute check: of 3 laundering txs:
    # - 09:00 A1->B1: has_prior_inflow = 0
    # - 09:00 B1->C1: has_prior_inflow = 0 (same minute as A1->B1!)
    # - 09:10 B1->D1: has_prior_inflow = 1 (interval=10m)
    fc = rep["causal_feature_comparison"]
    assert abs(fc["has_prior_inflow"]["laundering_mean"] - (1 / 3)) < 1e-4
    assert fc["recv_to_fwd_interval_min"]["laundering_n"] == 1
    assert fc["recv_to_fwd_interval_min"]["laundering_mean"] == 10.0
    # Invalid currency-ratio feature must be disabled and absent from active output
    assert "same_curr_ratio_in_50_125" not in fc
    assert "same_curr_ratio_in_50_125" in rep["excluded_for_invalid_evidence"]

    # Pattern clipped to Sep 1-6 ONLY, crossing 6/7 counted from pattern metadata
    ps = rep["pattern_summary_and_crossings"]
    assert ps["crosses_6_7"] == 1
    assert ps["train_only_refs_in_sep1_6"] == 1

    # Privacy check: no raw names or IDs in output
    serialized = json.dumps(rep)
    for forbidden in ("Bank Alpha", "Corp1", "A1", "B1", "C1", "D1"):
        assert forbidden not in serialized


def test_phase_d_cli(tmp_path: Path):
    data_dir = _write_phase_d_fixture(tmp_path / "fx")
    out_json = tmp_path / "phase_d.json"
    assert phase_d_main([str(data_dir), "--out", str(out_json)]) == 0
    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert "causal_feature_comparison" in loaded
    assert "same_curr_ratio_in_50_125" not in loaded["causal_feature_comparison"]
    assert "same_curr_ratio_in_50_125" in loaded["excluded_for_invalid_evidence"]
