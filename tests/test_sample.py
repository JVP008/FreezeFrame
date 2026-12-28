import json

import duckdb
import pytest
from fastapi.testclient import TestClient

from api.app.main import ROOT, app, database

URL = "/api/v1/runs/demo/cases/case-01"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEZEFRAME_DB", str(tmp_path / "test.duckdb"))
    with TestClient(app) as session:
        yield session


def test_contract(client):
    assert client.get("/health").json()["sample_rows"] == 8
    response = client.get(URL, params={"method": "sample_rules", "as_of": "2026-01-01T09:08:00Z"})
    assert response.json() == json.loads((ROOT / "contracts/case.json").read_text())


def test_late_observation(client):
    with duckdb.connect(str(database())) as db:
        db.execute("UPDATE demo_transfers SET observed_at = occurred_at + INTERVAL 1 HOUR WHERE transfer_id='T01'")
    result = client.get(URL).json()
    assert "T01" not in result["evidence_ids"]
    assert len(result["transfers"]) == 5


def test_reject_unknown_snapshots(client):
    assert client.get(URL + "?as_of=2026-01-01T09:04:00Z").status_code == 404
    assert client.get(URL + "?as_of=2026-01-01T09:10:00Z").status_code == 422
    assert client.get(URL + "?method=unknown").status_code == 422
    assert client.get(URL.replace("demo", "unknown")).status_code == 404
