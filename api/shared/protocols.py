"""Canonical typed protocols shared across ingestion, storage, and API routes.

Explicit signatures are enforced everywhere; avoid unrestricted **kwargs.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol, runtime_checkable

from .constants import MAX_UPLOAD_BYTES
from .models import (
    IngestionCounts,
    IngestionResult,
    NormalizedTransfer,
    RowError,
    RunRecord,
    RunSource,
    RunStatus,
)


@runtime_checkable
class CsvIngestorProtocol(Protocol):
    """Callable interface for parsing and validating custom CSV uploads."""

    def __call__(
        self,
        data: bytes,
        *,
        filename: str = "upload.csv",
        max_bytes: int = MAX_UPLOAD_BYTES,
    ) -> IngestionResult: ...


@runtime_checkable
class RunStoreProtocol(Protocol):
    """Persistence contract for isolated investigation runs and transfers."""

    def initialize(self) -> None: ...

    def create_run_with_transfers(
        self,
        *,
        run_id: str,
        source: RunSource,
        source_name: str,
        schema_version: str,
        status: RunStatus,
        file_sha256: str | None,
        transfers: Sequence[NormalizedTransfer],
        counts: IngestionCounts,
        window_start: datetime | None,
        window_end: datetime | None,
        assumptions: Sequence[str],
        warnings: Sequence[str],
        errors: Sequence[RowError],
        total_error_count: int,
        errors_truncated: bool,
    ) -> RunRecord: ...

    def get_run(self, run_id: str) -> RunRecord: ...

    def list_runs(self, *, limit: int = 50) -> list[RunRecord]: ...

    def get_transfers(
        self,
        run_id: str,
        *,
        as_of: datetime | None = None,
    ) -> list[NormalizedTransfer]: ...
