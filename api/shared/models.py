"""Canonical Pydantic v2 models shared across ingestion, storage, and API routes.

Financial arithmetic invariant:
    Amounts are exact integer minor units (never floats or booleans).
    Currency scales are stored independently for paid and received sides so the
    future IBM adapter never invents scales or converts foreign currencies to INR.

Row accounting invariant:
    received_rows == valid_rows + duplicate_rows + rejected_rows
    accepted_rows == persisted_rows
    persisted_rows <= valid_rows

    On an atomically failed upload:
        - valid_rows records how many rows passed validation before rejection
        - persisted_rows == 0 (no partial batch persisted)
        - accepted_rows == 0 (UI-facing count of rows accepted into the run ledger)

    On a ready upload:
        - persisted_rows == valid_rows
        - accepted_rows == persisted_rows
"""

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from .constants import MAX_BIGINT, MAX_REPORTED_ERRORS, SCHEMA_VERSION

RunStatus = Literal["processing", "ready", "failed"]
RunSource = Literal["custom_csv", "ibm_amlworld"]


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Timestamp must include an explicit timezone offset.")
    return value.astimezone(timezone.utc)


def _validate_positive_minor_int(value: Any) -> int:
    # Reject booleans (isinstance(True, int) is True in Python) and floats/strings.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("Monetary amount must be an exact integer in minor units.")
    if value <= 0 or value > MAX_BIGINT:
        raise ValueError(f"Monetary amount must be between 1 and {MAX_BIGINT}.")
    return value


class RowError(BaseModel):
    """Structured file-level or row-level error safe to expose to API clients."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    row: int | None = Field(
        default=None,
        ge=1,
        description="1-indexed CSV line number (header is row 1, first data row is row 2). Null for file-level errors.",
    )
    field: str | None = Field(default=None, description="Relevant field or column name, if applicable.")
    code: str = Field(min_length=1, description="Stable machine-readable error code.")
    message: str = Field(min_length=1, description="Safe human-readable description.")
    transfer_id: str | None = Field(default=None, description="Original transfer_id string when known.")


class IngestionCounts(BaseModel):
    """Exact row accounting for an ingestion run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    received_rows: int = Field(default=0, ge=0, description="Non-empty data rows read (excluding header).")
    valid_rows: int = Field(default=0, ge=0, description="Unique rows that passed validation.")
    duplicate_rows: int = Field(default=0, ge=0, description="Exact duplicate rows collapsed once.")
    rejected_rows: int = Field(default=0, ge=0, description="Invalid or conflicting rows.")
    persisted_rows: int = Field(
        default=0,
        ge=0,
        description="Rows atomically committed to DuckDB (always 0 on failed or processing runs).",
    )
    accepted_rows: int = Field(
        default=0,
        ge=0,
        description="UI-facing count of rows accepted and persisted into the ledger (always equals persisted_rows).",
    )

    @model_validator(mode="after")
    def _check_invariants(self) -> "IngestionCounts":
        total = self.valid_rows + self.duplicate_rows + self.rejected_rows
        if self.received_rows != total:
            raise ValueError(
                f"Row accounting mismatch: received_rows ({self.received_rows}) "
                f"!= valid_rows ({self.valid_rows}) + duplicate_rows ({self.duplicate_rows}) "
                f"+ rejected_rows ({self.rejected_rows})."
            )
        if self.accepted_rows != self.persisted_rows:
            raise ValueError(
                f"accepted_rows ({self.accepted_rows}) must equal persisted_rows ({self.persisted_rows})."
            )
        if self.persisted_rows > self.valid_rows:
            raise ValueError(
                f"persisted_rows ({self.persisted_rows}) cannot exceed valid_rows ({self.valid_rows})."
            )
        return self


class NormalizedTransfer(BaseModel):
    """Normalized directed transfer record compatible with custom CSV and future IBM adapter."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    transfer_id: str = Field(min_length=1)
    sender_id: str = Field(min_length=1)
    receiver_id: str = Field(min_length=1)
    occurred_at: AwareDatetime
    observed_at: AwareDatetime
    available_at: AwareDatetime | None = Field(
        default=None,
        description="UTC availability timestamp: max(occurred_at, observed_at). Computed automatically if omitted.",
    )
    observed_at_assumed: bool = False
    paid_minor: int = Field(gt=0, le=MAX_BIGINT)
    paid_currency: str = Field(min_length=1)
    paid_currency_scale: int | None = Field(
        default=None,
        ge=0,
        description="Decimal places for paid_minor (e.g., 2 for INR paise). Null when source scale is unclear.",
    )
    received_minor: int = Field(gt=0, le=MAX_BIGINT)
    received_currency: str = Field(min_length=1)
    received_currency_scale: int | None = Field(
        default=None,
        ge=0,
        description="Decimal places for received_minor (e.g., 2 for INR paise). Null when source scale is unclear.",
    )
    paid_raw: str | None = Field(
        default=None,
        description="Original unscaled decimal string for IBM rows when scaling is unclear.",
    )
    received_raw: str | None = Field(
        default=None,
        description="Original unscaled decimal string for IBM rows when scaling is unclear.",
    )
    source_row_id: str = Field(
        min_length=1,
        description="Stable source row identifier (e.g., 'row:2' for custom CSV or IBM source row key).",
    )

    @field_validator("paid_minor", "received_minor", mode="before")
    @classmethod
    def _strict_minor_int(cls, value: Any) -> int:
        return _validate_positive_minor_int(value)

    @field_validator("occurred_at", "observed_at", "available_at", mode="after")
    @classmethod
    def _normalize_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return _ensure_utc(value)

    @model_validator(mode="after")
    def _derive_available_at(self) -> "NormalizedTransfer":
        expected = max(self.occurred_at, self.observed_at)
        if self.available_at is None:
            object.__setattr__(self, "available_at", expected)
        elif self.available_at != expected:
            raise ValueError("available_at must equal max(occurred_at, observed_at) in UTC.")
        return self


class IngestionResult(BaseModel):
    """Structured output from parsing and validating an input file before storage persistence."""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    source: RunSource = "custom_csv"
    source_name: str = Field(min_length=1)
    file_sha256: str = Field(min_length=1)
    schema_version: str = Field(default=SCHEMA_VERSION, min_length=1)
    transfers: list[NormalizedTransfer] = Field(default_factory=list)
    counts: IngestionCounts
    window_start: AwareDatetime | None = None
    window_end: AwareDatetime | None = None
    assumptions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[RowError] = Field(default_factory=list, max_length=MAX_REPORTED_ERRORS)
    total_error_count: int = Field(default=0, ge=0)
    errors_truncated: bool = False

    @field_validator("window_start", "window_end", mode="after")
    @classmethod
    def _normalize_window_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return _ensure_utc(value)

    @model_validator(mode="after")
    def _check_consistency(self) -> "IngestionResult":
        if self.total_error_count < len(self.errors):
            raise ValueError("total_error_count cannot be less than len(errors).")
        expected_truncated = self.total_error_count > len(self.errors)
        if self.errors_truncated != expected_truncated:
            raise ValueError("errors_truncated must reflect whether total_error_count > len(errors).")
        if self.ok:
            if self.total_error_count != 0 or self.errors:
                raise ValueError("A successful IngestionResult cannot contain errors.")
            if len(self.transfers) != self.counts.valid_rows:
                raise ValueError("Successful IngestionResult transfers length must equal counts.valid_rows.")
            if self.counts.rejected_rows != 0:
                raise ValueError("A successful IngestionResult cannot have rejected_rows > 0.")
        else:
            if self.transfers:
                raise ValueError("A failed IngestionResult must not expose transfers for persistence.")
            if self.counts.persisted_rows != 0 or self.counts.accepted_rows != 0:
                raise ValueError("A failed IngestionResult must have persisted_rows == accepted_rows == 0.")
        return self


class RunRecord(BaseModel):
    """Persisted metadata for a single isolated investigation run."""

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1)
    source: RunSource
    source_name: str = Field(min_length=1)
    schema_version: str = Field(default=SCHEMA_VERSION, min_length=1)
    status: RunStatus
    file_sha256: str | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime
    window_start: AwareDatetime | None = None
    window_end: AwareDatetime | None = None
    counts: IngestionCounts
    assumptions: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[RowError] = Field(default_factory=list, max_length=MAX_REPORTED_ERRORS)
    total_error_count: int = Field(default=0, ge=0)
    errors_truncated: bool = False

    @field_validator("created_at", "updated_at", "window_start", "window_end", mode="after")
    @classmethod
    def _normalize_utc(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return _ensure_utc(value)

    @model_validator(mode="after")
    def _check_status_accounting(self) -> "RunRecord":
        if self.total_error_count < len(self.errors):
            raise ValueError("total_error_count cannot be less than len(errors).")
        expected_truncated = self.total_error_count > len(self.errors)
        if self.errors_truncated != expected_truncated:
            raise ValueError("errors_truncated must reflect whether total_error_count > len(errors).")
        if self.status != "ready" and (self.counts.persisted_rows != 0 or self.counts.accepted_rows != 0):
            raise ValueError("Non-ready runs must have persisted_rows == accepted_rows == 0.")
        if self.status == "ready" and self.counts.persisted_rows != self.counts.valid_rows:
            raise ValueError("Ready runs must have persisted_rows == valid_rows.")
        return self
