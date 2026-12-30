"""Comprehensive synthetic scoring and guardrail unit tests for FreezeFrame evaluation (SRS EV-01..EV-04, AT-05)."""

from __future__ import annotations

import json
import math
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from evaluation import (
    AnswerKeyLeakageError,
    CustomAnswerKey,
    CustomMethodResult,
    EvaluationCandidate,
    EvaluationConfigError,
    EvaluationIntegrityError,
    IbmAnswerKey,
    IbmLabeledTransfer,
    IbmMethodResult,
    LegitimateControlHour,
    MethodRankingOutput,
    MetricRatio,
    PlantedRing,
    RankedScore,
    SCHEMA_VERSION,
    TIE_BREAK_RULE,
    compute_candidate_pool_sha256,
    run_custom_evaluation,
    run_ibm_transfer_coverage_evaluation,
    select_ibm_scoring_window,
    verify_label_independence,
)
from evaluation.cli import main as cli_main

UTC = timezone.utc


def _dt(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(UTC)


def _cand(
    case_id: str,
    alert: str,
    core: set[str],
    evidence: set[str],
    *,
    senders: int = 1,
    anchors: tuple[str, ...] | None = None,
    avail: dict[str, str] | None = None,
    features: dict | None = None,
) -> EvaluationCandidate:
    return EvaluationCandidate(
        case_id=case_id,
        first_alert_at=_dt(alert),
        anchor_accounts=anchors or tuple(sorted(core))[:2],
        core_accounts=frozenset(core),
        evidence_ids=frozenset(evidence),
        features=features if features is not None else {"distinct_senders": senders},
        evidence_available_at={k: _dt(v) for k, v in (avail or {}).items()},
    )


def _precomp(
    method: str,
    scores: dict[str, float],
    as_of: datetime,
    *,
    actual_method: str | None = None,
    fallback_used: bool = False,
    fallback_reason: str | None = None,
    model_version: str = "test-v1",
    model_available: bool | None = None,
    pool_sha256: str | None = None,
    first_alerts: dict[str, datetime] | None = None,
) -> MethodRankingOutput:
    return MethodRankingOutput(
        requested_method=method,  # type: ignore[arg-type]
        actual_method=(actual_method or method),  # type: ignore[arg-type]
        scores=tuple(
            RankedScore(
                case_id=cid,
                score=sc,
                as_of=as_of,
                first_alert_at=(first_alerts or {}).get(cid),
            )
            for cid, sc in scores.items()
        ),
        as_of=as_of,
        candidate_pool_sha256=pool_sha256,
        model_version=model_version,
        model_available=model_available,
        fallback_used=fallback_used,
        fallback_reason=fallback_reason,
    )


def test_hand_calculated_precision_coverage_and_duplicate_accounting() -> None:
    w_start = _dt("2026-02-01T10:00:00Z")
    w_end = _dt("2026-02-01T12:00:00Z")
    # 2 planted rings, 1 legitimate merchant hour.
    answer_key = CustomAnswerKey(
        answer_key_id="hand-calc-key",
        planted_rings=(
            PlantedRing("R1", frozenset({"A", "B", "C"}), frozenset({"T1", "T2"})),
            PlantedRing("R2", frozenset({"D", "E", "F"}), frozenset({"T3", "T4"})),
        ),
        legitimate_hours=(
            LegitimateControlHour(_dt("2026-02-01T11:00:00Z"), control_type="merchant"),
        ),
        is_synthetic=True,
    )
    candidates = [
        # Matches R1 (exact 3/3 Jaccard, contains T1) -> new credit.
        _cand("c1", "2026-02-01T10:05:00Z", {"A", "B", "C"}, {"T1"}),
        # Also matches R1 (exact 3/3 Jaccard, contains T2) -> DUPLICATE hit (still uses budget!).
        _cand("c2", "2026-02-01T10:10:00Z", {"A", "B", "C"}, {"T2"}),
        # Exact 0.5 Jaccard boundary with R2: |{D,E}| / |{D,E,F,G}| = 2/4 = 0.5, contains T3 -> new credit!
        _cand("c3", "2026-02-01T10:15:00Z", {"D", "E", "G"}, {"T3"}),
        # Missing marked transfer (has core of R2, no T3/T4) -> false positive.
        _cand("c4", "2026-02-01T10:20:00Z", {"D", "E", "F"}, {"TX"}),
        # Merchant control hour false positive.
        _cand("c5", "2026-02-01T11:05:00Z", {"M1", "S1"}, {"TM1"}),
    ]
    outputs = {
        "rules": _precomp(
            "rules",
            {"c1": 5, "c2": 4, "c3": 3, "c4": 2, "c5": 1},
            w_end,
            model_version="rules-v1",
        )
    }

    report = run_custom_evaluation(
        run_id="run-hand-calc",
        evaluation_id="eval-hand-calc",
        candidates=candidates,
        answer_key=answer_key,
        window_start=w_start,
        window_end=w_end,
        methods=("rules",),
        precomputed_outputs=outputs,
        is_synthetic=True,
    )
    assert report.status == "complete"
    assert report.schema_version == SCHEMA_VERSION
    assert report.tie_break_rule == TIE_BREAK_RULE
    assert report.is_synthetic is True
    assert report.total_runtime_ms >= 0.0

    m = report.methods[0]
    assert isinstance(m, CustomMethodResult)
    # 5 selected reviews: c1 (new R1), c2 (dup R1), c3 (new R2), c4 (FP), c5 (FP).
    assert m.selected_reviews == 5
    assert m.reviews_with_new_credit == 2
    assert m.duplicate_review_hits == 1
    assert m.false_positive_reviews == 2
    assert m.distinct_credited_rings == 2
    assert m.planted_rings_total == 2
    assert m.missed_planted_rings == 0

    assert m.ring_recall.numerator == 2 and m.ring_recall.denominator == 2
    assert m.ring_recall.value == pytest.approx(1.0)
    assert m.review_precision.numerator == 2 and m.review_precision.denominator == 5
    assert m.review_precision.value == pytest.approx(0.4)
    assert m.duplicate_rate.numerator == 1 and m.duplicate_rate.denominator == 5
    assert m.duplicate_rate.value == pytest.approx(0.2)
    assert m.false_positive_rate.numerator == 2 and m.false_positive_rate.denominator == 5
    assert m.false_positive_rate.value == pytest.approx(0.4)
    assert m.legitimate_hours_flagged.numerator == 1 and m.legitimate_hours_flagged.denominator == 1
    assert m.legitimate_control_pass_rate.value == pytest.approx(0.0)
    assert m.merchant_controls_flagged.numerator == 1 and m.merchant_controls_flagged.denominator == 1
    assert m.sample_duplicate_review is not None
    assert m.sample_duplicate_review.identifier == "c2"
    assert m.sample_false_alert is not None
    assert m.sample_false_alert.identifier == "c4"
    assert m.sample_miss is None
    assert m.runtime_ms >= 0.0


def test_jaccard_below_half_rejected_and_ring_tie_break() -> None:
    w_start = _dt("2026-02-01T10:00:00Z")
    w_end = _dt("2026-02-01T11:00:00Z")
    # Candidate shares {A, B} with both R-ALPHA and R-BETA (identical 2/4 = 0.5 Jaccard).
    # Must select R-ALPHA (stable ring_id ascending) and credit AT MOST ONE ring per review.
    answer_key = CustomAnswerKey(
        answer_key_id="tie-ring-key",
        planted_rings=(
            PlantedRing("R-BETA", frozenset({"A", "B", "X"}), frozenset({"T1"})),
            PlantedRing("R-ALPHA", frozenset({"A", "B", "Y"}), frozenset({"T1"})),
            PlantedRing("R-LOW", frozenset({"A", "Z1", "Z2", "Z3"}), frozenset({"T2"})),
        ),
        legitimate_hours=(),
        is_synthetic=True,
    )
    candidates = [
        _cand("c-tie", "2026-02-01T10:05:00Z", {"A", "B", "C"}, {"T1"}),
        # Jaccard = |{A}| / |{A, C, Z1, Z2, Z3}| = 1/5 < 0.5 -> must NOT match R-LOW.
        _cand("c-low", "2026-02-01T10:10:00Z", {"A", "C"}, {"T2"}),
    ]
    report = run_custom_evaluation(
        run_id="run-ring-tie",
        evaluation_id="eval-ring-tie",
        candidates=candidates,
        answer_key=answer_key,
        window_start=w_start,
        window_end=w_end,
        methods=("rules",),
        precomputed_outputs={"rules": _precomp("rules", {"c-tie": 10, "c-low": 5}, w_end)},
        is_synthetic=True,
    )
    m = report.methods[0]
    assert isinstance(m, CustomMethodResult)
    assert m.credited_ring_ids == ("R-ALPHA",)
    assert m.missed_ring_ids == ("R-BETA", "R-LOW")
    assert m.reviews_with_new_credit == 1
    assert m.false_positive_reviews == 1


def test_fixed_budget_max_five_per_utc_hour_across_multiple_hours() -> None:
    w_start = _dt("2026-02-01T10:00:00Z")
    w_end = _dt("2026-02-01T12:00:00Z")
    # 7 candidates in hour 10, 6 candidates in hour 11 -> max 5 + 5 = 10 selected reviews.
    cands = []
    scores = {}
    rings = []
    for i in range(7):
        cid = f"h10-{i}"
        cands.append(_cand(cid, f"2026-02-01T10:0{i}:00Z", {f"A{i}", f"B{i}"}, {f"T10-{i}"}))
        scores[cid] = float(10 - i)
        rings.append(PlantedRing(f"R10-{i}", frozenset({f"A{i}", f"B{i}"}), frozenset({f"T10-{i}"})))
    for i in range(6):
        cid = f"h11-{i}"
        cands.append(_cand(cid, f"2026-02-01T11:0{i}:00Z", {f"C{i}", f"D{i}"}, {f"T11-{i}"}))
        scores[cid] = float(20 - i)
        rings.append(PlantedRing(f"R11-{i}", frozenset({f"C{i}", f"D{i}"}), frozenset({f"T11-{i}"})))

    key = CustomAnswerKey("multi-hour", tuple(rings), (), is_synthetic=True)
    # Budget > 5 must raise EvaluationConfigError without explicit override.
    with pytest.raises(EvaluationConfigError):
        run_custom_evaluation(
            run_id="run-budget-reject",
            evaluation_id="eval-budget-reject",
            candidates=cands,
            answer_key=key,
            window_start=w_start,
            window_end=w_end,
            methods=("rules",),
            precomputed_outputs={"rules": _precomp("rules", scores, w_end)},
            review_budget_per_hour=6,
        )

    report = run_custom_evaluation(
        run_id="run-budget-5",
        evaluation_id="eval-budget-5",
        candidates=cands,
        answer_key=key,
        window_start=w_start,
        window_end=w_end,
        methods=("rules",),
        precomputed_outputs={"rules": _precomp("rules", scores, w_end)},
        review_budget_per_hour=5,
        is_synthetic=True,
    )
    m = report.methods[0]
    assert isinstance(m, CustomMethodResult)
    assert m.selected_reviews == 10
    assert m.distinct_credited_rings == 10
    assert m.missed_planted_rings == 3
    assert m.sample_miss is not None
    assert m.sample_miss.reason == "not_selected_within_budget"
    assert report.budget_override_used is False

    # With explicit override flag, budget=6 is allowed and transparently flagged.
    report_ov = run_custom_evaluation(
        run_id="run-budget-override",
        evaluation_id="eval-budget-override",
        candidates=cands,
        answer_key=key,
        window_start=w_start,
        window_end=w_end,
        methods=("rules",),
        precomputed_outputs={"rules": _precomp("rules", scores, w_end)},
        review_budget_per_hour=6,
        allow_budget_override=True,
        is_synthetic=True,
    )
    assert report_ov.budget_override_used is True
    assert any("Budget override" in w for w in report_ov.warnings)
    assert report_ov.methods[0].selected_reviews == 12


def test_deterministic_tie_breaking_score_then_alert_then_case_id() -> None:
    w_start = _dt("2026-02-01T10:00:00Z")
    w_end = _dt("2026-02-01T11:00:00Z")
    # All 6 candidates have identical score=1.0.
    # Earliest alert first, then case_id ascending. Budget=5 should drop "c-late".
    cands = [
        _cand("c-late", "2026-02-01T10:30:00Z", {"L1", "L2"}, {"TL"}),
        _cand("c-b", "2026-02-01T10:10:00Z", {"B1", "B2"}, {"TB"}),
        _cand("c-a", "2026-02-01T10:10:00Z", {"A1", "A2"}, {"TA"}),
        _cand("c-first", "2026-02-01T10:01:00Z", {"F1", "F2"}, {"TF"}),
        _cand("c-d", "2026-02-01T10:20:00Z", {"D1", "D2"}, {"TD"}),
        _cand("c-c", "2026-02-01T10:20:00Z", {"C1", "C2"}, {"TC"}),
    ]
    key = CustomAnswerKey("tie-key", (), (), is_synthetic=True)
    scores = {c.case_id: 1.0 for c in cands}

    report = run_custom_evaluation(
        run_id="run-tie-order",
        evaluation_id="eval-tie-order",
        candidates=cands,
        answer_key=key,
        window_start=w_start,
        window_end=w_end,
        methods=("rules",),
        precomputed_outputs={"rules": _precomp("rules", scores, w_end)},
        is_synthetic=True,
    )
    m = report.methods[0]
    assert isinstance(m, CustomMethodResult)
    order = [d.case_id for d in m.decisions]
    assert order == ["c-first", "c-a", "c-b", "c-c", "c-d"]


def test_empty_denominators_never_zero_or_nan() -> None:
    w_start = _dt("2026-02-01T10:00:00Z")
    w_end = _dt("2026-02-01T11:00:00Z")
    empty_key = CustomAnswerKey("empty-key", (), (), is_synthetic=True)

    report = run_custom_evaluation(
        run_id="run-empty",
        evaluation_id="eval-empty",
        candidates=(),
        answer_key=empty_key,
        window_start=w_start,
        window_end=w_end,
        methods=("sender_count", "rules"),
        precomputed_outputs={
            "sender_count": _precomp("sender_count", {}, w_end),
            "rules": _precomp("rules", {}, w_end),
        },
        is_synthetic=True,
    )
    assert report.status == "incomplete"
    raw_json = report.to_json()
    assert "NaN" not in raw_json
    assert "Infinity" not in raw_json

    for m in report.methods:
        assert isinstance(m, CustomMethodResult)
        assert m.acceptance_status == "incomplete_empty_denominator"
        for ratio in (
            m.ring_recall,
            m.review_precision,
            m.duplicate_rate,
            m.false_positive_rate,
            m.legitimate_hours_flagged,
            m.legitimate_control_pass_rate,
            m.merchant_controls_flagged,
            m.merchant_control_pass_rate,
        ):
            assert ratio.denominator == 0
            assert ratio.value is None
            assert ratio.status == "unavailable_empty_denominator"

    with pytest.raises(EvaluationIntegrityError):
        MetricRatio(numerator=0, denominator=0, value=0.0, status="unavailable_empty_denominator")
    with pytest.raises(EvaluationIntegrityError):
        MetricRatio(numerator=0, denominator=0, value=math.nan, status="unavailable_empty_denominator")


def test_unfair_comparison_guardrails() -> None:
    w_start = _dt("2026-02-01T10:00:00Z")
    w_end = _dt("2026-02-01T11:00:00Z")
    cands = [
        _cand("c1", "2026-02-01T10:05:00Z", {"A", "B"}, {"T1"}),
        _cand("c2", "2026-02-01T10:15:00Z", {"C", "D"}, {"T2"}),
    ]
    key = CustomAnswerKey("guard-key", (), (), is_synthetic=True)

    # 1. Missing candidate in one method.
    with pytest.raises(EvaluationIntegrityError, match="missing scores"):
        run_custom_evaluation(
            run_id="run-g1",
            evaluation_id="e1",
            candidates=cands,
            answer_key=key,
            window_start=w_start,
            window_end=w_end,
            methods=("sender_count", "rules"),
            precomputed_outputs={
                "sender_count": _precomp("sender_count", {"c1": 1, "c2": 2}, w_end),
                "rules": _precomp("rules", {"c1": 1}, w_end),
            },
        )

    # 2. Mismatched cutoff (as_of).
    with pytest.raises(EvaluationIntegrityError, match="Cutoff mismatch"):
        run_custom_evaluation(
            run_id="run-g2",
            evaluation_id="e2",
            candidates=cands,
            answer_key=key,
            window_start=w_start,
            window_end=w_end,
            methods=("rules",),
            precomputed_outputs={
                "rules": _precomp("rules", {"c1": 1, "c2": 2}, w_end + timedelta(minutes=5))
            },
        )

    # 3. Mismatched candidate_pool_sha256.
    with pytest.raises(EvaluationIntegrityError, match="hash mismatch"):
        run_custom_evaluation(
            run_id="run-g3",
            evaluation_id="e3",
            candidates=cands,
            answer_key=key,
            window_start=w_start,
            window_end=w_end,
            methods=("rules",),
            precomputed_outputs={
                "rules": _precomp("rules", {"c1": 1, "c2": 2}, w_end, pool_sha256="deadbeef")
            },
        )

    # 4. Tampered first_alert_at on score entry.
    with pytest.raises(EvaluationIntegrityError, match="altered first_alert_at"):
        run_custom_evaluation(
            run_id="run-g4",
            evaluation_id="e4",
            candidates=cands,
            answer_key=key,
            window_start=w_start,
            window_end=w_end,
            methods=("rules",),
            precomputed_outputs={
                "rules": _precomp(
                    "rules",
                    {"c1": 1, "c2": 2},
                    w_end,
                    first_alerts={"c1": _dt("2026-02-01T10:00:00Z")},
                )
            },
        )

    # 5. Demo run excluded by default (EV-01).
    with pytest.raises(EvaluationConfigError, match="demo"):
        run_custom_evaluation(
            run_id="demo",
            evaluation_id="e5",
            candidates=cands,
            answer_key=key,
            window_start=w_start,
            window_end=w_end,
            methods=("rules",),
            precomputed_outputs={"rules": _precomp("rules", {"c1": 1, "c2": 2}, w_end)},
        )

    # 6. Synthetic fixture cannot be labeled split="holdout".
    with pytest.raises(EvaluationIntegrityError, match="holdout"):
        run_custom_evaluation(
            run_id="run-g6",
            evaluation_id="e6",
            candidates=cands,
            answer_key=key,
            window_start=w_start,
            window_end=w_end,
            methods=("rules",),
            precomputed_outputs={"rules": _precomp("rules", {"c1": 1, "c2": 2}, w_end)},
            split="holdout",
            is_synthetic=True,
        )

    # 7. Future evidence leakage inside a candidate.
    future_cand = _cand(
        "c-future",
        "2026-02-01T10:05:00Z",
        {"A", "B"},
        {"T-FUTURE"},
        avail={"T-FUTURE": "2026-02-01T11:30:00Z"},
    )
    with pytest.raises(EvaluationIntegrityError, match="Future evidence leakage"):
        run_custom_evaluation(
            run_id="run-g7",
            evaluation_id="e7",
            candidates=[future_cand],
            answer_key=key,
            window_start=w_start,
            window_end=w_end,
            methods=("rules",),
            precomputed_outputs={"rules": _precomp("rules", {"c-future": 1}, w_end)},
        )


def test_answer_key_leakage_rejected_and_label_independence() -> None:
    with pytest.raises(AnswerKeyLeakageError):
        _cand(
            "leak-1",
            "2026-02-01T10:05:00Z",
            {"A", "B"},
            {"T1"},
            features={"distinct_senders": 2, "is_laundering": 1},
        )
    with pytest.raises(AnswerKeyLeakageError):
        EvaluationCandidate.from_dict(
            {
                "case_id": "leak-2",
                "first_alert_at": "2026-02-01T10:05:00Z",
                "anchor_accounts": ["A"],
                "core_accounts": ["A", "B"],
                "evidence_ids": ["T1"],
                "nested": {"ring_id": "R1"},
            }
        )
    for bad_key in ("pattern_id", "pattern_type", "future_score", "target_rank", "oracle_flag"):
        with pytest.raises(AnswerKeyLeakageError):
            _cand(
                f"leak-{bad_key}",
                "2026-02-01T10:05:00Z",
                {"A", "B"},
                {"T1"},
                features={bad_key: 1},
            )

    cands = [
        _cand("c1", "2026-02-01T10:05:00Z", {"A", "B"}, {"T1"}, senders=3),
        _cand("c2", "2026-02-01T10:10:00Z", {"C", "D"}, {"T2"}, senders=5),
    ]
    cutoff = _dt("2026-02-01T11:00:00Z")

    def clean_ranker(pool, as_of, method):
        return MethodRankingOutput(
            requested_method=method,
            actual_method=method,
            as_of=as_of,
            candidate_pool_sha256=compute_candidate_pool_sha256(pool),
            scores=tuple(
                RankedScore(c.case_id, float(c.features["distinct_senders"]), as_of)
                for c in pool
            ),
        )

    assert verify_label_independence(clean_ranker, cands, as_of=cutoff, requested_method="sender_count")


def test_missing_model_fallback_and_live_runtime_measurement() -> None:
    w_start = _dt("2026-02-01T10:00:00Z")
    w_end = _dt("2026-02-01T11:00:00Z")
    cands = [_cand("c1", "2026-02-01T10:05:00Z", {"A", "B"}, {"T1"}, senders=4)]
    key = CustomAnswerKey(
        "fb-key",
        (PlantedRing("R1", frozenset({"A", "B"}), frozenset({"T1"})),),
        (LegitimateControlHour(_dt("2026-02-01T10:00:00Z"), control_type="payroll"),),
        is_synthetic=True,
    )

    def make_ranker(actual: str, *, fallback: bool = False):
        def _run(pool, as_of, req):
            return MethodRankingOutput(
                requested_method=req,
                actual_method=actual,  # type: ignore[arg-type]
                as_of=as_of,
                candidate_pool_sha256=compute_candidate_pool_sha256(pool),
                model_version=f"{actual}-v1",
                model_available=(not fallback) if req == "model" else None,
                fallback_used=fallback,
                fallback_reason="Model artifact missing." if fallback else None,
                scores=tuple(RankedScore(c.case_id, 1.0, as_of) for c in pool),
            )

        return _run

    report = run_custom_evaluation(
        run_id="run-fb",
        evaluation_id="eval-fb",
        candidates=cands,
        answer_key=key,
        window_start=w_start,
        window_end=w_end,
        rankers={
            "sender_count": make_ranker("sender_count"),
            "rules": make_ranker("rules"),
            "model": make_ranker("rules", fallback=True),
        },
        is_synthetic=True,
    )
    assert report.status == "incomplete"
    model_res = next(m for m in report.methods if m.requested_method == "model")
    assert isinstance(model_res, CustomMethodResult)
    assert model_res.actual_method == "rules"
    assert model_res.fallback_used is True
    assert model_res.model_available is False
    assert model_res.acceptance_status == "incomplete_model_fallback"
    assert model_res.runtime_ms >= 0.0
    # Payroll control hour has 0 merchant controls -> merchant metric unavailable (not 0.0!).
    assert model_res.merchant_controls_flagged.status == "unavailable_empty_denominator"
    assert model_res.merchant_controls_flagged.value is None
    assert model_res.legitimate_hours_flagged.numerator == 1
    assert model_res.legitimate_hours_flagged.denominator == 1


def test_ibm_transfer_coverage_separation_and_window_extension() -> None:
    ctx_start = _dt("2026-03-01T00:00:00Z")
    ctx_end = _dt("2026-03-02T00:00:00Z")

    # Day 1 after context has ZERO positive labels; Day 2 has 2 positives.
    # Context day has 1 positive that MUST be excluded from both numerator and denominator.
    labeled = (
        IbmLabeledTransfer("CTX-1", _dt("2026-03-01T15:00:00Z"), True),
        IbmLabeledTransfer("DAY2-1", _dt("2026-03-03T06:00:00Z"), True),
        IbmLabeledTransfer("DAY2-2", _dt("2026-03-03T18:00:00Z"), True),
    )
    w_start, w_end, extended, ext_days, reason = select_ibm_scoring_window(
        context_start=ctx_start,
        context_end=ctx_end,
        labeled_transfers=labeled,
    )
    assert w_start == ctx_end
    assert w_end == _dt("2026-03-04T00:00:00Z")
    assert extended is True
    assert ext_days == 1
    assert reason is not None

    cands = [
        _cand("ibm-1", "2026-03-03T06:10:00Z", {"001:0001", "002:0002"}, {"CTX-1", "DAY2-1"}),
        _cand("ibm-2", "2026-03-03T09:00:00Z", {"003:0003"}, {"NEG-1"}),
    ]
    ibm_key = IbmAnswerKey("ibm-test-key", labeled, is_synthetic=True)
    report = run_ibm_transfer_coverage_evaluation(
        run_id="run-ibm-sep",
        evaluation_id="eval-ibm-sep",
        candidates=cands,
        answer_key=ibm_key,
        context_start=ctx_start,
        context_end=ctx_end,
        methods=("rules",),
        precomputed_outputs={"rules": _precomp("rules", {"ibm-1": 2, "ibm-2": 1}, w_end)},
        is_synthetic=True,
    )
    assert report.dataset_scope == "ibm_transfer_coverage"
    assert report.window_extended is True
    assert report.extension_days == 1

    m = report.methods[0]
    assert isinstance(m, IbmMethodResult)
    assert m.distinct_labeled_transfers_hit == 1
    assert m.in_window_labeled_transfers_total == 2
    assert m.excluded_context_labeled_transfers_seen == 1
    assert m.transfer_coverage.value == pytest.approx(0.5)
    assert m.reviews_with_labeled_evidence.numerator == 1
    assert m.reviews_with_labeled_evidence.denominator == 2
    assert m.sample_miss_transfer_id == "DAY2-2"
    assert m.sample_false_alert_case_id == "ibm-2"

    # Strict separation: serialized JSON must NOT contain custom ring-ranking keys!
    serialized = json.loads(report.to_json())
    method_json = serialized["methods"][0]
    for forbidden_key in ("ring_recall", "review_precision", "planted_rings_total", "credited_ring_ids"):
        assert forbidden_key not in method_json
    # Precomputed output without runtime_ms warns clearly rather than claiming instantaneous run.
    assert any("unmeasured" in w for w in m.warnings)

    # Explicit IBM window slightly over 24h (24h30m) must report extension_days=1, not 0.
    explicit_end = ctx_end + timedelta(hours=24, minutes=30)
    explicit_report = run_ibm_transfer_coverage_evaluation(
        run_id="run-ibm-explicit-ext",
        evaluation_id="eval-ibm-explicit-ext",
        candidates=(),
        answer_key=ibm_key,
        context_start=ctx_start,
        context_end=ctx_end,
        window_start=ctx_end,
        window_end=explicit_end,
        methods=("rules",),
        precomputed_outputs={"rules": _precomp("rules", {}, explicit_end)},
        is_synthetic=True,
    )
    assert explicit_report.window_extended is True
    assert explicit_report.extension_days == 1


def test_at05_synthetic_fixture_and_cli_entrypoints(tmp_path: Path) -> None:
    out_custom = tmp_path / "at05_custom.json"
    exit_code = cli_main(
        ["--scope", "custom_case_ranking", "--synthetic-fixture", "--output", str(out_custom)]
    )
    assert exit_code == 0
    custom = json.loads(out_custom.read_text(encoding="utf-8"))
    assert custom["schema_version"] == "evaluation-v1"
    assert custom["dataset_scope"] == "custom_case_ranking"
    assert custom["is_synthetic"] is True
    assert custom["status"] == "incomplete"  # model fell back to rules
    assert custom["review_budget_per_hour"] == 5
    assert len(custom["methods"]) == 3

    by_method = {m["requested_method"]: m for m in custom["methods"]}
    # Sender count ranks merchant (6) highest, rules ranks relay (2) highest in respective hours.
    assert by_method["sender_count"]["distinct_credited_rings"] == 1
    assert by_method["sender_count"]["duplicate_review_hits"] == 1
    assert by_method["sender_count"]["legitimate_hours_flagged"]["numerator"] == 1
    assert by_method["sender_count"]["ring_recall"]["numerator"] == 1
    assert by_method["sender_count"]["ring_recall"]["denominator"] == 2
    assert by_method["sender_count"]["review_precision"]["numerator"] == 1
    assert by_method["sender_count"]["review_precision"]["denominator"] == 3

    assert by_method["model"]["actual_method"] == "rules"
    assert by_method["model"]["fallback_used"] is True
    assert by_method["model"]["acceptance_status"] == "incomplete_model_fallback"

    # Verify `python -m evaluation.runner` works cleanly for IBM synthetic fixture.
    repo_root = Path(__file__).resolve().parents[2]
    proc = subprocess.run(
        [sys.executable, "-m", "evaluation.runner", "--scope", "ibm_transfer_coverage", "--synthetic-fixture"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    ibm = json.loads(proc.stdout)
    assert ibm["dataset_scope"] == "ibm_transfer_coverage"
    assert ibm["is_synthetic"] is True
    assert ibm["methods"][0]["transfer_coverage"]["numerator"] == 1
    assert ibm["methods"][0]["transfer_coverage"]["denominator"] == 2
    assert ibm["methods"][0]["excluded_context_labeled_transfers_seen"] == 1
