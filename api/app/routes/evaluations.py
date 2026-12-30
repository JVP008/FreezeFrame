"""Read-only evaluation report endpoint serving validated evaluation-v1 JSON.

Serves only known local evaluation artifacts (currently the clearly labeled SYNTHETIC
smoke fixtures under ``evaluation/fixtures/``) built through ``evaluation.runner``.
Never fabricates live benchmark scores, never substitutes synthetic data for unknown
``run_id`` / ``evaluation_id`` lookups, and strictly separates ``custom_case_ranking``
from ``ibm_transfer_coverage``.
"""

from __future__ import annotations

import json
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

# Allowlisted local synthetic fixtures. Arbitrary paths are never accepted.
_SYNTHETIC_FIXTURE_PATHS: dict[DatasetScope, Path] = {
    "custom_case_ranking": FIXTURES_DIR / "synthetic_custom_at05.json",
    "ibm_transfer_coverage": FIXTURES_DIR / "synthetic_ibm_smoke.json",
}

# Deterministic in-memory cache keyed by (scope, fixture_path, mtime_ns, size).
_REPORT_CACHE: dict[tuple[DatasetScope, str, int, int], dict[str, Any]] = {}


class EvaluationUnavailableResponse(BaseModel):
    """Explicit 404 body returned when no matching evaluation artifact exists."""

    model_config = ConfigDict(extra="forbid")

    detail: str
    available: Literal[False] = False


def clear_evaluation_cache() -> None:
    """Clear the in-memory fixture report cache (primarily for tests)."""
    _REPORT_CACHE.clear()


def _unavailable_response(detail: str) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={"detail": detail, "available": False},
    )


def _build_fixture_report(scope: DatasetScope, fixture_path: Path) -> EvaluationReport:
    raw = json.loads(fixture_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise EvaluationError(f"Expected JSON object in fixture {fixture_path.name}.")

    candidates_data = raw["candidates_payload"]
    answer_key_data = raw["answer_key_payload"]
    rankings_data = raw["rankings_payload"]

    candidates = [EvaluationCandidate.from_dict(c) for c in candidates_data["candidates"]]
    precomputed = _parse_precomputed_outputs(rankings_data)
    methods = tuple(precomputed.keys())
    run_id = candidates_data["run_id"]
    evaluation_id = candidates_data.get("evaluation_id", f"eval-{run_id}")
    as_of = ensure_utc(candidates_data["as_of"]) if candidates_data.get("as_of") else None
    # Use the fixture cutoff as deterministic generated_at so repeated reads are identical.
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


def _load_cached_report(scope: DatasetScope) -> dict[str, Any] | None:
    fixture_path = _SYNTHETIC_FIXTURE_PATHS[scope]
    if not fixture_path.is_file():
        return None
    stat = fixture_path.stat()
    cache_key = (scope, str(fixture_path), stat.st_mtime_ns, stat.st_size)
    cached = _REPORT_CACHE.get(cache_key)
    if cached is not None:
        return cached

    report = _build_fixture_report(scope, fixture_path)
    # Enforce strict finite JSON (no NaN/Infinity).
    strict_json = report.to_json(indent=None)
    payload = json.loads(strict_json)
    json.dumps(payload, allow_nan=False)
    _REPORT_CACHE[cache_key] = payload
    return payload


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

    When neither ``evaluation_id`` nor ``run_id`` is provided, returns the clearly labeled
    local synthetic smoke fixture for the requested ``dataset_scope`` (defaulting to
    ``custom_case_ranking``). Unknown IDs and missing local artifacts return HTTP 404.
    """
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
            payload = _load_cached_report(scope)
        except (OSError, ValueError, KeyError, EvaluationError):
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
        # Re-validate strict finite JSON discipline before serving.
        json.dumps(payload, allow_nan=False)
        return JSONResponse(status_code=200, content=payload)

    if not found_any_artifact:
        target = dataset_scope or "custom_case_ranking"
        return _unavailable_response(
            f"Evaluation artifact unavailable: local fixture missing for scope '{target}'."
        )

    filters = []
    if evaluation_id is not None:
        filters.append(f"evaluation_id={evaluation_id!r}")
    if run_id is not None:
        filters.append(f"run_id={run_id!r}")
    if dataset_scope is not None:
        filters.append(f"dataset_scope={dataset_scope!r}")
    filter_desc = ", ".join(filters) if filters else "requested filter"
    return _unavailable_response(
        f"Evaluation artifact unavailable for {filter_desc}. No score was fabricated."
    )
