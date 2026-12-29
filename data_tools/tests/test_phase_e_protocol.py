"""Protocol, leakage-guard, and synthetic smoke tests for Phase E (v2.1).

Parses frozen JSON blocks directly from PHASE_E_EXPERIMENT_PROTOCOL.md and derives
run counts and ablation sets from the protocol to prevent drift between docs and
code. Uses ONLY tiny synthetic in-memory data — does NOT load HI-Small data, does
NOT train on real data, and does NOT inspect validation or test metrics.
"""
from __future__ import annotations

import importlib.metadata
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import average_precision_score

from data_tools.phase_e_runner import (
    EXPECTED_BUDGETS,
    EXPECTED_HYPERPARAMS,
    EXPECTED_KEEP_RULE,
    PROTOCOL_VERSION,
    ProtocolError,
    _check_feature_list,
    build_ablation_feature_sets,
    expected_total_runs,
    load_and_verify_protocol,
)

PROTO_PATH = (
    Path(__file__).resolve().parents[2]
    / "local_data"
    / "ibm"
    / "HI-Small"
    / "PHASE_E_EXPERIMENT_PROTOCOL.md"
)

FROZEN_WINDOWS = {
    "warmup": (date(2022, 9, 1), date(2022, 9, 1)),
    "train": (date(2022, 9, 2), date(2022, 9, 6)),
    "val_sep7": (date(2022, 9, 7), date(2022, 9, 7)),
    "val_sep8": (date(2022, 9, 8), date(2022, 9, 8)),
    "test_untouched": (date(2022, 9, 9), date(2022, 9, 10)),
    "excluded_tail": (date(2022, 9, 11), date(2022, 9, 18)),
}


def _require_loaded_proto() -> dict:
    if not PROTO_PATH.is_file():
        pytest.skip("Local HI-Small protocol file not present on this machine")
    return load_and_verify_protocol(PROTO_PATH)


def _passes_add_one_rule(
    base_pooled: float,
    cand_pooled: float,
    base_sep7: float,
    cand_sep7: float,
    base_sep8: float,
    cand_sep8: float,
    *,
    min_rel_gain: float = 0.05,
) -> bool:
    bp, cp = Decimal(str(base_pooled)), Decimal(str(cand_pooled))
    if bp <= 0:
        return False
    return (
        ((cp - bp) / bp) >= Decimal(str(min_rel_gain))
        and cand_sep7 >= base_sep7
        and cand_sep8 >= base_sep8
    )


def _passes_remove_one_rule(
    full_pooled: float,
    without_pooled: float,
    full_sep7: float,
    without_sep7: float,
    full_sep8: float,
    without_sep8: float,
    *,
    min_rel_degradation: float = 0.05,
) -> bool:
    fp, wp = Decimal(str(full_pooled)), Decimal(str(without_pooled))
    if fp <= 0:
        return False
    rel_degradation = (fp - wp) / fp
    return (
        rel_degradation >= Decimal(str(min_rel_degradation))
        and full_sep7 >= without_sep7
        and full_sep8 >= without_sep8
    )


def _top_k_daily_metrics(
    scored_rows: list[tuple[float, int, str, int]],
    k: int,
) -> dict[str, int | float]:
    ordered = sorted(scored_rows, key=lambda r: (-r[0], r[1], r[2]))
    selected = ordered[:k]
    tp = sum(r[3] for r in selected)
    total_pos = sum(r[3] for r in scored_rows)
    return {
        "k": k,
        "selected": len(selected),
        "tp": tp,
        "fp": len(selected) - tp,
        "precision": tp / len(selected) if selected else 0.0,
        "recall": tp / total_pos if total_pos else 0.0,
    }


def test_frozen_windows_are_strictly_ordered_and_disjoint():
    ordered_keys = ["warmup", "train", "val_sep7", "val_sep8", "test_untouched", "excluded_tail"]
    prev_end = None
    for key in ordered_keys:
        start, end = FROZEN_WINDOWS[key]
        assert start <= end
        if prev_end is not None:
            assert (start - prev_end).days == 1
        prev_end = end


def test_non_graph_baseline_has_zero_graph_candidates_and_no_leakage():
    proto = _require_loaded_proto()
    fs = proto["feature_sets"]
    base_b = fs["non_graph_baseline_no_format"]
    base_c = fs["non_graph_baseline_with_format"]
    graph_cols = {c for cols in fs["graph_candidate_units"].values() for c in cols}
    assert set(base_b).isdisjoint(graph_cols)
    assert set(base_c).isdisjoint(graph_cols)
    _check_feature_list(base_b, allow_payment_format=False)
    _check_feature_list(base_c, allow_payment_format=True)
    for bad in ("receiving_currency", "is_cross_currency", "same_curr_ratio_in_50_125"):
        with pytest.raises(ProtocolError):
            _check_feature_list([bad], allow_payment_format=True)
    with pytest.raises(ProtocolError):
        _check_feature_list(base_c, allow_payment_format=False)


def test_add_one_and_remove_one_rules_asymmetric_denominators():
    # Add-one: gain relative to baseline (0.20 -> 0.21 = +5.0% PASS; 0.20 -> 0.2099 FAIL)
    assert _passes_add_one_rule(0.200, 0.210, 0.18, 0.18, 0.22, 0.22) is True
    assert _passes_add_one_rule(0.200, 0.2099, 0.18, 0.19, 0.22, 0.23) is False
    assert _passes_add_one_rule(0.200, 0.220, 0.18, 0.179, 0.22, 0.24) is False

    # Remove-one: degradation relative to FULL (0.40 -> 0.38 = 5.0% degradation PASS;
    # note: (0.40 - 0.38) / 0.40 == 0.05 exact, whereas relative to 0.38 would be 5.26%!)
    assert _passes_remove_one_rule(0.400, 0.380, 0.39, 0.39, 0.41, 0.40) is True
    # Degradation = (0.400 - 0.381) / 0.400 = 0.0475 < 0.05 -> FAIL (even though 0.019/0.381 = 4.99%)
    assert _passes_remove_one_rule(0.400, 0.381, 0.39, 0.38, 0.41, 0.40) is False
    # Passes pooled degradation, but removing unit IMPROVES Sep 8 (full < without) -> FAIL
    assert _passes_remove_one_rule(0.400, 0.360, 0.39, 0.35, 0.41, 0.411) is False


def test_ablation_builder_treats_interval_unit_atomically():
    proto = _require_loaded_proto()
    fs = proto["feature_sets"]
    graph_units = fs["graph_candidate_units"]
    base_b = fs["non_graph_baseline_no_format"]
    base_c = fs["non_graph_baseline_with_format"]

    sets_b = dict(build_ablation_feature_sets(base_b, graph_units))
    assert len(sets_b) == 10  # 1 baseline + 4 add-one + 1 full + 4 remove-one
    assert expected_total_runs(proto) == 21
    assert sets_b["add_one:interval_unit"] == [
        *base_b,
        "no_earlier_receipt",
        "recv_to_fwd_interval_min",
    ]
    assert "no_earlier_receipt" not in sets_b["remove_one:interval_unit"]
    assert "recv_to_fwd_interval_min" not in sets_b["remove_one:interval_unit"]
    for cols in sets_b.values():
        assert "same_curr_ratio_in_50_125" not in cols
        _check_feature_list(cols, allow_payment_format=False)

    sets_c = dict(build_ablation_feature_sets(base_c, graph_units))
    assert len(sets_c) == 10
    for cols in sets_c.values():
        assert "payment_format" in cols
        assert "same_curr_ratio_in_50_125" not in cols
        _check_feature_list(cols, allow_payment_format=True)


def test_daily_alert_budget_top_k_deterministic_ties():
    rows = [
        (0.80, 20, "b", 0),
        (0.80, 10, "c", 1),
        (0.80, 10, "a", 1),
        (0.95, 30, "d", 1),
        (0.10, 5, "e", 0),
    ]
    assert _top_k_daily_metrics(rows, k=2)["tp"] == 2
    assert _top_k_daily_metrics(rows, k=3)["recall"] == 1.0
    assert _top_k_daily_metrics(rows, k=4)["fp"] == 1


def test_synthetic_smoke_feature_sets_lgbm_and_average_precision():
    """Purely synthetic in-memory smoke test (zero IBM data touched!)."""
    proto = _require_loaded_proto()
    fs = proto["feature_sets"]
    rng = np.random.default_rng(42)
    n = 40
    no_receipt = rng.integers(0, 2, size=n)
    intervals = np.where(no_receipt == 1, np.nan, rng.uniform(5.0, 1500.0, size=n))
    df = pd.DataFrame(
        {
            "amount_paid": rng.uniform(10.0, 5000.0, size=n),
            "payment_currency": pd.Categorical(
                rng.choice(["US Dollar", "Euro", "Rupee"], size=n),
                categories=["Euro", "Rupee", "US Dollar"],
            ),
            "hour_of_day": rng.integers(0, 24, size=n),
            "payment_format": pd.Categorical(
                rng.choice(["ACH", "Cheque", "Wire"], size=n),
                categories=["ACH", "Cheque", "Wire"],
            ),
            "reverse_edge_prior_24h": rng.integers(0, 2, size=n),
            "new_receiver_edge": rng.integers(0, 2, size=n),
            "sender_in_to_out_ratio_6h": rng.uniform(0.0, 2.0, size=n),
            "no_earlier_receipt": no_receipt,
            "recv_to_fwd_interval_min": intervals,
        }
    )
    y = np.array([1 if i % 5 == 0 else 0 for i in range(n)], dtype=int)

    # Confirm frozen hyperparameter instantiation works with LightGBM + scikit-learn.
    frozen_clf = lgb.LGBMClassifier(**EXPECTED_HYPERPARAMS)
    assert frozen_clf.get_params()["random_state"] == 42
    assert frozen_clf.get_params()["n_estimators"] == 200

    # Fit tiny synthetic-only smoke model (min_child_samples=5 ONLY for 40-row toy fixture!)
    sets_b = dict(build_ablation_feature_sets(fs["non_graph_baseline_no_format"], fs["graph_candidate_units"]))
    smoke_params = {**EXPECTED_HYPERPARAMS, "n_estimators": 5, "min_child_samples": 5, "n_jobs": 1}
    for name in ("baseline", "add_one:interval_unit", "full", "remove_one:interval_unit"):
        clf = lgb.LGBMClassifier(**smoke_params)
        X = df[sets_b[name]]
        clf.fit(X, y)
        probs = clf.predict_proba(X)[:, 1]
        ap = float(average_precision_score(y, probs))
        assert 0.0 <= ap <= 1.0

    # Exact hand-checked AP on 4 toy samples:
    # sorted scores: (0.9, 1), (0.8, 0), (0.7, 1), (0.1, 0) -> AP = (1/1 + 2/3) / 2 = 5/6
    toy_y = np.array([1, 0, 1, 0])
    toy_s = np.array([0.9, 0.8, 0.7, 0.1])
    assert abs(average_precision_score(toy_y, toy_s) - (5 / 6)) < 1e-12


def test_protocol_doc_matches_v2_1_frozen_constants_exactly():
    proto = _require_loaded_proto()
    text = PROTO_PATH.read_text(encoding="utf-8")
    fs = proto["feature_sets"]

    assert proto["protocol_version"] == PROTOCOL_VERSION == "phase-e-protocol-v2.1"
    assert proto["hyperparams"] == EXPECTED_HYPERPARAMS
    assert proto["budgets"] == EXPECTED_BUDGETS
    assert proto["keep_rule"] == EXPECTED_KEEP_RULE

    assert list(fs["graph_candidate_units"].keys()) == [
        "reverse_edge_prior_24h",
        "new_receiver_edge",
        "sender_in_to_out_ratio_6h",
        "interval_unit",
    ]
    assert fs["graph_candidate_units"]["interval_unit"] == [
        "no_earlier_receipt",
        "recv_to_fwd_interval_min",
    ]
    assert set(fs["excluded_for_invalid_evidence"].keys()) == {"same_curr_ratio_in_50_125"}
    assert set(fs["excluded_failed_phase_d"].keys()) == {
        "sender_fanout_concentration_6h",
        "receiver_fanin_concentration_6h",
    }
    assert "same_curr_ratio_in_50_125" not in fs["full_model_no_format"]
    assert "same_curr_ratio_in_50_125" not in fs["full_model_with_format"]
    assert len(fs["full_model_no_format"]) == 8
    assert len(fs["full_model_with_format"]) == 9
    assert len(fs["payment_currency_categories"]) == 15
    assert len(fs["payment_format_categories"]) == 7
    assert expected_total_runs(proto) == 21

    sk_ver = importlib.metadata.version("scikit-learn")
    for required in (
        "phase-e-protocol-v2.1",
        "excluded_for_invalid_evidence",
        "21 total",
        "4.7.0",
        sk_ver,
        "2022-09-01",
        "2022-09-02",
        "2022-09-06",
        "2022-09-07",
        "2022-09-08",
        "2022-09-09",
        "2022-09-10",
        "UNTOUCHED",
        "is_cross_currency",
        "receiving_currency",
    ):
        assert required in text, f"Missing required clause: {required}"
    assert "tested and ineffective" not in fs["excluded_for_invalid_evidence"]["same_curr_ratio_in_50_125"].lower() or "not tested and ineffective" in fs["excluded_for_invalid_evidence"]["same_curr_ratio_in_50_125"].lower()
    assert not re.findall(r"\b8[0-9A-F]{8}\b", text), "Possible raw account ID leak in protocol doc"
