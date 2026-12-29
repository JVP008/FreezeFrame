"""Unit tests for data_tools.phase_d_verify using tiny generic temp fixtures.

Note: These fixtures test warm-up isolation, strict earlier-minute causality,
reverse-edge concentration, no_earlier_receipt handling, medians, precision,
and privacy. They are NOT IBM HI-Small data.
"""
from __future__ import annotations

import json
from pathlib import Path

from data_tools.phase_d_verify import (
    ACCOUNTS_FILE,
    PATTERNS_FILE,
    TRANS_FILE,
    main as verify_main,
    run_phase_d_verify,
)


def _write_fixture(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / ACCOUNTS_FILE).write_text(
        "Bank Name,Bank ID,Account Number,Entity ID,Entity Name\n"
        "Bank Alpha,1,A1,E1,Corp1\n"
        "Bank Beta,2,B1,E2,Corp2\n"
        "Bank Gamma,3,C1,E3,Corp3\n",
        encoding="utf-8",
    )
    (root / TRANS_FILE).write_text(
        "Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,Amount Paid,Payment Currency,Payment Format,Is Laundering\n"
        # Warm-up Sep 1: A1 -> B1 (excluded from eval metrics, primes prior state!)
        "2022/09/01 10:00,001,A1,002,B1,100.00,US Dollar,100.00,US Dollar,ACH,0\n"
        # Day 2 (Sep 2) 09:00: B1 -> A1 (reverse edge from Sep 1 warm-up within 24h! interval=23h=1380m)
        "2022/09/02 09:00,002,B1,001,A1,90.00,US Dollar,90.00,US Dollar,ACH,1\n"
        # Day 2 (Sep 2) 09:00: A1 -> B1 SAME minute (must NOT count B1->A1 from 09:00; Sep 1 edge is 23h prior -> new_receiver=0!)
        "2022/09/02 09:00,001,A1,002,B1,50.00,US Dollar,50.00,US Dollar,Wire,0\n"
        # Day 2 (Sep 2) 09:05: C1 -> A1 (C1 has NO earlier receipt -> no_earlier_receipt=1, interval undefined!)
        "2022/09/02 09:05,003,C1,001,A1,40.00,Euro,40.00,Euro,ACH,1\n"
        # Day 2 (Sep 2) 09:10: self-transfer A1 -> A1 (excluded from everything!)
        "2022/09/02 09:10,001,A1,001,A1,20.00,US Dollar,20.00,US Dollar,Cash,1\n"
        # Validation row (Sep 7) — MUST be skipped!
        "2022/09/07 09:00,001,A1,002,B1,999.00,US Dollar,999.00,US Dollar,ACH,1\n",
        encoding="utf-8",
    )
    (root / PATTERNS_FILE).write_text(
        "BEGIN LAUNDERING ATTEMPT - CYCLE: Max 2 hops\n"
        "2022/09/02 09:00,002,B1,001,A1,90.00,US Dollar,90.00,US Dollar,ACH,1\n"
        "END LAUNDERING ATTEMPT - CYCLE\n",
        encoding="utf-8",
    )
    return root


def test_phase_d_verify_warmup_reverse_edge_and_no_earlier_receipt(tmp_path: Path):
    data_dir = _write_fixture(tmp_path / "fx")
    rep = run_phase_d_verify(data_dir)
    c = rep["counts"]

    # Sep 1 is warm-up, Sep 7 skipped, Sep 2 self-transfer excluded
    assert c["rows_skipped_outside_sep1_6"] == 1
    assert c["warmup_sep1_non_self_rows"] == 1
    assert c["self_transfers_excluded_sep1_6"] == 1
    assert c["eval_days2_6_non_self_rows"] == 3
    assert c["eval_days2_6_laundering_non_self"] == 2
    assert c["eval_days2_6_legitimate_non_self"] == 1

    # Reverse edge check: ONLY B1->A1 (pos) sees A1->B1 from Sep 1 warm-up (23h prior)!
    rev = rep["features"]["reverse_edge_prior_24h"]["days_2_6_overall"]
    assert rev["pos_count_eq_1"] == 1
    assert rev["neg_count_eq_1"] == 0
    assert rev["feature_precision"] == 1.0

    rc = rep["reverse_edge_concentration_days_2_6"]
    assert rc["positive_rows_with_reverse_24h"] == 1
    assert rc["by_pattern_type_sep1_6"] == {"CYCLE": 1}
    assert rc["distinct_cycle_blocks_contributing"] == 1
    assert rc["timing_breakdown"] == {"prior_day_within_24h": 1}

    # no_earlier_receipt & recv_to_fwd_interval_min separated cleanly:
    # - Pos B1->A1: has earlier receipt from Sep 1 (1380m)
    # - Pos C1->A1: NO earlier receipt -> no_earlier_receipt=1, excluded from interval!
    nor = rep["features"]["no_earlier_receipt"]["days_2_6_overall"]
    assert nor["pos_count_eq_1"] == 1
    assert nor["pos_n"] == 2
    iv = rep["features"]["recv_to_fwd_interval_min"]["days_2_6_overall"]
    assert iv["pos_n"] == 1
    assert iv["pos_mean"] == 1380.0
    assert iv["pos_median"] == 1380.0

    # Gate status must stay PENDING_VALIDATION_PR_AUC (never claimed passed yet!)
    assert rep["features"]["reverse_edge_prior_24h"]["gate_checks"]["overall_status"] == "PENDING_VALIDATION_PR_AUC"

    # Invalid currency-ratio feature must be disabled and absent from active output
    assert "same_curr_ratio_in_50_125" not in rep["features"]
    assert "same_curr_ratio_in_50_125" in rep["excluded_for_invalid_evidence"]

    # Privacy check
    serialized = json.dumps(rep)
    for forbidden in ("Bank Alpha", "Corp1", "A1", "B1", "C1"):
        assert forbidden not in serialized


def test_phase_d_verify_cli(tmp_path: Path):
    data_dir = _write_fixture(tmp_path / "fx")
    out_json = tmp_path / "verify.json"
    assert verify_main([str(data_dir), "--out", str(out_json)]) == 0
    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert "reverse_edge_concentration_days_2_6" in loaded
    assert "currency_limitations" in loaded
    assert "same_curr_ratio_in_50_125" not in loaded["features"]
    assert "same_curr_ratio_in_50_125" in loaded["excluded_for_invalid_evidence"]
