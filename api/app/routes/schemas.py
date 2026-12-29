"""OpenAPI-documented Pydantic v2 response and error schemas for run routes.

Domain models are reused directly from ``api.shared.models`` with no duplicate
field definitions.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from api.shared.models import IngestionCounts, RowError, RunRecord, RunStatus


class RunResponse(RunRecord):
    """Canonical run metadata returned by POST /api/v1/runs (202) and GET /api/v1/runs/{run_id} (200)."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "run_id": "run-a1b2c3d4e5f6",
                "source": "custom_csv",
                "source_name": "transfers.csv",
                "schema_version": "ingestion-v1",
                "status": "ready",
                "file_sha256": "0123456789abcdef" * 4,
                "created_at": "2026-01-15T09:00:00Z",
                "updated_at": "2026-01-15T09:00:00Z",
                "window_start": "2026-01-15T08:00:00Z",
                "window_end": "2026-01-15T08:30:00Z",
                "counts": {
                    "received_rows": 3,
                    "valid_rows": 3,
                    "duplicate_rows": 0,
                    "rejected_rows": 0,
                    "persisted_rows": 3,
                    "accepted_rows": 3,
                },
                "assumptions": [],
                "warnings": [],
                "errors": [],
                "total_error_count": 0,
                "errors_truncated": False,
            }
        },
    )


class ErrorResponse(BaseModel):
    """Structured API error envelope returned directly without FastAPI's ``detail`` wrapper."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "code": "validation_failed",
                "message": "CSV upload failed validation and no transfers were persisted.",
                "run_id": "run-a1b2c3d4e5f6",
                "status": "failed",
                "counts": {
                    "received_rows": 2,
                    "valid_rows": 1,
                    "duplicate_rows": 0,
                    "rejected_rows": 1,
                    "persisted_rows": 0,
                    "accepted_rows": 0,
                },
                "warnings": [],
                "errors": [
                    {
                        "row": 3,
                        "field": "amount_paise",
                        "code": "invalid_amount",
                        "message": "amount_paise must be a positive integer.",
                        "transfer_id": "T-2",
                    }
                ],
                "total_error_count": 1,
                "errors_truncated": False,
            }
        },
    )

    code: str = Field(min_length=1, description="Stable machine-readable error code.")
    message: str = Field(min_length=1, description="Safe human-readable error description.")
    run_id: str | None = Field(
        default=None,
        description="Persisted run identifier when failure metadata was recorded.",
    )
    status: RunStatus | None = Field(
        default=None,
        description="Persisted run status when a run record exists (typically 'failed').",
    )
    counts: IngestionCounts | None = Field(
        default=None,
        description="Exact row accounting for a failed upload, when available.",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Safe non-fatal warnings produced during ingestion.",
    )
    errors: list[RowError] = Field(
        default_factory=list,
        description="Structured file- or row-level errors (capped to configured limit).",
    )
    total_error_count: int = Field(
        default=0,
        ge=0,
        description="Exact total number of errors detected before truncation.",
    )
    errors_truncated: bool = Field(
        default=False,
        description="True when total_error_count exceeds len(errors).",
    )


class DetailErrorResponse(BaseModel):
    """HTTP error body returned by investigation and replay business-rule checks."""

    detail: str


class ValidationErrorItem(BaseModel):
    """Single FastAPI request-validation error entry."""

    loc: list[str | int]
    msg: str
    type: str
    input: Any = None
    ctx: dict[str, Any] | None = None


class ValidationErrorResponse(BaseModel):
    """FastAPI request-validation error body returned on schema/query mismatches."""

    detail: list[ValidationErrorItem]
