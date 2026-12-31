"""Run in a separate pytest process after exporting the hosted frontend."""

from fastapi.testclient import TestClient

from api.app.hosted import DEMOS, create_app


def test_hosted_site(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEZEFRAME_DB", str(tmp_path / "smoke.duckdb"))
    with TestClient(create_app()) as client:
        assert client.get("/health").json() == {"status": "ok", "sample_rows": 8}
        for route in ("/", "/explorer", "/patterns", "/patterns?pattern=circular-transactions"):
            page = client.get(route)
            assert page.status_code == 200
            assert "text/html" in page.headers["content-type"]
            assert "FreezeFrame" in page.text
        for name, data in DEMOS.items():
            result = client.post("/api/v1/runs", files={"file": (name, data)})
            assert result.status_code == 202
        rejected = client.post("/api/v1/runs", files={"file": ("transfers.csv", b"changed")})
        assert rejected.status_code == 422
        assert "synthetic" in rejected.json()["message"]
