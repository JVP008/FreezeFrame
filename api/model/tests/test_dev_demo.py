"""Tests for reproducible SYNTHETIC LightGBM dev-demo CLI and API verifier.

NOTE:
  - Skipped cleanly via ``pytest.importorskip("lightgbm")`` in pure-stdlib envs.
  - Writes ZERO model artifacts into the git repository (uses ``tmp_path``).
  - Zero predictive accuracy, precision, recall, or benchmark claims.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

lightgbm = pytest.importorskip("lightgbm")
pytest.importorskip("numpy")

from api.model import FEATURE_NAMES, validate_feature_names, validate_train_holdout_split
from api.model.dev_demo import (
    DATA_SOURCE_LABEL,
    LIGHTGBM_CVE_WARNING,
    SYNTHETIC_DISCLAIMER,
    build_synthetic_dev_split,
    ensure_outside_repo,
    main,
    train_dev_demo_bundle,
    verify_dev_demo_api,
)


def test_refuses_to_write_bundle_inside_repo():
    repo_root = Path(__file__).resolve().parents[3]
    in_repo_dir = repo_root / "api" / "model" / "_should_not_exist"
    with pytest.raises(ValueError, match="git repository"):
        ensure_outside_repo(in_repo_dir)
    assert not in_repo_dir.exists()

    exit_code = main(["--out-dir", str(in_repo_dir)])
    assert exit_code == 1
    assert not in_repo_dir.exists()


def test_synthetic_dev_split_strictly_separated_and_label_free():
    train_recs, holdout_recs = build_synthetic_dev_split()
    summary = validate_train_holdout_split(train_recs, holdout_recs, objective="binary")
    assert summary["train_rows"] == 32
    assert summary["holdout_rows"] == 8
    assert summary["train_groups"] == 8
    assert summary["holdout_groups"] == 2
    assert summary["train_window_end"] < summary["holdout_window_start"]

    for rec in (*train_recs, *holdout_recs):
        assert tuple(rec.features.keys()) == FEATURE_NAMES
        validate_feature_names(list(rec.features.keys()))


@pytest.mark.parametrize("objective", ["binary", "lambdarank"])
def test_dev_demo_train_and_verify_queue_detail_report_and_fallback(
    tmp_path: Path, objective: str
):
    out_dir = tmp_path / f"dev_demo_{objective}"
    target_dir, metadata = train_dev_demo_bundle(
        out_dir,
        objective=objective,
        seed=42,
    )
    assert target_dir == out_dir.resolve()
    assert metadata.is_synthetic_dev is True
    assert metadata.data_source_label == DATA_SOURCE_LABEL
    assert metadata.library == "lightgbm"
    assert metadata.library_version == lightgbm.__version__

    report = verify_dev_demo_api(target_dir, metadata=metadata)
    assert report["is_synthetic_dev"] is True
    assert report["data_source_label"] == DATA_SOURCE_LABEL
    assert report["disclaimer"] == SYNTHETIC_DISCLAIMER
    assert "CVE-2026-92786" in report["security_advisory"]
    assert report["security_advisory"] == LIGHTGBM_CVE_WARNING
    assert report["library_versions"]["lightgbm"] == lightgbm.__version__
    assert report["library_versions"]["numpy"] is not None

    # Ensure zero fabricated predictive metrics appear in output.
    serialized = json.dumps(report).lower()
    for forbidden_metric in ('"accuracy"', '"precision"', '"recall"', '"pr_auc"', '"roc_auc"'):
        assert forbidden_metric not in serialized

    # Active LightGBM model selected across queue, detail, and report.
    active = report["active_model_check"]
    assert active["all_selected_model"] is True
    assert active["case_id_consistent"] is True
    assert active["evidence_ids_consistent"] is True
    for ep in ("queue", "detail", "report"):
        assert active[ep]["requested_method"] == "model"
        assert active[ep]["method"] == "model"
        assert active[ep]["version_matches_expected"] is True
        assert active[ep]["synthetic_warning_present"] is True
        assert active[ep]["score_is_finite_float"] is True
    assert active["detail"]["contribution_note_present"] is True
    assert active["report"]["contribution_note_present"] is True

    # Explicit fallback to rules across queue, detail, and report when unconfigured.
    fallback = report["fallback_check"]
    assert fallback["all_fell_back_to_rules"] is True
    assert fallback["case_id_consistent"] is True
    assert fallback["evidence_ids_consistent"] is True
    for ep in ("queue", "detail", "report"):
        assert fallback[ep]["requested_method"] == "model"
        assert fallback[ep]["method"] == "rules"
        assert fallback[ep]["unavailable_warning_present"] is True


def test_dev_demo_cli_verify_outputs_valid_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    out_dir = tmp_path / "cli_demo"
    rc = main(["--out-dir", str(out_dir), "--objective", "binary", "--seed", "42", "--verify"])
    assert rc == 0
    stdout = capsys.readouterr().out
    data = json.loads(stdout)
    assert data["active_model_check"]["all_selected_model"] is True
    assert data["fallback_check"]["all_fell_back_to_rules"] is True
    assert "CVE-2026-92786" in data["security_advisory"]
    assert "SYNTHETIC smoke fixture only" in data["disclaimer"]
    # Output directory raw path must not appear in CLI JSON summary.
    assert str(out_dir) not in stdout


def test_cli_fails_when_evidence_verification_fails(tmp_path, monkeypatch, capsys):
    from api.model import dev_demo

    original = dev_demo._probe_three_endpoints

    def mismatched(*args, **kwargs):
        result = original(*args, **kwargs)
        result["evidence_ids_consistent"] = False
        return result

    monkeypatch.setattr(dev_demo, "_probe_three_endpoints", mismatched)
    rc = main(["--out-dir", str(tmp_path / "verify"), "--verify"])
    assert rc == 1
    assert json.loads(capsys.readouterr().out)["verification_passed"] is False
