"""Versioned, pure-stdlib data models for FreezeFrame independent evaluation (SRS EV-01..EV-04).

All models are frozen dataclasses with strict validation, UTC timestamp enforcement,
exact integer numerator/denominator accounting, and ``allow_nan=False`` JSON serialization.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from .errors import AnswerKeyLeakageError, EvaluationConfigError, EvaluationIntegrityError

SCHEMA_VERSION = "evaluation-v1"
DEFAULT_REVIEW_BUDGET_PER_HOUR = 5
TIE_BREAK_RULE = "score_desc,first_alert_at_asc,case_id_asc"
CANONICAL_METHODS: tuple[str, ...] = ("sender_count", "rules", "model")

DatasetScope = Literal["custom_case_ranking", "ibm_transfer_coverage"]
MethodName = Literal["sender_count", "rules", "model"]
MetricStatus = Literal["ok", "unavailable_empty_denominator"]
EvaluationStatus = Literal["complete", "incomplete", "blocked"]
MethodAcceptanceStatus = Literal[
    "complete",
    "incomplete_model_fallback",
    "incomplete_empty_denominator",
    "incomplete_blocked_dataset",
]
ReviewOutcome = Literal["new_credit", "duplicate_credit", "false_positive"]
SplitName = Literal["dev", "validation", "holdout", "synthetic_fixture"]

# Keys forbidden inside candidate metadata or feature dicts passed to rankers (SRS DET-03 / EV-01).
PROHIBITED_CANDIDATE_KEYS: frozenset[str] = frozenset(
    {
        "is_laundering",
        "laundering_flag",
        "label",
        "labels",
        "y_true",
        "target",
        "ring_id",
        "planted_ring_id",
        "is_planted",
        "answer",
        "answer_key",
        "ground_truth",
        "scenario_name",
        "scenario_id",
        "pattern_id",
        "pattern_type",
        "complaint_outcome",
        "future_events",
        "future_transfers",
        "account_label",
        "is_mule",
    }
)
PROHIBITED_CANDIDATE_PREFIXES: tuple[str, ...] = ("future_", "target_", "oracle_")


def ensure_utc(value: datetime | str, *, field_name: str = "timestamp") -> datetime:
    """Parse or validate a timezone-aware timestamp and normalize it to UTC."""
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            raise EvaluationIntegrityError(f"{field_name} must be a non-empty ISO-8601 timestamp.")
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError as exc:
            raise EvaluationIntegrityError(f"Invalid ISO-8601 {field_name}: {value!r}") from exc
    elif isinstance(value, datetime):
        dt = value
    else:
        raise EvaluationIntegrityError(f"{field_name} must be datetime or ISO-8601 string.")

    if dt.tzinfo is None or dt.utcoffset() is None:
        raise EvaluationIntegrityError(
            f"{field_name} must include an explicit timezone offset (naive timestamp rejected): {dt!r}"
        )
    return dt.astimezone(timezone.utc)


def format_utc(dt: datetime) -> str:
    """Format a UTC datetime canonically with trailing 'Z'."""
    utc_dt = ensure_utc(dt)
    return utc_dt.isoformat().replace("+00:00", "Z")


def utc_hour_bucket(dt: datetime) -> datetime:
    """Truncate a timezone-aware timestamp to the start of its UTC hour."""
    utc_dt = ensure_utc(dt)
    return utc_dt.replace(minute=0, second=0, microsecond=0)


def validate_no_prohibited_keys(mapping: dict[str, Any] | None, *, context: str) -> None:
    """Recursively reject answer-key / label / future-event fields inside ranker inputs."""
    if not mapping:
        return
    stack: list[tuple[str, Any]] = [(context, mapping)]
    while stack:
        prefix, current = stack.pop()
        if isinstance(current, dict):
            for key, val in current.items():
                norm_key = str(key).strip().lower()
                if norm_key in PROHIBITED_CANDIDATE_KEYS or norm_key.startswith(
                    PROHIBITED_CANDIDATE_PREFIXES
                ):
                    raise AnswerKeyLeakageError(
                        f"Prohibited answer-key/label field {key!r} detected in {prefix}."
                    )
                if isinstance(val, (dict, list, tuple)):
                    stack.append((f"{prefix}.{key}", val))
        elif isinstance(current, (list, tuple)):
            for idx, item in enumerate(current):
                if isinstance(item, (dict, list, tuple)):
                    stack.append((f"{prefix}[{idx}]", item))


def _check_non_negative_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise EvaluationIntegrityError(f"{name} must be a non-negative integer, got {value!r}.")
    return value


def _check_finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise EvaluationIntegrityError(f"{name} must be a finite number, got {value!r}.")
    fval = float(value)
    if not math.isfinite(fval):
        raise EvaluationIntegrityError(f"{name} must be finite (no NaN/Inf), got {value!r}.")
    return fval


def _check_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise EvaluationIntegrityError(f"{name} must be a non-empty string, got {value!r}.")
    return value


@dataclass(frozen=True)
class MetricRatio:
    """Exact count/denominator metric with explicit empty-denominator status (never silent 0.0 or NaN)."""

    numerator: int
    denominator: int
    value: float | None
    status: MetricStatus
    note: str | None = None

    def __post_init__(self) -> None:
        _check_non_negative_int(self.numerator, "numerator")
        _check_non_negative_int(self.denominator, "denominator")
        if self.denominator == 0:
            if self.numerator != 0:
                raise EvaluationIntegrityError(
                    f"MetricRatio cannot have numerator={self.numerator} when denominator=0."
                )
            if self.value is not None:
                raise EvaluationIntegrityError(
                    "MetricRatio value must be None when denominator=0 (never silent 0.0 or NaN)."
                )
            if self.status != "unavailable_empty_denominator":
                raise EvaluationIntegrityError(
                    "MetricRatio status must be 'unavailable_empty_denominator' when denominator=0."
                )
        else:
            if self.numerator > self.denominator:
                raise EvaluationIntegrityError(
                    f"MetricRatio numerator ({self.numerator}) cannot exceed denominator ({self.denominator})."
                )
            if self.value is None:
                raise EvaluationIntegrityError("MetricRatio value must be numeric when denominator > 0.")
            _check_finite_number(self.value, "value")
            if self.status != "ok":
                raise EvaluationIntegrityError("MetricRatio status must be 'ok' when denominator > 0.")

    @classmethod
    def from_counts(cls, numerator: int, denominator: int, *, note: str | None = None) -> MetricRatio:
        _check_non_negative_int(numerator, "numerator")
        _check_non_negative_int(denominator, "denominator")
        if denominator == 0:
            return cls(
                numerator=0,
                denominator=0,
                value=None,
                status="unavailable_empty_denominator",
                note=note or "Unavailable: zero denominator.",
            )
        return cls(
            numerator=numerator,
            denominator=denominator,
            value=numerator / denominator,
            status="ok",
            note=note,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "numerator": self.numerator,
            "denominator": self.denominator,
            "value": self.value,
            "status": self.status,
            "note": self.note,
        }


@dataclass(frozen=True)
class EvaluationCandidate:
    """Label-free candidate case presented identically to every ranking method."""

    case_id: str
    first_alert_at: datetime
    anchor_accounts: tuple[str, ...]
    core_accounts: frozenset[str]
    evidence_ids: frozenset[str]
    features: dict[str, Any] = field(default_factory=dict)
    evidence_available_at: dict[str, datetime] = field(default_factory=dict)
    source_metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _check_non_empty_str(self.case_id, "case_id")
        utc_alert = ensure_utc(self.first_alert_at, field_name="first_alert_at")
        object.__setattr__(self, "first_alert_at", utc_alert)
        object.__setattr__(self, "anchor_accounts", tuple(str(a) for a in self.anchor_accounts))
        object.__setattr__(self, "core_accounts", frozenset(str(a) for a in self.core_accounts))
        object.__setattr__(self, "evidence_ids", frozenset(str(t) for t in self.evidence_ids))

        norm_avail: dict[str, datetime] = {}
        for tid, ts in self.evidence_available_at.items():
            norm_avail[str(tid)] = ensure_utc(ts, field_name=f"evidence_available_at[{tid}]")
        object.__setattr__(self, "evidence_available_at", norm_avail)

        # Enforce zero answer-key leakage in ranker-visible dicts.
        validate_no_prohibited_keys(self.features, context=f"candidate[{self.case_id}].features")
        validate_no_prohibited_keys(
            self.source_metadata, context=f"candidate[{self.case_id}].source_metadata"
        )

    @property
    def hour_bucket(self) -> datetime:
        """UTC hour in which this case first opened (SRS EV-02)."""
        return utc_hour_bucket(self.first_alert_at)

    def to_label_free_dict(self) -> dict[str, Any]:
        """Deterministic label-free representation used for hashing and external ranker calls."""
        return {
            "case_id": self.case_id,
            "first_alert_at": format_utc(self.first_alert_at),
            "anchor_accounts": sorted(self.anchor_accounts),
            "core_accounts": sorted(self.core_accounts),
            "evidence_ids": sorted(self.evidence_ids),
            "features": dict(sorted(self.features.items())),
            "evidence_available_at": {
                k: format_utc(v) for k, v in sorted(self.evidence_available_at.items())
            },
            "source_metadata": dict(sorted(self.source_metadata.items())),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvaluationCandidate:
        validate_no_prohibited_keys(data, context="candidate_input")
        return cls(
            case_id=data["case_id"],
            first_alert_at=ensure_utc(data["first_alert_at"], field_name="first_alert_at"),
            anchor_accounts=tuple(data.get("anchor_accounts", ())),
            core_accounts=frozenset(data.get("core_accounts", ())),
            evidence_ids=frozenset(data.get("evidence_ids", ())),
            features=dict(data.get("features", {})),
            evidence_available_at={
                k: ensure_utc(v, field_name=f"evidence_available_at[{k}]")
                for k, v in data.get("evidence_available_at", {}).items()
            },
            source_metadata=dict(data.get("source_metadata", {})),
        )


@dataclass(frozen=True)
class PlantedRing:
    """Held-out ground-truth planted network for custom case-ranking scoring (EV-03).

    Never passed to detectors or rankers.
    """

    ring_id: str
    core_accounts: frozenset[str]
    marked_transfer_ids: frozenset[str]
    pattern_type: str | None = None

    def __post_init__(self) -> None:
        _check_non_empty_str(self.ring_id, "ring_id")
        object.__setattr__(self, "core_accounts", frozenset(str(a) for a in self.core_accounts))
        object.__setattr__(
            self, "marked_transfer_ids", frozenset(str(t) for t in self.marked_transfer_ids)
        )
        if not self.core_accounts:
            raise EvaluationIntegrityError(
                f"PlantedRing {self.ring_id!r} must define non-empty core_accounts."
            )
        if not self.marked_transfer_ids:
            raise EvaluationIntegrityError(
                f"PlantedRing {self.ring_id!r} must define non-empty marked_transfer_ids."
            )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlantedRing:
        return cls(
            ring_id=data["ring_id"],
            core_accounts=frozenset(data["core_accounts"]),
            marked_transfer_ids=frozenset(data["marked_transfer_ids"]),
            pattern_type=data.get("pattern_type"),
        )


@dataclass(frozen=True)
class LegitimateControlHour:
    """A legitimate control UTC hour (merchant, payroll, refund, household) with no planted ring."""

    hour_utc: datetime
    control_type: str = "merchant"
    control_id: str | None = None

    def __post_init__(self) -> None:
        utc_hour = utc_hour_bucket(ensure_utc(self.hour_utc, field_name="hour_utc"))
        object.__setattr__(self, "hour_utc", utc_hour)
        _check_non_empty_str(self.control_type, "control_type")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LegitimateControlHour:
        return cls(
            hour_utc=ensure_utc(data["hour_utc"], field_name="hour_utc"),
            control_type=data.get("control_type", "merchant"),
            control_id=data.get("control_id"),
        )


@dataclass(frozen=True)
class CustomAnswerKey:
    """Evaluation-only ground truth for custom case ranking (SRS EV-01 / EV-03)."""

    answer_key_id: str
    planted_rings: tuple[PlantedRing, ...]
    legitimate_hours: tuple[LegitimateControlHour, ...]
    is_synthetic: bool = False

    def __post_init__(self) -> None:
        _check_non_empty_str(self.answer_key_id, "answer_key_id")
        ring_ids = [r.ring_id for r in self.planted_rings]
        if len(ring_ids) != len(set(ring_ids)):
            raise EvaluationIntegrityError("Duplicate ring_id in CustomAnswerKey.")
        hours = [h.hour_utc for h in self.legitimate_hours]
        if len(hours) != len(set(hours)):
            raise EvaluationIntegrityError("Duplicate hour_utc in CustomAnswerKey.legitimate_hours.")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> CustomAnswerKey:
        return cls(
            answer_key_id=data.get("answer_key_id", "custom-key"),
            planted_rings=tuple(PlantedRing.from_dict(r) for r in data.get("planted_rings", ())),
            legitimate_hours=tuple(
                LegitimateControlHour.from_dict(h) for h in data.get("legitimate_hours", ())
            ),
            is_synthetic=bool(data.get("is_synthetic", False)),
        )


@dataclass(frozen=True)
class IbmLabeledTransfer:
    """Evaluation-only positive-labeled IBM transfer record (SRS EV-04)."""

    transfer_id: str
    available_at: datetime
    is_positive: bool = True

    def __post_init__(self) -> None:
        _check_non_empty_str(self.transfer_id, "transfer_id")
        object.__setattr__(
            self, "available_at", ensure_utc(self.available_at, field_name="available_at")
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IbmLabeledTransfer:
        return cls(
            transfer_id=data["transfer_id"],
            available_at=ensure_utc(data["available_at"], field_name="available_at"),
            is_positive=bool(data.get("is_positive", True)),
        )


@dataclass(frozen=True)
class IbmAnswerKey:
    """Evaluation-only labeled transfers for IBM transfer-coverage evaluation (SRS EV-04)."""

    answer_key_id: str
    labeled_transfers: tuple[IbmLabeledTransfer, ...]
    is_synthetic: bool = False

    def __post_init__(self) -> None:
        _check_non_empty_str(self.answer_key_id, "answer_key_id")
        tids = [t.transfer_id for t in self.labeled_transfers]
        if len(tids) != len(set(tids)):
            raise EvaluationIntegrityError("Duplicate transfer_id in IbmAnswerKey.")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IbmAnswerKey:
        return cls(
            answer_key_id=data.get("answer_key_id", "ibm-key"),
            labeled_transfers=tuple(
                IbmLabeledTransfer.from_dict(t) for t in data.get("labeled_transfers", ())
            ),
            is_synthetic=bool(data.get("is_synthetic", False)),
        )


@dataclass(frozen=True)
class RankedScore:
    """Single candidate score emitted by a ranker for a specific evaluation cutoff."""

    case_id: str
    score: float
    as_of: datetime
    first_alert_at: datetime | None = None

    def __post_init__(self) -> None:
        _check_non_empty_str(self.case_id, "case_id")
        object.__setattr__(self, "score", _check_finite_number(self.score, f"score[{self.case_id}]"))
        object.__setattr__(self, "as_of", ensure_utc(self.as_of, field_name="as_of"))
        if self.first_alert_at is not None:
            object.__setattr__(
                self, "first_alert_at", ensure_utc(self.first_alert_at, field_name="first_alert_at")
            )


@dataclass(frozen=True)
class MethodRankingOutput:
    """Frozen output returned by a single ranking method (including honest fallback metadata)."""

    requested_method: MethodName
    actual_method: MethodName
    scores: tuple[RankedScore, ...]
    as_of: datetime
    candidate_pool_sha256: str | None = None
    model_version: str | None = None
    feature_version: str | None = None
    model_available: bool | None = None
    fallback_used: bool = False
    fallback_reason: str | None = None
    runtime_ms: float | None = None
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.requested_method not in CANONICAL_METHODS:
            raise EvaluationConfigError(f"Unsupported requested_method: {self.requested_method!r}")
        if self.actual_method not in CANONICAL_METHODS:
            raise EvaluationConfigError(f"Unsupported actual_method: {self.actual_method!r}")
        object.__setattr__(self, "as_of", ensure_utc(self.as_of, field_name="as_of"))
        if self.fallback_used and not (self.fallback_reason and self.fallback_reason.strip()):
            raise EvaluationIntegrityError(
                "fallback_reason must be provided when fallback_used is True."
            )
        if self.requested_method != self.actual_method and not self.fallback_used:
            raise EvaluationIntegrityError(
                f"requested_method ({self.requested_method!r}) != actual_method "
                f"({self.actual_method!r}) requires fallback_used=True."
            )
        if self.runtime_ms is not None:
            val = _check_finite_number(self.runtime_ms, "runtime_ms")
            if val < 0.0:
                raise EvaluationIntegrityError(f"runtime_ms must be non-negative, got {val}.")
            object.__setattr__(self, "runtime_ms", val)


@dataclass(frozen=True)
class ReviewDecisionRecord:
    """Traceable scoring decision for one budgeted review slot."""

    hour_utc: str
    rank: int
    case_id: str
    score: float
    first_alert_at: str
    outcome: ReviewOutcome
    matched_ring_id: str | None = None
    jaccard_numerator: int | None = None
    jaccard_denominator: int | None = None
    matched_transfer_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "hour_utc": self.hour_utc,
            "rank": self.rank,
            "case_id": self.case_id,
            "score": self.score,
            "first_alert_at": self.first_alert_at,
            "outcome": self.outcome,
            "matched_ring_id": self.matched_ring_id,
            "jaccard_numerator": self.jaccard_numerator,
            "jaccard_denominator": self.jaccard_denominator,
            "matched_transfer_ids": list(self.matched_transfer_ids),
        }


@dataclass(frozen=True)
class SampleDiagnostic:
    """One concrete miss, false alert, or duplicate review for judge transparency (SRS EV-04)."""

    kind: Literal["miss", "false_alert", "duplicate_review"]
    identifier: str
    reason: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "identifier": self.identifier,
            "reason": self.reason,
            "details": self.details,
        }


@dataclass(frozen=True)
class CustomMethodResult:
    """Complete EV-02/EV-03 scoring result for one method on custom case ranking."""

    requested_method: MethodName
    actual_method: MethodName
    fallback_used: bool
    fallback_reason: str | None
    model_available: bool | None
    model_version: str | None
    feature_version: str | None
    acceptance_status: MethodAcceptanceStatus
    runtime_ms: float
    candidate_count: int
    selected_reviews: int
    reviews_with_new_credit: int
    duplicate_review_hits: int
    false_positive_reviews: int
    distinct_credited_rings: int
    planted_rings_total: int
    missed_planted_rings: int
    ring_recall: MetricRatio
    review_precision: MetricRatio
    duplicate_rate: MetricRatio
    false_positive_rate: MetricRatio
    legitimate_hours_flagged: MetricRatio
    legitimate_control_pass_rate: MetricRatio
    merchant_controls_flagged: MetricRatio
    merchant_control_pass_rate: MetricRatio
    unbudgeted_legitimate_hour_candidates: int
    credited_ring_ids: tuple[str, ...]
    missed_ring_ids: tuple[str, ...]
    flagged_legitimate_hours: tuple[str, ...]
    sample_miss: SampleDiagnostic | None
    sample_false_alert: SampleDiagnostic | None
    sample_duplicate_review: SampleDiagnostic | None
    decisions: tuple[ReviewDecisionRecord, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested_method": self.requested_method,
            "actual_method": self.actual_method,
            "fallback_used": self.fallback_used,
            "fallback_reason": self.fallback_reason,
            "model_available": self.model_available,
            "model_version": self.model_version,
            "feature_version": self.feature_version,
            "acceptance_status": self.acceptance_status,
            "runtime_ms": self.runtime_ms,
            "candidate_count": self.candidate_count,
            "selected_reviews": self.selected_reviews,
            "reviews_with_new_credit": self.reviews_with_new_credit,
            "duplicate_review_hits": self.duplicate_review_hits,
            "false_positive_reviews": self.false_positive_reviews,
            "distinct_credited_rings": self.distinct_credited_rings,
            "planted_rings_total": self.planted_rings_total,
            "missed_planted_rings": self.missed_planted_rings,
            "ring_recall": self.ring_recall.to_dict(),
            "review_precision": self.review_precision.to_dict(),
            "duplicate_rate": self.duplicate_rate.to_dict(),
            "false_positive_rate": self.false_positive_rate.to_dict(),
            "legitimate_hours_flagged": self.legitimate_hours_flagged.to_dict(),
            "legitimate_control_pass_rate": self.legitimate_control_pass_rate.to_dict(),
            "merchant_controls_flagged": self.merchant_controls_flagged.to_dict(),
            "merchant_control_pass_rate": self.merchant_control_pass_rate.to_dict(),
            "unbudgeted_legitimate_hour_candidates": self.unbudgeted_legitimate_hour_candidates,
            "credited_ring_ids": list(self.credited_ring_ids),
            "missed_ring_ids": list(self.missed_ring_ids),
            "flagged_legitimate_hours": list(self.flagged_legitimate_hours),
            "sample_miss": self.sample_miss.to_dict() if self.sample_miss else None,
            "sample_false_alert": (
                self.sample_false_alert.to_dict() if self.sample_false_alert else None
            ),
            "sample_duplicate_review": (
                self.sample_duplicate_review.to_dict() if self.sample_duplicate_review else None
            ),
            "decisions": [d.to_dict() for d in self.decisions],
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class IbmMethodResult:
    """Complete EV-04 transfer-coverage scoring result (strictly distinct from custom ring metrics)."""

    requested_method: MethodName
    actual_method: MethodName
    fallback_used: bool
    fallback_reason: str | None
    model_available: bool | None
    model_version: str | None
    feature_version: str | None
    acceptance_status: MethodAcceptanceStatus
    runtime_ms: float
    candidate_count: int
    selected_reviews: int
    distinct_labeled_transfers_hit: int
    in_window_labeled_transfers_total: int
    excluded_context_labeled_transfers_seen: int
    transfer_coverage: MetricRatio
    reviews_with_labeled_evidence: MetricRatio
    sample_miss_transfer_id: str | None
    sample_false_alert_case_id: str | None
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested_method": self.requested_method,
            "actual_method": self.actual_method,
            "fallback_used": self.fallback_used,
            "fallback_reason": self.fallback_reason,
            "model_available": self.model_available,
            "model_version": self.model_version,
            "feature_version": self.feature_version,
            "acceptance_status": self.acceptance_status,
            "runtime_ms": self.runtime_ms,
            "candidate_count": self.candidate_count,
            "selected_reviews": self.selected_reviews,
            "distinct_labeled_transfers_hit": self.distinct_labeled_transfers_hit,
            "in_window_labeled_transfers_total": self.in_window_labeled_transfers_total,
            "excluded_context_labeled_transfers_seen": self.excluded_context_labeled_transfers_seen,
            "transfer_coverage": self.transfer_coverage.to_dict(),
            "reviews_with_labeled_evidence": self.reviews_with_labeled_evidence.to_dict(),
            "sample_miss_transfer_id": self.sample_miss_transfer_id,
            "sample_false_alert_case_id": self.sample_false_alert_case_id,
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class EvaluationReport:
    """Versioned top-level JSON contract compatible with GET /api/v1/evaluations."""

    schema_version: str
    evaluation_id: str
    run_id: str
    dataset_scope: DatasetScope
    split: SplitName
    is_synthetic: bool
    source: str
    generated_at: datetime
    window_start: datetime
    window_end: datetime
    review_budget_per_hour: int
    budget_override_used: bool
    tie_break_rule: str
    candidate_pool_sha256: str
    candidate_count: int
    evaluated_hours_utc: tuple[str, ...]
    status: EvaluationStatus
    methods: tuple[CustomMethodResult | IbmMethodResult, ...]
    total_runtime_ms: float
    as_of: datetime | None = None
    answer_key_sha256: str | None = None
    context_start: datetime | None = None
    context_end: datetime | None = None
    window_extended: bool = False
    extension_days: int = 0
    extension_reason: str | None = None
    source_metadata: dict[str, Any] = field(default_factory=dict)
    acceptance_notes: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.dataset_scope == "custom_case_ranking":
            for m in self.methods:
                if not isinstance(m, CustomMethodResult):
                    raise EvaluationIntegrityError(
                        "custom_case_ranking report may only contain CustomMethodResult entries."
                    )
        elif self.dataset_scope == "ibm_transfer_coverage":
            for m in self.methods:
                if not isinstance(m, IbmMethodResult):
                    raise EvaluationIntegrityError(
                        "ibm_transfer_coverage report may only contain IbmMethodResult entries."
                    )
        else:
            raise EvaluationIntegrityError(f"Unsupported dataset_scope: {self.dataset_scope!r}")

        object.__setattr__(self, "generated_at", ensure_utc(self.generated_at, field_name="generated_at"))
        object.__setattr__(self, "window_start", ensure_utc(self.window_start, field_name="window_start"))
        object.__setattr__(self, "window_end", ensure_utc(self.window_end, field_name="window_end"))
        if self.window_end < self.window_start:
            raise EvaluationIntegrityError("window_end must not precede window_start.")
        if self.as_of is not None:
            object.__setattr__(self, "as_of", ensure_utc(self.as_of, field_name="as_of"))
        if self.context_start is not None:
            object.__setattr__(
                self, "context_start", ensure_utc(self.context_start, field_name="context_start")
            )
        if self.context_end is not None:
            object.__setattr__(
                self, "context_end", ensure_utc(self.context_end, field_name="context_end")
            )
        val = _check_finite_number(self.total_runtime_ms, "total_runtime_ms")
        if val < 0.0:
            raise EvaluationIntegrityError("total_runtime_ms must be non-negative.")
        object.__setattr__(self, "total_runtime_ms", val)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema_version": self.schema_version,
            "evaluation_id": self.evaluation_id,
            "run_id": self.run_id,
            "dataset_scope": self.dataset_scope,
            "split": self.split,
            "is_synthetic": self.is_synthetic,
            "source": self.source,
            "generated_at": format_utc(self.generated_at),
            "as_of": format_utc(self.as_of) if self.as_of else format_utc(self.window_end),
            "window_start": format_utc(self.window_start),
            "window_end": format_utc(self.window_end),
            "context_start": format_utc(self.context_start) if self.context_start else None,
            "context_end": format_utc(self.context_end) if self.context_end else None,
            "window_extended": self.window_extended,
            "extension_days": self.extension_days,
            "extension_reason": self.extension_reason,
            "review_budget_per_hour": self.review_budget_per_hour,
            "budget_override_used": self.budget_override_used,
            "tie_break_rule": self.tie_break_rule,
            "candidate_pool_sha256": self.candidate_pool_sha256,
            "candidate_count": self.candidate_count,
            "evaluated_hours_utc": list(self.evaluated_hours_utc),
            "source_metadata": dict(self.source_metadata),
            "answer_key_sha256": self.answer_key_sha256,
            "status": self.status,
            "acceptance_notes": list(self.acceptance_notes),
            "warnings": list(self.warnings),
            "exclusions": list(self.exclusions),
            "limitations": list(self.limitations),
            "methods": [m.to_dict() for m in self.methods],
            "total_runtime_ms": self.total_runtime_ms,
        }
        return payload

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialize strictly with allow_nan=False so NaN/Inf can never leak into JSON."""
        return json.dumps(self.to_dict(), indent=indent, allow_nan=False, sort_keys=False)
