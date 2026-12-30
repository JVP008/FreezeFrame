"""Read-only evaluation report endpoint serving validated evaluation-v1 JSON.

Supports locally configured, validated ``evaluation-v1`` reports via server environment
variables only (zero uploads, zero user-supplied query paths):

- ``FREEZEFRAME_EVALUATION_PATH``: path to a single ``evaluation-v1`` JSON report file.
- ``FREEZEFRAME_EVALUATIONS_DIR``: path to a directory containing ``*.json`` report files.

When neither environment variable is configured and no explicit ``run_id`` /
``evaluation_id`` filter is requested, returns the allowlisted local **synthetic** smoke
fixtures under ``evaluation/fixtures/`` (built through ``evaluation.runner``).

Never fabricates live benchmark scores, never serves a default synthetic fixture for an
explicit ``run_id`` / ``evaluation_id``, rejects contradictory fallback or invalid ratio
claims, strictly separates ``custom_case_ranking`` from ``ibm_transfer_coverage``, and
never leaks local filesystem paths in error responses.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from evaluation.cli import _parse_precomputed_outputs
from evaluation.errors import EvaluationError
from evaluation.runner import run_custom_evaluation, run_ibm_transfer_coverage_evaluation
from evaluation.schema import (
    CustomAnswerKey,
    EvaluationCandidate,
    EvaluationReport,
    IbmAnswerKey,
    ensure_utc,
)

router = APIRouter(prefix="/api/v1", tags=["evaluations"])

DatasetScope = Literal["custom_case_ranking", "ibm_transfer_coverage"]

REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES_DIR = REPO_ROOT / "evaluation" / "fixtures"

ENV_EVALUATION_PATH = "FREEZEFRAME_EVALUATION_PATH"
ENV_EVALUATIONS_DIR = "FREEZEFRAME_EVALUATIONS_DIR"

_VALID_SCOPES = frozenset({"custom_case_ranking", "ibm_transfer_coverage"})
_VALID_SPLITS = frozenset({"dev", "validation", "holdout", "synthetic_fixture"})
_VALID_STATUSES = frozenset({"complete", "incomplete", "blocked"})
_VALID_METHODS = frozenset({"sender_count", "rules", "model"})

_CUSTOM_REQUIRED_RATIOS = ("ring_recall", "review_precision", "legitimate_hours_flagged")
_CUSTOM_ALL_RATIOS = (
    "ring_recall",
    "review_precision",
    "duplicate_rate",
    "false_positive_rate",
    "legitimate_hours_flagged",
    "legitimate_control_pass_rate",
    "merchant_controls_flagged",
    "merchant_control_pass_rate",
)
_CUSTOM_FORBIDDEN_KEYS = frozenset({"transfer_coverage", "reviews_with_labeled_evidence"})

_IBM_REQUIRED_RATIOS = ("transfer_coverage", "reviews_with_labeled_evidence")
_IBM_ALL_RATIOS = ("transfer_coverage", "reviews_with_labeled_evidence")
_IBM_FORBIDDEN_KEYS = frozenset(
    {
        "ring_recall",
        "review_precision",
        "planted_rings_total",
        "credited_ring_ids",
        "merchant_controls_flagged",
    }
)

# Allowlisted local synthetic fixtures. Arbitrary paths are never accepted.
_SYNTHETIC_FIXTURE_PATHS: dict[DatasetScope, Path] = {
    "custom_case_ranking": FIXTURES_DIR / "synthetic_custom_at05.json",
    "ibm_transfer_coverage": FIXTURES_DIR / "synthetic_ibm_smoke.json",
}

# Deterministic in-memory cache keyed by (kind, path, mtime_ns, size).
_REPORT_CACHE: dict[tuple[str, str, int, int], dict[str, Any]] = {}


class EvaluationUnavailableResponse(BaseModel):
    """Explicit 404 body returned when no matching valid evaluation artifact exists."""

    model_config = ConfigDict(extra="forbid")

    detail: str
    available: Literal[False] = False


class _ReportValidationError(ValueError):
    """Internal validation failure (messages are never exposed with local paths)."""


def clear_evaluation_cache() -> None:
    """Clear the in-memory report cache (primarily for tests)."""
    _REPORT_CACHE.clear()


def _unavailable_response(detail: str) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={"detail": detail, "available": False},
    )


def _reject_non_finite_constant(token: str) -> Any:
    raise _ReportValidationError(f"Non-finite JSON constant rejected: {token}")


def _parse_strict_json(raw_text: str) -> Any:
    try:
        data = json.loads(raw_text, parse_constant=_reject_non_finite_constant)
    except (ValueError, TypeError) as exc:
        raise _ReportValidationError("Malformed or non-finite JSON.") from exc
    try:
        json.dumps(data, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise _ReportValidationError("Payload is not strict finite JSON.") from exc
    return data


def _require_non_empty_str(obj: dict[str, Any], key: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise _ReportValidationError(f"Field '{key}' must be a non-empty string.")
    return value


def _require_bool(obj: dict[str, Any], key: str) -> bool:
    value = obj.get(key)
    if not isinstance(value, bool):
        raise _ReportValidationError(f"Field '{key}' must be a strict boolean.")
    return value


def _require_non_negative_int(obj: dict[str, Any], key: str) -> int:
    value = obj.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _ReportValidationError(f"Field '{key}' must be a non-negative integer.")
    return value


def _require_str_list(obj: dict[str, Any], key: str) -> list[str]:
    value = obj.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _ReportValidationError(f"Field '{key}' must be a list of strings.")
    return value


def _validate_metric_ratio(ratio: Any, *, field_name: str) -> None:
    if not isinstance(ratio, dict):
        raise _ReportValidationError(f"Metric ratio '{field_name}' must be an object.")
    numerator = _require_non_negative_int(ratio, "numerator")
    denominator = _require_non_negative_int(ratio, "denominator")
    value = ratio.get("value")
    status = ratio.get("status")

    if "value" not in ratio:
        raise _ReportValidationError("A metric ratio must include its value.")
    if denominator == 0:
        if numerator != 0:
            raise _ReportValidationError(
                f"Metric ratio '{field_name}' cannot have non-zero numerator with zero denominator."
            )
        if value is not None:
            raise _ReportValidationError(
                f"Metric ratio '{field_name}' value must be null when denominator is 0."
            )
        if status != "unavailable_empty_denominator":
            raise _ReportValidationError(
                f"Metric ratio '{field_name}' status must be 'unavailable_empty_denominator' when denominator is 0."
            )
    else:
        if numerator > denominator:
            raise _ReportValidationError(
                f"Metric ratio '{field_name}' numerator cannot exceed denominator."
            )
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise _ReportValidationError(
                f"Metric ratio '{field_name}' value must be a finite number when denominator > 0."
            )
        fval = float(value)
        if not math.isfinite(fval):
            raise _ReportValidationError(f"Metric ratio '{field_name}' value must be finite.")
        expected = numerator / denominator
        if not math.isclose(fval, expected, rel_tol=0.0, abs_tol=1e-9):
            raise _ReportValidationError(
                f"Metric ratio '{field_name}' value does not match numerator/denominator."
            )
        if status != "ok":
            raise _ReportValidationError(
                f"Metric ratio '{field_name}' status must be 'ok' when denominator > 0."
            )


def _validate_method_entry(method: Any, *, scope: str) -> None:
    if not isinstance(method, dict):
        raise _ReportValidationError("Each method entry must be an object.")

    requested = _require_non_empty_str(method, "requested_method")
    actual = _require_non_empty_str(method, "actual_method")
    if requested not in _VALID_METHODS or actual not in _VALID_METHODS:
        raise _ReportValidationError("Method name must be sender_count, rules, or model.")

    model_version = method.get("model_version")
    if model_version is not None and (not isinstance(model_version, str) or not model_version.strip()):
        raise _ReportValidationError("Field 'model_version' must be a non-empty string or null.")

    fallback_used = _require_bool(method, "fallback_used")
    model_available = method.get("model_available")
    if model_available is not None and not isinstance(model_available, bool):
        raise _ReportValidationError("Field 'model_available' must be a strict boolean or null.")

    # Reject contradictory fallback / trained-model claims.
    if requested != actual and not fallback_used:
        raise _ReportValidationError(
            "Contradictory fallback claim: requested_method != actual_method with fallback_used=false."
        )
    if actual == "model" and model_available is False:
        raise _ReportValidationError(
            "Contradictory model claim: actual_method='model' with model_available=false."
        )
    if requested == "model" and fallback_used and actual == "model":
        raise _ReportValidationError(
            "Contradictory fallback claim: fallback_used=true cannot report actual_method='model'."
        )
    if fallback_used:
        fallback_reason = method.get("fallback_reason")
        if not isinstance(fallback_reason, str) or not fallback_reason.strip():
            raise _ReportValidationError("fallback_reason is required when fallback_used=true.")
        if requested == "model" and method.get("acceptance_status") == "complete":
            raise _ReportValidationError(
                "Contradictory acceptance claim: model fallback cannot have acceptance_status='complete'."
            )

    runtime_ms = method.get("runtime_ms")
    if runtime_ms is not None:
        if isinstance(runtime_ms, bool) or not isinstance(runtime_ms, (int, float)):
            raise _ReportValidationError("runtime_ms must be a finite non-negative number.")
        if not math.isfinite(float(runtime_ms)) or float(runtime_ms) < 0.0:
            raise _ReportValidationError("runtime_ms must be a finite non-negative number.")

    if scope == "custom_case_ranking":
        for forbidden in _CUSTOM_FORBIDDEN_KEYS:
            if forbidden in method:
                raise _ReportValidationError(f"IBM metric '{forbidden}' forbidden in custom scope.")
        for req_ratio in _CUSTOM_REQUIRED_RATIOS:
            if req_ratio not in method:
                raise _ReportValidationError(f"Missing required custom ratio '{req_ratio}'.")
        for ratio_key in _CUSTOM_ALL_RATIOS:
            if ratio_key in method:
                _validate_metric_ratio(method[ratio_key], field_name=ratio_key)
    else:
        for forbidden in _IBM_FORBIDDEN_KEYS:
            if forbidden in method:
                raise _ReportValidationError(f"Custom metric '{forbidden}' forbidden in IBM scope.")
        for req_ratio in _IBM_REQUIRED_RATIOS:
            if req_ratio not in method:
                raise _ReportValidationError(f"Missing required IBM ratio '{req_ratio}'.")
        for ratio_key in _IBM_ALL_RATIOS:
            if ratio_key in method:
                _validate_metric_ratio(method[ratio_key], field_name=ratio_key)


def _check_counts(method: dict[str, Any], scope: str, candidates: int) -> None:
    """Cross-check raw counts with the ratios used by the explorer."""
    def matches(key: str, expected: int) -> None:
        if key in method and _require_non_negative_int(method, key) != expected:
            raise _ReportValidationError(f"Inconsistent count: {key}")

    matches("candidate_count", candidates)
    custom = scope == "custom_case_ranking"
    precision = method["review_precision" if custom else "reviews_with_labeled_evidence"]
    selected = precision["denominator"]
    matches("selected_reviews", selected)
    if selected > candidates:
        raise _ReportValidationError("More reviews than candidates.")

    if not custom:
        coverage = method["transfer_coverage"]
        matches("distinct_labeled_transfers_hit", coverage["numerator"])
        matches("in_window_labeled_transfers_total", coverage["denominator"])
        return

    recall = method["ring_recall"]
    credited = recall["numerator"]
    if credited != precision["numerator"]:
        raise _ReportValidationError("Ring credit must match newly credited reviews.")
    matches("reviews_with_new_credit", credited)
    matches("distinct_credited_rings", credited)
    matches("planted_rings_total", recall["denominator"])
    matches("missed_planted_rings", recall["denominator"] - credited)
    for ratio, count in (("duplicate_rate", "duplicate_review_hits"),
                         ("false_positive_rate", "false_positive_reviews")):
        if ratio in method:
            if method[ratio]["denominator"] != selected:
                raise _ReportValidationError("Review denominators must match.")
            matches(count, method[ratio]["numerator"])
    for flagged, passed in (("legitimate_hours_flagged", "legitimate_control_pass_rate"),
                            ("merchant_controls_flagged", "merchant_control_pass_rate")):
        if passed in method:
            a, b = method.get(flagged), method[passed]
            if (not a or a["denominator"] != b["denominator"]
                    or a["numerator"] + b["numerator"] != a["denominator"]):
                raise _ReportValidationError("Control totals do not reconcile.")


def _aggregate_response(report: dict[str, Any]) -> dict[str, Any]:
    """Keep private answer keys, example IDs, decisions and local metadata off the wire."""
    public = {key: report[key] for key in (
        "schema_version", "evaluation_id", "run_id", "dataset_scope", "split",
        "is_synthetic", "source", "generated_at", "as_of", "window_start", "window_end",
        "context_start", "context_end", "window_extended", "extension_days", "extension_reason",
        "review_budget_per_hour", "budget_override_used", "tie_break_rule", "candidate_count",
        "candidate_pool_sha256", "answer_key_sha256", "evaluated_hours_utc", "status",
        "warnings", "exclusions", "limitations", "total_runtime_ms",
    ) if key in report}
    custom = report["dataset_scope"] == "custom_case_ranking"
    counts = (
        "reviews_with_new_credit", "duplicate_review_hits", "false_positive_reviews",
        "distinct_credited_rings", "planted_rings_total", "missed_planted_rings",
    ) if custom else (
        "distinct_labeled_transfers_hit", "in_window_labeled_transfers_total",
        "excluded_context_labeled_transfers_seen",
    )
    # Only the documented list fields contain collections. An object in a
    # text/count slot must never become a second way to publish a sidecar.
    for key, value in public.items():
        if key in {"evaluated_hours_utc", "warnings", "exclusions", "limitations"}:
            _require_str_list(public, key)
        elif isinstance(value, (dict, list)):
            raise _ReportValidationError("Unexpected structured report field.")
    public["methods"] = []
    for method in report["methods"]:
        item = {key: method[key] for key in (
            "requested_method", "actual_method", "fallback_used", "fallback_reason",
            "model_available", "model_version", "feature_version", "acceptance_status",
            "runtime_ms", "candidate_count", "selected_reviews", "warnings", *counts,
        ) if key in method}
        for key, value in item.items():
            if key == "warnings":
                _require_str_list(item, key)
            elif isinstance(value, (dict, list)):
                raise _ReportValidationError("Unexpected structured method field.")
        for key in (_CUSTOM_ALL_RATIOS if custom else _IBM_ALL_RATIOS):
            if key in method:
                item[key] = {k: method[key][k] for k in ("numerator", "denominator", "status", "value")}
        public["methods"].append(item)
    return public


def validate_evaluation_payload(payload: Any) -> dict[str, Any]:
    """Validate an ``evaluation-v1`` JSON report strictly before serving."""
    if not isinstance(payload, dict):
        raise _ReportValidationError("Evaluation payload must be a JSON object.")

    if payload.get("schema_version") != "evaluation-v1":
        raise _ReportValidationError("schema_version must equal 'evaluation-v1'.")

    scope = _require_non_empty_str(payload, "dataset_scope")
    if scope not in _VALID_SCOPES:
        raise _ReportValidationError("dataset_scope must be custom_case_ranking or ibm_transfer_coverage.")

    _require_non_empty_str(payload, "evaluation_id")
    _require_non_empty_str(payload, "run_id")
    source = _require_non_empty_str(payload, "source")
    for field in ("generated_at", "window_start", "window_end"):
        ensure_utc(_require_non_empty_str(payload, field), field_name=field)
    if ensure_utc(payload["window_start"]) >= ensure_utc(payload["window_end"]):
        raise _ReportValidationError("Evaluation window must have positive duration.")
    candidates = _require_non_negative_int(payload, "candidate_count")

    split = _require_non_empty_str(payload, "split")
    if split not in _VALID_SPLITS:
        raise _ReportValidationError("Invalid split value.")

    status = _require_non_empty_str(payload, "status")
    if status not in _VALID_STATUSES:
        raise _ReportValidationError("Invalid status value.")

    is_synthetic = _require_bool(payload, "is_synthetic")
    if not is_synthetic and (split == "synthetic_fixture" or source == "synthetic_fixture"):
        raise _ReportValidationError("A synthetic fixture must be labeled as synthetic.")
    if is_synthetic and split == "holdout":
        raise _ReportValidationError("Synthetic report cannot declare split='holdout'.")

    budget = payload.get("review_budget_per_hour")
    if isinstance(budget, bool) or not isinstance(budget, int) or budget <= 0:
        raise _ReportValidationError("review_budget_per_hour must be a positive integer.")

    if budget > 5 and payload.get("budget_override_used") is not True:
        raise _ReportValidationError("A nonstandard review budget requires an explicit override.")
    _require_str_list(payload, "exclusions")
    _require_str_list(payload, "limitations")

    total_runtime = payload.get("total_runtime_ms")
    if total_runtime is not None:
        if isinstance(total_runtime, bool) or not isinstance(total_runtime, (int, float)):
            raise _ReportValidationError("total_runtime_ms must be a finite non-negative number.")
        if not math.isfinite(float(total_runtime)) or float(total_runtime) < 0.0:
            raise _ReportValidationError("total_runtime_ms must be a finite non-negative number.")

    methods = payload.get("methods")
    if not isinstance(methods, list) or not methods:
        raise _ReportValidationError("Field 'methods' must be a non-empty list.")
    seen = set()
    for method in methods:
        _validate_method_entry(method, scope=scope)
        _check_counts(method, scope, candidates)
        requested, actual = method["requested_method"], method["actual_method"]
        if requested in seen:
            raise _ReportValidationError("Duplicate requested method.")
        seen.add(requested)
        if method["fallback_used"] and (requested, actual) != ("model", "rules"):
            raise _ReportValidationError("Only a model request may fall back to rules.")
        if actual == "model":
            _require_non_empty_str(method, "model_version")
            if method.get("model_available") is not True:
                raise _ReportValidationError("A trained result must include model availability.")
        if status == "complete" and (
            method["fallback_used"] or method.get("acceptance_status") != "complete"
        ):
            raise _ReportValidationError("Incomplete comparison cannot claim completion.")

    # Confirm the entire object re-serializes cleanly without NaN/Infinity.
    try:
        json.dumps(payload, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise _ReportValidationError("Payload contains non-finite values.") from exc

    return _aggregate_response(payload)


def _build_fixture_report(scope: DatasetScope, fixture_path: Path) -> EvaluationReport:
    raw = _parse_strict_json(fixture_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise EvaluationError("Expected JSON object in fixture.")

    candidates_data = raw["candidates_payload"]
    answer_key_data = raw["answer_key_payload"]
    rankings_data = raw["rankings_payload"]

    candidates = [EvaluationCandidate.from_dict(c) for c in candidates_data["candidates"]]
    precomputed = _parse_precomputed_outputs(rankings_data)
    methods = tuple(precomputed.keys())
    run_id = candidates_data["run_id"]
    evaluation_id = candidates_data.get("evaluation_id", f"eval-{run_id}")
    as_of = ensure_utc(candidates_data["as_of"]) if candidates_data.get("as_of") else None
    generated_at = as_of

    if scope == "custom_case_ranking":
        answer_key = CustomAnswerKey.from_dict(answer_key_data)
        return run_custom_evaluation(
            run_id=run_id,
            evaluation_id=evaluation_id,
            candidates=candidates,
            answer_key=answer_key,
            window_start=ensure_utc(candidates_data["window_start"], field_name="window_start"),
            window_end=ensure_utc(candidates_data["window_end"], field_name="window_end"),
            as_of=as_of,
            methods=methods,
            precomputed_outputs=precomputed,
            split=candidates_data.get("split", "synthetic_fixture"),
            is_synthetic=True,
            source=candidates_data.get("source", "synthetic_fixture"),
            source_metadata=candidates_data.get("source_metadata"),
            generated_at=generated_at,
        )

    answer_key = IbmAnswerKey.from_dict(answer_key_data)
    return run_ibm_transfer_coverage_evaluation(
        run_id=run_id,
        evaluation_id=evaluation_id,
        candidates=candidates,
        answer_key=answer_key,
        context_start=ensure_utc(candidates_data["context_start"], field_name="context_start"),
        context_end=ensure_utc(candidates_data["context_end"], field_name="context_end"),
        window_start=(
            ensure_utc(candidates_data["window_start"])
            if candidates_data.get("window_start")
            else None
        ),
        window_end=(
            ensure_utc(candidates_data["window_end"])
            if candidates_data.get("window_end")
            else None
        ),
        as_of=as_of,
        methods=methods,
        precomputed_outputs=precomputed,
        split=candidates_data.get("split", "synthetic_fixture"),
        is_synthetic=True,
        source=candidates_data.get("source", "synthetic_fixture"),
        source_metadata=candidates_data.get("source_metadata"),
        generated_at=generated_at,
    )


def _load_cached_fixture_report(scope: DatasetScope) -> dict[str, Any] | None:
    fixture_path = _SYNTHETIC_FIXTURE_PATHS[scope]
    if not fixture_path.is_file():
        return None
    stat = fixture_path.stat()
    cache_key = ("fixture", str(fixture_path), stat.st_mtime_ns, stat.st_size)
    cached = _REPORT_CACHE.get(cache_key)
    if cached is not None:
        return cached

    report = _build_fixture_report(scope, fixture_path)
    payload = _parse_strict_json(report.to_json(indent=None))
    payload = validate_evaluation_payload(payload)
    _REPORT_CACHE[cache_key] = payload
    return payload


def _load_cached_external_report(report_path: Path) -> dict[str, Any]:
    stat = report_path.stat()
    cache_key = ("external", str(report_path), stat.st_mtime_ns, stat.st_size)
    cached = _REPORT_CACHE.get(cache_key)
    if cached is not None:
        return cached

    raw_text = report_path.read_text(encoding="utf-8")
    payload = _parse_strict_json(raw_text)
    validated = validate_evaluation_payload(payload)
    _REPORT_CACHE[cache_key] = validated
    return validated


def _configured_report_paths() -> tuple[bool, list[Path], bool]:
    """Resolve server-configured local report paths from env vars only.

    Returns ``(is_configured, candidate_files, had_missing_config_target)``.
    """
    raw_file = (os.getenv(ENV_EVALUATION_PATH) or "").strip()
    raw_dir = (os.getenv(ENV_EVALUATIONS_DIR) or "").strip()
    if not raw_file and not raw_dir:
        return False, [], False

    paths: list[Path] = []
    seen: set[Path] = set()
    had_missing = False

    if raw_file:
        file_path = Path(raw_file)
        if file_path.is_file():
            resolved = file_path.resolve()
            if resolved not in seen:
                seen.add(resolved)
                paths.append(file_path)
        else:
            had_missing = True

    if raw_dir:
        dir_path = Path(raw_dir)
        if dir_path.is_dir():
            for child in sorted(dir_path.iterdir(), key=lambda p: p.name):
                if child.is_file() and child.suffix.lower() == ".json":
                    resolved = child.resolve()
                    if resolved not in seen:
                        seen.add(resolved)
                        paths.append(child)
        else:
            had_missing = True

    return True, paths, had_missing


def _select_matching_report(
    reports: list[dict[str, Any]],
    *,
    evaluation_id: str | None,
    run_id: str | None,
    dataset_scope: DatasetScope | None,
) -> dict[str, Any] | None:
    matches = [
        payload
        for payload in reports
        if (dataset_scope is None or payload["dataset_scope"] == dataset_scope)
        and (evaluation_id is None or payload["evaluation_id"] == evaluation_id)
        and (run_id is None or payload["run_id"] == run_id)
    ]
    if not matches:
        return None
    # Prefer independently measured reports (is_synthetic=False) over synthetic fixtures
    # when multiple valid configured reports match the same query filter.
    matches.sort(key=lambda item: (bool(item["is_synthetic"]), item["evaluation_id"]))
    return matches[0]


@router.get(
    "/evaluations",
    responses={
        200: {"description": "Validated evaluation-v1 JSON report."},
        404: {"model": EvaluationUnavailableResponse},
    },
)
def get_evaluations(
    evaluation_id: str | None = Query(
        default=None,
        min_length=1,
        description="Optional stored evaluation identifier.",
    ),
    run_id: str | None = Query(
        default=None,
        min_length=1,
        description="Optional evaluated run identifier.",
    ),
    dataset_scope: DatasetScope | None = Query(
        default=None,
        description="Optional scope filter: 'custom_case_ranking' or 'ibm_transfer_coverage'.",
    ),
):
    """Return a validated evaluation-v1 report without inventing live scores.

    If ``FREEZEFRAME_EVALUATION_PATH`` or ``FREEZEFRAME_EVALUATIONS_DIR`` is configured on
    the server, serves only strictly validated reports from those local paths (never falling
    back silently to synthetic fixtures and never exposing local paths on failure).

    Otherwise, when neither ``evaluation_id`` nor ``run_id`` is provided, returns the
    clearly labeled local synthetic smoke fixture for ``dataset_scope`` (defaulting to
    ``custom_case_ranking``). Explicit unknown IDs always return HTTP 404.
    """
    try:
        is_configured, configured_paths, had_missing_target = _configured_report_paths()
    except (OSError, ValueError):
        return _unavailable_response("Configured evaluation reports could not be read.")

    if is_configured:
        valid_reports: list[dict[str, Any]] = []
        had_invalid = False
        for path in configured_paths:
            try:
                valid_reports.append(_load_cached_external_report(path))
            except (OSError, ValueError, KeyError, EvaluationError, OverflowError):
                had_invalid = True

        selected = _select_matching_report(
            valid_reports,
            evaluation_id=evaluation_id,
            run_id=run_id,
            dataset_scope=dataset_scope,
        )
        if selected is not None:
            json.dumps(selected, allow_nan=False)
            return JSONResponse(status_code=200, content=selected)

        if not valid_reports:
            if had_invalid:
                return _unavailable_response(
                    "Evaluation artifact unavailable: configured report failed validation. No score was fabricated."
                )
            if had_missing_target or not configured_paths:
                return _unavailable_response(
                    "Evaluation artifact unavailable: configured evaluation source not found. No score was fabricated."
                )

        filters = []
        if evaluation_id is not None:
            filters.append("requested evaluation_id")
        if run_id is not None:
            filters.append("requested run_id")
        if dataset_scope is not None:
            filters.append(f"dataset_scope='{dataset_scope}'")
        filter_desc = ", ".join(filters) if filters else "requested filter"
        return _unavailable_response(
            f"Evaluation artifact unavailable for {filter_desc}. No score was fabricated."
        )

    # Default unconfigured mode: serve allowlisted local synthetic fixtures only when no
    # explicit run_id/evaluation_id disagrees.
    scopes_to_check: tuple[DatasetScope, ...]
    if dataset_scope is not None:
        scopes_to_check = (dataset_scope,)
    elif evaluation_id is not None or run_id is not None:
        scopes_to_check = ("custom_case_ranking", "ibm_transfer_coverage")
    else:
        scopes_to_check = ("custom_case_ranking",)

    found_any_artifact = False
    for scope in scopes_to_check:
        try:
            payload = _load_cached_fixture_report(scope)
        except (OSError, ValueError, KeyError, EvaluationError, _ReportValidationError):
            return _unavailable_response(
                f"Evaluation artifact unavailable or invalid for scope '{scope}'."
            )
        if payload is None:
            continue
        found_any_artifact = True
        if evaluation_id is not None and payload.get("evaluation_id") != evaluation_id:
            continue
        if run_id is not None and payload.get("run_id") != run_id:
            continue
        json.dumps(payload, allow_nan=False)
        return JSONResponse(status_code=200, content=payload)

    if not found_any_artifact:
        target = dataset_scope or "custom_case_ranking"
        return _unavailable_response(
            f"Evaluation artifact unavailable: local fixture missing for scope '{target}'."
        )

    filters = []
    if evaluation_id is not None:
        filters.append("requested evaluation_id")
    if run_id is not None:
        filters.append("requested run_id")
    if dataset_scope is not None:
        filters.append(f"dataset_scope='{dataset_scope}'")
    filter_desc = ", ".join(filters) if filters else "requested filter"
    return _unavailable_response(
        f"Evaluation artifact unavailable for {filter_desc}. No score was fabricated."
    )
