"""Deterministic unit and route tests for FreezeFrame run ingestion endpoints."""

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import threading
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from api.app.routes import (
    ErrorResponse,
    RunResponse,
    get_csv_ingestor,
    get_run_store,
    router,
    sanitize_upload_filename,
)
from api.shared.constants import (
    ERR_INVALID_AMOUNT,
    ERR_MALFORMED_CSV,
    ERR_PAYLOAD_TOO_LARGE,
    ERR_RUN_ALREADY_EXISTS,
    ERR_RUN_NOT_FOUND,
    ERR_STORAGE_ERROR,
    ERR_VALIDATION_FAILED,
    MAX_REPORTED_ERRORS,
    MAX_REQUEST_BODY_BYTES,
    MAX_UPLOAD_BYTES,
    SCHEMA_VERSION,
)
from api.shared.errors import (
    InvalidCSVError,
    PayloadTooLargeError,
    RunAlreadyExistsError,
    RunNotFoundError,
    StorageError,
)
from api.shared.models import (
    IngestionCounts,
    IngestionResult,
    NormalizedTransfer,
    RowError,
    RunRecord,
    RunSource,
    RunStatus,
)


def _sample_transfer(idx: int = 1) -> NormalizedTransfer:
    occurred = datetime(2026, 1, 15, 8, idx % 60, 0, tzinfo=timezone.utc)
    return NormalizedTransfer(
        transfer_id=f"T-{idx}",
        sender_id=f"ACC-S-{idx}",
        receiver_id=f"ACC-R-{idx}",
        occurred_at=occurred,
        observed_at=occurred,
        paid_minor=10_000 * idx,
        paid_currency="INR",
        paid_currency_scale=2,
        received_minor=10_000 * idx,
        received_currency="INR",
        received_currency_scale=2,
        source_row_id=f"row:{idx + 1}",
    )


def _ok_result(filename: str, data: bytes, *, num_rows: int = 2, duplicate_rows: int = 0) -> IngestionResult:
    transfers = [_sample_transfer(i) for i in range(1, num_rows + 1)]
    return IngestionResult(
        ok=True,
        source="custom_csv",
        source_name=filename,
        file_sha256=hashlib.sha256(data).hexdigest(),
        schema_version=SCHEMA_VERSION,
        transfers=transfers,
        counts=IngestionCounts(
            received_rows=num_rows + duplicate_rows,
            valid_rows=num_rows,
            duplicate_rows=duplicate_rows,
            rejected_rows=0,
            persisted_rows=0,
            accepted_rows=0,
        ),
        window_start=transfers[0].occurred_at if transfers else None,
        window_end=transfers[-1].occurred_at if transfers else None,
        assumptions=["observed_at defaulted to occurred_at"] if num_rows else [],
        warnings=["Exact duplicate row collapsed."] if duplicate_rows else [],
        errors=[],
        total_error_count=0,
        errors_truncated=False,
    )


def _failed_result(
    filename: str,
    data: bytes,
    *,
    valid_rows: int = 1,
    rejected_rows: int = 1,
    errors: list[RowError] | None = None,
    total_error_count: int | None = None,
    errors_truncated: bool | None = None,
    warnings: list[str] | None = None,
) -> IngestionResult:
    err_list = (
        errors
        if errors is not None
        else [
            RowError(
                row=3,
                field="amount_paise",
                code=ERR_INVALID_AMOUNT,
                message="amount_paise must be a positive integer.",
                transfer_id="T-2",
            )
        ]
    )
    total = total_error_count if total_error_count is not None else len(err_list)
    truncated = errors_truncated if errors_truncated is not None else (total > len(err_list))
    return IngestionResult(
        ok=False,
        source="custom_csv",
        source_name=filename,
        file_sha256=hashlib.sha256(data).hexdigest(),
        schema_version=SCHEMA_VERSION,
        transfers=[],
        counts=IngestionCounts(
            received_rows=valid_rows + rejected_rows,
            valid_rows=valid_rows,
            duplicate_rows=0,
            rejected_rows=rejected_rows,
            persisted_rows=0,
            accepted_rows=0,
        ),
        warnings=warnings or ["Row validation stopped persistence."],
        errors=err_list,
        total_error_count=total,
        errors_truncated=truncated,
    )


class InMemoryRunStore:
    """Thread-safe test double implementing ``RunStoreProtocol``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.runs: dict[str, RunRecord] = {}
        self.transfers: dict[str, list[NormalizedTransfer]] = {}
        self.fail_on_create: Exception | None = None
        self.fail_on_get: Exception | None = None

    def initialize(self) -> None:
        return None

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
        if self.fail_on_create is not None:
            raise self.fail_on_create
        now = datetime.now(timezone.utc)
        record = RunRecord(
            run_id=run_id,
            source=source,
            source_name=source_name,
            schema_version=schema_version,
            status=status,
            file_sha256=file_sha256,
            created_at=now,
            updated_at=now,
            window_start=window_start,
            window_end=window_end,
            counts=counts,
            assumptions=list(assumptions),
            warnings=list(warnings),
            errors=list(errors),
            total_error_count=total_error_count,
            errors_truncated=errors_truncated,
        )
        with self._lock:
            self.runs[run_id] = record
            self.transfers[run_id] = list(transfers)
        return record

    def get_run(self, run_id: str) -> RunRecord:
        if self.fail_on_get is not None:
            raise self.fail_on_get
        with self._lock:
            if run_id not in self.runs:
                raise RunNotFoundError(run_id)
            return self.runs[run_id]

    def list_runs(self, *, limit: int = 50) -> list[RunRecord]:
        with self._lock:
            return list(self.runs.values())[:limit]

    def get_transfers(
        self,
        run_id: str,
        *,
        as_of: datetime | None = None,
    ) -> list[NormalizedTransfer]:
        with self._lock:
            if run_id not in self.runs:
                raise RunNotFoundError(run_id)
            rows = list(self.transfers[run_id])
        if as_of is not None:
            return [r for r in rows if r.available_at is not None and r.available_at <= as_of]
        return rows


def _make_app(
    store: InMemoryRunStore,
    ingestor: Callable[..., IngestionResult],
    *,
    include_demo_stub: bool = False,
) -> FastAPI:
    app = FastAPI(title="FreezeFrame Test")
    app.include_router(router)
    app.dependency_overrides[get_run_store] = lambda: store
    app.dependency_overrides[get_csv_ingestor] = lambda: ingestor

    if include_demo_stub:

        @app.get("/api/v1/runs/{run_id}/cases/{case_id}")
        def demo_case(run_id: str, case_id: str) -> dict[str, str]:
            return {"run_id": run_id, "case_id": case_id, "stub": "ok"}

    return app


def test_unoverridden_dependencies_raise_runtime_error() -> None:
    with pytest.raises(RuntimeError, match="RunStoreProtocol"):
        get_run_store()
    with pytest.raises(RuntimeError, match="CsvIngestorProtocol"):
        get_csv_ingestor()


def test_post_valid_upload_returns_202_and_persists_run() -> None:
    store = InMemoryRunStore()
    app = _make_app(
        store,
        lambda data, *, filename="upload.csv", max_bytes=MAX_UPLOAD_BYTES: _ok_result(
            filename, data, num_rows=3, duplicate_rows=1
        ),
    )
    client = TestClient(app)

    resp = client.post(
        "/api/v1/runs",
        files={"file": ("transfers.csv", b"col\n1\n2\n3\n", "text/csv")},
    )
    assert resp.status_code == 202
    body = RunResponse.model_validate(resp.json())
    assert body.run_id.startswith("run-")
    assert body.status == "ready"
    assert body.source_name == "transfers.csv"
    assert body.counts.received_rows == 4
    assert body.counts.valid_rows == 3
    assert body.counts.duplicate_rows == 1
    assert body.counts.rejected_rows == 0
    assert body.counts.persisted_rows == 3
    assert body.counts.accepted_rows == 3
    assert body.total_error_count == 0
    assert body.errors_truncated is False

    get_resp = client.get(f"/api/v1/runs/{body.run_id}")
    assert get_resp.status_code == 200
    assert RunResponse.model_validate(get_resp.json()) == body


def test_sequential_identical_uploads_produce_distinct_runs() -> None:
    store = InMemoryRunStore()
    app = _make_app(
        store,
        lambda data, *, filename="upload.csv", max_bytes=MAX_UPLOAD_BYTES: _ok_result(
            filename, data, num_rows=2
        ),
    )
    client = TestClient(app)
    payload = b"transfer_id\nT-1\nT-2\n"

    r1 = client.post("/api/v1/runs", files={"file": ("same.csv", payload, "text/csv")})
    r2 = client.post("/api/v1/runs", files={"file": ("same.csv", payload, "text/csv")})
    assert r1.status_code == 202
    assert r2.status_code == 202
    id1 = r1.json()["run_id"]
    id2 = r2.json()["run_id"]
    assert id1 != id2
    assert store.runs[id1].file_sha256 == store.runs[id2].file_sha256
    assert len(store.get_transfers(id1)) == 2
    assert len(store.get_transfers(id2)) == 2


def test_simultaneous_uploads_are_isolated() -> None:
    store = InMemoryRunStore()
    barrier = threading.Barrier(2, timeout=5)

    def concurrent_ingestor(
        data: bytes,
        *,
        filename: str = "upload.csv",
        max_bytes: int = MAX_UPLOAD_BYTES,
    ) -> IngestionResult:
        barrier.wait()
        count = 2 if filename == "a.csv" else 4
        return _ok_result(filename, data, num_rows=count)

    app = _make_app(store, concurrent_ingestor)

    def upload(name: str, payload: bytes) -> dict[str, Any]:
        with TestClient(app) as client:
            resp = client.post("/api/v1/runs", files={"file": (name, payload, "text/csv")})
            assert resp.status_code == 202
            return resp.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(upload, "a.csv", b"payload-a")
        f2 = pool.submit(upload, "b.csv", b"payload-b")
        res1, res2 = f1.result(), f2.result()

    assert res1["run_id"] != res2["run_id"]
    assert res1["counts"]["persisted_rows"] == 2
    assert res2["counts"]["persisted_rows"] == 4
    assert len(store.get_transfers(res1["run_id"])) == 2
    assert len(store.get_transfers(res2["run_id"])) == 4


def test_invalid_csv_result_returns_422_and_persists_failed_metadata() -> None:
    store = InMemoryRunStore()
    app = _make_app(
        store,
        lambda data, *, filename="upload.csv", max_bytes=MAX_UPLOAD_BYTES: _failed_result(
            filename, data, valid_rows=5, rejected_rows=2
        ),
    )
    client = TestClient(app)

    resp = client.post("/api/v1/runs", files={"file": ("bad.csv", b"bad", "text/csv")})
    assert resp.status_code == 422
    err = ErrorResponse.model_validate(resp.json())
    assert err.code == ERR_VALIDATION_FAILED
    assert err.run_id is not None
    assert err.status == "failed"
    assert err.counts is not None
    assert err.counts.received_rows == 7
    assert err.counts.valid_rows == 5
    assert err.counts.rejected_rows == 2
    assert err.counts.persisted_rows == 0
    assert err.counts.accepted_rows == 0
    assert err.total_error_count == 1
    assert err.errors_truncated is False
    assert len(store.get_transfers(err.run_id)) == 0

    get_resp = client.get(f"/api/v1/runs/{err.run_id}")
    assert get_resp.status_code == 200
    record = RunResponse.model_validate(get_resp.json())
    assert record.status == "failed"
    assert record.counts == err.counts
    assert record.errors == err.errors


def test_error_truncation_preserved_in_422_and_get() -> None:
    store = InMemoryRunStore()
    capped_errors = [
        RowError(
            row=i + 2,
            field="amount_paise",
            code=ERR_INVALID_AMOUNT,
            message=f"Invalid row {i + 2}",
            transfer_id=f"T-{i}",
        )
        for i in range(MAX_REPORTED_ERRORS)
    ]
    app = _make_app(
        store,
        lambda data, *, filename="upload.csv", max_bytes=MAX_UPLOAD_BYTES: _failed_result(
            filename,
            data,
            valid_rows=0,
            rejected_rows=MAX_REPORTED_ERRORS + 25,
            errors=capped_errors,
            total_error_count=MAX_REPORTED_ERRORS + 25,
            errors_truncated=True,
        ),
    )
    client = TestClient(app)

    resp = client.post("/api/v1/runs", files={"file": ("many_errors.csv", b"x", "text/csv")})
    assert resp.status_code == 422
    err = ErrorResponse.model_validate(resp.json())
    assert len(err.errors) == MAX_REPORTED_ERRORS
    assert err.total_error_count == MAX_REPORTED_ERRORS + 25
    assert err.errors_truncated is True
    assert err.run_id is not None

    get_resp = client.get(f"/api/v1/runs/{err.run_id}")
    assert get_resp.status_code == 200
    record = RunResponse.model_validate(get_resp.json())
    assert len(record.errors) == MAX_REPORTED_ERRORS
    assert record.total_error_count == MAX_REPORTED_ERRORS + 25
    assert record.errors_truncated is True


def test_exact_max_upload_bytes_succeeds() -> None:
    store = InMemoryRunStore()
    seen_lengths: list[int] = []

    def ingestor(data: bytes, *, filename: str = "upload.csv", max_bytes: int = MAX_UPLOAD_BYTES) -> IngestionResult:
        seen_lengths.append(len(data))
        assert max_bytes == MAX_UPLOAD_BYTES
        return _ok_result(filename, data, num_rows=1)

    app = _make_app(store, ingestor)
    client = TestClient(app)

    payload = b"a" * MAX_UPLOAD_BYTES
    resp = client.post("/api/v1/runs", files={"file": ("exact.csv", payload, "text/csv")})
    assert resp.status_code == 202
    assert seen_lengths == [MAX_UPLOAD_BYTES]


def test_max_upload_bytes_plus_one_returns_413() -> None:
    store = InMemoryRunStore()
    called = False

    def ingestor(data: bytes, *, filename: str = "upload.csv", max_bytes: int = MAX_UPLOAD_BYTES) -> IngestionResult:
        nonlocal called
        called = True
        return _ok_result(filename, data)

    app = _make_app(store, ingestor)
    client = TestClient(app)

    payload = b"a" * (MAX_UPLOAD_BYTES + 1)
    resp = client.post("/api/v1/runs", files={"file": ("too_big.csv", payload, "text/csv")})
    assert resp.status_code == 413
    err = ErrorResponse.model_validate(resp.json())
    assert err.code == ERR_PAYLOAD_TOO_LARGE
    assert called is False
    assert store.runs == {}


def test_oversized_content_length_header_fails_early_with_413() -> None:
    store = InMemoryRunStore()
    called = False

    def ingestor(data: bytes, *, filename: str = "upload.csv", max_bytes: int = MAX_UPLOAD_BYTES) -> IngestionResult:
        nonlocal called
        called = True
        return _ok_result(filename, data)

    app = _make_app(store, ingestor)
    client = TestClient(app)

    resp = client.post(
        "/api/v1/runs",
        headers={"Content-Length": str(MAX_REQUEST_BODY_BYTES + 1)},
        files={"file": ("small.csv", b"ok", "text/csv")},
    )
    assert resp.status_code == 413
    err = ErrorResponse.model_validate(resp.json())
    assert err.code == ERR_PAYLOAD_TOO_LARGE
    assert called is False


def test_ingestor_exceptions_mapped_safely() -> None:
    store = InMemoryRunStore()

    def too_large(data: bytes, *, filename: str = "upload.csv", max_bytes: int = MAX_UPLOAD_BYTES) -> IngestionResult:
        raise PayloadTooLargeError("Payload exceeded limit.")

    app_413 = _make_app(store, too_large)
    resp_413 = TestClient(app_413).post("/api/v1/runs", files={"file": ("x.csv", b"x", "text/csv")})
    assert resp_413.status_code == 413
    assert ErrorResponse.model_validate(resp_413.json()).code == ERR_PAYLOAD_TOO_LARGE

    def bad_csv(data: bytes, *, filename: str = "upload.csv", max_bytes: int = MAX_UPLOAD_BYTES) -> IngestionResult:
        raise InvalidCSVError("Malformed UTF-8 byte sequence.", code=ERR_MALFORMED_CSV)

    app_422 = _make_app(store, bad_csv)
    resp_422 = TestClient(app_422).post("/api/v1/runs", files={"file": ("x.csv", b"\xff", "text/csv")})
    assert resp_422.status_code == 422
    err_422 = ErrorResponse.model_validate(resp_422.json())
    assert err_422.code == ERR_MALFORMED_CSV
    assert err_422.total_error_count == 1
    assert err_422.errors_truncated is False


def test_missing_file_field_returns_422() -> None:
    store = InMemoryRunStore()
    app = _make_app(
        store,
        lambda data, *, filename="upload.csv", max_bytes=MAX_UPLOAD_BYTES: _ok_result(filename, data),
    )
    resp = TestClient(app).post("/api/v1/runs")
    assert resp.status_code == 422


def test_get_run_handles_ready_processing_and_failed() -> None:
    store = InMemoryRunStore()
    now = datetime(2026, 1, 15, 9, 0, 0, tzinfo=timezone.utc)
    store.runs["run-ready"] = RunRecord(
        run_id="run-ready",
        source="custom_csv",
        source_name="ready.csv",
        status="ready",
        created_at=now,
        updated_at=now,
        counts=IngestionCounts(received_rows=2, valid_rows=2, persisted_rows=2, accepted_rows=2),
    )
    store.runs["run-proc"] = RunRecord(
        run_id="run-proc",
        source="custom_csv",
        source_name="proc.csv",
        status="processing",
        created_at=now,
        updated_at=now,
        counts=IngestionCounts(received_rows=2, valid_rows=0, duplicate_rows=0, rejected_rows=2),
    )
    store.runs["run-fail"] = RunRecord(
        run_id="run-fail",
        source="custom_csv",
        source_name="fail.csv",
        status="failed",
        created_at=now,
        updated_at=now,
        counts=IngestionCounts(received_rows=1, valid_rows=0, rejected_rows=1),
        errors=[RowError(row=2, code=ERR_INVALID_AMOUNT, message="Bad amount")],
        total_error_count=1,
        errors_truncated=False,
    )

    client = TestClient(
        _make_app(
            store,
            lambda data, *, filename="upload.csv", max_bytes=MAX_UPLOAD_BYTES: _ok_result(filename, data),
        )
    )
    for rid, expected_status in [("run-ready", "ready"), ("run-proc", "processing"), ("run-fail", "failed")]:
        resp = client.get(f"/api/v1/runs/{rid}")
        assert resp.status_code == 200
        assert RunResponse.model_validate(resp.json()).status == expected_status


def test_get_unknown_and_reserved_demo_and_invalid_run_id() -> None:
    store = InMemoryRunStore()
    client = TestClient(
        _make_app(
            store,
            lambda data, *, filename="upload.csv", max_bytes=MAX_UPLOAD_BYTES: _ok_result(filename, data),
        )
    )

    r_unknown = client.get("/api/v1/runs/run-doesnotexist")
    assert r_unknown.status_code == 404
    assert ErrorResponse.model_validate(r_unknown.json()).code == ERR_RUN_NOT_FOUND

    r_demo = client.get("/api/v1/runs/demo")
    assert r_demo.status_code == 404
    err_demo = ErrorResponse.model_validate(r_demo.json())
    assert err_demo.code == ERR_RUN_NOT_FOUND
    assert "/api/v1/runs/demo/cases/case-01" in err_demo.message

    r_bad = client.get("/api/v1/runs/bad$id!")
    assert r_bad.status_code == 422


def test_storage_error_is_sanitized_in_500_response() -> None:
    store = InMemoryRunStore()
    secret_marker = r"C:\internal\secrets\freezeframe.duckdb PASSWORD=supersecret"
    store.fail_on_create = StorageError(secret_marker)
    store.fail_on_get = StorageError(secret_marker)

    client = TestClient(
        _make_app(
            store,
            lambda data, *, filename="upload.csv", max_bytes=MAX_UPLOAD_BYTES: _ok_result(filename, data),
        )
    )

    post_resp = client.post("/api/v1/runs", files={"file": ("ok.csv", b"ok", "text/csv")})
    assert post_resp.status_code == 500
    post_err = ErrorResponse.model_validate(post_resp.json())
    assert post_err.code == ERR_STORAGE_ERROR
    assert secret_marker not in post_resp.text
    assert "supersecret" not in post_resp.text
    assert "duckdb" not in post_resp.text.lower()

    get_resp = client.get("/api/v1/runs/run-abc123")
    assert get_resp.status_code == 500
    assert ErrorResponse.model_validate(get_resp.json()).code == ERR_STORAGE_ERROR
    assert "supersecret" not in get_resp.text


def test_run_already_exists_returns_409_without_leaking_error() -> None:
    store = InMemoryRunStore()
    secret_marker = r"C:\internal\secrets\freezeframe.duckdb PASSWORD=supersecret"
    store.fail_on_create = RunAlreadyExistsError(secret_marker)

    client = TestClient(
        _make_app(
            store,
            lambda data, *, filename="upload.csv", max_bytes=MAX_UPLOAD_BYTES: _ok_result(filename, data),
        )
    )

    resp = client.post("/api/v1/runs", files={"file": ("ok.csv", b"ok", "text/csv")})
    assert resp.status_code == 409
    err = ErrorResponse.model_validate(resp.json())
    assert err.code == ERR_RUN_ALREADY_EXISTS
    assert "supersecret" not in resp.text
    assert "duckdb" not in resp.text.lower()


def test_persists_ingestor_source_name_alignment() -> None:
    store = InMemoryRunStore()
    seen_filenames: list[str] = []

    def ok_ingestor(
        data: bytes,
        *,
        filename: str = "upload.csv",
        max_bytes: int = MAX_UPLOAD_BYTES,
    ) -> IngestionResult:
        seen_filenames.append(filename)
        return _ok_result("canonical_from_ingestor.csv", data, num_rows=1)

    client = TestClient(_make_app(store, ok_ingestor))
    resp = client.post("/api/v1/runs", files={"file": ("../../dir/raw name.csv", b"ok", "text/csv")})
    assert resp.status_code == 202
    body = RunResponse.model_validate(resp.json())
    assert seen_filenames == ["raw name.csv"]
    assert body.source_name == "canonical_from_ingestor.csv"

    def fail_ingestor(
        data: bytes,
        *,
        filename: str = "upload.csv",
        max_bytes: int = MAX_UPLOAD_BYTES,
    ) -> IngestionResult:
        seen_filenames.append(filename)
        return _failed_result("canonical_failed_name.csv", data)

    fail_client = TestClient(_make_app(store, fail_ingestor))
    fail_resp = fail_client.post("/api/v1/runs", files={"file": (r"C:\secret\bad.csv", b"bad", "text/csv")})
    assert fail_resp.status_code == 422
    fail_err = ErrorResponse.model_validate(fail_resp.json())
    assert fail_err.run_id is not None
    assert seen_filenames[-1] == "bad.csv"
    assert store.get_run(fail_err.run_id).source_name == "canonical_failed_name.csv"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("../../etc/passwd.csv", "passwd.csv"),
        (r"C:\secret\folder\file.csv", "file.csv"),
        ("nested/dir\\report.csv", "report.csv"),
        ("bad\x00name\r\n.csv", "badname.csv"),
        (None, "upload.csv"),
        ("", "upload.csv"),
        ("..", "upload.csv"),
        ("dir/", "upload.csv"),
    ],
)
def test_sanitize_upload_filename(raw: str | None, expected: str) -> None:
    assert sanitize_upload_filename(raw) == expected


def test_sanitize_upload_filename_caps_length_preserving_extension() -> None:
    sanitized = sanitize_upload_filename("x" * 300 + ".csv")
    assert len(sanitized) <= 128
    assert sanitized.endswith(".csv")


def test_coexistence_with_demo_case_route_and_openapi() -> None:
    store = InMemoryRunStore()
    app = _make_app(
        store,
        lambda data, *, filename="upload.csv", max_bytes=MAX_UPLOAD_BYTES: _ok_result(filename, data),
        include_demo_stub=True,
    )
    client = TestClient(app)

    demo_resp = client.get("/api/v1/runs/demo/cases/case-01")
    assert demo_resp.status_code == 200
    assert demo_resp.json() == {"run_id": "demo", "case_id": "case-01", "stub": "ok"}

    openapi = client.get("/openapi.json").json()
    post_op = openapi["paths"]["/api/v1/runs"]["post"]
    assert "multipart/form-data" in post_op["requestBody"]["content"]
    assert {"202", "409", "413", "422", "500"}.issubset(post_op["responses"].keys())

    get_op = openapi["paths"]["/api/v1/runs/{run_id}"]["get"]
    assert {"200", "404", "422"}.issubset(get_op["responses"].keys())
