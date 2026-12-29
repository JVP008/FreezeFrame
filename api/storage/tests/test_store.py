"""Deterministic test suite for DuckDBStore and FreezeFrame storage schema."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import time

import duckdb
import pytest

from api.shared.constants import MAX_BIGINT, SCHEMA_VERSION
from api.shared.errors import (
    DataIntegrityError,
    RunAlreadyExistsError,
    RunNotFoundError,
)
from api.shared.models import (
    IngestionCounts,
    NormalizedTransfer,
    RowError,
)
from api.shared.protocols import RunStoreProtocol
from api.storage import (
    RUNS_TABLE_DDL,
    TRANSFERS_TABLE_DDL,
    DuckDBStore,
    initialize_schema,
)


def _utc(year: int, month: int, day: int, hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)


def _make_transfer(
    transfer_id: str,
    *,
    sender_id: str = "00123",
    receiver_id: str = "00456",
    occurred_at: datetime | None = None,
    observed_at: datetime | None = None,
    observed_at_assumed: bool = False,
    paid_minor: int = 10_000,
    paid_currency: str = "INR",
    paid_currency_scale: int | None = 2,
    received_minor: int = 10_000,
    received_currency: str = "INR",
    received_currency_scale: int | None = 2,
    paid_raw: str | None = None,
    received_raw: str | None = None,
    source_row_id: str = "row:2",
) -> NormalizedTransfer:
    occ = occurred_at or _utc(2026, 1, 1, 9, 0)
    obs = observed_at or occ
    return NormalizedTransfer(
        transfer_id=transfer_id,
        sender_id=sender_id,
        receiver_id=receiver_id,
        occurred_at=occ,
        observed_at=obs,
        observed_at_assumed=observed_at_assumed,
        paid_minor=paid_minor,
        paid_currency=paid_currency,
        paid_currency_scale=paid_currency_scale,
        received_minor=received_minor,
        received_currency=received_currency,
        received_currency_scale=received_currency_scale,
        paid_raw=paid_raw,
        received_raw=received_raw,
        source_row_id=source_row_id,
    )


def _ready_counts(valid: int, duplicate: int = 0) -> IngestionCounts:
    return IngestionCounts(
        received_rows=valid + duplicate,
        valid_rows=valid,
        duplicate_rows=duplicate,
        rejected_rows=0,
        persisted_rows=valid,
        accepted_rows=valid,
    )


def _persist_ready(
    store: DuckDBStore,
    run_id: str,
    transfers: list[NormalizedTransfer],
    *,
    duplicate_rows: int = 0,
    source: str = "custom_csv",
    source_name: str = "sample.csv",
    assumptions: list[str] | None = None,
    warnings: list[str] | None = None,
):
    window_start = min(t.occurred_at for t in transfers) if transfers else None
    window_end = max(t.available_at for t in transfers) if transfers else None
    return store.create_run_with_transfers(
        run_id=run_id,
        source=source,
        source_name=source_name,
        schema_version=SCHEMA_VERSION,
        status="ready",
        file_sha256="a" * 64,
        transfers=transfers,
        counts=_ready_counts(len(transfers), duplicate=duplicate_rows),
        window_start=window_start,
        window_end=window_end,
        assumptions=assumptions or [],
        warnings=warnings or [],
        errors=[],
        total_error_count=0,
        errors_truncated=False,
    )


def _create_demo_table(db_path) -> None:
    with duckdb.connect(str(db_path)) as db:
        db.execute(
            """CREATE OR REPLACE TABLE demo_transfers (
                transfer_id VARCHAR PRIMARY KEY, sender_id VARCHAR, receiver_id VARCHAR,
                occurred_at TIMESTAMPTZ, amount_paise BIGINT, currency VARCHAR,
                observed_at TIMESTAMPTZ)"""
        )
        db.execute(
            "INSERT INTO demo_transfers VALUES (?, ?, ?, ?, ?, ?, ?)",
            ["T01", "A01", "A02", _utc(2026, 1, 1, 9, 0), 50000, "INR", _utc(2026, 1, 1, 9, 0)],
        )


def test_protocol_conformance(tmp_path):
    store = DuckDBStore(tmp_path / "nested" / "app.duckdb")
    assert isinstance(store, RunStoreProtocol)


def test_schema_exports_and_idempotent_init_with_demo_table(tmp_path):
    assert "CREATE TABLE IF NOT EXISTS runs" in RUNS_TABLE_DDL
    assert "CREATE TABLE IF NOT EXISTS transfers" in TRANSFERS_TABLE_DDL

    db_path = tmp_path / "sub" / "freeze.duckdb"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    _create_demo_table(db_path)

    with duckdb.connect(str(db_path)) as db:
        initialize_schema(db)
        initialize_schema(db)

    store = DuckDBStore(db_path)
    store.initialize()
    store.initialize()

    with duckdb.connect(str(db_path)) as db:
        tables = {row[0] for row in db.execute("SHOW TABLES").fetchall()}
        demo_rows = db.execute("SELECT transfer_id, amount_paise FROM demo_transfers").fetchall()

    assert {"demo_transfers", "runs", "transfers"}.issubset(tables)
    assert demo_rows == [("T01", 50000)]


def test_persistence_across_store_reopen(tmp_path):
    db_path = tmp_path / "persist.duckdb"
    store1 = DuckDBStore(db_path)
    store1.initialize()

    t1 = _make_transfer("00001", source_row_id="row:2")
    created = _persist_ready(
        store1,
        "run-persist-1",
        [t1],
        duplicate_rows=1,
        assumptions=["observed_at defaulted to occurred_at"],
        warnings=["1 exact duplicate collapsed"],
    )

    store2 = DuckDBStore(db_path)
    fetched = store2.get_run("run-persist-1")
    assert fetched.run_id == created.run_id
    assert fetched.counts.received_rows == 2
    assert fetched.counts.valid_rows == 1
    assert fetched.counts.duplicate_rows == 1
    assert fetched.counts.rejected_rows == 0
    assert fetched.counts.persisted_rows == 1
    assert fetched.counts.accepted_rows == 1
    assert fetched.assumptions == ["observed_at defaulted to occurred_at"]
    assert fetched.warnings == ["1 exact duplicate collapsed"]

    transfers = store2.get_transfers("run-persist-1")
    assert transfers == [t1]


def test_failed_and_processing_runs_accounting(tmp_path):
    store = DuckDBStore(tmp_path / "status.duckdb")
    store.initialize()

    err = RowError(
        row=3,
        field="amount_paise",
        code="invalid_amount",
        message="Amount must be positive integer minor units.",
        transfer_id="00099",
    )
    failed_counts = IngestionCounts(
        received_rows=5,
        valid_rows=3,
        duplicate_rows=1,
        rejected_rows=1,
        persisted_rows=0,
        accepted_rows=0,
    )
    failed = store.create_run_with_transfers(
        run_id="run-failed",
        source="custom_csv",
        source_name="bad.csv",
        schema_version=SCHEMA_VERSION,
        status="failed",
        file_sha256="b" * 64,
        transfers=[],
        counts=failed_counts,
        window_start=None,
        window_end=None,
        assumptions=[],
        warnings=[],
        errors=[err],
        total_error_count=1,
        errors_truncated=False,
    )
    assert failed.status == "failed"
    assert failed.counts.persisted_rows == 0
    assert failed.counts.accepted_rows == 0
    assert store.get_run("run-failed").errors == [err]
    assert store.get_transfers("run-failed") == []

    processing_counts = IngestionCounts(
        received_rows=0,
        valid_rows=0,
        duplicate_rows=0,
        rejected_rows=0,
        persisted_rows=0,
        accepted_rows=0,
    )
    store.create_run_with_transfers(
        run_id="run-processing",
        source="custom_csv",
        source_name="pending.csv",
        schema_version=SCHEMA_VERSION,
        status="processing",
        file_sha256=None,
        transfers=[],
        counts=processing_counts,
        window_start=None,
        window_end=None,
        assumptions=[],
        warnings=[],
        errors=[],
        total_error_count=0,
        errors_truncated=False,
    )
    assert store.get_run("run-processing").status == "processing"

    listed = store.list_runs(limit=10)
    assert [r.run_id for r in listed] == ["run-processing", "run-failed"]
    assert [r.run_id for r in store.list_runs(limit=1)] == ["run-processing"]

    with pytest.raises(ValueError):
        store.list_runs(limit=0)

    # Reject non-empty transfers or non-zero persisted counts on failed run
    with pytest.raises(DataIntegrityError):
        store.create_run_with_transfers(
            run_id="run-failed-bad",
            source="custom_csv",
            source_name="bad.csv",
            schema_version=SCHEMA_VERSION,
            status="failed",
            file_sha256="c" * 64,
            transfers=[_make_transfer("T01")],
            counts=failed_counts,
            window_start=None,
            window_end=None,
            assumptions=[],
            warnings=[],
            errors=[err],
            total_error_count=1,
            errors_truncated=False,
        )


def test_run_isolation_same_transfer_id(tmp_path):
    store = DuckDBStore(tmp_path / "isolation.duckdb")
    store.initialize()

    t_run1 = _make_transfer("T06", sender_id="A01", receiver_id="A02", paid_minor=111)
    t_run2 = _make_transfer("T06", sender_id="B01", receiver_id="B02", paid_minor=222)

    _persist_ready(store, "run-1", [t_run1])
    _persist_ready(store, "run-2", [t_run2])

    assert store.get_transfers("run-1") == [t_run1]
    assert store.get_transfers("run-2") == [t_run2]


def test_leading_zeros_max_bigint_and_nullable_ibm_scales(tmp_path):
    store = DuckDBStore(tmp_path / "precision.duckdb")
    store.initialize()

    t_max = _make_transfer(
        "00001",
        sender_id="00123",
        receiver_id="00009",
        paid_minor=MAX_BIGINT,
        received_minor=MAX_BIGINT - 1,
        paid_currency="INR",
        paid_currency_scale=2,
        received_currency="INR",
        received_currency_scale=2,
        source_row_id="row:2",
    )
    t_ibm = _make_transfer(
        "00002",
        sender_id="00888",
        receiver_id="00999",
        occurred_at=_utc(2026, 1, 1, 9, 5),
        paid_minor=123456,
        paid_currency="USD",
        paid_currency_scale=None,
        received_minor=102500,
        received_currency="EUR",
        received_currency_scale=None,
        paid_raw="1234.56",
        received_raw="1025.00",
        source_row_id="ibm:row:42",
    )

    _persist_ready(store, "run-ibm", [t_max, t_ibm], source="ibm_amlworld", source_name="hi_small.csv")
    rows = store.get_transfers("run-ibm")
    assert rows == [t_max, t_ibm]
    assert rows[0].transfer_id == "00001"
    assert rows[0].sender_id == "00123"
    assert rows[0].receiver_id == "00009"
    assert type(rows[0].paid_minor) is int
    assert rows[0].paid_minor == MAX_BIGINT
    assert rows[1].paid_currency_scale is None
    assert rows[1].received_currency_scale is None
    assert rows[1].paid_raw == "1234.56"
    assert rows[1].received_raw == "1025.00"


def test_atomic_rollback_on_duplicate_transfer_id_in_batch(tmp_path):
    db_path = tmp_path / "dup_batch.duckdb"
    store = DuckDBStore(db_path)
    store.initialize()

    t1 = _make_transfer("T01", source_row_id="row:2")
    t_dup = _make_transfer("T01", paid_minor=999, source_row_id="row:3")

    with pytest.raises(DataIntegrityError):
        _persist_ready(store, "run-dup-tx", [t1, t_dup])

    with duckdb.connect(str(db_path)) as db:
        runs_count = db.execute("SELECT count(*) FROM runs").fetchone()[0]
        transfers_count = db.execute("SELECT count(*) FROM transfers").fetchone()[0]

    assert runs_count == 0
    assert transfers_count == 0


def test_atomic_rollback_on_invalid_amount_and_injected_error(tmp_path, monkeypatch):
    db_path = tmp_path / "rollback.duckdb"
    store = DuckDBStore(db_path)
    store.initialize()

    t_good = _make_transfer("T01", source_row_id="row:2")
    t_bad_amount = NormalizedTransfer.model_construct(
        transfer_id="T02",
        sender_id="A01",
        receiver_id="A02",
        occurred_at=_utc(2026, 1, 1, 9, 0),
        observed_at=_utc(2026, 1, 1, 9, 0),
        available_at=_utc(2026, 1, 1, 9, 0),
        observed_at_assumed=False,
        paid_minor=-100,
        paid_currency="INR",
        paid_currency_scale=2,
        received_minor=100,
        received_currency="INR",
        received_currency_scale=2,
        paid_raw=None,
        received_raw=None,
        source_row_id="row:3",
    )

    with pytest.raises(DataIntegrityError):
        _persist_ready(store, "run-neg-amount", [t_good, t_bad_amount])

    t_float_amount = NormalizedTransfer.model_construct(
        transfer_id="T03",
        sender_id="A01",
        receiver_id="A02",
        occurred_at=_utc(2026, 1, 1, 9, 0),
        observed_at=_utc(2026, 1, 1, 9, 0),
        available_at=_utc(2026, 1, 1, 9, 0),
        observed_at_assumed=False,
        paid_minor=100.5,  # type: ignore[arg-type]
        paid_currency="INR",
        paid_currency_scale=2,
        received_minor=100,
        received_currency="INR",
        received_currency_scale=2,
        paid_raw=None,
        received_raw=None,
        source_row_id="row:4",
    )
    with pytest.raises(DataIntegrityError):
        _persist_ready(store, "run-float-amount", [t_good, t_float_amount])

    def _boom(db, rows):
        raise RuntimeError("injected mid-insert failure")

    monkeypatch.setattr(store, "_insert_transfers_in_tx", _boom)
    with pytest.raises(RuntimeError, match="injected mid-insert failure"):
        _persist_ready(store, "run-boom", [t_good])

    with duckdb.connect(str(db_path)) as db:
        runs_count = db.execute("SELECT count(*) FROM runs").fetchone()[0]
        transfers_count = db.execute("SELECT count(*) FROM transfers").fetchone()[0]

    assert runs_count == 0
    assert transfers_count == 0


def test_duplicate_run_id_and_unknown_run_id(tmp_path):
    store = DuckDBStore(tmp_path / "errors.duckdb")
    store.initialize()

    _persist_ready(store, "run-one", [_make_transfer("T01")])

    with pytest.raises(RunAlreadyExistsError):
        _persist_ready(store, "run-one", [_make_transfer("T02")])

    with pytest.raises(RunNotFoundError):
        store.get_run("missing-run")

    with pytest.raises(RunNotFoundError):
        store.get_transfers("missing-run")


def test_late_observation_filtering_and_naive_as_of(tmp_path):
    store = DuckDBStore(tmp_path / "as_of.duckdb")
    store.initialize()

    t_early = _make_transfer(
        "T01",
        occurred_at=_utc(2026, 1, 1, 9, 0),
        observed_at=_utc(2026, 1, 1, 9, 5),
        source_row_id="row:2",
    )
    t_late = _make_transfer(
        "T02",
        occurred_at=_utc(2026, 1, 1, 9, 0),
        observed_at=_utc(2026, 1, 1, 9, 11),
        source_row_id="row:3",
    )
    t_future = _make_transfer(
        "T03",
        occurred_at=_utc(2026, 1, 1, 9, 12),
        observed_at=_utc(2026, 1, 1, 9, 12),
        source_row_id="row:4",
    )
    _persist_ready(store, "run-time", [t_future, t_late, t_early])

    # Non-UTC offset equivalent to 09:08Z (+05:30 -> 14:38)
    ist = timezone(timedelta(hours=5, minutes=30))
    at_0908 = datetime(2026, 1, 1, 14, 38, tzinfo=ist)
    assert [t.transfer_id for t in store.get_transfers("run-time", as_of=at_0908)] == ["T01"]

    at_0911 = _utc(2026, 1, 1, 9, 11)
    assert [t.transfer_id for t in store.get_transfers("run-time", as_of=at_0911)] == ["T01", "T02"]

    assert [t.transfer_id for t in store.get_transfers("run-time")] == ["T01", "T02", "T03"]

    with pytest.raises(ValueError, match="timezone-aware"):
        store.get_transfers("run-time", as_of=datetime(2026, 1, 1, 9, 8))


def test_concurrent_reads_and_writes_single_store(tmp_path):
    store = DuckDBStore(tmp_path / "threads.duckdb")
    store.initialize()

    _persist_ready(store, "seed", [_make_transfer("T00")])

    def _writer(i: int) -> str:
        run_id = f"writer-{i}"
        _persist_ready(store, run_id, [_make_transfer(f"T{i:03d}")])
        return run_id

    def _reader(_: int) -> int:
        return len(store.get_transfers("seed"))

    with ThreadPoolExecutor(max_workers=8) as pool:
        write_futures = [pool.submit(_writer, i) for i in range(1, 9)]
        read_futures = [pool.submit(_reader, i) for i in range(1, 17)]
        written = [f.result() for f in write_futures]
        reads = [f.result() for f in read_futures]

    assert all(count == 1 for count in reads)
    assert len(written) == 8
    all_runs = store.list_runs(limit=50)
    assert len(all_runs) == 9


def test_demo_transfers_external_update_compatibility(tmp_path):
    """Mimics tests/test_sample.py updating demo_transfers via duckdb.connect(str(db_path))."""
    db_path = tmp_path / "compat.duckdb"
    _create_demo_table(db_path)

    store = DuckDBStore(db_path)
    store.initialize()
    _persist_ready(store, "run-compat", [_make_transfer("T01", paid_minor=777)])

    with duckdb.connect(str(db_path)) as db:
        db.execute(
            "UPDATE demo_transfers SET observed_at = occurred_at + INTERVAL 1 HOUR "
            "WHERE transfer_id = 'T01'"
        )
        demo_obs = db.execute(
            "SELECT observed_at FROM demo_transfers WHERE transfer_id = 'T01'"
        ).fetchone()[0]

    assert demo_obs.astimezone(timezone.utc) == _utc(2026, 1, 1, 10, 0)
    assert store.get_transfers("run-compat")[0].paid_minor == 777


@pytest.mark.parametrize("row_count", [1_000, 10_000])
def test_benchmark_insert_and_read(tmp_path, row_count: int):
    store = DuckDBStore(tmp_path / f"bench_{row_count}.duckdb")
    store.initialize()

    base = _utc(2026, 1, 1, 0, 0)
    transfers = [
        _make_transfer(
            f"T{i:06d}",
            sender_id=f"A{i % 200:04d}",
            receiver_id=f"A{(i + 1) % 200:04d}",
            occurred_at=base + timedelta(seconds=i),
            observed_at=base + timedelta(seconds=i + (i % 5)),
            paid_minor=1000 + i,
            received_minor=1000 + i,
            source_row_id=f"row:{i + 2}",
        )
        for i in range(row_count)
    ]

    t0 = time.perf_counter()
    _persist_ready(store, f"bench-{row_count}", transfers)
    insert_s = time.perf_counter() - t0

    t1 = time.perf_counter()
    loaded = store.get_transfers(f"bench-{row_count}")
    read_all_s = time.perf_counter() - t1

    cutoff = base + timedelta(seconds=row_count // 2)
    t2 = time.perf_counter()
    loaded_as_of = store.get_transfers(f"bench-{row_count}", as_of=cutoff)
    read_as_of_s = time.perf_counter() - t2

    print(
        f"\n[benchmark rows={row_count}] "
        f"insert={insert_s:.4f}s read_all={read_all_s:.4f}s ({len(loaded)} rows) "
        f"read_as_of={read_as_of_s:.4f}s ({len(loaded_as_of)} rows)"
    )

    assert len(loaded) == row_count
    assert 0 < len(loaded_as_of) < row_count
