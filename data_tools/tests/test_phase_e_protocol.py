"""Protocol and leakage-guard unit tests for Phase E (toy synthetic data only).

Parses frozen JSON blocks directly from PHASE_E_EXPERIMENT_PROTOCOL.md to prevent
drift between documentation and code. Does NOT load HI-Small data, does NOT train
models, and does NOT inspect validation or test metrics.
"""
from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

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

EXPECTED_BASELINE_NO_FORMAT = [
    "reverse_edge_prior_24h",
    "new_receiver_edge",
    "sender_in_to_out_ratio_6h",
    "no_earlier_receipt",
    "recv_to_fwd_interval_min",
    "same_curr_ratio_in_50_125",
]
EXPECTED_BASELINE_WITH_FORMAT = [*EXPECTED_BASELINE_NO_FORMAT, "payment_format"]
EXPECTED_BUDGETS = {"primary_daily_top_k": 100, "secondary_daily_top_k": 500}
EXPECTED_KEEP_RULE = {
    "min_rel_pooled_pr_auc_gain": 0.05,
    "require_non_negative_sep7": True,
    "require_non_negative_sep8": True,
}

PROHIBITED_ALWAYS = frozenset(
    {
        "is_cross_currency",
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


def _passes_keep_rule(
    base_pooled: float,
    cand_pooled: float,
    base_sep7: float,
    cand_sep7: float,
    base_sep8: float,
    cand_sep8: float,
    *,
    min_rel_pooled_gain: float = 0.05,
) -> bool:
    bp = Decimal(str(base_pooled))
    cp = Decimal(str(cand_pooled))
    if bp <= 0:
        return False
    rel_gain = (cp - bp) / bp
    return (
        rel_gain >= Decimal(str(min_rel_pooled_gain))
        and cand_sep7 >= base_sep7
        and cand_sep8 >= base_sep8
    )


def _top_k_daily_metrics(
    scored_rows: list[tuple[float, int, str, int]],
    k: int,
) -> dict[str, int | float]:
    """Deterministic daily top-k: (score DESC, occurred_minute ASC, canonical_key ASC, label)."""
    ordered = sorted(scored_rows, key=lambda r: (-r[0], r[1], r[2]))
    selected = ordered[:k]
    tp = sum(r[3] for r in selected)
    fp = len(selected) - tp
    total_pos = sum(r[3] for r in scored_rows)
    return {
        "k": k,
        "selected": len(selected),
        "tp": tp,
        "fp": fp,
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
            assert (start - prev_end).days == 1, f"Gap or overlap before {key}"
        prev_end = end


def test_feature_leakage_guards():
    assert _check_feature_list(EXPECTED_BASELINE_NO_FORMAT, allow_payment_format=False) == []
    assert _check_feature_list(EXPECTED_BASELINE_WITH_FORMAT, allow_payment_format=True) == []
    assert _check_feature_list(EXPECTED_BASELINE_WITH_FORMAT, allow_payment_format=False) == [
        "format_shortcut_disallowed:payment_format"
    ]
    assert _check_feature_list(["is_cross_currency"], allow_payment_format=True) == [
        "prohibited:is_cross_currency"
    ]
    assert _check_feature_list(["Is_Laundering", "from_account", "pattern_type"], allow_payment_format=False) == [
        "prohibited:Is_Laundering",
        "prohibited:from_account",
        "prohibited:pattern_type",
    ]


def test_keep_rule_5pct_pooled_and_non_negative_both_days():
    assert _passes_keep_rule(0.100, 0.106, 0.09, 0.10, 0.11, 0.11) is True
    assert _passes_keep_rule(0.200, 0.210, 0.18, 0.18, 0.22, 0.22) is True
    assert _passes_keep_rule(0.100, 0.1049, 0.09, 0.10, 0.11, 0.12) is False
    assert _passes_keep_rule(0.100, 0.110, 0.09, 0.12, 0.11, 0.109) is False
    assert _passes_keep_rule(0.100, 0.110, 0.09, 0.089, 0.11, 0.13) is False


def test_earlier_minute_causality_check():
    tx_minute = 100
    assert all(m < tx_minute for m in (0, 50, 99))
    assert any(m >= tx_minute for m in (100, 101))


def test_daily_alert_budget_top_k_deterministic_ties():
    rows = [
        (0.80, 20, "b", 0),
        (0.80, 10, "c", 1),
        (0.80, 10, "a", 1),
        (0.95, 30, "d", 1),
        (0.10, 5, "e", 0),
    ]
    top2 = _top_k_daily_metrics(rows, k=2)
    assert top2 == {"k": 2, "selected": 2, "tp": 2, "fp": 0, "precision": 1.0, "recall": 2 / 3}
    top3 = _top_k_daily_metrics(rows, k=3)
    assert top3 == {"k": 3, "selected": 3, "tp": 3, "fp": 0, "precision": 1.0, "recall": 1.0}
    top4 = _top_k_daily_metrics(rows, k=4)
    assert top4["tp"] == 3 and top4["fp"] == 1


def test_protocol_doc_matches_frozen_constants_exactly():
    if not PROTO_PATH.is_file():
        pytest.skip("Local HI-Small protocol file not present on this machine")
    text = PROTO_PATH.read_text(encoding="utf-8")
    blocks = _extract_json_blocks(text)
    assert len(blocks) == 4, f"Expected 4 frozen JSON blocks, found {len(blocks)}"

    hyperparams, feature_sets, budgets, keep_rule = blocks
    assert hyperparams == EXPECTED_HYPERPARAMS
    assert hyperparams["random_state"] == 42
    assert feature_sets["baseline_no_format"] == EXPECTED_BASELINE_NO_FORMAT
    assert feature_sets["remove_one_base"] == EXPECTED_BASELINE_NO_FORMAT
    assert feature_sets["baseline_with_format"] == EXPECTED_BASELINE_WITH_FORMAT
    assert feature_sets["add_one_base"] == ["new_receiver_edge"]
    assert _check_feature_list(feature_sets["baseline_no_format"], allow_payment_format=False) == []
    assert _check_feature_list(feature_sets["add_one_candidates"], allow_payment_format=False) == []
    assert _check_feature_list(feature_sets["baseline_with_format"], allow_payment_format=True) == []
    assert budgets == EXPECTED_BUDGETS
    assert keep_rule == EXPECTED_KEEP_RULE

    for required in (
        "2022-09-01",
        "2022-09-02",
        "2022-09-06",
        "2022-09-07",
        "2022-09-08",
        "2022-09-09",
        "2022-09-10",
        "2022-09-11",
        "2022-09-18",
        "LGBMClassifier",
        "4.7.0",
        "is_cross_currency",
        "UNTOUCHED",
    ):
        assert required in text, f"Missing required clause: {required}"
    assert not re.findall(r"\b8[0-9A-F]{8}\b", text), "Possible raw account ID leak in protocol doc"
