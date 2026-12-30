"""Synthetic-only tests for data_tools.phase_e_runner (zero IBM data touched)."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from data_tools.phase_e_runner import (
    EXPECTED_KEEP_RULE,
    PATTERNS_FILE,
    ProtocolError,
    TRANS_FILE,
    _check_feature_list,
    _evaluate_retention,
    build_feature_splits,
    expected_total_runs,
    load_and_verify_protocol,
    run_phase_e,
    validate_manifest,
)

PROTO_PATH = (
    Path(__file__).resolve().parents[2]
    / "local_data"
    / "ibm"
    / "HI-Small"
    / "PHASE_E_EXPERIMENT_PROTOCOL.md"
)

HEADER = (
    "Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,"
    "Amount Paid,Payment Currency,Payment Format,Is Laundering\n"
)


def _make_synthetic_dataset(root: Path, *, include_bad_currency: bool = False) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    rows = [
        # Warm-up Sep 1 (history ONLY — never emitted in train/val!)
        "2022/09/01 08:00,001,A1,002,B1,100.00,US Dollar,100.00,US Dollar,ACH,0",
        # Cross-currency inflow to C1 on Sep 1 (USD paid -> Euro received!)
        "2022/09/01 09:00,001,A1,003,C1,90.00,Euro,100.00,US Dollar,Wire,0",
        # Train Sep 2..6 (mix of pos/neg, self-transfer, reverse edge, same-curr ratio, missing ratio)
        "2022/09/02 10:00,002,B1,001,A1,80.00,US Dollar,80.00,US Dollar,ACH,1",
        "2022/09/02 10:00,001,A1,002,B1,40.00,US Dollar,40.00,US Dollar,Cheque,0",
        # C1 pays 90 Euro -> MUST match Sep 1 Euro RECEIVED (90.00), NOT USD paid (100.00)! ratio=1.0 -> 1.0
        "2022/09/02 11:00,003,C1,004,D1,90.00,Euro,90.00,Euro,ACH,1",
        # Self-transfer on Sep 3 (kept in pool, excluded from graph state)
        "2022/09/03 12:00,001,A1,001,A1,10.00,US Dollar,10.00,US Dollar,Cash,0",
        # New account Z1 has NO earlier receipt -> interval=NaN, same_curr_ratio=NaN (NEVER 0!)
        "2022/09/03 13:00,009,Z1,004,D1,50.00,Rupee,50.00,Rupee,ACH,0",
        "2022/09/04 14:00,004,D1,002,B1,70.00,Euro,70.00,Euro,Wire,0",
        "2022/09/05 15:00,002,B1,003,C1,60.00,US Dollar,60.00,US Dollar,ACH,1",
        "2022/09/06 16:00,003,C1,002,B1,55.00,US Dollar,55.00,US Dollar,Cheque,0",
        # Val Sep 7 (incl. 1 exact duplicate for sensitivity check!)
        "2022/09/07 09:00,002,B1,001,A1,85.00,US Dollar,85.00,US Dollar,ACH,1",
        "2022/09/07 10:00,001,A1,004,D1,25.00,Euro,25.00,Euro,Cheque,0",
        "2022/09/07 10:00,001,A1,004,D1,25.00,Euro,25.00,Euro,Cheque,0",
        # Val Sep 8
        "2022/09/08 09:00,003,C1,002,B1,75.00,US Dollar,75.00,US Dollar,ACH,1",
        "2022/09/08 11:00,004,D1,001,A1,30.00,US Dollar,30.00,US Dollar,Wire,0",
        # Test Sep 9 & excluded Sep 11 -> MUST NEVER BE LOADED!
        "2022/09/09 09:00,001,A1,002,B1,999.00,US Dollar,999.00,US Dollar,ACH,1",
        "2022/09/11 09:00,001,A1,002,B1,777.00,US Dollar,777.00,US Dollar,ACH,1",
    ]
    if include_bad_currency:
        rows.append("2022/09/04 10:00,001,A1,002,B1,10.00,Martian,10.00,Martian,ACH,0")

    (root / TRANS_FILE).write_text(HEADER + "\n".join(rows) + "\n", encoding="utf-8")
    (root / PATTERNS_FILE).write_text(
        "BEGIN LAUNDERING ATTEMPT - CYCLE: Max 2 hops\n"
        "2022/09/07 09:00,002,B1,001,A1,85.00,US Dollar,85.00,US Dollar,ACH,1\n"
        "2022/09/09 09:00,001,A1,002,B1,999.00,US Dollar,999.00,US Dollar,ACH,1\n"
        "END LAUNDERING ATTEMPT - CYCLE\n",
        encoding="utf-8",
    )
    return root


def _require_proto() -> Path:
    if not PROTO_PATH.is_file():
        pytest.skip("Local protocol file not present on this machine")
    return PROTO_PATH


def test_date_isolation_nan_missing_and_excluded_feature_absent(tmp_path: Path):
    proto = load_and_verify_protocol(_require_proto())
    data_dir = _make_synthetic_dataset(tmp_path / "fx")
    dfs, meta = build_feature_splits(data_dir, proto)

    # Sep 9 & Sep 11 NEVER loaded; Sep 1 warm-up NOT emitted into train/val
    assert meta["rows_skipped_sep9_plus"] == 2
    assert meta["warmup_sep1_rows"] == 2
    assert meta["train_rows"] == 8
    assert meta["val_sep7_rows"] == 3
    assert meta["val_sep8_rows"] == 2
    assert meta["rows_seen_le_sep8"] == 15

    tr = dfs["train"]
    # Invalid-evidence feature must NOT be emitted
    assert "same_curr_ratio_in_50_125" not in tr.columns
    assert "same_curr_ratio_in_50_125" not in dfs["val_sep7"].columns
    assert "same_curr_ratio_in_50_125" not in dfs["val_sep8"].columns

    # Z1 row has no earlier receipt -> NaN for interval (never 0!)
    z1_row = tr.loc[(tr["payment_currency"] == "Rupee")].iloc[0]
    assert z1_row["no_earlier_receipt"] == 1
    assert math.isnan(z1_row["recv_to_fwd_interval_min"])

    # C1 Euro row at 11:00 still sees Sep 1 earlier inflow time (no_earlier_receipt == 0)
    c1_row = tr.loc[(tr["payment_currency"] == "Euro") & (tr["hour_of_day"] == 11)].iloc[0]
    assert c1_row["no_earlier_receipt"] == 0
    assert c1_row["recv_to_fwd_interval_min"] > 0

    # Val Sep 7 exact duplicate flagged for sensitivity check; pattern assigned count = 1
    assert int(dfs["val_sep7"]["_is_exact_dup"].sum()) == 1
    assert int(dfs["val_sep7"]["_in_pattern"].sum()) == 1


def test_excluded_invalid_evidence_feature_is_rejected_by_guard():
    with pytest.raises(ProtocolError, match="same_curr_ratio_in_50_125"):
        _check_feature_list(["amount_paid", "same_curr_ratio_in_50_125"], allow_payment_format=True)


def test_unknown_currency_and_protocol_mismatch_stop_loudly(tmp_path: Path):
    proto = load_and_verify_protocol(_require_proto())
    bad_dir = _make_synthetic_dataset(tmp_path / "bad", include_bad_currency=True)
    with pytest.raises(ProtocolError, match="Unknown payment_currency"):
        build_feature_splits(bad_dir, proto)

    bad_proto = tmp_path / "bad_proto.md"
    bad_proto.write_text(
        PROTO_PATH.read_text(encoding="utf-8").replace('"random_state": 42', '"random_state": 99'),
        encoding="utf-8",
    )
    with pytest.raises(ProtocolError, match="FROZEN_HYPERPARAMS mismatch"):
        load_and_verify_protocol(bad_proto)


def test_runner_refuses_output_outside_local_data(tmp_path: Path):
    data_dir = _make_synthetic_dataset(tmp_path / "fx")
    with pytest.raises(ProtocolError, match="local_data"):
        run_phase_e(data_dir, _require_proto(), tmp_path / "outside")


def test_runner_all_21_comparisons_deterministic_and_artifacts_complete(tmp_path: Path):
    proto_path = _require_proto()
    proto = load_and_verify_protocol(proto_path)
    expected_runs = expected_total_runs(proto)
    assert expected_runs == 21
    data_dir = _make_synthetic_dataset(tmp_path / "fx")
    smoke_params = {
        **proto["hyperparams"],
        "n_estimators": 5,
        "min_child_samples": 2,
        "n_jobs": 1,
    }
    out_a = tmp_path / "run_a"
    out_b = tmp_path / "run_b"

    res_a = run_phase_e(
        data_dir, proto_path, out_a, hyperparams_override=smoke_params, _allow_external_out_dir_for_tests=True
    )
    res_b = run_phase_e(
        data_dir, proto_path, out_b, hyperparams_override=smoke_params, _allow_external_out_dir_for_tests=True
    )

    # Exact run count derived from frozen protocol: 1 ACH-only + 10 Arm B + 10 Arm C = 21
    assert len(res_a["results"]) == expected_runs
    assert res_a["manifest"]["total_runs"] == expected_runs
    assert "arm_b" in res_a["manifest"]["primary_arm"]
    assert "same_curr_ratio_in_50_125" in res_a["manifest"]["excluded_for_invalid_evidence"]
    validate_manifest(res_a["manifest"], proto)

    # No run includes excluded invalid-evidence feature
    for run_name, entry in res_a["results"].items():
        assert "same_curr_ratio_in_50_125" not in entry["features"], run_name

    # Artifact completeness & privacy
    assert (out_a / "manifest.json").is_file()
    assert (out_a / "results.json").is_file()
    score_files = list((out_a / "scores").glob("*.npz"))
    assert len(score_files) == expected_runs
    for forbidden in ("A1", "B1", "C1", "D1", "Z1"):
        assert forbidden not in (out_a / "manifest.json").read_text(encoding="utf-8")
        assert forbidden not in (out_a / "results.json").read_text(encoding="utf-8")

    # Manifest validation catches run-count drift
    bad_manifest = {**res_a["manifest"], "total_runs": 25}
    with pytest.raises(ProtocolError, match="total_runs"):
        validate_manifest(bad_manifest, proto)

    # Deterministic scores & metrics across two runs
    assert json.dumps(res_a["results"], sort_keys=True) == json.dumps(res_b["results"], sort_keys=True)
    for sf in score_files:
        np.testing.assert_array_equal(
            np.load(sf)["sep7_scores"], np.load(out_b / "scores" / sf.name)["sep7_scores"]
        )
        np.testing.assert_array_equal(
            np.load(sf)["sep8_scores"], np.load(out_b / "scores" / sf.name)["sep8_scores"]
        )

    # Atomic interval unit check derived directly from protocol
    interval_cols = proto["feature_sets"]["graph_candidate_units"]["interval_unit"]
    expected_without_interval = [
        c for c in proto["feature_sets"]["full_model_no_format"] if c not in interval_cols
    ]
    assert "arm_b:add_one:interval_unit" in res_a["results"]
    assert res_a["results"]["arm_b:remove_one:interval_unit"]["features"] == expected_without_interval


def test_tied_ranking_and_duplicate_detection_ignore_labels(tmp_path: Path):
    proto = {"feature_sets": {
        "payment_currency_categories": ["US Dollar"],
        "payment_format_categories": ["ACH"],
    }}
    (tmp_path / PATTERNS_FILE).write_text("", encoding="utf-8")

    def load_day(flip: int):
        rows = [
            f"2022/09/07 08:10,1,A{i},2,B{i},5.00,US Dollar,5.00,US Dollar,ACH,{i % 2 ^ flip}"
            for i in range(200)
        ]
        # Repeat the first payment with the opposite label.
        rows.append(rows[0][:-1] + str(1 - flip))
        (tmp_path / TRANS_FILE).write_text(HEADER + "\n".join(rows) + "\n", encoding="utf-8")
        frames, _ = build_feature_splits(tmp_path, proto)
        return frames["val_sep7"]

    before, after = load_day(0), load_day(1)
    # With identical scores and minutes the key alone determines the top 100.
    assert before["_canonical_key"].argsort()[:100].equals(after["_canonical_key"].argsort()[:100])
    assert before["_canonical_key"].equals(after["_canonical_key"])
    assert before["_canonical_key"].is_unique
    assert before["_is_exact_dup"].tolist() == [False] * 200 + [True]
    assert before["_is_exact_dup"].equals(after["_is_exact_dup"])


@pytest.mark.parametrize("arm", ["baseline", "full", "add_one:graph", "remove_one:graph"])
@pytest.mark.parametrize("split", ["sep7", "sep8", "pooled"])
def test_retention_rejects_unavailable_average_precision(arm, split):
    results = {
        f"arm_b:{name}": {day: {"pr_auc": 0.5} for day in ("sep7", "sep8", "pooled")}
        for name in ("baseline", "full", "add_one:graph", "remove_one:graph")
    }
    results[f"arm_b:{arm}"][split]["pr_auc"] = None
    with pytest.raises(ProtocolError, match=f"arm_b:{arm}.*{split}"):
        _evaluate_retention(results, "arm_b", {"graph": ["new_receiver_edge"]}, EXPECTED_KEEP_RULE)


def test_retention_rule_or_logic_and_remove_one_daily_delta():
    # Toy results: u_add passes add_one only; u_rem passes remove_one only; u_both passes both; u_none fails both
    def _entry(pool: float, s7: float, s8: float) -> dict:
        return {"pooled": {"pr_auc": pool}, "sep7": {"pr_auc": s7}, "sep8": {"pr_auc": s8}}

    results = {
        "arm_b:baseline": _entry(0.200, 0.180, 0.220),
        "arm_b:full": _entry(0.400, 0.390, 0.410),
        "arm_b:add_one:u_add": _entry(0.215, 0.190, 0.225),      # +7.5% PASS
        "arm_b:remove_one:u_add": _entry(0.395, 0.388, 0.408),   # 1.25% deg FAIL
        "arm_b:add_one:u_rem": _entry(0.202, 0.181, 0.221),      # +1.0% FAIL
        "arm_b:remove_one:u_rem": _entry(0.375, 0.370, 0.390),   # 6.25% deg, AP(full)-AP(w) > 0 PASS
        "arm_b:add_one:u_both": _entry(0.220, 0.200, 0.230),     # +10% PASS
        "arm_b:remove_one:u_both": _entry(0.360, 0.350, 0.370),  # 10% deg PASS
        "arm_b:add_one:u_none": _entry(0.205, 0.181, 0.221),     # +2.5% FAIL
        "arm_b:remove_one:u_none": _entry(0.390, 0.395, 0.385),  # 2.5% deg & sep7 delta = -0.005 FAIL
    }
    units = {k: [k] for k in ("u_add", "u_rem", "u_both", "u_none")}
    keep_rule = {
        "min_rel_pooled_pr_auc_gain": 0.05,
        "min_rel_pooled_pr_auc_degradation": 0.05,
        "require_non_negative_sep7": True,
        "require_non_negative_sep8": True,
    }
    dec = _evaluate_retention(results, "arm_b", units, keep_rule)
    assert dec["u_add"]["retain"] is True and dec["u_add"]["passed_by"] == "add_one"
    assert dec["u_rem"]["retain"] is True and dec["u_rem"]["passed_by"] == "remove_one"
    assert dec["u_both"]["retain"] is True and dec["u_both"]["passed_by"] == "both"
    assert dec["u_none"]["retain"] is False and dec["u_none"]["passed_by"] == "neither"
    # Verify exact remove-one delta formula: AP(full) - AP(full without feature)
    assert dec["u_rem"]["remove_one"]["sep7_delta_full_minus_without"] == pytest.approx(0.020)
    assert dec["u_none"]["remove_one"]["sep7_delta_full_minus_without"] == pytest.approx(-0.005)
