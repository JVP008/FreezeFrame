"""Standalone FastAPI route tests for GET /api/v1/evaluations (evaluation-v1)."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.app.routes import evaluations as evaluations_route


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(evaluations_route.router)
    return TestClient(app)


def test_default_evaluations_returns_synthetic_custom_v1() -> None:
    evaluations_route.clear_evaluation_cache()
    client = _client()

    resp = client.get("/api/v1/evaluations")
    assert resp.status_code == 200
    assert "NaN" not in resp.text and "Infinity" not in resp.text

    body = resp.json()
    json.dumps(body, allow_nan=False)
    assert body["schema_version"] == "evaluation-v1"
    assert body["dataset_scope"] == "custom_case_ranking"
    assert body["is_synthetic"] is True
    assert body["source"] == "synthetic_fixture"
    assert body["split"] == "synthetic_fixture"
    assert body["review_budget_per_hour"] == 5
    assert body["status"] == "incomplete"
    assert body["limitations"]
    assert body["warnings"]
    assert body["answer_key_sha256"]

    by_method = {m["requested_method"]: m for m in body["methods"]}
    assert set(by_method.keys()) == {"sender_count", "rules", "model"}
    assert by_method["model"]["actual_method"] == "rules"
    assert by_method["model"]["fallback_used"] is True
    assert by_method["model"]["acceptance_status"] == "incomplete_model_fallback"

    # Cached repeat call returns byte-identical deterministic JSON payload.
    resp2 = client.get("/api/v1/evaluations")
    assert resp2.status_code == 200
    assert resp2.json() == body


def test_ibm_transfer_coverage_scope_is_strictly_separated() -> None:
    client = _client()
    resp = client.get("/api/v1/evaluations?dataset_scope=ibm_transfer_coverage")
    assert resp.status_code == 200
    body = resp.json()

    assert body["schema_version"] == "evaluation-v1"
    assert body["dataset_scope"] == "ibm_transfer_coverage"
    assert body["evaluation_id"] == "eval-synthetic-ibm-smoke"
    assert body["is_synthetic"] is True
    assert body["source"] == "synthetic_fixture"
    assert body["context_start"] is not None
    assert body["context_end"] is not None

    for method in body["methods"]:
        assert "transfer_coverage" in method
        assert "reviews_with_labeled_evidence" in method
        for forbidden in (
            "ring_recall",
            "review_precision",
            "planted_rings_total",
            "credited_ring_ids",
            "merchant_controls_flagged",
        ):
            assert forbidden not in method


def test_lookup_by_evaluation_id_and_unknown_filters_return_404() -> None:
    client = _client()

    ok_custom = client.get("/api/v1/evaluations?evaluation_id=eval-synthetic-at05-custom")
    assert ok_custom.status_code == 200
    assert ok_custom.json()["dataset_scope"] == "custom_case_ranking"

    ok_ibm = client.get("/api/v1/evaluations?evaluation_id=eval-synthetic-ibm-smoke")
    assert ok_ibm.status_code == 200
    assert ok_ibm.json()["dataset_scope"] == "ibm_transfer_coverage"

    # Scope mismatch must return 404.
    mismatch = client.get(
        "/api/v1/evaluations?evaluation_id=eval-synthetic-at05-custom&dataset_scope=ibm_transfer_coverage"
    )
    assert mismatch.status_code == 404
    assert mismatch.json()["available"] is False

    # Unknown evaluation_id or arbitrary run_id must never fabricate a score.
    unknown_eval = client.get("/api/v1/evaluations?evaluation_id=does-not-exist")
    assert unknown_eval.status_code == 404
    assert unknown_eval.json()["available"] is False
    assert "unavailable" in unknown_eval.json()["detail"].lower()

    unknown_run = client.get("/api/v1/evaluations?run_id=run-uploaded-1234")
    assert unknown_run.status_code == 404
    assert unknown_run.json()["available"] is False


def test_invalid_dataset_scope_returns_422() -> None:
    client = _client()
    resp = client.get("/api/v1/evaluations?dataset_scope=bogus")
    assert resp.status_code == 422


def test_missing_local_fixture_returns_404(monkeypatch, tmp_path: Path) -> None:
    evaluations_route.clear_evaluation_cache()
    missing = tmp_path / "missing_fixture.json"
    monkeypatch.setitem(evaluations_route._SYNTHETIC_FIXTURE_PATHS, "custom_case_ranking", missing)

    client = _client()
    resp = client.get("/api/v1/evaluations")
    assert resp.status_code == 404
    assert resp.json()["available"] is False
    assert "missing" in resp.json()["detail"].lower()
