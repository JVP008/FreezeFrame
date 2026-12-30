"""Prepared synthetic sample listing and isolated DuckDB ingestion routes."""

from dataclasses import dataclass
from datetime import UTC
import logging
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from api.shared.constants import MAX_REPORTED_ERRORS, RESERVED_RUN_IDS
from api.shared.errors import DataIntegrityError, RunAlreadyExistsError, StorageError
from api.shared.models import IngestionCounts, NormalizedTransfer, RowError
from api.shared.protocols import RunStoreProtocol
from data_tools.ibm_adapter import IBMAdapterError, load_ibm_batches, to_normalized_transfer_dict

from .dependencies import get_run_store
from .schemas import DetailErrorResponse

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1", tags=["samples"])

REPO_ROOT = Path(__file__).resolve().parents[3]
TIMESTAMP_ASSUMPTION = "Naive dataset timestamps treated as UTC for demo ingestion only."
IBM_CURRENCY_SCALE_MAP: dict[str, int] = {
    "US Dollar": 2,
    "Euro": 2,
    "Rupee": 2,
    "Bitcoin": 8,
}


@dataclass(frozen=True)
class _PreparedSampleSpec:
    sample_id: str
    label: str
    source: Literal["ibm_amlworld"]
    is_synthetic: bool
    description: str
    source_name: str
    path: Path


_ALLOWED_SAMPLES: dict[str, _PreparedSampleSpec] = {
    "ibm-hi-small-synthetic": _PreparedSampleSpec(
        sample_id="ibm-hi-small-synthetic",
        label="IBM AMLworld HI-Small (Synthetic Fixture)",
        source="ibm_amlworld",
        is_synthetic=True,
        description=(
            "Label-free synthetic HI-Small-shaped CSV with leading-zero bank/account IDs, "
            "USD/EUR cross-currency transfer, Rupee and Bitcoin amounts, duplicates, and "
            "invalid rows excluded during validation."
        ),
        source_name="synthetic_ibm_hi_small_sample.csv",
        path=REPO_ROOT / "data_tools" / "fixtures" / "synthetic_ibm_hi_small_sample.csv",
    ),
}


class SampleDescriptor(BaseModel):
    """Public metadata for an allowlisted prepared sample (never exposes filesystem paths)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    source: Literal["ibm_amlworld"]
    is_synthetic: bool
    available: bool
    description: str


class CurrencyTotalResponse(BaseModel):
    """Exact per-currency aggregate without FX conversion or cross-currency summing."""

    model_config = ConfigDict(extra="forbid")

    row_count: int = Field(ge=0)
    exact_decimal_sum: str


class SampleLoadResponse(BaseModel):
    """Summary returned when a prepared synthetic sample is ingested into an isolated run."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    sample_id: str
    is_synthetic: bool
    source: Literal["ibm_amlworld"]
    counts: IngestionCounts
    warnings: list[str]
    paid_by_currency: dict[str, CurrencyTotalResponse]
    received_by_currency: dict[str, CurrencyTotalResponse]
    cross_currency_rows: int = Field(ge=0)
    timestamp_assumption: str


def _generate_run_id() -> str:
    while True:
        candidate = f"run-{uuid4().hex[:12]}"
        if candidate not in RESERVED_RUN_IDS:
            return candidate


def _format_currency_totals(totals: dict | None) -> dict[str, CurrencyTotalResponse]:
    if not totals:
        return {}
    return {
        currency: CurrencyTotalResponse(
            row_count=item.row_count,
            exact_decimal_sum=item.exact_decimal_sum,
        )
        for currency, item in sorted(totals.items())
    }


@router.get(
    "/samples",
    status_code=200,
    response_model=list[SampleDescriptor],
    summary="List allowlisted prepared synthetic samples",
)
def list_samples() -> list[SampleDescriptor]:
    """Return prepared sample metadata without accepting or exposing filesystem paths."""
    return [
        SampleDescriptor(
            id=spec.sample_id,
            label=spec.label,
            source=spec.source,
            is_synthetic=spec.is_synthetic,
            available=spec.path.is_file(),
            description=spec.description,
        )
        for spec in _ALLOWED_SAMPLES.values()
    ]


@router.post(
    "/samples/{sample_id}/load",
    status_code=202,
    response_model=SampleLoadResponse,
    summary="Load an allowlisted prepared sample into an isolated DuckDB run",
    responses={
        202: {"model": SampleLoadResponse, "description": "Sample loaded into a ready run."},
        404: {"model": DetailErrorResponse, "description": "Unknown or unavailable sample."},
        409: {"model": DetailErrorResponse, "description": "Run identifier conflict."},
        422: {"model": DetailErrorResponse, "description": "Sample could not be ingested."},
        500: {"model": DetailErrorResponse, "description": "Storage error persisting sample run."},
    },
)
def load_sample(
    sample_id: str,
    store: Annotated[RunStoreProtocol, Depends(get_run_store)],
) -> SampleLoadResponse:
    """Ingest a hardcoded allowlisted sample via the unified IBM adapter into a new run."""
    spec = _ALLOWED_SAMPLES.get(sample_id)
    if spec is None:
        raise HTTPException(status_code=404, detail="Sample not found.")
    if not spec.path.is_file():
        raise HTTPException(status_code=404, detail="Prepared sample is unavailable.")

    try:
        batches, summary = load_ibm_batches(
            spec.path,
            assumed_timezone=UTC,
            currency_scale_map=IBM_CURRENCY_SCALE_MAP,
            on_invalid_row="collect",
            max_reported_errors=MAX_REPORTED_ERRORS,
        )
        transfers: list[NormalizedTransfer] = [
            NormalizedTransfer.model_validate(
                to_normalized_transfer_dict(record, assumed_timezone=UTC)
            )
            for batch in batches
            for record in batch.records
        ]
    except (IBMAdapterError, ValueError) as exc:
        logger.warning("Prepared sample ingestion failed sample_id=%s error=%s", spec.sample_id, exc)
        raise HTTPException(status_code=422, detail="Prepared sample could not be ingested.") from exc

    if not transfers:
        raise HTTPException(status_code=422, detail="Prepared sample produced no valid transfers.")

    counts = IngestionCounts.model_validate(
        summary.to_ingestion_counts_dict(persisted_rows=len(transfers))
    )
    window_start = min(item.occurred_at for item in transfers)
    window_end = max(item.available_at for item in transfers if item.available_at is not None)

    warnings = list(summary.warnings)
    warnings.append(TIMESTAMP_ASSUMPTION)
    if any(
        item.paid_currency != "INR" or item.received_currency != "INR"
        for item in transfers
    ):
        warnings.append(
            "Sample contains non-INR or cross-currency transfers; original currencies and "
            "minor-unit scales are preserved verbatim with no FX conversion."
        )
    warnings = list(dict.fromkeys(warnings))

    assumptions = list(summary.assumptions)
    assumptions.append(TIMESTAMP_ASSUMPTION)
    scale_desc = ", ".join(
        f"{currency}={scale}" for currency, scale in sorted(IBM_CURRENCY_SCALE_MAP.items())
    )
    assumptions.append(f"Explicit demo currency_scale_map applied: {scale_desc}.")
    assumptions = list(dict.fromkeys(assumptions))

    row_errors = [
        RowError(
            row=err.row,
            field=err.field,
            code=err.code,
            message=err.message,
        )
        for err in summary.errors
    ]

    run_id = _generate_run_id()
    try:
        store.create_run_with_transfers(
            run_id=run_id,
            source=spec.source,
            source_name=spec.source_name,
            schema_version=summary.schema_version,
            status="ready",
            file_sha256=summary.file_sha256,
            transfers=transfers,
            counts=counts,
            window_start=window_start,
            window_end=window_end,
            assumptions=assumptions,
            warnings=warnings,
            errors=row_errors,
            total_error_count=summary.total_error_count,
            errors_truncated=summary.errors_truncated,
        )
    except RunAlreadyExistsError:
        raise HTTPException(status_code=409, detail="Generated run identifier already exists.") from None
    except (DataIntegrityError, StorageError) as exc:
        logger.error("Failed to persist sample run_id=%s error_type=%s", run_id, type(exc).__name__)
        raise HTTPException(status_code=500, detail="Unable to persist prepared sample run.") from None

    return SampleLoadResponse(
        run_id=run_id,
        sample_id=spec.sample_id,
        is_synthetic=spec.is_synthetic,
        source=spec.source,
        counts=counts,
        warnings=warnings,
        paid_by_currency=_format_currency_totals(summary.paid_by_currency),
        received_by_currency=_format_currency_totals(summary.received_by_currency),
        cross_currency_rows=summary.cross_currency_rows,
        timestamp_assumption=TIMESTAMP_ASSUMPTION,
    )
