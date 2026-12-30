"""Independent evaluation engine for FreezeFrame (SRS EV-01..EV-04, AT-05).

Pure stdlib implementation — runs offline with zero external dependencies and never imports
``api/``, ``web/``, or ``data_tools/``. Supports both scoring live ranker callables and scoring
frozen precomputed ranking outputs while enforcing identical candidate pools, identical cutoffs,
fixed review budgets (max 5/method/UTC hour), deterministic tie-breaking, and strict non-leakage.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from typing import Any

from .errors import AnswerKeyLeakageError, EvaluationConfigError, EvaluationIntegrityError
from .schema import (
    CANONICAL_METHODS,
    DEFAULT_REVIEW_BUDGET_PER_HOUR,
    SCHEMA_VERSION,
    TIE_BREAK_RULE,
    CustomAnswerKey,
    CustomMethodResult,
    EvaluationCandidate,
    EvaluationReport,
    EvaluationStatus,
    IbmAnswerKey,
    IbmLabeledTransfer,
    IbmMethodResult,
    MethodAcceptanceStatus,
    MethodName,
    MethodRankingOutput,
    MetricRatio,
    PlantedRing,
    RankedScore,
    ReviewDecisionRecord,
    SampleDiagnostic,
    SplitName,
    ensure_utc,
    format_utc,
    utc_hour_bucket,
    validate_no_prohibited_keys,
)

# Signature for pluggable rankers. Answer keys are NEVER passed to this callable.
RankerCallable = Callable[[tuple[EvaluationCandidate, ...], datetime, MethodName], MethodRankingOutput]

SRS_HOLDOUT_TARGET_RINGS = 30
SRS_HOLDOUT_TARGET_LEGIT_HOURS = 30


def _sha256_canonical(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def compute_candidate_pool_sha256(candidates: Sequence[EvaluationCandidate]) -> str:
    """Compute a deterministic SHA-256 digest over the sorted label-free candidate pool."""
    ordered = sorted(
        (c.to_label_free_dict() for c in candidates),
        key=lambda item: item["case_id"],
    )
    return _sha256_canonical(ordered)


def compute_answer_key_sha256(answer_key: CustomAnswerKey | IbmAnswerKey) -> str:
    """Compute a non-reversible SHA-256 digest of the answer key for provenance without exposure."""
    if isinstance(answer_key, CustomAnswerKey):
        payload: dict[str, Any] = {
            "answer_key_id": answer_key.answer_key_id,
            "is_synthetic": answer_key.is_synthetic,
            "planted_rings": [
                {
                    "ring_id": r.ring_id,
                    "core_accounts": sorted(r.core_accounts),
                    "marked_transfer_ids": sorted(r.marked_transfer_ids),
                }
                for r in sorted(answer_key.planted_rings, key=lambda x: x.ring_id)
            ],
            "legitimate_hours": [
                {
                    "hour_utc": format_utc(h.hour_utc),
                    "control_type": h.control_type,
                    "control_id": h.control_id,
                }
                for h in sorted(answer_key.legitimate_hours, key=lambda x: x.hour_utc)
            ],
        }
    else:
        payload = {
            "answer_key_id": answer_key.answer_key_id,
            "is_synthetic": answer_key.is_synthetic,
            "labeled_transfers": [
                {
                    "transfer_id": t.transfer_id,
                    "available_at": format_utc(t.available_at),
                    "is_positive": t.is_positive,
                }
                for t in sorted(answer_key.labeled_transfers, key=lambda x: x.transfer_id)
            ],
        }
    return _sha256_canonical(payload)


def _validate_run_and_budget(
    *,
    run_id: str,
    review_budget_per_hour: int,
    allow_budget_override: bool,
    allow_demo_run: bool,
) -> bool:
    if not isinstance(run_id, str) or not run_id.strip():
        raise EvaluationConfigError("run_id must be a non-empty string.")
    if run_id.strip().lower() == "demo" and not allow_demo_run:
        raise EvaluationConfigError(
            "The worked demo run ('demo') must stay outside benchmark comparisons (SRS EV-01)."
        )
    if isinstance(review_budget_per_hour, bool) or not isinstance(review_budget_per_hour, int):
        raise EvaluationConfigError("review_budget_per_hour must be an exact integer.")
    if review_budget_per_hour < 1:
        raise EvaluationConfigError("review_budget_per_hour must be >= 1.")
    if review_budget_per_hour > DEFAULT_REVIEW_BUDGET_PER_HOUR and not allow_budget_override:
        raise EvaluationConfigError(
            f"review_budget_per_hour ({review_budget_per_hour}) exceeds SRS maximum "
            f"{DEFAULT_REVIEW_BUDGET_PER_HOUR} per method per UTC hour without "
            "allow_budget_override=True (SRS EV-02)."
        )
    return review_budget_per_hour > DEFAULT_REVIEW_BUDGET_PER_HOUR


def _validate_candidates_and_window(
    candidates: Sequence[EvaluationCandidate],
    *,
    window_start: datetime,
    window_end: datetime,
) -> tuple[EvaluationCandidate, ...]:
    w_start = ensure_utc(window_start, field_name="window_start")
    w_end = ensure_utc(window_end, field_name="window_end")
    if w_end <= w_start:
        raise EvaluationIntegrityError("window_end must be strictly after window_start.")

    seen_ids: set[str] = set()
    validated: list[EvaluationCandidate] = []
    for cand in candidates:
        if not isinstance(cand, EvaluationCandidate):
            raise EvaluationIntegrityError(
                f"Expected EvaluationCandidate, got {type(cand).__name__}."
            )
        # Re-check dicts defensively in case caller mutated nested mutable dicts after construction.
        validate_no_prohibited_keys(cand.features, context=f"candidate[{cand.case_id}].features")
        validate_no_prohibited_keys(
            cand.source_metadata, context=f"candidate[{cand.case_id}].source_metadata"
        )
        if cand.case_id in seen_ids:
            raise EvaluationIntegrityError(f"Duplicate case_id {cand.case_id!r} in candidate pool.")
        seen_ids.add(cand.case_id)

        if cand.first_alert_at < w_start or cand.first_alert_at >= w_end:
            raise EvaluationIntegrityError(
                f"Candidate {cand.case_id!r} first_alert_at={format_utc(cand.first_alert_at)} "
                f"is outside evaluation window [{format_utc(w_start)}, {format_utc(w_end)})."
            )
        hour_cutoff = cand.hour_bucket + timedelta(hours=1)
        effective_cutoff = min(hour_cutoff, w_end)
        for tid, avail in cand.evidence_available_at.items():
            if avail > effective_cutoff:
                raise EvaluationIntegrityError(
                    f"Future evidence leakage: candidate {cand.case_id!r} transfer {tid!r} "
                    f"available_at={format_utc(avail)} exceeds cutoff={format_utc(effective_cutoff)}."
                )
        validated.append(cand)

    # Canonical immutable ordering so every method receives the exact same sequence.
    validated.sort(key=lambda c: (c.first_alert_at, c.case_id))
    return tuple(validated)


def _validate_method_output(
    *,
    expected_method: MethodName,
    output: MethodRankingOutput,
    candidates: tuple[EvaluationCandidate, ...],
    expected_as_of: datetime,
    expected_pool_sha256: str,
) -> dict[str, RankedScore]:
    if output.requested_method != expected_method:
        raise EvaluationIntegrityError(
            f"Method slot mismatch: expected requested_method={expected_method!r}, "
            f"got {output.requested_method!r}."
        )
    if output.as_of != expected_as_of:
        raise EvaluationIntegrityError(
            f"Cutoff mismatch for method {expected_method!r}: expected as_of="
            f"{format_utc(expected_as_of)}, got {format_utc(output.as_of)}."
        )
    if output.candidate_pool_sha256 is not None and output.candidate_pool_sha256 != expected_pool_sha256:
        raise EvaluationIntegrityError(
            f"Candidate pool hash mismatch for method {expected_method!r}: "
            f"expected {expected_pool_sha256}, got {output.candidate_pool_sha256}."
        )

    cand_by_id = {c.case_id: c for c in candidates}
    score_by_id: dict[str, RankedScore] = {}
    for entry in output.scores:
        if entry.case_id in score_by_id:
            raise EvaluationIntegrityError(
                f"Duplicate score for case_id={entry.case_id!r} in method {expected_method!r}."
            )
        if entry.as_of != expected_as_of:
            raise EvaluationIntegrityError(
                f"Score cutoff mismatch for case_id={entry.case_id!r} in method {expected_method!r}: "
                f"expected {format_utc(expected_as_of)}, got {format_utc(entry.as_of)}."
            )
        if entry.case_id not in cand_by_id:
            raise EvaluationIntegrityError(
                f"Method {expected_method!r} scored unexpected case_id={entry.case_id!r} "
                "not in the shared candidate pool."
            )
        cand = cand_by_id[entry.case_id]
        if entry.first_alert_at is not None and entry.first_alert_at != cand.first_alert_at:
            raise EvaluationIntegrityError(
                f"Method {expected_method!r} altered first_alert_at for case_id={entry.case_id!r}: "
                f"expected {format_utc(cand.first_alert_at)}, got {format_utc(entry.first_alert_at)}."
            )
        score_by_id[entry.case_id] = entry

    expected_ids = set(cand_by_id.keys())
    actual_ids = set(score_by_id.keys())
    if actual_ids != expected_ids:
        missing = sorted(expected_ids - actual_ids)
        raise EvaluationIntegrityError(
            f"Candidate pool mismatch for method {expected_method!r}: "
            f"missing scores for {missing[:5]} (total missing={len(missing)})."
        )
    return score_by_id


def _collect_method_outputs(
    *,
    candidates: tuple[EvaluationCandidate, ...],
    expected_as_of: datetime,
    pool_sha256: str,
    methods: Sequence[MethodName],
    rankers: Mapping[MethodName, RankerCallable] | None,
    precomputed_outputs: Mapping[MethodName, MethodRankingOutput] | None,
) -> list[tuple[MethodName, MethodRankingOutput, dict[str, RankedScore], float]]:
    if (rankers is None) == (precomputed_outputs is None):
        raise EvaluationConfigError(
            "Provide exactly one of `rankers` or `precomputed_outputs`."
        )
    if not methods:
        raise EvaluationConfigError("At least one evaluation method must be specified.")
    for m in methods:
        if m not in CANONICAL_METHODS:
            raise EvaluationConfigError(f"Unsupported evaluation method: {m!r}")
    if len(set(methods)) != len(methods):
        raise EvaluationConfigError("Duplicate method names in `methods`.")

    collected: list[tuple[MethodName, MethodRankingOutput, dict[str, RankedScore], float]] = []
    if rankers is not None:
        missing_rankers = [m for m in methods if m not in rankers]
        if missing_rankers:
            raise EvaluationConfigError(f"Missing ranker callables for methods: {missing_rankers}")
        extra_rankers = [m for m in rankers if m not in methods]
        if extra_rankers:
            raise EvaluationConfigError(f"Unexpected ranker callables not in methods: {extra_rankers}")
        for method in methods:
            # Copy immutable label-free candidates into a fresh tuple per method.
            t0 = time.perf_counter_ns()
            output = rankers[method](candidates, expected_as_of, method)
            elapsed_ms = max(0.0, (time.perf_counter_ns() - t0) / 1_000_000.0)
            score_map = _validate_method_output(
                expected_method=method,
                output=output,
                candidates=candidates,
                expected_as_of=expected_as_of,
                expected_pool_sha256=pool_sha256,
            )
            collected.append((method, output, score_map, elapsed_ms))
    else:
        assert precomputed_outputs is not None
        missing_out = [m for m in methods if m not in precomputed_outputs]
        if missing_out:
            raise EvaluationConfigError(f"Missing precomputed outputs for methods: {missing_out}")
        extra_out = [m for m in precomputed_outputs if m not in methods]
        if extra_out:
            raise EvaluationConfigError(
                f"Unexpected precomputed outputs not in methods: {extra_out}"
            )
        for method in methods:
            output = precomputed_outputs[method]
            score_map = _validate_method_output(
                expected_method=method,
                output=output,
                candidates=candidates,
                expected_as_of=expected_as_of,
                expected_pool_sha256=pool_sha256,
            )
            if output.runtime_ms is None:
                elapsed_ms = 0.0
                output_warnings = (*output.warnings, "runtime_ms unmeasured for precomputed output; reported as 0.0.")
                output = MethodRankingOutput(
                    requested_method=output.requested_method,
                    actual_method=output.actual_method,
                    scores=output.scores,
                    as_of=output.as_of,
                    candidate_pool_sha256=output.candidate_pool_sha256,
                    model_version=output.model_version,
                    feature_version=output.feature_version,
                    model_available=output.model_available,
                    fallback_used=output.fallback_used,
                    fallback_reason=output.fallback_reason,
                    runtime_ms=output.runtime_ms,
                    warnings=output_warnings,
                )
            else:
                elapsed_ms = output.runtime_ms
            collected.append((method, output, score_map, elapsed_ms))

    return collected


def _match_planted_ring(
    candidate: EvaluationCandidate,
    planted_rings: Sequence[PlantedRing],
) -> tuple[PlantedRing, int, int, tuple[str, ...]] | None:
    """Apply SRS EV-03 matching rule using exact integer arithmetic.

    A review matches a planted ring iff:
      1. It contains at least one marked transfer ID of that ring.
      2. Jaccard overlap |core_cand ∩ core_ring| / |core_cand ∪ core_ring| >= 1/2
         (checked exactly as 2 * |intersection| >= |union|).
    When multiple rings match, choose the highest exact overlap, breaking ties by ring_id asc.
    """
    best: tuple[Fraction, str, PlantedRing, int, int, tuple[str, ...]] | None = None
    for ring in planted_rings:
        marked_hits = candidate.evidence_ids & ring.marked_transfer_ids
        if not marked_hits:
            continue
        inter = len(candidate.core_accounts & ring.core_accounts)
        union = len(candidate.core_accounts | ring.core_accounts)
        if union == 0 or (2 * inter) < union:
            continue
        ratio = Fraction(inter, union)
        if best is None or ratio > best[0] or (ratio == best[0] and ring.ring_id < best[1]):
            best = (ratio, ring.ring_id, ring, inter, union, tuple(sorted(marked_hits)))
    if best is None:
        return None
    _, _, ring, inter, union, hits = best
    return ring, inter, union, hits


def _rank_hour_bucket(
    bucket_candidates: Sequence[EvaluationCandidate],
    score_map: Mapping[str, RankedScore],
) -> list[tuple[int, EvaluationCandidate, float]]:
    """Apply deterministic SRS EV-02 tie-breaking: score desc, first_alert_at asc, case_id asc."""
    ordered = sorted(
        bucket_candidates,
        key=lambda c: (-score_map[c.case_id].score, c.first_alert_at, c.case_id),
    )
    return [(rank, cand, score_map[cand.case_id].score) for rank, cand in enumerate(ordered, start=1)]


def _derive_method_acceptance(
    *,
    output: MethodRankingOutput,
    has_empty_denominator: bool,
) -> MethodAcceptanceStatus:
    if output.requested_method == "model" and (output.fallback_used or output.actual_method != "model"):
        return "incomplete_model_fallback"
    if has_empty_denominator:
        return "incomplete_empty_denominator"
    return "complete"


def _iter_hour_labels(window_start: datetime, window_end: datetime, candidates: Sequence[EvaluationCandidate]) -> list[str]:
    hours: set[datetime] = set()
    cursor = utc_hour_bucket(window_start)
    while cursor < window_end:
        hours.add(cursor)
        cursor += timedelta(hours=1)
    for c in candidates:
        hours.add(c.hour_bucket)
    return [format_utc(h) for h in sorted(hours)]


def verify_label_independence(
    ranker: RankerCallable,
    candidates: Sequence[EvaluationCandidate],
    *,
    as_of: datetime,
    requested_method: MethodName,
) -> bool:
    """Verify a ranker returns identical scores on clean copies of candidates (SRS EV-01).

    Raises AnswerKeyLeakageError if any candidate contains prohibited label fields.
    Returns True when repeated calls produce identical score ordering and values.
    """
    utc_as_of = ensure_utc(as_of, field_name="as_of")
    clean_forward = tuple(
        EvaluationCandidate.from_dict(c.to_label_free_dict())
        for c in sorted(candidates, key=lambda item: (item.first_alert_at, item.case_id))
    )
    clean_reverse = tuple(reversed(clean_forward))

    out_a = ranker(clean_forward, utc_as_of, requested_method)
    out_b = ranker(clean_reverse, utc_as_of, requested_method)

    scores_a = sorted((s.case_id, s.score) for s in out_a.scores)
    scores_b = sorted((s.case_id, s.score) for s in out_b.scores)
    return scores_a == scores_b


def run_custom_evaluation(
    *,
    run_id: str,
    evaluation_id: str,
    candidates: Sequence[EvaluationCandidate],
    answer_key: CustomAnswerKey,
    window_start: datetime,
    window_end: datetime,
    as_of: datetime | None = None,
    methods: Sequence[MethodName] = CANONICAL_METHODS,
    rankers: Mapping[MethodName, RankerCallable] | None = None,
    precomputed_outputs: Mapping[MethodName, MethodRankingOutput] | None = None,
    review_budget_per_hour: int = DEFAULT_REVIEW_BUDGET_PER_HOUR,
    allow_budget_override: bool = False,
    allow_demo_run: bool = False,
    split: SplitName = "synthetic_fixture",
    is_synthetic: bool = True,
    source: str = "custom_csv",
    source_metadata: dict[str, Any] | None = None,
    generated_at: datetime | None = None,
) -> EvaluationReport:
    """Run independent custom case-ranking evaluation per SRS EV-01, EV-02, and EV-03."""
    t_total_start = time.perf_counter_ns()
    budget_override_used = _validate_run_and_budget(
        run_id=run_id,
        review_budget_per_hour=review_budget_per_hour,
        allow_budget_override=allow_budget_override,
        allow_demo_run=allow_demo_run,
    )

    w_start = ensure_utc(window_start, field_name="window_start")
    w_end = ensure_utc(window_end, field_name="window_end")
    eval_as_of = ensure_utc(as_of, field_name="as_of") if as_of is not None else w_end
    if eval_as_of < w_end:
        raise EvaluationIntegrityError(
            f"Evaluation cutoff as_of ({format_utc(eval_as_of)}) cannot precede window_end ({format_utc(w_end)})."
        )

    validated_candidates = _validate_candidates_and_window(
        candidates, window_start=w_start, window_end=w_end
    )
    pool_sha256 = compute_candidate_pool_sha256(validated_candidates)
    key_sha256 = compute_answer_key_sha256(answer_key)

    if split == "holdout" and (is_synthetic or answer_key.is_synthetic):
        raise EvaluationIntegrityError(
            "Synthetic data or synthetic answer keys must not be labeled split='holdout'."
        )

    method_outputs = _collect_method_outputs(
        candidates=validated_candidates,
        expected_as_of=eval_as_of,
        pool_sha256=pool_sha256,
        methods=methods,
        rankers=rankers,
        precomputed_outputs=precomputed_outputs,
    )

    # Pre-group candidates by UTC hour bucket.
    by_hour: dict[datetime, list[EvaluationCandidate]] = defaultdict(list)
    for cand in validated_candidates:
        by_hour[cand.hour_bucket].append(cand)
    sorted_hours = sorted(by_hour.keys())

    # Pre-compute which planted rings appear anywhere in the candidate pool (for miss diagnostics).
    rings_in_pool: set[str] = set()
    for cand in validated_candidates:
        match = _match_planted_ring(cand, answer_key.planted_rings)
        if match is not None:
            rings_in_pool.add(match[0].ring_id)

    legit_hours_by_bucket = {h.hour_utc: h for h in answer_key.legitimate_hours}
    merchant_hours = {
        h.hour_utc for h in answer_key.legitimate_hours if h.control_type.lower() == "merchant"
    }

    report_warnings: list[str] = []
    exclusions: list[str] = [
        "Worked demo run ('demo') excluded from benchmark comparisons (SRS EV-01).",
        "Held-out answer key isolated from ranker inputs and omitted from report payload (only SHA-256 recorded).",
    ]
    limitations: list[str] = [
        "Custom case-ranking metrics apply strictly to custom planted-ring evaluation and never to IBM transfer labels.",
    ]
    acceptance_notes: list[str] = []

    if is_synthetic or answer_key.is_synthetic:
        report_warnings.append("Synthetic evaluation fixture — not a holdout benchmark claim.")
    if budget_override_used:
        report_warnings.append(
            f"Budget override used: review_budget_per_hour={review_budget_per_hour} exceeds SRS default cap of {DEFAULT_REVIEW_BUDGET_PER_HOUR}."
        )
    if split == "holdout":
        if len(answer_key.planted_rings) < SRS_HOLDOUT_TARGET_RINGS:
            report_warnings.append(
                f"Holdout contains {len(answer_key.planted_rings)} planted rings (< SRS target {SRS_HOLDOUT_TARGET_RINGS})."
            )
        if len(answer_key.legitimate_hours) < SRS_HOLDOUT_TARGET_LEGIT_HOURS:
            report_warnings.append(
                f"Holdout contains {len(answer_key.legitimate_hours)} legitimate hours (< SRS target {SRS_HOLDOUT_TARGET_LEGIT_HOURS})."
            )

    results: list[CustomMethodResult] = []
    any_incomplete = False

    for method_name, output, score_map, runtime_ms in method_outputs:
        credited_rings: set[str] = set()
        selected_reviews = 0
        reviews_with_new_credit = 0
        duplicate_review_hits = 0
        false_positive_reviews = 0
        flagged_legit_hours: set[datetime] = set()
        unbudgeted_legit_candidates = 0
        decisions: list[ReviewDecisionRecord] = []
        sample_false_alert: SampleDiagnostic | None = None
        sample_duplicate: SampleDiagnostic | None = None

        method_warnings = list(output.warnings)
        if output.fallback_used:
            method_warnings.append(
                f"Fallback used: requested={output.requested_method}, actual={output.actual_method}, "
                f"reason={output.fallback_reason}"
            )
            acceptance_notes.append(
                f"Method '{output.requested_method}' fell back to '{output.actual_method}': AI acceptance incomplete (SRS DET-03)."
            )

        for hour in sorted_hours:
            ranked = _rank_hour_bucket(by_hour[hour], score_map)
            selected = ranked[:review_budget_per_hour]
            unbudgeted = ranked[review_budget_per_hour:]

            if hour in legit_hours_by_bucket:
                if selected:
                    flagged_legit_hours.add(hour)
                unbudgeted_legit_candidates += len(unbudgeted)

            for rank, cand, score in selected:
                selected_reviews += 1
                match = _match_planted_ring(cand, answer_key.planted_rings)
                if match is None:
                    false_positive_reviews += 1
                    outcome = "false_positive"
                    decisions.append(
                        ReviewDecisionRecord(
                            hour_utc=format_utc(hour),
                            rank=rank,
                            case_id=cand.case_id,
                            score=score,
                            first_alert_at=format_utc(cand.first_alert_at),
                            outcome=outcome,
                        )
                    )
                    if sample_false_alert is None:
                        sample_false_alert = SampleDiagnostic(
                            kind="false_alert",
                            identifier=cand.case_id,
                            reason=(
                                "Legitimate control hour alert"
                                if hour in legit_hours_by_bucket
                                else "Selected review matched no planted ring (missing marked transfer or Jaccard < 0.5)"
                            ),
                            details={
                                "hour_utc": format_utc(hour),
                                "rank": rank,
                                "score": score,
                                "anchor_accounts": sorted(cand.anchor_accounts),
                                "evidence_ids": sorted(cand.evidence_ids),
                                "legitimate_control_type": (
                                    legit_hours_by_bucket[hour].control_type
                                    if hour in legit_hours_by_bucket
                                    else None
                                ),
                            },
                        )
                else:
                    ring, inter, union, hit_tids = match
                    if ring.ring_id not in credited_rings:
                        credited_rings.add(ring.ring_id)
                        reviews_with_new_credit += 1
                        outcome = "new_credit"
                    else:
                        duplicate_review_hits += 1
                        outcome = "duplicate_credit"
                        if sample_duplicate is None:
                            sample_duplicate = SampleDiagnostic(
                                kind="duplicate_review",
                                identifier=cand.case_id,
                                reason=(
                                    f"Ring {ring.ring_id!r} already credited earlier; "
                                    "counted against budget with no additional ring credit."
                                ),
                                details={
                                    "hour_utc": format_utc(hour),
                                    "rank": rank,
                                    "matched_ring_id": ring.ring_id,
                                    "jaccard": f"{inter}/{union}",
                                    "matched_transfer_ids": list(hit_tids),
                                },
                            )
                    decisions.append(
                        ReviewDecisionRecord(
                            hour_utc=format_utc(hour),
                            rank=rank,
                            case_id=cand.case_id,
                            score=score,
                            first_alert_at=format_utc(cand.first_alert_at),
                            outcome=outcome,
                            matched_ring_id=ring.ring_id,
                            jaccard_numerator=inter,
                            jaccard_denominator=union,
                            matched_transfer_ids=hit_tids,
                        )
                    )

        planted_total = len(answer_key.planted_rings)
        distinct_credited = len(credited_rings)
        missed_rings = sorted(r.ring_id for r in answer_key.planted_rings if r.ring_id not in credited_rings)

        sample_miss: SampleDiagnostic | None = None
        if missed_rings:
            first_missed_id = missed_rings[0]
            first_missed = next(r for r in answer_key.planted_rings if r.ring_id == first_missed_id)
            miss_reason = (
                "not_selected_within_budget"
                if first_missed_id in rings_in_pool
                else "not_in_candidates"
            )
            sample_miss = SampleDiagnostic(
                kind="miss",
                identifier=first_missed_id,
                reason=miss_reason,
                details={
                    "core_accounts": sorted(first_missed.core_accounts),
                    "marked_transfer_ids": sorted(first_missed.marked_transfer_ids),
                    "pattern_type": first_missed.pattern_type,
                },
            )

        legit_total = len(legit_hours_by_bucket)
        legit_flagged = len(flagged_legit_hours)
        merchant_total = len(merchant_hours)
        merchant_flagged = len(flagged_legit_hours & merchant_hours)

        ring_recall = MetricRatio.from_counts(
            distinct_credited,
            planted_total,
            note=None if planted_total > 0 else "No planted rings in evaluation answer key.",
        )
        review_precision = MetricRatio.from_counts(
            reviews_with_new_credit,
            selected_reviews,
            note=None if selected_reviews > 0 else "No reviews selected within budget.",
        )
        duplicate_rate = MetricRatio.from_counts(
            duplicate_review_hits,
            selected_reviews,
            note=None if selected_reviews > 0 else "No reviews selected within budget.",
        )
        fp_rate = MetricRatio.from_counts(
            false_positive_reviews,
            selected_reviews,
            note=None if selected_reviews > 0 else "No reviews selected within budget.",
        )
        legit_flagged_ratio = MetricRatio.from_counts(
            legit_flagged,
            legit_total,
            note=None if legit_total > 0 else "No legitimate control hours supplied.",
        )
        legit_pass_ratio = MetricRatio.from_counts(
            legit_total - legit_flagged,
            legit_total,
            note=None if legit_total > 0 else "No legitimate control hours supplied.",
        )
        merchant_flagged_ratio = MetricRatio.from_counts(
            merchant_flagged,
            merchant_total,
            note=None if merchant_total > 0 else "No merchant control hours supplied.",
        )
        merchant_pass_ratio = MetricRatio.from_counts(
            merchant_total - merchant_flagged,
            merchant_total,
            note=None if merchant_total > 0 else "No merchant control hours supplied.",
        )

        has_empty_denom = any(
            r.status == "unavailable_empty_denominator"
            for r in (ring_recall, review_precision, legit_flagged_ratio)
        )
        acceptance_status = _derive_method_acceptance(
            output=output, has_empty_denominator=has_empty_denom
        )
        if acceptance_status != "complete":
            any_incomplete = True

        # Preserve explicit model_available flag for model method.
        model_available = output.model_available
        if output.requested_method == "model" and model_available is None:
            model_available = (not output.fallback_used) and (output.actual_method == "model")

        results.append(
            CustomMethodResult(
                requested_method=output.requested_method,
                actual_method=output.actual_method,
                fallback_used=output.fallback_used,
                fallback_reason=output.fallback_reason,
                model_available=model_available,
                model_version=output.model_version,
                feature_version=output.feature_version,
                acceptance_status=acceptance_status,
                runtime_ms=runtime_ms,
                candidate_count=len(validated_candidates),
                selected_reviews=selected_reviews,
                reviews_with_new_credit=reviews_with_new_credit,
                duplicate_review_hits=duplicate_review_hits,
                false_positive_reviews=false_positive_reviews,
                distinct_credited_rings=distinct_credited,
                planted_rings_total=planted_total,
                missed_planted_rings=len(missed_rings),
                ring_recall=ring_recall,
                review_precision=review_precision,
                duplicate_rate=duplicate_rate,
                false_positive_rate=fp_rate,
                legitimate_hours_flagged=legit_flagged_ratio,
                legitimate_control_pass_rate=legit_pass_ratio,
                merchant_controls_flagged=merchant_flagged_ratio,
                merchant_control_pass_rate=merchant_pass_ratio,
                unbudgeted_legitimate_hour_candidates=unbudgeted_legit_candidates,
                credited_ring_ids=tuple(sorted(credited_rings)),
                missed_ring_ids=tuple(missed_rings),
                flagged_legitimate_hours=tuple(format_utc(h) for h in sorted(flagged_legit_hours)),
                sample_miss=sample_miss,
                sample_false_alert=sample_false_alert,
                sample_duplicate_review=sample_duplicate,
                decisions=tuple(decisions),
                warnings=tuple(method_warnings),
            )
        )

    total_runtime_ms = max(0.0, (time.perf_counter_ns() - t_total_start) / 1_000_000.0)
    status: EvaluationStatus = "incomplete" if any_incomplete else "complete"

    return EvaluationReport(
        schema_version=SCHEMA_VERSION,
        evaluation_id=evaluation_id,
        run_id=run_id,
        dataset_scope="custom_case_ranking",
        split=split,
        is_synthetic=is_synthetic or answer_key.is_synthetic,
        source=source,
        generated_at=generated_at or datetime.now(timezone.utc),
        as_of=eval_as_of,
        window_start=w_start,
        window_end=w_end,
        review_budget_per_hour=review_budget_per_hour,
        budget_override_used=budget_override_used,
        tie_break_rule=TIE_BREAK_RULE,
        candidate_pool_sha256=pool_sha256,
        candidate_count=len(validated_candidates),
        evaluated_hours_utc=tuple(_iter_hour_labels(w_start, w_end, validated_candidates)),
        source_metadata=dict(source_metadata or {}),
        answer_key_sha256=key_sha256,
        status=status,
        acceptance_notes=tuple(acceptance_notes),
        warnings=tuple(report_warnings),
        exclusions=tuple(exclusions),
        limitations=tuple(limitations),
        methods=tuple(results),
        total_runtime_ms=total_runtime_ms,
    )


def select_ibm_scoring_window(
    *,
    context_start: datetime,
    context_end: datetime,
    labeled_transfers: Sequence[IbmLabeledTransfer],
    max_extension_days: int = 7,
) -> tuple[datetime, datetime, bool, int, str | None]:
    """Select the IBM scoring window per SRS EV-04.

    Starts with the first full 24 hours immediately after ``context_end``.
    Extends by successive full 24-hour blocks only while zero positive labels fall
    in ``[window_start, window_end)``, up to ``max_extension_days``.
    """
    c_start = ensure_utc(context_start, field_name="context_start")
    c_end = ensure_utc(context_end, field_name="context_end")
    if c_end <= c_start:
        raise EvaluationIntegrityError("context_end must be strictly after context_start.")
    if max_extension_days < 0:
        raise EvaluationConfigError("max_extension_days must be >= 0.")

    w_start = c_end
    w_end = w_start + timedelta(hours=24)
    extension_days = 0

    def _positives_in_window(end: datetime) -> int:
        return sum(
            1
            for t in labeled_transfers
            if t.is_positive and w_start <= t.available_at < end
        )

    while _positives_in_window(w_end) == 0 and extension_days < max_extension_days:
        w_end += timedelta(hours=24)
        extension_days += 1

    extended = extension_days > 0
    positives_found = _positives_in_window(w_end)
    if extended:
        if positives_found > 0:
            reason: str | None = (
                f"Extended by {extension_days} day(s) because initial 24h window had zero positive labels."
            )
        else:
            reason = (
                f"Extended by max {extension_days} day(s); still zero positive labels in scored window."
            )
    else:
        reason = None
    return w_start, w_end, extended, extension_days, reason


def run_ibm_transfer_coverage_evaluation(
    *,
    run_id: str,
    evaluation_id: str,
    candidates: Sequence[EvaluationCandidate],
    answer_key: IbmAnswerKey,
    context_start: datetime,
    context_end: datetime,
    window_start: datetime | None = None,
    window_end: datetime | None = None,
    max_extension_days: int = 7,
    as_of: datetime | None = None,
    methods: Sequence[MethodName] = CANONICAL_METHODS,
    rankers: Mapping[MethodName, RankerCallable] | None = None,
    precomputed_outputs: Mapping[MethodName, MethodRankingOutput] | None = None,
    review_budget_per_hour: int = DEFAULT_REVIEW_BUDGET_PER_HOUR,
    allow_budget_override: bool = False,
    allow_demo_run: bool = False,
    split: SplitName = "synthetic_fixture",
    is_synthetic: bool = True,
    source: str = "ibm_amlworld",
    source_metadata: dict[str, Any] | None = None,
    generated_at: datetime | None = None,
) -> EvaluationReport:
    """Run strictly separated IBM transfer-coverage evaluation per SRS EV-04.

    Does NOT compute ring recall, ring precision, or infer ring/account labels from payment labels.
    Context-window labeled transfers are strictly excluded from both numerator and denominator.
    """
    t_total_start = time.perf_counter_ns()
    budget_override_used = _validate_run_and_budget(
        run_id=run_id,
        review_budget_per_hour=review_budget_per_hour,
        allow_budget_override=allow_budget_override,
        allow_demo_run=allow_demo_run,
    )

    c_start = ensure_utc(context_start, field_name="context_start")
    c_end = ensure_utc(context_end, field_name="context_end")
    if c_end <= c_start:
        raise EvaluationIntegrityError("context_end must be strictly after context_start.")

    if window_start is None and window_end is None:
        w_start, w_end, window_extended, extension_days, extension_reason = select_ibm_scoring_window(
            context_start=c_start,
            context_end=c_end,
            labeled_transfers=answer_key.labeled_transfers,
            max_extension_days=max_extension_days,
        )
    elif window_start is not None and window_end is not None:
        w_start = ensure_utc(window_start, field_name="window_start")
        w_end = ensure_utc(window_end, field_name="window_end")
        if w_start < c_end:
            raise EvaluationIntegrityError(
                "IBM scoring window_start cannot overlap the context window (must be >= context_end)."
            )
        base_end = w_start + timedelta(hours=24)
        extra_seconds = (w_end - base_end).total_seconds()
        window_extended = extra_seconds > 0
        extension_days = math.ceil(extra_seconds / 86400) if window_extended else 0
        extension_reason = (
            f"Explicit window spans {w_end - w_start} after context_end."
            if window_extended
            else None
        )
    else:
        raise EvaluationConfigError("Specify both window_start and window_end, or neither.")

    eval_as_of = ensure_utc(as_of, field_name="as_of") if as_of is not None else w_end
    if eval_as_of < w_end:
        raise EvaluationIntegrityError("as_of cannot precede IBM scoring window_end.")

    validated_candidates = _validate_candidates_and_window(
        candidates, window_start=w_start, window_end=w_end
    )
    pool_sha256 = compute_candidate_pool_sha256(validated_candidates)
    key_sha256 = compute_answer_key_sha256(answer_key)

    if split == "holdout" and (is_synthetic or answer_key.is_synthetic):
        raise EvaluationIntegrityError(
            "Synthetic data or synthetic answer keys must not be labeled split='holdout'."
        )

    method_outputs = _collect_method_outputs(
        candidates=validated_candidates,
        expected_as_of=eval_as_of,
        pool_sha256=pool_sha256,
        methods=methods,
        rankers=rankers,
        precomputed_outputs=precomputed_outputs,
    )

    in_window_positives: set[str] = {
        t.transfer_id
        for t in answer_key.labeled_transfers
        if t.is_positive and w_start <= t.available_at < w_end
    }
    context_positives: set[str] = {
        t.transfer_id
        for t in answer_key.labeled_transfers
        if t.is_positive and c_start <= t.available_at < c_end
    }

    by_hour: dict[datetime, list[EvaluationCandidate]] = defaultdict(list)
    for cand in validated_candidates:
        by_hour[cand.hour_bucket].append(cand)
    sorted_hours = sorted(by_hour.keys())

    report_warnings: list[str] = []
    if is_synthetic or answer_key.is_synthetic:
        report_warnings.append("Synthetic IBM-shaped fixture — not a real AMLworld benchmark claim.")
    if window_extended and extension_reason:
        report_warnings.append(extension_reason)
    if budget_override_used:
        report_warnings.append(
            f"Budget override used: review_budget_per_hour={review_budget_per_hour} exceeds SRS default cap of {DEFAULT_REVIEW_BUDGET_PER_HOUR}."
        )

    exclusions: list[str] = [
        f"Context window [{format_utc(c_start)}, {format_utc(c_end)}) excluded from numerator and denominator ({len(context_positives)} positive-labeled context transfer(s) excluded).",
        "No ring or account labels inferred from IBM payment-level labels (SRS EV-04).",
    ]
    limitations: list[str] = [
        "IBM transfer coverage measures transfer-level evidence overlap only and is strictly separated from custom_case_ranking metrics.",
    ]
    acceptance_notes: list[str] = []

    results: list[IbmMethodResult] = []
    any_incomplete = False

    for method_name, output, score_map, runtime_ms in method_outputs:
        selected_reviews = 0
        reviews_with_label = 0
        hit_in_window_ids: set[str] = set()
        seen_context_label_ids: set[str] = set()
        sample_false_case: str | None = None

        method_warnings = list(output.warnings)
        if output.fallback_used:
            method_warnings.append(
                f"Fallback used: requested={output.requested_method}, actual={output.actual_method}, "
                f"reason={output.fallback_reason}"
            )
            acceptance_notes.append(
                f"Method '{output.requested_method}' fell back to '{output.actual_method}': AI acceptance incomplete (SRS DET-03)."
            )

        for hour in sorted_hours:
            selected = _rank_hour_bucket(by_hour[hour], score_map)[:review_budget_per_hour]
            for _, cand, _ in selected:
                selected_reviews += 1
                seen_context_label_ids |= cand.evidence_ids & context_positives
                in_window_hits = cand.evidence_ids & in_window_positives
                if in_window_hits:
                    reviews_with_label += 1
                    hit_in_window_ids |= in_window_hits
                elif sample_false_case is None:
                    sample_false_case = cand.case_id

        missed_transfer_ids = sorted(in_window_positives - hit_in_window_ids)
        sample_miss_tid = missed_transfer_ids[0] if missed_transfer_ids else None

        transfer_coverage = MetricRatio.from_counts(
            len(hit_in_window_ids),
            len(in_window_positives),
            note=None if in_window_positives else "Zero positive-labeled transfers in scored window.",
        )
        reviews_with_labeled = MetricRatio.from_counts(
            reviews_with_label,
            selected_reviews,
            note=None if selected_reviews > 0 else "No reviews selected within budget.",
        )

        has_empty_denom = any(
            r.status == "unavailable_empty_denominator"
            for r in (transfer_coverage, reviews_with_labeled)
        )
        acceptance_status = _derive_method_acceptance(
            output=output, has_empty_denominator=has_empty_denom
        )
        if acceptance_status != "complete":
            any_incomplete = True

        model_available = output.model_available
        if output.requested_method == "model" and model_available is None:
            model_available = (not output.fallback_used) and (output.actual_method == "model")

        results.append(
            IbmMethodResult(
                requested_method=output.requested_method,
                actual_method=output.actual_method,
                fallback_used=output.fallback_used,
                fallback_reason=output.fallback_reason,
                model_available=model_available,
                model_version=output.model_version,
                feature_version=output.feature_version,
                acceptance_status=acceptance_status,
                runtime_ms=runtime_ms,
                candidate_count=len(validated_candidates),
                selected_reviews=selected_reviews,
                distinct_labeled_transfers_hit=len(hit_in_window_ids),
                in_window_labeled_transfers_total=len(in_window_positives),
                excluded_context_labeled_transfers_seen=len(seen_context_label_ids),
                transfer_coverage=transfer_coverage,
                reviews_with_labeled_evidence=reviews_with_labeled,
                sample_miss_transfer_id=sample_miss_tid,
                sample_false_alert_case_id=sample_false_case,
                warnings=tuple(method_warnings),
            )
        )

    total_runtime_ms = max(0.0, (time.perf_counter_ns() - t_total_start) / 1_000_000.0)
    status: EvaluationStatus = "incomplete" if any_incomplete else "complete"

    return EvaluationReport(
        schema_version=SCHEMA_VERSION,
        evaluation_id=evaluation_id,
        run_id=run_id,
        dataset_scope="ibm_transfer_coverage",
        split=split,
        is_synthetic=is_synthetic or answer_key.is_synthetic,
        source=source,
        generated_at=generated_at or datetime.now(timezone.utc),
        as_of=eval_as_of,
        window_start=w_start,
        window_end=w_end,
        context_start=c_start,
        context_end=c_end,
        window_extended=window_extended,
        extension_days=extension_days,
        extension_reason=extension_reason,
        review_budget_per_hour=review_budget_per_hour,
        budget_override_used=budget_override_used,
        tie_break_rule=TIE_BREAK_RULE,
        candidate_pool_sha256=pool_sha256,
        candidate_count=len(validated_candidates),
        evaluated_hours_utc=tuple(_iter_hour_labels(w_start, w_end, validated_candidates)),
        source_metadata=dict(source_metadata or {}),
        answer_key_sha256=key_sha256,
        status=status,
        acceptance_notes=tuple(acceptance_notes),
        warnings=tuple(report_warnings),
        exclusions=tuple(exclusions),
        limitations=tuple(limitations),
        methods=tuple(results),
        total_runtime_ms=total_runtime_ms,
    )


if __name__ == "__main__":
    from .cli import main

    raise SystemExit(main())
