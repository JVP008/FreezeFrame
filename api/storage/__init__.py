"""DuckDB persistence layer for FreezeFrame investigation runs and transfers."""

from api.shared.errors import (
    DataIntegrityError,
    FreezeFrameError,
    RunAlreadyExistsError,
    RunNotFoundError,
    StorageError,
)
from api.shared.models import (
    IngestionCounts,
    NormalizedTransfer,
    RowError,
    RunRecord,
    RunSource,
    RunStatus,
)
from api.shared.protocols import RunStoreProtocol

from .schema import RUNS_TABLE_DDL, TRANSFERS_TABLE_DDL, initialize_schema
from .store import DuckDBStore

__all__ = [
    "DataIntegrityError",
    "DuckDBStore",
    "FreezeFrameError",
    "IngestionCounts",
    "NormalizedTransfer",
    "RUNS_TABLE_DDL",
    "RowError",
    "RunAlreadyExistsError",
    "RunNotFoundError",
    "RunRecord",
    "RunSource",
    "RunStatus",
    "RunStoreProtocol",
    "StorageError",
    "TRANSFERS_TABLE_DDL",
    "initialize_schema",
]
