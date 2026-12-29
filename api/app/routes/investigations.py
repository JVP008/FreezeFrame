"""Resolve evidence at a single cutoff for listing, reviewing and exporting."""

import math
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    StringConstraints,
    TypeAdapter,
)

from api.app.detector_adapter import Detector, get_detector
from api.shared.constants import RESERVED_RUN_IDS
from api.shared.errors import RunNotFoundError, StorageError
from api.storage import DuckDBStore

from .dependencies import get_run_store
from .schemas import DetailErrorResponse, ValidationErrorResponse

_JSON = TypeAdapter(dict)


def _snapshot(data: dict) -> dict:
    """Use identical UTC strings in responses, saved reviews and exports."""
    return _JSON.dump_python(data, mode="json")


router = APIRouter(prefix="/api/v1/runs/{run_id}/cases", tags=["investigations"])
Method = Literal["rules", "sender_count", "model", "sample_rules"]
Store = Annotated[DuckDBStore, Depends(get_run_store)]
Provider = Annotated[Detector, Depends(get_detector)]


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    as_of: AwareDatetime
    method: Method
    decision: Literal["Needs context", "Escalate for review", "Dismiss"]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class CaseNodeResponse(BaseModel):
    id: str


class CaseSummaryResponse(BaseModel):
    case_id: str
    rank: int
    score: int | float
    anchor_accounts: list[str]
    first_alert_at: AwareDatetime
    first_reasons: list[str]
    later_reasons: list[str]
    reasons: list[str]


class CaseListResponse(BaseModel):
    run_id: str
    as_of: AwareDatetime
    method: str
    requested_method: str | None = None
    model_version: str
    source: str | None = None
    warnings: list[str]
    cases: list[CaseSummaryResponse | dict]
    total: int


class CaseDetailResponse(BaseModel):
    run_id: str
    case_id: str
    source: str
    as_of: AwareDatetime
    first_alert_at: AwareDatetime
    method: str
    requested_method: str | None = None
    model_version: str | None = None
    rank: int | None = None
    score: int | float | None = None
    anchor_accounts: list[str]
    nodes: list[CaseNodeResponse]
    transfers: list[dict]
    evidence_ids: list[str]
    later_evidence_ids: list[str]
    later_evidence_visible_from: dict[str, AwareDatetime] | None = None
    first_reasons: list[str] | None = None
    later_reasons: list[str] | None = None
    reasons: list[str]
    cautions: list[str]
    warnings: list[str] | None = None
    assumptions: list[str] | None = None
    source_name: str | None = None
    file_sha256: str | None = None
    schema_version: str | None = None


class ReviewResponse(BaseModel):
    review_id: str
    decision: Literal["Needs context", "Escalate for review", "Dismiss"]
    reason: str
    recorded_at: AwareDatetime


class ReportResponse(BaseModel):
    format: str
    case: CaseDetailResponse
    model_version: str
    assumptions: list[str]
    review: ReviewResponse | None = None


def _resolve(request, store, detector, run_id, cutoff, method, case_id=None, limit=5):
    if run_id == "demo":
        sample = request.app.state.sample_case(
            "demo", case_id or "case-01", cutoff, method or "sample_rules"
        )
        if case_id:
            return sample
        return {
            "run_id": run_id,
            "as_of": sample["as_of"],
            "method": "sample_rules",
            "total": 1,
            "model_version": "fixture-v1",
            "warnings": ["Fixed synthetic example."],
            "cases": [sample],
        }
    if run_id.casefold() in RESERVED_RUN_IDS:
        raise HTTPException(
            404,
            f"Run '{run_id}' is a reserved sample fixture. "
            "Query /api/v1/runs/demo/cases/case-01 instead.",
        )
    if method == "sample_rules":
        raise HTTPException(422, "Sample rules only apply to the demo.")
    try:
        run = store.get_run(run_id)
    except RunNotFoundError:
        raise HTTPException(404, "Unknown run") from None
    if run.status != "ready" or run.window_end is None:
        raise HTTPException(409, "Run is not ready for investigation.")
    clock = (cutoff or run.window_end).astimezone(UTC)
    rows = store.get_transfers(run_id, as_of=clock)
    visible = {p.transfer_id: p for p in rows}
    requested = method or "rules"
    result = detector(rows, as_of=clock, method=requested)
    common = {
        "run_id": run_id,
        "as_of": clock,
        "method": result.method,
        "requested_method": requested,
        "model_version": result.version,
        "source": run.source,
        "warnings": result.warnings,
    }
    seen_case_ids: set[str] = set()
    for finding in result.findings:
        if (
            finding.case_id in seen_case_ids
            or isinstance(finding.score, bool)
            or not isinstance(finding.score, (int, float))
            or not math.isfinite(finding.score)
            or finding.first_alert_at.tzinfo is None
            or finding.first_alert_at.utcoffset() is None
        ):
            raise HTTPException(502, "Detector returned inconsistent evidence.")
        seen_case_ids.add(finding.case_id)
    queue = []
    ranked = sorted(
        result.findings,
        key=lambda f: (-f.score, f.first_alert_at.astimezone(UTC), f.case_id),
    )
    for rank, finding in enumerate(ranked, 1):
        if case_id and finding.case_id != case_id:
            continue
        first_alert_utc = finding.first_alert_at.astimezone(UTC)
        first, later = finding.evidence_ids, finding.later_evidence_ids
        later_set = set(later)
        raw_visible_from = finding.later_evidence_visible_from
        ids = first + later
        if (
            not isinstance(raw_visible_from, dict)
            or not first
            or len(set(ids)) != len(ids)
            or first_alert_utc > clock
            or any(key not in visible for key in ids)
            or any(visible[key].available_at > first_alert_utc for key in first)
            or not set(raw_visible_from).issubset(later_set)
        ):
            raise HTTPException(502, "Detector returned inconsistent evidence.")
        later_visible_from: dict[str, datetime] = {}
        for key in later:
            if key not in raw_visible_from:
                if visible[key].available_at <= first_alert_utc:
                    raise HTTPException(502, "Detector returned inconsistent evidence.")
                later_visible_from[key] = visible[key].available_at.astimezone(UTC)
                continue
            vf = raw_visible_from[key]
            if not isinstance(vf, datetime) or vf.tzinfo is None or vf.utcoffset() is None:
                raise HTTPException(502, "Detector returned inconsistent evidence.")
            vf_utc = vf.astimezone(UTC)
            if (
                vf_utc <= first_alert_utc
                or vf_utc > clock
                or vf_utc < visible[key].available_at
            ):
                raise HTTPException(502, "Detector returned inconsistent evidence.")
            later_visible_from[key] = vf_utc
        summary = {
            "case_id": finding.case_id,
            "rank": rank,
            "score": finding.score,
            "anchor_accounts": finding.anchor_accounts,
            "first_alert_at": first_alert_utc,
            "first_reasons": finding.reasons,
            "later_reasons": finding.later_reasons,
            "reasons": finding.reasons + finding.later_reasons,
        }
        if case_id is None:
            queue.append(summary)
            if len(queue) >= limit:
                break
            continue
        payments = [visible[key] for key in ids]
        accounts = sorted({x for p in payments for x in (p.sender_id, p.receiver_id)})
        transfers = []
        for payment in payments:
            record = payment.model_dump()
            if payment.paid_currency == "INR" and payment.paid_currency_scale == 2:
                record.update(amount_paise=payment.paid_minor, currency="INR")
            transfers.append(record)
        return {
            **common,
            **summary,
            "source_name": run.source_name,
            "file_sha256": run.file_sha256,
            "schema_version": run.schema_version,
            "nodes": [{"id": x} for x in accounts],
            "transfers": transfers,
            "evidence_ids": first,
            "later_evidence_ids": later,
            "later_evidence_visible_from": {
                key: later_visible_from[key] for key in sorted(later_visible_from)
            },
            "cautions": result.warnings,
            "assumptions": [
                "Observation time assumed equal to transfer time for " + p.transfer_id
                for p in payments
                if p.observed_at_assumed
            ],
        }
    if case_id:
        raise HTTPException(404, "Case not visible in this run at the selected time.")
    return {**common, "cases": queue, "total": len(ranked)}


@router.get(
    "",
    responses={
        200: {"model": CaseListResponse},
        404: {"model": DetailErrorResponse},
        409: {"model": DetailErrorResponse},
        422: {"model": DetailErrorResponse | ValidationErrorResponse},
        502: {"model": DetailErrorResponse},
    },
)
def list_cases(
    request: Request,
    run_id: str,
    store: Store,
    detector: Provider,
    as_of: AwareDatetime | None = None,
    method: Method | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 5,
):
    return _snapshot(_resolve(request, store, detector, run_id, as_of, method, limit=limit))


@router.get(
    "/{case_id}",
    responses={
        200: {"model": CaseDetailResponse},
        404: {"model": DetailErrorResponse},
        409: {"model": DetailErrorResponse},
        422: {"model": DetailErrorResponse | ValidationErrorResponse},
        502: {"model": DetailErrorResponse},
    },
)
def get_case(
    request: Request,
    run_id: str,
    case_id: str,
    store: Store,
    detector: Provider,
    as_of: AwareDatetime | None = None,
    method: Method | None = None,
):
    return _snapshot(_resolve(request, store, detector, run_id, as_of, method, case_id))


@router.post(
    "/{case_id}/reviews",
    status_code=201,
    responses={
        201: {"model": ReviewResponse},
        404: {"model": DetailErrorResponse},
        409: {"model": DetailErrorResponse},
        422: {"model": DetailErrorResponse | ValidationErrorResponse},
        500: {"model": DetailErrorResponse},
        502: {"model": DetailErrorResponse},
    },
)
def review(
    request: Request, run_id: str, case_id: str, body: ReviewInput, store: Store, detector: Provider
):
    case = _resolve(request, store, detector, run_id, body.as_of, body.method, case_id)
    entry = {
        "review_id": uuid4().hex,
        "decision": body.decision,
        "reason": body.reason,
        "recorded_at": datetime.now(UTC).isoformat(),
    }
    try:
        store.save_review(entry, _snapshot(case))
    except StorageError:
        raise HTTPException(500, "Unable to save investigation review.") from None
    return entry


@router.get(
    "/{case_id}/report",
    responses={
        200: {"model": ReportResponse},
        404: {"model": DetailErrorResponse},
        409: {"model": DetailErrorResponse},
        422: {"model": DetailErrorResponse | ValidationErrorResponse},
        500: {"model": DetailErrorResponse},
        502: {"model": DetailErrorResponse},
    },
)
def report(
    request: Request,
    run_id: str,
    case_id: str,
    store: Store,
    detector: Provider,
    as_of: AwareDatetime | None = None,
    method: Method | None = None,
    review_id: str | None = None,
):
    case = _snapshot(_resolve(request, store, detector, run_id, as_of, method, case_id))
    review = None
    if review_id is not None:
        try:
            review = store.matching_review(review_id, case)
        except StorageError:
            raise HTTPException(500, "Unable to retrieve investigation review.") from None
        if review is None:
            raise HTTPException(409, "Review does not match this case, time, method or evidence.")
    payload = {
        "format": "freezeframe-investigation-v1",
        "case": case,
        "model_version": case.get("model_version", "fixture-v1"),
        "assumptions": case.get("assumptions", ["Fixed synthetic example."]),
        "review": review,
    }
    return JSONResponse(
        payload,
        headers={
            "Content-Disposition": 'attachment; filename="investigation.json"',
            "Cache-Control": "no-store",
        },
    )
