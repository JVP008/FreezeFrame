"""Integration tests for prepared synthetic sample routes and mounted app routers."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app.main import ROOT, app
from api.app.routes.samples import TIMESTAMP_ASSUMPTION


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEZEFRAME_DB", str(tmp_path / "samples_test.duckdb"))
    with TestClient(app) as session:
        yield session


def test_list_samples_returns_allowlisted_synthetic_fixture(client):
    response = client.get("/api/v1/samples")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert isinstance(payload, list)
    assert len(payload) >= 1

    match = next((item for item in payload if item["id"] == "ibm-hi-small-synthetic"), None)
    assert match is not None
    assert match["label"]
    assert match["source"] == "ibm_amlworld"
    assert match["is_synthetic"] is True
    assert match["available"] is True
    assert match["description"]

    serialized = json.dumps(payload).lower()
    assert "synthetic_ibm_hi_small_sample.csv" not in serialized
    assert "data_tools" not in serialized
    assert "path" not in match


def test_load_synthetic_ibm_sample_persists_isolated_run_without_fx_or_labels(client):
    load_resp = client.post("/api/v1/samples/ibm-hi-small-synthetic/load")
    assert load_resp.status_code == 202, load_resp.text
    body = load_resp.json()

    assert body["sample_id"] == "ibm-hi-small-synthetic"
    assert body["is_synthetic"] is True
    assert body["source"] == "ibm_amlworld"
    assert body["timestamp_assumption"] == TIMESTAMP_ASSUMPTION
    assert body["cross_currency_rows"] == 1

    counts = body["counts"]
    assert counts == {
        "received_rows": 16,
        "valid_rows": 9,
        "duplicate_rows": 2,
        "rejected_rows": 5,
        "persisted_rows": 9,
        "accepted_rows": 9,
    }
    assert body["paid_by_currency"] == {
        "Bitcoin": {"row_count": 1, "exact_decimal_sum": "0.00012345"},
        "Rupee": {"row_count": 1, "exact_decimal_sum": "50000.00"},
        "US Dollar": {"row_count": 7, "exact_decimal_sum": "3511.80"},
    }
    assert body["received_by_currency"] == {
        "Bitcoin": {"row_count": 1, "exact_decimal_sum": "0.00012345"},
        "Euro": {"row_count": 1, "exact_decimal_sum": "920.25"},
        "Rupee": {"row_count": 1, "exact_decimal_sum": "50000.00"},
        "US Dollar": {"row_count": 6, "exact_decimal_sum": "2511.65"},
    }
    assert any("differing paid/received currencies" in w for w in body["warnings"])
    assert any("no FX conversion" in w for w in body["warnings"])
    assert "is laundering" not in load_resp.text.lower()
    assert "is_laundering" not in load_resp.text.lower()

    run_id = body["run_id"]
    run_resp = client.get(f"/api/v1/runs/{run_id}")
    assert run_resp.status_code == 200, run_resp.text
    run_data = run_resp.json()
    assert run_data["source"] == "ibm_amlworld"
    assert run_data["source_name"] == "synthetic_ibm_hi_small_sample.csv"
    assert run_data["status"] == "ready"
    assert run_data["counts"] == counts
    assert "is laundering" not in run_resp.text.lower() or "stripped" in run_resp.text.lower()

    stored = app.state.run_store.get_transfers(run_id)
    assert len(stored) == 9
    senders = {row.sender_id for row in stored}
    receivers = {row.receiver_id for row in stored}
    # Leading zeros preserved and distinct from unpadded bank/account IDs.
    assert "ibm:3:001:000123" in senders
    assert "ibm:1:1:123" in senders
    assert "ibm:3:002:000456" in receivers
    assert "ibm:1:2:456" in receivers
    # Length-prefixed encoding prevents colon ambiguity.
    assert "ibm:4:01:0:0123" in senders
    assert "ibm:2:01:0:0123" in receivers

    # Cross-currency transfer preserved verbatim with zero FX conversion.
    cross = [row for row in stored if row.paid_currency != row.received_currency]
    assert len(cross) == 1
    fx_row = cross[0]
    assert fx_row.paid_currency == "US Dollar"
    assert fx_row.paid_minor == 100010
    assert fx_row.paid_currency_scale == 2
    assert fx_row.received_currency == "Euro"
    assert fx_row.received_minor == 92025
    assert fx_row.received_currency_scale == 2
    assert fx_row.paid_raw == "1000.10"
    assert fx_row.received_raw == "920.25"

    # Bitcoin precision preserved at scale 8.
    btc = [row for row in stored if row.paid_currency == "Bitcoin"]
    assert len(btc) == 1
    assert btc[0].paid_minor == 12345
    assert btc[0].paid_currency_scale == 8

    # Ensure label field never leaked into NormalizedTransfer records.
    for row in stored:
        dumped = row.model_dump()
        assert "is_laundering" not in dumped
        assert "Is Laundering" not in dumped
        assert "label" not in dumped

    # Cases endpoint must honestly warn about non-INR / incompatible-currency rows.
    cases_resp = client.get(f"/api/v1/runs/{run_id}/cases")
    assert cases_resp.status_code == 200, cases_resp.text
    cases_data = cases_resp.json()
    warnings_text = " ".join(cases_data["warnings"]).lower()
    assert (
        "incompatible currency" in warnings_text
        or "multiple currencies" in warnings_text
        or "non-inr" in warnings_text
    ), f"Expected honest currency/coverage warning, got: {cases_data['warnings']}"
    assert "never combined" in warnings_text or "partial coverage" in warnings_text or "skipped" in warnings_text


def test_loading_sample_twice_creates_isolated_runs(client):
    first = client.post("/api/v1/samples/ibm-hi-small-synthetic/load")
    second = client.post("/api/v1/samples/ibm-hi-small-synthetic/load")
    assert first.status_code == 202
    assert second.status_code == 202
    first_id = first.json()["run_id"]
    second_id = second.json()["run_id"]
    assert first_id != second_id
    assert len(app.state.run_store.get_transfers(first_id)) == 9
    assert len(app.state.run_store.get_transfers(second_id)) == 9


@pytest.mark.parametrize(
    "sample_id",
    [
        "unknown",
        "../etc/passwd",
        "%2e%2e%2fetc%2fpasswd",
        "..%5cetc%5cpasswd",
        "synthetic_ibm_hi_small_sample.csv",
    ],
)
def test_unknown_or_traversal_sample_id_returns_404(client, sample_id):
    before = {r.run_id for r in app.state.run_store.list_runs(limit=50)}
    response = client.post(f"/api/v1/samples/{sample_id}/load")
    assert response.status_code == 404
    after = {r.run_id for r in app.state.run_store.list_runs(limit=50)}
    assert after == before


def test_evaluations_router_mounted_on_main_app(client):
    response = client.get("/api/v1/evaluations")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["schema_version"] == "evaluation-v1"
    assert payload["is_synthetic"] is True


def test_cors_supports_custom_web_origin_env(tmp_path):
    env = os.environ.copy()
    env["WEB_ORIGIN"] = "http://127.0.0.1:3319"
    env["FREEZEFRAME_DB"] = str(tmp_path / "cors_test.duckdb")
    script = (
        "from fastapi.testclient import TestClient; "
        "from api.app.main import app; "
        "c = TestClient(app); "
        "r = c.get('/api/v1/samples', headers={'Origin': 'http://127.0.0.1:3319'}); "
        "assert r.status_code == 200, r.text; "
        "assert r.headers.get('access-control-allow-origin') == 'http://127.0.0.1:3319', r.headers"
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(Path(ROOT)),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
