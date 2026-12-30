"""Read-only seeded community membership and bounded multi-hop trace endpoint."""

from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict

from api.app.detector_adapter import Detector, get_detector
from api.detection import (
    DEFAULT_LOUVAIN_SEED,
    MULTI_HOP_MAX_HOPS,
    MULTI_HOP_MAX_TRANSFERS,
    RISK_PROXIMITY_DISCLAIMER,
    build_multigraph,
    compute_risk_proximity,
    detect_communities,
    detect_fan_in,
)
from api.shared.constants import RESERVED_RUN_IDS
from api.shared.errors import RunNotFoundError, StorageError
from api.shared.models import NormalizedTransfer
from api.shared.protocols import RunStoreProtocol

from .dependencies import get_run_store
from .schemas import DetailErrorResponse, ValidationErrorResponse

router = APIRouter(prefix="/api/v1/runs/{run_id}/cases/{case_id}", tags=["communities"])

Store = Annotated[RunStoreProtocol, Depends(get_run_store)]
Provider = Annotated[Detector, Depends(get_detector)]


class CommunityMemberResponse(BaseModel):
    """Account membership and graph-distance proximity (never a fraud probability)."""

    model_config = ConfigDict(extra="forbid")

    account_id: str
    community_id: str
    proximity_score: float | None = None
    hop_distance: int | None = None
    role: str
    merchant_context_note: str | None = None


class SearchTruncationResponse(BaseModel):
    """Explicit search-bound truncation metadata (SRS GR-05 / NFR-02)."""

    model_config = ConfigDict(extra="forbid")

    truncated: bool
    truncation_reason: str | None = None
    inspected_transfers: int
    max_transfers: int
    max_hops: int


class MultiHopStepResponse(BaseModel):
    """Single ordered transfer hop inside a multi-hop trace."""

    model_config = ConfigDict(extra="forbid")

    hop_index: int
    transfer: dict
    is_later_evidence: bool
    visible_from: AwareDatetime


class MultiHopTraceResponse(BaseModel):
    """Bounded multi-hop trace starting from the case primary anchor account."""

    model_config = ConfigDict(extra="forbid")

    start_account: str
    as_of: AwareDatetime
    steps: list[MultiHopStepResponse]
    truncation: SearchTruncationResponse


class CommunitySnapshotResponse(BaseModel):
    """Community partition, proximity scores, and bounded multi-hop trace at one cutoff."""

    model_config = ConfigDict(extra="forbid")

    algorithm: str
    seed: int
    modularity: float
    cutoff_as_of: AwareDatetime
    members: list[CommunityMemberResponse]
    disclaimer: str
    truncation: SearchTruncationResponse
    trace: MultiHopTraceResponse
    warnings: list[str]


def _serialize_transfer(payment: NormalizedTransfer) -> dict:
    record = payment.model_dump(mode="json")
    if payment.paid_currency == "INR" and payment.paid_currency_scale == 2:
        record["amount_paise"] = payment.paid_minor
        record["currency"] = "INR"
    return record


@router.get(
    "/communities",
    status_code=200,
    response_model=CommunitySnapshotResponse,
    summary="Compute seeded Louvain communities, proximity, and bounded multi-hop trace",
    responses={
        200: {"model": CommunitySnapshotResponse},
        404: {"model": DetailErrorResponse},
        409: {"model": DetailErrorResponse},
        422: {"model": DetailErrorResponse | ValidationErrorResponse},
        500: {"model": DetailErrorResponse},
    },
)
def get_case_communities(
    run_id: str,
    case_id: str,
    store: Store,
    detector: Provider,
    as_of: AwareDatetime | None = None,
    max_hops: Annotated[int, Query(ge=1, le=MULTI_HOP_MAX_HOPS)] = MULTI_HOP_MAX_HOPS,
    max_transfers: Annotated[
        int, Query(ge=1, le=MULTI_HOP_MAX_TRANSFERS)
    ] = MULTI_HOP_MAX_TRANSFERS,
    seed: Annotated[int, Query()] = DEFAULT_LOUVAIN_SEED,
) -> CommunitySnapshotResponse:
    """Return deterministic community membership and bounded trace strictly at ``as_of``."""
    if run_id == "demo":
        raise HTTPException(
            status_code=404,
            detail=(
                "Communities and multi-hop trace are not available for the fixed demo fixture. "
                "Upload or select a run to inspect communities."
            ),
        )
    if run_id.casefold() in RESERVED_RUN_IDS:
        raise HTTPException(
            status_code=404,
            detail=(
                f"Run '{run_id}' is a reserved sample fixture. "
                "Query /api/v1/runs/demo/cases/case-01 instead."
            ),
        )

    try:
        run = store.get_run(run_id)
    except RunNotFoundError:
        raise HTTPException(status_code=404, detail="Unknown run") from None
    except StorageError:
        raise HTTPException(status_code=500, detail="Unable to load run metadata.") from None

    if run.status != "ready" or run.window_end is None:
        raise HTTPException(status_code=409, detail="Run is not ready for investigation.")

    clock = (as_of or run.window_end).astimezone(UTC)
    try:
        rows = store.get_transfers(run_id, as_of=clock)
    except StorageError:
        raise HTTPException(status_code=500, detail="Unable to load run transfers.") from None

    visible_by_id = {payment.transfer_id: payment for payment in rows}
    detection = detector(rows, as_of=clock, method="rules")
    finding = next((item for item in detection.findings if item.case_id == case_id), None)
    if finding is None:
        raise HTTPException(
            status_code=404,
            detail="Case not visible in this run at the selected time.",
        )

    anchor_accounts = list(finding.anchor_accounts)
    if not anchor_accounts:
        raise HTTPException(status_code=404, detail="Case has no anchor accounts.")
    anchor_set = set(anchor_accounts)
    primary_anchor = anchor_accounts[0]

    # Use one bounded, strictly ordered traversal per anchor for both proximity
    # and the UI. Closing edges must be reached from the anchor in time order.
    graph = build_multigraph(rows, as_of=clock)
    proximity = compute_risk_proximity(
        graph,
        anchor_accounts,
        max_hops=max_hops,
        max_transfers=max_transfers,
        require_strictly_increasing_time=True,
        include_return_to_start=True,
    )
    primary_trace = proximity.traces[primary_anchor]

    # Partition only the selected case's evidence and bounded neighborhood.
    # Disconnected activity must not change membership or modularity.
    scope_ids = set(finding.evidence_ids) | set(finding.later_evidence_ids)
    for trace in proximity.traces.values():
        for path in trace.paths:
            scope_ids.update(path.transfer_ids)
    case_graph = build_multigraph(
        (row for row in rows if row.transfer_id in scope_ids), as_of=clock
    )
    communities = detect_communities(case_graph, seed=seed)

    merchant_notes: dict[str, str] = {}
    for fan_in in detect_fan_in(graph):
        if fan_in.merchant_context.merchant_like and fan_in.account_id not in merchant_notes:
            merchant_notes[fan_in.account_id] = fan_in.merchant_context.explanation

    members: list[CommunityMemberResponse] = []
    for account_id, community_id in sorted(
        communities.memberships.items(),
        key=lambda item: (item[1], item[0]),
    ):
        prox = proximity.scores.get(account_id)
        hop_distance = prox.shortest_hop_count if prox is not None else None
        proximity_score = prox.proximity if prox is not None else None
        merchant_note = merchant_notes.get(account_id)
        if account_id in anchor_set:
            role = "anchor"
        elif merchant_note is not None:
            role = "merchant_context"
        elif hop_distance is not None and hop_distance > 0:
            role = "neighbor"
        else:
            role = "member"
        members.append(
            CommunityMemberResponse(
                account_id=account_id,
                community_id=community_id,
                proximity_score=proximity_score,
                hop_distance=hop_distance,
                role=role,
                merchant_context_note=merchant_note,
            )
        )

    later_set = set(finding.later_evidence_ids)
    later_visible_from: dict[str, datetime] = {
        tid: vf.astimezone(UTC) for tid, vf in finding.later_evidence_visible_from.items()
    }

    step_candidates: dict[tuple[int, str], tuple[int, NormalizedTransfer]] = {}
    for path in primary_trace.paths:
        for idx, edge in enumerate(path.edges, start=1):
            payment = visible_by_id.get(edge.transfer_id)
            if payment is None:
                continue
            key = (idx, edge.transfer_id)
            if key not in step_candidates:
                step_candidates[key] = (idx, payment)

    steps = [
        MultiHopStepResponse(
            hop_index=hop_idx,
            transfer=_serialize_transfer(payment),
            is_later_evidence=payment.transfer_id in later_set,
            visible_from=later_visible_from.get(
                payment.transfer_id,
                (payment.available_at or max(payment.occurred_at, payment.observed_at)).astimezone(UTC),
            ),
        )
        for hop_idx, payment in sorted(
            step_candidates.values(),
            key=lambda item: (item[0], item[1].occurred_at, item[1].transfer_id),
        )
    ]

    truncation = SearchTruncationResponse(
        truncated=primary_trace.truncated,
        truncation_reason=primary_trace.truncation_reason,
        inspected_transfers=primary_trace.inspected_transfers,
        max_transfers=primary_trace.max_transfers,
        max_hops=primary_trace.max_hops,
    )

    warnings = list(
        dict.fromkeys(
            [*case_graph.warnings, *communities.warnings, *proximity.warnings,
             RISK_PROXIMITY_DISCLAIMER]
        )
    )

    return CommunitySnapshotResponse(
        algorithm="seeded_louvain",
        seed=communities.seed,
        modularity=communities.modularity,
        cutoff_as_of=clock,
        members=members,
        disclaimer=RISK_PROXIMITY_DISCLAIMER,
        truncation=truncation,
        trace=MultiHopTraceResponse(
            start_account=primary_anchor,
            as_of=clock,
            steps=steps,
            truncation=truncation,
        ),
        warnings=warnings,
    )
