"""Real FastAPI, multipart parser and DuckDB together on an isolated database."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import os

import duckdb
from fastapi.testclient import TestClient
import pytest

from api.app.main import ROOT, app, database
from api.shared.constants import MAX_REQUEST_BODY_BYTES, MAX_UPLOAD_BYTES
from api.storage import DuckDBStore

RUNS = "/api/v1/runs"
SAMPLE = (ROOT / "contracts/transfers.csv").read_bytes()
MERCHANT_SAMPLE = (ROOT / "contracts/merchant.csv").read_bytes()
HEADER = b"transfer_id,sender_id,receiver_id,occurred_at,amount_paise,currency,observed_at\n"
ROW = b"001,002,003,2026-01-01T09:00:00Z,600000,INR,"
BASE = b"2026-01-01T09:00:00Z\n"
LATE = b"2026-01-01T09:11:00Z\n"


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEZEFRAME_DB", str(tmp_path / "runs.duckdb"))
    return DuckDBStore(database())


def upload(client, body):
    return client.post(RUNS, files={"file": ("input.csv", body, "text/csv")})


def test_concurrent_uploads_and_demo_survive_restart(db):
    with TestClient(app) as client, duckdb.connect(str(database())) as connection:
        with ThreadPoolExecutor(max_workers=3) as pool:
            requests = [pool.submit(upload, client, SAMPLE) for _ in range(2)]
            assert client.get("/health").json()["sample_rows"] == 8
            assert client.get(RUNS + "/demo/cases/case-01").status_code == 200
            responses = [future.result() for future in requests]
        assert all(r.status_code == 202 for r in responses)
        ids = {r.json()["run_id"] for r in responses}
        assert len(ids) == 2
        assert connection.execute("SELECT COUNT(*) FROM transfers").fetchone() == (16,)
    with TestClient(app) as client:
        for run_id in ids:
            report = client.get(f"{RUNS}/{run_id}").json()
            assert report["status"] == "ready"
            assert report["counts"]["persisted_rows"] == len(db.get_transfers(run_id)) == 8


@pytest.mark.parametrize("rows", [(ROW + b"\n", ROW + BASE), (ROW + BASE, ROW + b"\n")])
def test_observation_provenance_does_not_duplicate_money(db, rows):
    with TestClient(app) as client:
        response = upload(client, HEADER + b"".join(rows))
    assert response.status_code == 202
    run = response.json()
    assert run["counts"]["duplicate_rows"] == 1
    assert run["assumptions"]
    payment, = db.get_transfers(run["run_id"])
    assert payment.sender_id == "002" and payment.paid_minor == 600000
    assert payment.observed_at_assumed is False
    assert payment.source_row_id == ("row:2" if rows[0] == ROW + BASE else "row:3")


def test_failed_batch_records_metadata_only(db):
    with TestClient(app) as client:
        result = upload(client, HEADER + ROW + BASE + ROW + LATE)
        assert result.status_code == 422
        error = result.json()
        assert error["errors"][0]["code"] == "conflicting_transfer_id"
        run_id = error["run_id"]
        detail = client.get(f"{RUNS}/{run_id}").json()
        assert detail["status"] == "failed"
        assert detail["counts"] == error["counts"] == {
            "received_rows": 2, "valid_rows": 1, "duplicate_rows": 0,
            "rejected_rows": 1, "persisted_rows": 0, "accepted_rows": 0,
        }
        assert db.get_transfers(run_id) == []


def test_conflicting_transfer_amount_rejects_entire_upload(db):
    other_valid = b"004,005,006,2026-01-01T09:02:00Z,700000,INR,2026-01-01T09:02:00Z\n"
    conflicting_amount = ROW.replace(b"600000", b"650000") + BASE
    with TestClient(app) as client:
        response = upload(client, HEADER + ROW + BASE + conflicting_amount + other_valid)

        assert response.status_code == 422
        error = response.json()
        assert error["errors"][0]["code"] == "conflicting_transfer_id"
        assert error["errors"][0]["field"] == "transfer_id"
        run_id = error["run_id"]
        detail = client.get(f"{RUNS}/{run_id}").json()

    assert detail["status"] == "failed"
    assert detail["counts"]["persisted_rows"] == 0
    assert detail["counts"]["accepted_rows"] == 0
    assert db.get_transfers(run_id) == []


def test_negative_amount_rejects_entire_upload(db):
    valid = b"004,005,006,2026-01-01T09:02:00Z,700000,INR,2026-01-01T09:02:00Z\n"
    negative = b"007,008,009,2026-01-01T09:03:00Z,-1,INR,2026-01-01T09:03:00Z\n"
    with TestClient(app) as client:
        response = upload(client, HEADER + valid + negative)

        assert response.status_code == 422
        error = response.json()
        assert error["errors"][0]["code"] == "invalid_amount"
        assert error["errors"][0]["field"] == "amount_paise"
        run_id = error["run_id"]
        detail = client.get(f"{RUNS}/{run_id}").json()

    assert detail["status"] == "failed"
    assert detail["counts"]["persisted_rows"] == 0
    assert detail["counts"]["accepted_rows"] == 0
    assert db.get_transfers(run_id) == []


def test_missing_required_currency_column_rejects_entire_upload(db):
    header_without_currency = b"transfer_id,sender_id,receiver_id,occurred_at,amount_paise,observed_at\n"
    rows = (
        b"001,002,003,2026-01-01T09:00:00Z,600000," + BASE
        + b"004,005,006,2026-01-01T09:02:00Z,700000,2026-01-01T09:02:00Z\n"
    )
    with TestClient(app) as client:
        response = upload(client, header_without_currency + rows)

        assert response.status_code == 422
        error = response.json()
        assert error["errors"][0]["code"] == "missing_required_columns"
        assert error["errors"][0]["field"] == "header"
        assert "currency" in error["errors"][0]["message"]
        run_id = error["run_id"]
        detail = client.get(f"{RUNS}/{run_id}").json()

    assert detail["status"] == "failed"
    assert detail["counts"]["persisted_rows"] == 0
    assert detail["counts"]["accepted_rows"] == 0
    assert db.get_transfers(run_id) == []


def test_late_observation_window_and_db_constraint(db):
    with TestClient(app) as client:
        run = upload(client, HEADER + ROW + LATE).json()
    end = datetime.fromisoformat(run["window_end"])
    assert end == datetime.fromisoformat(LATE.decode().strip())
    assert db.get_transfers(run["run_id"], as_of=end.replace(minute=8)) == []
    assert len(db.get_transfers(run["run_id"], as_of=end)) == 1
    with duckdb.connect(str(database())) as conn, pytest.raises(duckdb.ConstraintException):
        conn.execute("UPDATE transfers SET available_at = occurred_at")


def test_cors_and_file_limit(db):
    origin = os.getenv("WEB_ORIGIN", "http://127.0.0.1:3000")
    with TestClient(app) as client:
        headers = {"origin": origin, "access-control-request-method": "POST"}
        assert client.options(RUNS, headers=headers).status_code == 200
        assert client.options(RUNS, headers={**headers, "origin": "https://other.invalid"}).status_code == 400
        payload = HEADER + ROW + BASE
        lines, spaces = divmod(MAX_UPLOAD_BYTES - len(payload), 1024)
        payload += (b" " * 1023 + b"\n") * lines + b" " * spaces
        assert upload(client, payload).status_code == 202
        assert upload(client, payload + b"x").status_code == 413
        assert len(db.list_runs()) == 1


def test_body_cap_before_multipart_parser(db):
    with TestClient(app) as client:
        headers = {"content-type": "multipart/form-data", "content-length": str(MAX_REQUEST_BODY_BYTES + 1)}
        assert client.post(RUNS, content=b"x", headers=headers).status_code == 413
        headers.pop("content-length")
        data = (b"x" * n for n in (MAX_REQUEST_BODY_BYTES, 1))
        response = client.post(RUNS, content=data, headers=headers)
        assert response.status_code == 413
        assert response.json()["code"] == "payload_too_large"
        assert db.list_runs() == []


@pytest.mark.parametrize("data, code", [
    (HEADER.rstrip() + b",TRANSFER_ID\n", "duplicate_header"),
    (HEADER + ROW.replace(b"INR", b"secret-unsupported-value") + BASE, "unsupported_currency"),
    (HEADER + ROW.replace(b"2026-01-01T09:00:00Z", b"0001-01-01T00:00:00+01:00") + BASE, "invalid_timestamp"),
])
def test_invalid_inputs_do_not_leak_or_crash(db, data, code):
    with TestClient(app) as client:
        response = upload(client, data)
        assert response.status_code == 422
        assert response.json()["errors"][0]["code"] == code
        assert "secret-unsupported-value" not in response.text
        assert db.get_transfers(response.json()["run_id"]) == []


def test_envelope_for_missing_file_and_invalid_run_id(db):
    with TestClient(app) as client:
        for response, field in ((client.post(RUNS), "file"), (client.get(RUNS + "/bad!"), "run_id")):
            assert response.status_code == 422
            assert response.json()["errors"][0]["field"] == field
        assert not db.list_runs()


def test_sample_file_plus_duplicate_and_unknown_columns(db):
    lines = SAMPLE.decode().splitlines()
    rows = [lines[0] + ",label"] + [line + ",hidden-target" for line in lines[1:] + [lines[1]]]
    with TestClient(app) as client:
        response = upload(client, "\n".join(rows).encode())
        assert response.status_code == 202
        report = response.json()
        assert report["counts"]["duplicate_rows"] == 1
        assert report["counts"]["persisted_rows"] == 8
        assert report["warnings"] and "hidden-target" not in response.text
        assert len(db.get_transfers(report["run_id"])) == 8


def test_merchant_fixture_uploads_and_persists_all_seven_transfers(db):
    with TestClient(app) as client:
        response = upload(client, MERCHANT_SAMPLE)
        assert response.status_code == 202
        run = response.json()

        assert run["status"] == "ready"
        assert run["source_name"] == "input.csv"
        assert run["counts"] == {
            "received_rows": 7,
            "valid_rows": 7,
            "duplicate_rows": 0,
            "rejected_rows": 0,
            "persisted_rows": 7,
            "accepted_rows": 7,
        }

        stored = db.get_transfers(run["run_id"])
        assert len(stored) == 7
        assert [transfer.transfer_id for transfer in stored] == [
            "M01", "M02", "M03", "M04", "M05", "M06", "M07",
        ]
        assert all(transfer.paid_currency == "INR" for transfer in stored)
        assert all(transfer.observed_at_assumed is False for transfer in stored)
        assert [transfer.sender_id for transfer in stored[-1:]] == ["MERCHANT-01"]
        assert stored[-1].receiver_id == "SETTLEMENT-01"

        fetched = client.get(f"{RUNS}/{run['run_id']}")
        assert fetched.status_code == 200
        assert fetched.json()["counts"] == run["counts"]
