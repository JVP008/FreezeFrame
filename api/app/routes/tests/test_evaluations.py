"""Standalone FastAPI route tests for GET /api/v1/evaluations (evaluation-v1)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.app.routes import evaluations as evaluations_route


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(evaluations_route.router)
    return TestClient(app)


def _ratio(num: int, den: int) -> dict:
    if den == 0:
        return {
            "numerator": 0,
            "denominator": 0,
            "value": None,
            "status": "unavailable_empty_denominator",
            "note": "Zero denominator.",
        }
    return {
        "numerator": num,
        "denominator": den,
        "value": num / den,
        "status": "ok",
        "note": None,
    }


def _make_custom_report(
    *,
    evaluation_id: str = "eval-measured-001",
    run_id: str = "run-measured-001",
    is_synthetic: bool = False,
    split: str = "holdout",
    source: str = "custom_csv",
    status: str = "complete",
    model_actual: str = "model",
    model_available: bool | None = True,
    fallback_used: bool = False,
    fallback_reason: str | None = None,
    acceptance_status: str = "complete",
) -> dict:
    return {
        "schema_version": "evaluation-v1",
        "evaluation_id": evaluation_id,
        "run_id": run_id,
        "dataset_scope": "custom_case_ranking",
        "split": split,
        "is_synthetic": is_synthetic,
        "source": source,
        "generated_at": "2026-03-10T12:00:00Z",
        "as_of": "2026-03-10T12:00:00Z",
        "window_start": "2026-03-10T10:00:00Z",
        "window_end": "2026-03-10T12:00:00Z",
        "review_budget_per_hour": 5,
        "budget_override_used": False,
        "tie_break_rule": "score_desc,first_alert_at_asc,case_id_asc",
        "candidate_pool_sha256": "a" * 64,
        "candidate_count": 4,
        "evaluated_hours_utc": ["2026-03-10T10:00:00Z", "2026-03-10T11:00:00Z"],
        "status": status,
        "exclusions": ["Demo run excluded."],
        "limitations": ["Applies strictly to custom case ranking."],
        "warnings": [],
        "total_runtime_ms": 12.5,
        "methods": [
            {
                "requested_method": "sender_count",
                "actual_method": "sender_count",
                "fallback_used": False,
                "fallback_reason": None,
                "model_available": None,
                "model_version": "sender-count-v1",
                "acceptance_status": "complete",
                "runtime_ms": 1.2,
                "ring_recall": _ratio(1, 2),
                "review_precision": _ratio(1, 4),
                "legitimate_hours_flagged": _ratio(1, 2),
            },
            {
                "requested_method": "rules",
                "actual_method": "rules",
                "fallback_used": False,
                "fallback_reason": None,
                "model_available": None,
                "model_version": "graph-intelligence-v1",
                "acceptance_status": "complete",
                "runtime_ms": 2.3,
                "ring_recall": _ratio(2, 2),
                "review_precision": _ratio(2, 4),
                "legitimate_hours_flagged": _ratio(0, 2),
            },
            {
                "requested_method": "model",
                "actual_method": model_actual,
                "fallback_used": fallback_used,
                "fallback_reason": fallback_reason,
                "model_available": model_available,
                "model_version": "lgbm-test-v1" if model_actual == "model" else "graph-intelligence-v1",
                "acceptance_status": acceptance_status,
                "runtime_ms": 3.4,
                "ring_recall": _ratio(2, 2),
                "review_precision": _ratio(2, 4),
                "legitimate_hours_flagged": _ratio(0, 0),
            },
        ],
    }


def _assert_no_path_leak(body: dict, secret_path: Path) -> None:
    text = json.dumps(body)
    assert str(secret_path) not in text
    assert secret_path.name not in text
    assert secret_path.parent.name not in text


def test_default_evaluations_returns_synthetic_custom_v1(monkeypatch) -> None:
    monkeypatch.delenv(evaluations_route.ENV_EVALUATION_PATH, raising=False)
    monkeypatch.delenv(evaluations_route.ENV_EVALUATIONS_DIR, raising=False)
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

    resp2 = client.get("/api/v1/evaluations")
    assert resp2.status_code == 200
    assert resp2.json() == body


def test_ibm_transfer_coverage_scope_is_strictly_separated(monkeypatch) -> None:
    monkeypatch.delenv(evaluations_route.ENV_EVALUATION_PATH, raising=False)
    monkeypatch.delenv(evaluations_route.ENV_EVALUATIONS_DIR, raising=False)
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


def test_lookup_by_evaluation_id_and_unknown_filters_return_404(monkeypatch) -> None:
    monkeypatch.delenv(evaluations_route.ENV_EVALUATION_PATH, raising=False)
    monkeypatch.delenv(evaluations_route.ENV_EVALUATIONS_DIR, raising=False)
    client = _client()

    ok_custom = client.get("/api/v1/evaluations?evaluation_id=eval-synthetic-at05-custom")
    assert ok_custom.status_code == 200
    assert ok_custom.json()["dataset_scope"] == "custom_case_ranking"

    ok_ibm = client.get("/api/v1/evaluations?evaluation_id=eval-synthetic-ibm-smoke")
    assert ok_ibm.status_code == 200
    assert ok_ibm.json()["dataset_scope"] == "ibm_transfer_coverage"

    mismatch = client.get(
        "/api/v1/evaluations?evaluation_id=eval-synthetic-at05-custom&dataset_scope=ibm_transfer_coverage"
    )
    assert mismatch.status_code == 404
    assert mismatch.json()["available"] is False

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
    monkeypatch.delenv(evaluations_route.ENV_EVALUATION_PATH, raising=False)
    monkeypatch.delenv(evaluations_route.ENV_EVALUATIONS_DIR, raising=False)
    evaluations_route.clear_evaluation_cache()
    missing = tmp_path / "missing_fixture.json"
    monkeypatch.setitem(evaluations_route._SYNTHETIC_FIXTURE_PATHS, "custom_case_ranking", missing)

    client = _client()
    resp = client.get("/api/v1/evaluations")
    assert resp.status_code == 404
    assert resp.json()["available"] is False
    assert "missing" in resp.json()["detail"].lower()
    _assert_no_path_leak(resp.json(), missing)


def test_configured_measured_report_file_is_served_and_distinguished(
    monkeypatch, tmp_path: Path
) -> None:
    evaluations_route.clear_evaluation_cache()
    report_file = tmp_path / "secret_eval_dir" / "holdout_custom.json"
    report_file.parent.mkdir()
    report_file.write_text(json.dumps(_make_custom_report()), encoding="utf-8")

    monkeypatch.setenv(evaluations_route.ENV_EVALUATION_PATH, str(report_file))
    monkeypatch.delenv(evaluations_route.ENV_EVALUATIONS_DIR, raising=False)

    client = _client()
    resp = client.get("/api/v1/evaluations")
    assert resp.status_code == 200
    body = resp.json()
    assert body["is_synthetic"] is False
    assert body["split"] == "holdout"
    assert body["evaluation_id"] == "eval-measured-001"
    assert body["run_id"] == "run-measured-001"
    assert body["methods"][2]["legitimate_hours_flagged"]["value"] is None
    assert body["methods"][2]["legitimate_hours_flagged"]["status"] == "unavailable_empty_denominator"

    # Explicit unknown ID/run or mismatched scope never falls back to default synthetic fixture.
    for query in (
        "?dataset_scope=ibm_transfer_coverage",
        "?run_id=some-other-run",
        "?evaluation_id=eval-synthetic-at05-custom",
    ):
        miss = client.get(f"/api/v1/evaluations{query}")
        assert miss.status_code == 404
        assert miss.json()["available"] is False
        _assert_no_path_leak(miss.json(), report_file)


def test_configured_directory_prefers_measured_and_preserves_synthetic(
    monkeypatch, tmp_path: Path
) -> None:
    evaluations_route.clear_evaluation_cache()
    eval_dir = tmp_path / "private_reports"
    eval_dir.mkdir()

    # Alphabetically earlier synthetic report + later measured report.
    syn = _make_custom_report(
        evaluation_id="eval-a-synthetic",
        run_id="run-syn",
        is_synthetic=True,
        split="synthetic_fixture",
        source="synthetic_fixture",
        status="incomplete",
        model_actual="rules",
        model_available=False,
        fallback_used=True,
        fallback_reason="Model artifact unavailable.",
        acceptance_status="incomplete_model_fallback",
    )
    measured = _make_custom_report(
        evaluation_id="eval-z-measured",
        run_id="run-real",
        is_synthetic=False,
        split="validation",
    )
    (eval_dir / "01_syn.json").write_text(json.dumps(syn), encoding="utf-8")
    (eval_dir / "02_measured.json").write_text(json.dumps(measured), encoding="utf-8")

    monkeypatch.delenv(evaluations_route.ENV_EVALUATION_PATH, raising=False)
    monkeypatch.setenv(evaluations_route.ENV_EVALUATIONS_DIR, str(eval_dir))

    client = _client()
    default_resp = client.get("/api/v1/evaluations")
    assert default_resp.status_code == 200
    assert default_resp.json()["evaluation_id"] == "eval-z-measured"
    assert default_resp.json()["is_synthetic"] is False

    # Synthetic incomplete report remains addressable explicitly with fallback preserved.
    syn_resp = client.get("/api/v1/evaluations?evaluation_id=eval-a-synthetic")
    assert syn_resp.status_code == 200
    syn_body = syn_resp.json()
    assert syn_body["is_synthetic"] is True
    assert syn_body["status"] == "incomplete"
    assert syn_body["methods"][2]["requested_method"] == "model"
    assert syn_body["methods"][2]["actual_method"] == "rules"
    assert syn_body["methods"][2]["fallback_used"] is True


def test_missing_configured_path_and_dir_return_404_without_path_leak(
    monkeypatch, tmp_path: Path
) -> None:
    evaluations_route.clear_evaluation_cache()
    missing_file = tmp_path / "secret_parent_a" / "missing.json"
    missing_dir = tmp_path / "secret_parent_b" / "missing_dir"
    client = _client()

    monkeypatch.setenv(evaluations_route.ENV_EVALUATION_PATH, str(missing_file))
    monkeypatch.delenv(evaluations_route.ENV_EVALUATIONS_DIR, raising=False)
    resp_file = client.get("/api/v1/evaluations")
    assert resp_file.status_code == 404
    assert resp_file.json()["available"] is False
    _assert_no_path_leak(resp_file.json(), missing_file)

    monkeypatch.delenv(evaluations_route.ENV_EVALUATION_PATH, raising=False)
    monkeypatch.setenv(evaluations_route.ENV_EVALUATIONS_DIR, str(missing_dir))
    resp_dir = client.get("/api/v1/evaluations")
    assert resp_dir.status_code == 404
    assert resp_dir.json()["available"] is False
    _assert_no_path_leak(resp_dir.json(), missing_dir)


def test_invalid_configured_reports_rejected_without_path_leak(
    monkeypatch, tmp_path: Path
) -> None:
    client = _client()
    base = _make_custom_report()

    bad_cases: list[tuple[str, str]] = [("malformed_json", "{not-json")]

    # Non-finite NaN constant in JSON.
    bad_nan = json.dumps(base).replace("12.5", "NaN")
    bad_cases.append(("nan_value", bad_nan))

    # Zero denominator with numeric 0.0 instead of null.
    bad_zero_den = copy.deepcopy(base)
    bad_zero_den["methods"][2]["legitimate_hours_flagged"]["value"] = 0.0
    bad_cases.append(("zero_den_not_null", json.dumps(bad_zero_den)))

    # Mismatched float value vs numerator/denominator.
    bad_ratio_math = copy.deepcopy(base)
    bad_ratio_math["methods"][0]["ring_recall"]["value"] = 0.99
    bad_cases.append(("bad_ratio_math", json.dumps(bad_ratio_math)))

    # Contradictory fallback: requested != actual with fallback_used=False.
    bad_fb_1 = copy.deepcopy(base)
    bad_fb_1["methods"][2]["actual_method"] = "rules"
    bad_fb_1["methods"][2]["fallback_used"] = False
    bad_cases.append(("contradictory_fb_flag", json.dumps(bad_fb_1)))

    # Contradictory model claim: actual_method == "model" with model_available=False.
    bad_fb_2 = copy.deepcopy(base)
    bad_fb_2["methods"][2]["actual_method"] = "model"
    bad_fb_2["methods"][2]["model_available"] = False
    bad_cases.append(("contradictory_model_avail", json.dumps(bad_fb_2)))

    # Contradictory fallback: synthetic marked as holdout.
    bad_syn_holdout = copy.deepcopy(base)
    bad_syn_holdout["is_synthetic"] = True
    bad_syn_holdout["split"] = "holdout"
    bad_cases.append(("synthetic_holdout", json.dumps(bad_syn_holdout)))

    for label, content in bad_cases:
        evaluations_route.clear_evaluation_cache()
        bad_file = tmp_path / f"secret_{label}" / f"{label}.json"
        bad_file.parent.mkdir(parents=True, exist_ok=True)
        bad_file.write_text(content, encoding="utf-8")

        monkeypatch.setenv(evaluations_route.ENV_EVALUATION_PATH, str(bad_file))
        monkeypatch.delenv(evaluations_route.ENV_EVALUATIONS_DIR, raising=False)
        resp = client.get("/api/v1/evaluations")
        assert resp.status_code == 404, f"Expected 404 for {label}, got {resp.status_code}"
        assert resp.json()["available"] is False
        _assert_no_path_leak(resp.json(), bad_file)


def test_configured_reports_reject_inconsistent_aggregates(monkeypatch, tmp_path):
    monkeypatch.delenv(evaluations_route.ENV_EVALUATIONS_DIR, raising=False)
    client = _client()
    cases = [
        ({"split": "synthetic_fixture"}, {}),
        ({"generated_at": None}, {}),
        ({"warnings": [{"answer_key": "private"}]}, {}),
        ({"review_budget_per_hour": 6}, {}),
        ({}, {"requested_method": "rules", "actual_method": "rules"}),
        ({}, {"selected_reviews": 1, "reviews_with_new_credit": 2}),
        ({}, {"model_available": None, "model_version": None}),
        ({}, {"fallback_used": True, "fallback_reason": "unavailable", "actual_method": "rules",
              "model_available": False, "acceptance_status": "incomplete_model_fallback"}),
        ({}, {"legitimate_control_pass_rate": _ratio(1, 1)}),
        ({}, {"candidate_count": 2}),
        ({}, {"planted_rings_total": 5}),
        ({}, {"reviews_with_new_credit": 3}),
    ]
    for index, (report_fields, method_fields) in enumerate(cases):
        report = _make_custom_report()
        report.update(report_fields)
        report["methods"][2].update(method_fields)
        path = tmp_path / f"invalid-{index}.json"
        path.write_text(json.dumps(report), encoding="utf-8")
        monkeypatch.setenv(evaluations_route.ENV_EVALUATION_PATH, str(path))
        assert client.get("/api/v1/evaluations").status_code == 404, index


def test_configured_api_returns_aggregates_only(monkeypatch, tmp_path):
    monkeypatch.delenv(evaluations_route.ENV_EVALUATIONS_DIR, raising=False)
    report = _make_custom_report()
    private = {"private_marker": "hidden_answer"}
    report.update(source_metadata=private, answer_key_payload=private)
    report["methods"][0].update(decisions=[private], sample_miss=private)
    report["methods"][0]["ring_recall"].update(private)
    path = tmp_path / "report.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setenv(evaluations_route.ENV_EVALUATION_PATH, str(path))
    reply = _client().get("/api/v1/evaluations")
    assert reply.status_code == 200
    assert "private_marker" not in reply.text
    assert reply.json()["methods"][0]["ring_recall"]["value"] == 0.5


def test_configured_ibm_counts_must_match_coverage(monkeypatch, tmp_path):
    monkeypatch.delenv(evaluations_route.ENV_EVALUATIONS_DIR, raising=False)
    report = copy.deepcopy(evaluations_route._load_cached_fixture_report("ibm_transfer_coverage"))
    report["methods"][0]["distinct_labeled_transfers_hit"] += 1
    path = tmp_path / "ibm.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setenv(evaluations_route.ENV_EVALUATION_PATH, str(path))
    assert _client().get("/api/v1/evaluations").status_code == 404
