"""Protocol, leakage-guard, and synthetic smoke tests for Phase E (v2.0).

Parses frozen JSON blocks directly from PHASE_E_EXPERIMENT_PROTOCOL.md to prevent
drift between documentation and code. Uses ONLY tiny synthetic in-memory data —
does NOT load HI-Small data, does NOT train on real data, and does NOT inspect
validation or test metrics.
"""
from __future__ import annotations

import importlib.metadata
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import average_precision_score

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

EXPECTED_HYPERPARAMS = {
    "objective": "binary",
    "boosting_type": "gbdt",
    "n_estimators": 200,
    "learning_rate": 0.05,
    "num_leaves": 31,
    "max_depth": 6,
    "min_child_samples": 100,
    "subsample": 0.8,
    "subsample_freq": 1,
    "colsample_bytree": 0.8,
    "reg_alpha": 0.0,
    "reg_lambda": 1.0,
    "random_state": 42,
    "n_jobs": 4,
    "deterministic": True,
    "force_row_wise": True,
    "importance_type": "gain",
    "class_weight": None,
    "verbose": -1,
}

EXPECTED_BASELINE_NO_FORMAT = ["amount_paid", "payment_currency", "hour_of_day"]
EXPECTED_BASELINE_WITH_FORMAT = [*EXPECTED_BASELINE_NO_FORMAT, "payment_format"]
EXPECTED_GRAPH_UNITS = {
    "reverse_edge_prior_24h": ["reverse_edge_prior_24h"],
    "new_receiver_edge": ["new_receiver_edge"],
    "sender_in_to_out_ratio_6h": ["sender_in_to_out_ratio_6h"],
    "interval_unit": ["no_earlier_receipt", "recv_to_fwd_interval_min"],
    "same_curr_ratio_in_50_125": ["same_curr_ratio_in_50_125"],
}
EXPECTED_EXCLUDED_FAILED = {
    "sender_fanout_concentration_6h",
    "receiver_fanin_concentration_6h",
}
EXPECTED_BUDGETS = {"primary_daily_top_k": 100, "secondary_daily_top_k": 500}
EXPECTED_KEEP_RULE = {
    "min_rel_pooled_pr_auc_gain": 0.05,
    "min_rel_pooled_pr_auc_degradation": 0.05,
    "require_non_negative_sep7": True,
    "require_non_negative_sep8": True,
}

PROHIBITED_ALWAYS = frozenset(
    {
        "is_cross_currency",
        "receiving_currency",
        "from_bank",
        "from_account",
        "to_bank",
        "to_account",
        "entity_id",
        "bank_name",
        "entity_name",
        "is_laundering",
        "pattern_type",
        "pattern_description",
        "pattern_block_id",
        "row_number",
    }
)
FORMAT_SHORTCUT_COLS = frozenset({"payment_format", "is_ach", "is_ach_control"})


def _extract_json_blocks(text: str) -> list[dict]:
    blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    return [json.loads(b) for b in blocks]


def _check_feature_list(features: list[str], *, allow_payment_format: bool) -> list[str]:
    violations: list[str] = []
    for f in features:
        low = f.lower()
        if low in PROHIBITED_ALWAYS:
            violations.append(f"prohibited:{f}")
        if not allow_payment_format and low in FORMAT_SHORTCUT_COLS:
            violations.append(f"format_shortcut_disallowed:{f}")
    return violations


def _build_ablation_feature_sets(
    baseline: list[str],
    graph_units: dict[str, list[str]],
) -> dict[str, list[str]]:
    """Build exact baseline, add-one, full, and remove-one feature sets."""
    all_graph_cols = [col for cols in graph_units.values() for col in cols]
    full = [*baseline, *all_graph_cols]
    sets: dict[str, list[str]] = {"baseline": list(baseline), "full": full}
    for unit_name, unit_cols in graph_units.items():
        sets[f"add_one:{unit_name}"] = [*baseline, *unit_cols]
        sets[f"remove_one:{unit_name}"] = [c for c in full if c not in unit_cols]
    return sets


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
    graph_cols = {c for cols in EXPECTED_GRAPH_UNITS.values() for c in cols}
    assert set(EXPECTED_BASELINE_NO_FORMAT).isdisjoint(graph_cols)
    assert set(EXPECTED_BASELINE_WITH_FORMAT).isdisjoint(graph_cols)
    assert _check_feature_list(EXPECTED_BASELINE_NO_FORMAT, allow_payment_format=False) == []
    assert _check_feature_list(EXPECTED_BASELINE_WITH_FORMAT, allow_payment_format=True) == []
    assert _check_feature_list(["receiving_currency"], allow_payment_format=True) == [
        "prohibited:receiving_currency"
    ]
    assert _check_feature_list(["is_cross_currency"], allow_payment_format=True) == [
        "prohibited:is_cross_currency"
    ]
    assert _check_feature_list(EXPECTED_BASELINE_WITH_FORMAT, allow_payment_format=False) == [
        "format_shortcut_disallowed:payment_format"
    ]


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
    sets_b = _build_ablation_feature_sets(EXPECTED_BASELINE_NO_FORMAT, EXPECTED_GRAPH_UNITS)
    assert len(sets_b) == 12  # 1 baseline + 5 add-one + 1 full + 5 remove-one
    assert sets_b["add_one:interval_unit"] == [
        *EXPECTED_BASELINE_NO_FORMAT,
        "no_earlier_receipt",
        "recv_to_fwd_interval_min",
    ]
    assert "no_earlier_receipt" not in sets_b["remove_one:interval_unit"]
    assert "recv_to_fwd_interval_min" not in sets_b["remove_one:interval_unit"]
    for name, cols in sets_b.items():
        assert _check_feature_list(cols, allow_payment_format=False) == [], name

    sets_c = _build_ablation_feature_sets(EXPECTED_BASELINE_WITH_FORMAT, EXPECTED_GRAPH_UNITS)
    assert len(sets_c) == 12
    for name, cols in sets_c.items():
        assert "payment_format" in cols, name
        assert _check_feature_list(cols, allow_payment_format=True) == [], name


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
            "same_curr_ratio_in_50_125": rng.integers(0, 2, size=n),
        }
    )
    y = np.array([1 if i % 5 == 0 else 0 for i in range(n)], dtype=int)

    # Confirm frozen hyperparameter instantiation works with LightGBM + scikit-learn.
    frozen_clf = lgb.LGBMClassifier(**EXPECTED_HYPERPARAMS)
    assert frozen_clf.get_params()["random_state"] == 42
    assert frozen_clf.get_params()["n_estimators"] == 200

    # Fit tiny synthetic-only smoke model (min_child_samples=5 ONLY for 40-row toy fixture!)
    sets_b = _build_ablation_feature_sets(EXPECTED_BASELINE_NO_FORMAT, EXPECTED_GRAPH_UNITS)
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


def test_protocol_doc_matches_v2_frozen_constants_exactly():
    if not PROTO_PATH.is_file():
        pytest.skip("Local HI-Small protocol file not present on this machine")
    text = PROTO_PATH.read_text(encoding="utf-8")
    blocks = _extract_json_blocks(text)
    assert len(blocks) == 4, f"Expected 4 frozen JSON blocks, found {len(blocks)}"

    hyperparams, feature_sets, budgets, keep_rule = blocks
    assert hyperparams == EXPECTED_HYPERPARAMS
    assert feature_sets["non_graph_baseline_no_format"] == EXPECTED_BASELINE_NO_FORMAT
    assert feature_sets["non_graph_baseline_with_format"] == EXPECTED_BASELINE_WITH_FORMAT
    assert feature_sets["graph_candidate_units"] == EXPECTED_GRAPH_UNITS
    assert set(feature_sets["excluded_failed_phase_d"].keys()) == EXPECTED_EXCLUDED_FAILED
    assert feature_sets["full_model_no_format"] == [
        *EXPECTED_BASELINE_NO_FORMAT,
        *[c for cols in EXPECTED_GRAPH_UNITS.values() for c in cols],
    ]
    assert feature_sets["full_model_with_format"] == [
        *EXPECTED_BASELINE_WITH_FORMAT,
        *[c for cols in EXPECTED_GRAPH_UNITS.values() for c in cols],
    ]
    assert len(feature_sets["payment_currency_categories"]) == 15
    assert len(feature_sets["payment_format_categories"]) == 7
    assert budgets == EXPECTED_BUDGETS
    assert keep_rule == EXPECTED_KEEP_RULE

    sk_ver = importlib.metadata.version("scikit-learn")
    for required in (
        "phase-e-protocol-v2.0",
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
    assert not re.findall(r"\b8[0-9A-F]{8}\b", text), "Possible raw account ID leak in protocol doc"
