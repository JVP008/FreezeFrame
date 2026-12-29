"""Thread-safe DuckDB implementation of RunStoreProtocol.

Concurrency note:
    The internal `threading.RLock` serializes DuckDB access across threads
    within a single Python app process ONLY. It does NOT coordinate concurrent
    access across multiple OS processes sharing the same DuckDB database file.

Connection note:
    Every operation opens a short-lived read-write connection
    (`duckdb.connect(str(db_path))`, default `read_only=False`) with
    `SET TimeZone='UTC'`. Using default `read_only=False` matches
    `api/app/main.py` lifespan initialization and `tests/test_sample.py`,
    avoiding DuckDB same-process configuration conflicts.
"""

from collections.abc import Sequence
from datetime import datetime, timezone
import json
from pathlib import Path
import threading
from typing import Any

import duckdb
from pydantic import ValidationError

from api.shared.constants import MAX_BIGINT, MAX_REPORTED_ERRORS
from api.shared.errors import (
    DataIntegrityError,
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

from .schema import initialize_schema

_VALID_STATUSES: frozenset[str] = frozenset({"processing", "ready", "failed"})

_RUN_COLUMNS = (
    "run_id, source, source_name, schema_version, status, file_sha256, "
    "created_at, updated_at, window_start, window_end, "
    "received_rows, valid_rows, duplicate_rows, rejected_rows, "
    "persisted_rows, accepted_rows, "
    "assumptions_json, warnings_json, errors_json, "
    "total_error_count, errors_truncated"
)

_INSERT_RUN_SQL = (
    f"INSERT INTO runs ({_RUN_COLUMNS}) VALUES ("
    "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)

_SELECT_RUN_BY_ID_SQL = f"SELECT {_RUN_COLUMNS} FROM runs WHERE run_id = ?"

_LIST_RUNS_SQL = (
    f"SELECT {_RUN_COLUMNS} FROM runs "
    "ORDER BY created_at DESC, run_id ASC LIMIT ?"
)

_TRANSFER_COLUMNS = (
    "run_id, transfer_id, sender_id, receiver_id, "
    "occurred_at, observed_at, available_at, observed_at_assumed, "
    "paid_minor, paid_currency, paid_currency_scale, "
    "received_minor, received_currency, received_currency_scale, "
    "paid_raw, received_raw, source_row_id"
)

_TRANSFER_ROW_PLACEHOLDERS = "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"

_TRANSFER_INSERT_PREFIX = f"INSERT INTO transfers ({_TRANSFER_COLUMNS}) VALUES "

_TRANSFER_INSERT_BATCH_SIZE = 500

_SELECT_TRANSFERS_ALL_SQL = (
    "SELECT transfer_id, sender_id, receiver_id, "
    "occurred_at, observed_at, available_at, observed_at_assumed, "
    "paid_minor, paid_currency, paid_currency_scale, "
    "received_minor, received_currency, received_currency_scale, "
    "paid_raw, received_raw, source_row_id "
    "FROM transfers WHERE run_id = ? "
    "ORDER BY occurred_at ASC, transfer_id ASC"
)

_SELECT_TRANSFERS_AS_OF_SQL = (
    "SELECT transfer_id, sender_id, receiver_id, "
    "occurred_at, observed_at, available_at, observed_at_assumed, "
    "paid_minor, paid_currency, paid_currency_scale, "
    "received_minor, received_currency, received_currency_scale, "
    "paid_raw, received_raw, source_row_id "
    "FROM transfers "
    "WHERE run_id = ? AND occurred_at <= ? AND observed_at <= ? "
    "ORDER BY occurred_at ASC, transfer_id ASC"
)

_RUN_EXISTS_SQL = "SELECT 1 FROM runs WHERE run_id = ?"


def _to_utc_aware(value: datetime, *, field: str, use_value_error: bool = False) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        message = f"{field} must be a timezone-aware datetime."
        if use_value_error:
            raise ValueError(message)
        raise DataIntegrityError(message, field=field)
    return value.astimezone(timezone.utc)


def _optional_utc(value: datetime | None, *, field: str) -> datetime | None:
    if value is None:
        return None
    return _to_utc_aware(value, field=field)


def _require_strict_minor_int(value: Any, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise DataIntegrityError(
            f"{field} must be an exact integer in minor units.",
            field=field,
        )
    if value <= 0 or value > MAX_BIGINT:
        raise DataIntegrityError(
            f"{field} must be between 1 and {MAX_BIGINT}.",
            field=field,
        )
    return value


def _require_optional_non_negative_int(value: Any, *, field: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise DataIntegrityError(
            f"{field} must be null or a non-negative integer.",
            field=field,
        )
    return value


def _row_to_run_record(row: tuple[Any, ...]) -> RunRecord:
    try:
        assumptions = json.loads(row[16])
        warnings = json.loads(row[17])
        raw_errors = json.loads(row[18])
        errors = [RowError.model_validate(item) for item in raw_errors]
        counts = IngestionCounts(
            received_rows=row[10],
            valid_rows=row[11],
            duplicate_rows=row[12],
            rejected_rows=row[13],
            persisted_rows=row[14],
            accepted_rows=row[15],
        )
        return RunRecord(
            run_id=row[0],
            source=row[1],
            source_name=row[2],
            schema_version=row[3],
            status=row[4],
            file_sha256=row[5],
            created_at=row[6].astimezone(timezone.utc),
            updated_at=row[7].astimezone(timezone.utc),
            window_start=row[8].astimezone(timezone.utc) if row[8] is not None else None,
            window_end=row[9].astimezone(timezone.utc) if row[9] is not None else None,
            counts=counts,
            assumptions=assumptions,
            warnings=warnings,
            errors=errors,
            total_error_count=row[19],
            errors_truncated=bool(row[20]),
        )
    except (json.JSONDecodeError, TypeError, ValidationError, ValueError) as exc:
        raise DataIntegrityError("Stored run record failed integrity validation.") from exc


def _row_to_transfer(row: tuple[Any, ...]) -> NormalizedTransfer:
    try:
        return NormalizedTransfer(
            transfer_id=row[0],
            sender_id=row[1],
            receiver_id=row[2],
            occurred_at=row[3].astimezone(timezone.utc),
            observed_at=row[4].astimezone(timezone.utc),
            available_at=row[5].astimezone(timezone.utc),
            observed_at_assumed=bool(row[6]),
            paid_minor=int(row[7]),
            paid_currency=row[8],
            paid_currency_scale=int(row[9]) if row[9] is not None else None,
            received_minor=int(row[10]),
            received_currency=row[11],
            received_currency_scale=int(row[12]) if row[12] is not None else None,
            paid_raw=row[13],
            received_raw=row[14],
            source_row_id=row[15],
        )
    except (TypeError, ValidationError, ValueError) as exc:
        raise DataIntegrityError("Stored transfer record failed integrity validation.") from exc


def _prepare_transfer_tuple(run_id: str, transfer: NormalizedTransfer) -> tuple[Any, ...]:
    occurred_at = _to_utc_aware(transfer.occurred_at, field="occurred_at")
    observed_at = _to_utc_aware(transfer.observed_at, field="observed_at")
    expected_available = max(occurred_at, observed_at)
    if transfer.available_at is None:
        available_at = expected_available
    else:
        available_at = _to_utc_aware(transfer.available_at, field="available_at")
        if available_at != expected_available:
            raise DataIntegrityError(
                "available_at must equal max(occurred_at, observed_at) in UTC.",
                field="available_at",
            )

    paid_minor = _require_strict_minor_int(transfer.paid_minor, field="paid_minor")
    received_minor = _require_strict_minor_int(transfer.received_minor, field="received_minor")
    paid_scale = _require_optional_non_negative_int(
        transfer.paid_currency_scale,
        field="paid_currency_scale",
    )
    received_scale = _require_optional_non_negative_int(
        transfer.received_currency_scale,
        field="received_currency_scale",
    )

    if not transfer.transfer_id:
        raise DataIntegrityError("transfer_id must be non-empty.", field="transfer_id")
    if not transfer.sender_id:
        raise DataIntegrityError("sender_id must be non-empty.", field="sender_id")
    if not transfer.receiver_id:
        raise DataIntegrityError("receiver_id must be non-empty.", field="receiver_id")
    if not transfer.paid_currency:
        raise DataIntegrityError("paid_currency must be non-empty.", field="paid_currency")
    if not transfer.received_currency:
        raise DataIntegrityError("received_currency must be non-empty.", field="received_currency")
    if not transfer.source_row_id:
        raise DataIntegrityError("source_row_id must be non-empty.", field="source_row_id")

    return (
        run_id,
        str(transfer.transfer_id),
        str(transfer.sender_id),
        str(transfer.receiver_id),
        occurred_at,
        observed_at,
        available_at,
        bool(transfer.observed_at_assumed),
        paid_minor,
        str(transfer.paid_currency),
        paid_scale,
        received_minor,
        str(transfer.received_currency),
        received_scale,
        transfer.paid_raw,
        transfer.received_raw,
        str(transfer.source_row_id),
    )


def _parse_utc_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _matches_legacy_snapshot(saved_snapshot: Any, current_snapshot: Any) -> bool:
    """Match pre-``later_evidence_visible_from`` snapshots only when unambiguous."""
    if not isinstance(saved_snapshot, dict) or not isinstance(current_snapshot, dict):
        return False
    if (
        "later_evidence_visible_from" in saved_snapshot
        or "later_evidence_visible_from" not in current_snapshot
    ):
        return False
    without_field = {
        k: v for k, v in current_snapshot.items() if k != "later_evidence_visible_from"
    }
    if saved_snapshot != without_field:
        return False

    later_ids = current_snapshot.get("later_evidence_ids")
    visible_map = current_snapshot.get("later_evidence_visible_from")
    transfers = current_snapshot.get("transfers")
    if (
        not isinstance(later_ids, list)
        or not isinstance(visible_map, dict)
        or not isinstance(transfers, list)
        or set(visible_map.keys()) != set(later_ids)
    ):
        return False
    if not later_ids:
        return visible_map == {}

    first_alert = _parse_utc_iso(current_snapshot.get("first_alert_at"))
    if first_alert is None:
        return False
    available_by_id: dict[str, datetime] = {}
    for transfer in transfers:
        if not isinstance(transfer, dict):
            return False
        tid = transfer.get("transfer_id")
        avail = _parse_utc_iso(transfer.get("available_at"))
        if not isinstance(tid, str) or tid in available_by_id or avail is None:
            return False
        available_by_id[tid] = avail

    for tid in later_ids:
        avail = available_by_id.get(tid)
        recorded = _parse_utc_iso(visible_map.get(tid))
        if avail is None or recorded is None or avail <= first_alert or recorded != avail:
            return False
    return True


def _safe_rollback(db: duckdb.DuckDBPyConnection) -> None:
    try:
        db.execute("ROLLBACK")
    except duckdb.Error:
        pass


class DuckDBStore:
    """DuckDB-backed store for isolated investigation runs and transfers."""

    def __init__(self, db_path: str | Path) -> None:
        self._db_path = Path(db_path)
        self._lock = threading.RLock()

    def _open_connection(self) -> duckdb.DuckDBPyConnection:
        db = duckdb.connect(str(self._db_path))
        try:
            db.execute("SET TimeZone='UTC'")
        except Exception:
            db.close()
            raise
        return db

    def initialize(self) -> None:
        """Create parent directory if needed and initialize schema idempotently."""
        with self._lock:
            try:
                self._db_path.parent.mkdir(parents=True, exist_ok=True)
                with self._open_connection() as db:
                    initialize_schema(db)
            except OSError as exc:
                raise StorageError("Failed to prepare database directory.") from exc
            except duckdb.Error as exc:
                raise StorageError("Failed to initialize database schema.") from exc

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
    ) -> RunRecord:
        """Atomically persist a run record and its full batch of normalized transfers."""
        if not isinstance(run_id, str) or not run_id.strip():
            raise DataIntegrityError("run_id must be a non-empty string.", field="run_id")
        if status not in _VALID_STATUSES:
            raise DataIntegrityError(
                "status must be one of 'processing', 'ready', or 'failed'.",
                field="status",
            )
        if not isinstance(counts, IngestionCounts):
            raise DataIntegrityError("counts must be an IngestionCounts instance.", field="counts")

        transfer_list = list(transfers)
        assumption_list = list(assumptions)
        warning_list = list(warnings)
        error_list = list(errors)

        if len(error_list) > MAX_REPORTED_ERRORS:
            raise DataIntegrityError(
                f"errors cannot exceed {MAX_REPORTED_ERRORS} entries.",
                field="errors",
            )

        # Enforce row accounting invariants before opening a write transaction.
        expected_total = counts.valid_rows + counts.duplicate_rows + counts.rejected_rows
        if counts.received_rows != expected_total:
            raise DataIntegrityError(
                "received_rows must equal valid_rows + duplicate_rows + rejected_rows.",
                field="counts",
            )
        if counts.accepted_rows != counts.persisted_rows:
            raise DataIntegrityError(
                "accepted_rows must equal persisted_rows.",
                field="counts",
            )
        if counts.persisted_rows > counts.valid_rows:
            raise DataIntegrityError(
                "persisted_rows cannot exceed valid_rows.",
                field="counts",
            )

        if status == "ready":
            if not (
                len(transfer_list)
                == counts.persisted_rows
                == counts.accepted_rows
                == counts.valid_rows
            ):
                raise DataIntegrityError(
                    "For ready runs, len(transfers), persisted_rows, accepted_rows, "
                    "and valid_rows must all be equal.",
                    field="counts",
                )
        else:
            if (
                len(transfer_list) != 0
                or counts.persisted_rows != 0
                or counts.accepted_rows != 0
            ):
                raise DataIntegrityError(
                    "For non-ready runs, transfers must be empty and persisted_rows "
                    "and accepted_rows must be 0.",
                    field="counts",
                )

        utc_window_start = _optional_utc(window_start, field="window_start")
        utc_window_end = _optional_utc(window_end, field="window_end")
        now_utc = datetime.now(timezone.utc)

        try:
            run_record = RunRecord(
                run_id=run_id,
                source=source,
                source_name=source_name,
                schema_version=schema_version,
                status=status,
                file_sha256=file_sha256,
                created_at=now_utc,
                updated_at=now_utc,
                window_start=utc_window_start,
                window_end=utc_window_end,
                counts=counts,
                assumptions=assumption_list,
                warnings=warning_list,
                errors=error_list,
                total_error_count=total_error_count,
                errors_truncated=errors_truncated,
            )
        except ValidationError as exc:
            raise DataIntegrityError("Run metadata failed integrity validation.") from exc

        prepared_rows = [_prepare_transfer_tuple(run_record.run_id, item) for item in transfer_list]

        assumptions_json = json.dumps(run_record.assumptions, ensure_ascii=False)
        warnings_json = json.dumps(run_record.warnings, ensure_ascii=False)
        errors_json = json.dumps(
            [err.model_dump(mode="json") for err in run_record.errors],
            ensure_ascii=False,
        )

        run_params = (
            run_record.run_id,
            run_record.source,
            run_record.source_name,
            run_record.schema_version,
            run_record.status,
            run_record.file_sha256,
            run_record.created_at,
            run_record.updated_at,
            run_record.window_start,
            run_record.window_end,
            run_record.counts.received_rows,
            run_record.counts.valid_rows,
            run_record.counts.duplicate_rows,
            run_record.counts.rejected_rows,
            run_record.counts.persisted_rows,
            run_record.counts.accepted_rows,
            assumptions_json,
            warnings_json,
            errors_json,
            run_record.total_error_count,
            run_record.errors_truncated,
        )

        with self._lock:
            try:
                with self._open_connection() as db:
                    db.execute("BEGIN")
                    try:
                        existing = db.execute(_RUN_EXISTS_SQL, [run_record.run_id]).fetchone()
                        if existing is not None:
                            _safe_rollback(db)
                            raise RunAlreadyExistsError(run_record.run_id)

                        db.execute(_INSERT_RUN_SQL, run_params)
                        if prepared_rows:
                            self._insert_transfers_in_tx(db, prepared_rows)

                        db.execute("COMMIT")
                    except (RunAlreadyExistsError, DataIntegrityError):
                        _safe_rollback(db)
                        raise
                    except duckdb.ConstraintException as exc:
                        _safe_rollback(db)
                        raise DataIntegrityError(
                            "Run or transfer batch violated a database integrity constraint."
                        ) from exc
                    except Exception:
                        _safe_rollback(db)
                        raise
            except (RunAlreadyExistsError, DataIntegrityError):
                raise
            except duckdb.Error as exc:
                raise StorageError("Failed to persist run and transfers.") from exc

        return run_record

    def _insert_transfers_in_tx(
        self,
        db: duckdb.DuckDBPyConnection,
        rows: list[tuple[Any, ...]],
    ) -> None:
        # Chunked multi-row parameterized INSERT (? placeholders only, zero data
        # interpolation). Relies on DuckDB's PRIMARY KEY (run_id, transfer_id) and
        # CHECK constraints inside the active transaction so any conflict or
        # violation triggers an atomic ROLLBACK of both tables.
        for start in range(0, len(rows), _TRANSFER_INSERT_BATCH_SIZE):
            chunk = rows[start : start + _TRANSFER_INSERT_BATCH_SIZE]
            values_sql = ", ".join([_TRANSFER_ROW_PLACEHOLDERS] * len(chunk))
            params = [value for row in chunk for value in row]
            db.execute(_TRANSFER_INSERT_PREFIX + values_sql, params)

    def get_run(self, run_id: str) -> RunRecord:
        """Fetch a persisted run record by run_id or raise RunNotFoundError."""
        with self._lock:
            try:
                with self._open_connection() as db:
                    row = db.execute(_SELECT_RUN_BY_ID_SQL, [run_id]).fetchone()
            except duckdb.Error as exc:
                raise StorageError("Failed to read run metadata.") from exc

        if row is None:
            raise RunNotFoundError(run_id)
        return _row_to_run_record(row)

    def list_runs(self, *, limit: int = 50) -> list[RunRecord]:
        """List persisted runs ordered newest first, tie-broken by run_id ascending."""
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            raise ValueError("limit must be an integer >= 1.")

        with self._lock:
            try:
                with self._open_connection() as db:
                    rows = db.execute(_LIST_RUNS_SQL, [limit]).fetchall()
            except duckdb.Error as exc:
                raise StorageError("Failed to list runs.") from exc

        return [_row_to_run_record(row) for row in rows]

    def get_transfers(
        self,
        run_id: str,
        *,
        as_of: datetime | None = None,
    ) -> list[NormalizedTransfer]:
        """Return transfers for a run, optionally filtered to occurred_at <= as_of and observed_at <= as_of."""
        as_of_utc: datetime | None = None
        if as_of is not None:
            as_of_utc = _to_utc_aware(as_of, field="as_of", use_value_error=True)

        with self._lock:
            try:
                with self._open_connection() as db:
                    exists = db.execute(_RUN_EXISTS_SQL, [run_id]).fetchone()
                    if exists is None:
                        raise RunNotFoundError(run_id)

                    if as_of_utc is None:
                        rows = db.execute(_SELECT_TRANSFERS_ALL_SQL, [run_id]).fetchall()
                    else:
                        rows = db.execute(
                            _SELECT_TRANSFERS_AS_OF_SQL,
                            [run_id, as_of_utc, as_of_utc],
                        ).fetchall()
            except RunNotFoundError:
                raise
            except duckdb.Error as exc:
                raise StorageError("Failed to read transfers for run.") from exc

        return [_row_to_transfer(row) for row in rows]

    def save_review(self, entry: dict, snapshot: dict) -> None:
        """Persist the actual evidence, not just the IDs or current ranking."""
        try:
            with self._lock, self._open_connection() as db:
                db.execute(
                    "INSERT INTO investigation_reviews VALUES (?, ?, ?, ?, ?)",
                    [entry["review_id"], snapshot["run_id"], snapshot["case_id"],
                     json.dumps(entry), json.dumps(snapshot)],
                )
        except (KeyError, TypeError, ValueError) as exc:
            raise DataIntegrityError("Invalid review or snapshot payload.") from exc
        except duckdb.Error as exc:
            raise StorageError("Failed to save investigation review.") from exc

    def matching_review(self, review_id: str, snapshot: dict) -> dict | None:
        try:
            with self._lock, self._open_connection() as db:
                row = db.execute(
                    """SELECT review_json, snapshot_json FROM investigation_reviews
                       WHERE review_id = ? AND run_id = ? AND case_id = ?""",
                    [review_id, snapshot["run_id"], snapshot["case_id"]],
                ).fetchone()
        except (KeyError, TypeError) as exc:
            raise DataIntegrityError("Invalid snapshot payload for review lookup.") from exc
        except duckdb.Error as exc:
            raise StorageError("Failed to read investigation review.") from exc
        if row is None:
            return None
        try:
            saved_snapshot = json.loads(row[1])
            saved_review = json.loads(row[0])
        except (json.JSONDecodeError, TypeError) as exc:
            raise DataIntegrityError("Stored investigation review failed integrity validation.") from exc
        if saved_snapshot == snapshot or _matches_legacy_snapshot(saved_snapshot, snapshot):
            return saved_review
        return None
