"""Real LightGBM 4.x end-to-end smoke & API integration tests.

IMPORTANT:
  - Skipped cleanly via ``pytest.importorskip("lightgbm")`` in pure-stdlib envs.
  - Trains ONLY on clearly labeled SYNTHETIC development inputs inside ``tmp_path``.
  - Writes ZERO model artifacts into the repository.
  - Makes ZERO predictive accuracy, precision, recall, or benchmark claims.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

lightgbm = pytest.importorskip("lightgbm")
pytest.importorskip("numpy")

from api.app.detector_adapter import get_detector
from api.app.main import ROOT, app
from api.detection import DETECTOR_VERSION
from api.model import (
    FEATURE_NAMES,
    FEATURE_SCHEMA_VERSION,
    ProhibitedFeatureError,
    TrainingRecord,
    load_model_bundle,
    train_ranker,
    validate_feature_names,
)
from api.shared.models import NormalizedTransfer

RUNS = "/api/v1/runs"
TRANSFERS_CSV = (ROOT / "contracts" / "transfers.csv").read_text(encoding="utf-8")


def _utc(hour: int, minute: int, *, day: int = 1) -> datetime:
    return datetime(2026, 1, day, hour, minute, 0, tzinfo=timezone.utc)


def _synth_features(
    *,
    senders: int,
    circular: int,
    fwd_ratio: float | None,
    rev_edge: int,
    min_sec: float | None,
    hour: int,
) -> dict[str, float | int | None]:
    vals: dict[str, float | int | None] = {name: 0 for name in FEATURE_NAMES}
    vals.update(
        {
            "distinct_incoming_senders": senders,
            "distinct_outgoing_receivers": 1 + circular,
            "incoming_tx_count": senders + circular,
            "outgoing_tx_count": 1 + circular,
            "forwarding_ratio": fwd_ratio,
            "has_same_currency_inflow": 0 if fwd_ratio is None else 1,
            "multi_currency_or_unscaled": 0,
            "min_recv_to_fwd_sec": min_sec,
            "median_recv_to_fwd_sec": min_sec,
            "no_earlier_receipt": 1 if min_sec is None else 0,
            "tx_velocity_per_min": 0.5 + 0.3 * senders,
            "reverse_edge_count_24h": rev_edge,
            "has_reverse_edge_24h": 1 if rev_edge > 0 else 0,
            "new_receiver_edge_count": 1,
            "circular_flow_indicator": circular,
            "circular_flow_count": circular,
            "hop1_neighbor_count": senders + 1,
            "hop2_neighbor_count": 1 + circular,
            "hop_search_truncated": 0,
            "in_to_out_tx_ratio_6h": senders / 2.0,
            "log_max_paid_minor_norm": 8.0 + 0.2 * senders,
            "paid_to_median_anchor_ratio": 1.0 if fwd_ratio is None else fwd_ratio,
            "evidence_count": 3 + senders,
            "anchor_count": 2,
            "hour_of_day_utc": hour,
        }
    )
    return vals


def _synthetic_dev_dataset() -> tuple[list[TrainingRecord], list[TrainingRecord]]:
    """Build tiny SYNTHETIC development splits (strictly separated groups & windows)."""
    train: list[TrainingRecord] = []
    # 6 distinct hourly groups, 4 synthetic rows each (24 train rows total).
    for g in range(6):
        ws = _utc(g, 0, day=1)
        we = _utc(g, 59, day=1)
        gid = f"synth-train-g{g}"
        train.extend(
            [
                TrainingRecord(
                    f"tr-{g}-p1",
                    gid,
                    ws,
                    we,
                    _synth_features(
                        senders=4, circular=1, fwd_ratio=0.90, rev_edge=1, min_sec=180.0, hour=g
                    ),
                    1,
                ),
                TrainingRecord(
                    f"tr-{g}-p2",
                    gid,
                    ws,
                    we,
                    _synth_features(
                        senders=3, circular=1, fwd_ratio=0.80, rev_edge=0, min_sec=240.0, hour=g
                    ),
                    1,
                ),
                TrainingRecord(
                    f"tr-{g}-n1",
                    gid,
                    ws,
                    we,
                    _synth_features(
                        senders=1, circular=0, fwd_ratio=0.15, rev_edge=0, min_sec=None, hour=g
                    ),
                    0,
                ),
                TrainingRecord(
                    f"tr-{g}-n2",
                    gid,
                    ws,
                    we,
                    _synth_features(
                        senders=2, circular=0, fwd_ratio=None, rev_edge=0, min_sec=1800.0, hour=g
                    ),
                    0,
                ),
            ]
        )

    holdout = [
        TrainingRecord(
            "ho-0-p1",
            "synth-holdout-g0",
            _utc(0, 0, day=2),
            _utc(0, 59, day=2),
            _synth_features(
                senders=4, circular=1, fwd_ratio=0.92, rev_edge=1, min_sec=120.0, hour=0
            ),
            1,
        ),
        TrainingRecord(
            "ho-0-n1",
            "synth-holdout-g0",
            _utc(0, 0, day=2),
            _utc(0, 59, day=2),
            _synth_features(
                senders=1, circular=0, fwd_ratio=0.10, rev_edge=0, min_sec=None, hour=0
            ),
            0,
        ),
    ]
    return train, holdout


def _train_synthetic_bundle(
    out_dir: Path,
    *,
    objective: str = "binary",
    model_version: str = "synth-lgbm-smoke-v1",
) -> None:
    train, holdout = _synthetic_dev_dataset()
    meta = train_ranker(
        train,
        holdout,
        out_dir=out_dir,
        model_version=model_version,
        data_source_label="synthetic-dev-smoke-fixture",
        is_synthetic_dev=True,
        objective=objective,
        hyperparams={
            "n_estimators": 8,
            "num_leaves": 4,
            "max_depth": 2,
            "min_child_samples": 2,
        },
        seed=42,
    )
    assert meta.library == "lightgbm"
    assert meta.library_version == lightgbm.__version__
    assert meta.is_synthetic_dev is True
    assert meta.feature_schema_version == FEATURE_SCHEMA_VERSION
    assert (out_dir / "metadata.json").is_file()
    assert (out_dir / meta.artifact_filename).is_file()


@pytest.mark.parametrize("objective", ["binary", "lambdarank"])
def test_real_lightgbm_train_reload_and_detector_smoke(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, objective: str
):
    bundle_dir = tmp_path / f"bundle_{objective}"
    version = f"synth-lgbm-{objective}-v1"
    _train_synthetic_bundle(bundle_dir, objective=objective, model_version=version)

    # Direct bundle reload verifies SHA-256 + schema + exact feature order.
    meta, _model, _backend = load_model_bundle(bundle_dir)
    assert meta.model_version == version
    assert meta.library == "lightgbm"
    assert meta.is_synthetic_dev is True

    # Ensure prohibited names remain rejected even with real LightGBM installed.
    with pytest.raises(ProhibitedFeatureError):
        validate_feature_names(["is_laundering"])
    with pytest.raises(ProhibitedFeatureError):
        validate_feature_names(["sender_id"])

    # Wire via server env FREEZEFRAME_MODEL_DIR and invoke get_detector() + FastAPI route.
    monkeypatch.setenv("FREEZEFRAME_MODEL_DIR", str(bundle_dir))
    monkeypatch.setenv("FREEZEFRAME_DB", str(tmp_path / f"smoke_{objective}.duckdb"))

    with TestClient(app) as client:
        up = client.post(RUNS, files={"file": ("transfers.csv", TRANSFERS_CSV, "text/csv")})
        assert up.status_code == 202, up.text
        run_id = up.json()["run_id"]
        queue_url = f"{RUNS}/{run_id}/cases"

        # Rules baseline at 09:08 for immutable-field comparison.
        rules_q = client.get(
            queue_url, params={"as_of": "2026-01-01T09:08:00Z", "method": "rules"}
        ).json()
        assert rules_q["total"] == 1
        rules_case = client.get(
            f"{queue_url}/{rules_q['cases'][0]['case_id']}",
            params={"as_of": "2026-01-01T09:08:00Z", "method": "rules"},
        ).json()

        # Real LightGBM model path at 09:08.
        model_q_res = client.get(
            queue_url, params={"as_of": "2026-01-01T09:08:00Z", "method": "model"}
        )
        assert model_q_res.status_code == 200, model_q_res.text
        model_q = model_q_res.json()
        assert model_q["requested_method"] == "model"
        assert model_q["method"] == "model"
        assert model_q["model_version"] == version
        assert any(
            "synthetic development model bundle" in w.lower() for w in model_q["warnings"]
        )
        assert model_q["total"] == 1

        cid = model_q["cases"][0]["case_id"]
        model_case = client.get(
            f"{queue_url}/{cid}",
            params={"as_of": "2026-01-01T09:08:00Z", "method": "model"},
        ).json()
        assert model_case["method"] == "model"
        assert model_case["model_version"] == version
        assert isinstance(model_case["score"], float)
        assert not isinstance(model_case["score"], bool)
        assert math.isfinite(model_case["score"])

        # Candidate identity & evidence must stay identical to rules snapshot.
        assert model_case["case_id"] == rules_case["case_id"]
        assert model_case["first_alert_at"] == rules_case["first_alert_at"]
        assert model_case["anchor_accounts"] == rules_case["anchor_accounts"]
        assert model_case["evidence_ids"] == rules_case["evidence_ids"]
        assert model_case["later_evidence_ids"] == rules_case["later_evidence_ids"]
        assert model_case["later_evidence_visible_from"] == rules_case["later_evidence_visible_from"]

        # Feature contribution explanation must be present and honestly labeled.
        assert any(
            "ranking contributions" in r.lower() and "not a fraud probability" in r.lower()
            for r in model_case["reasons"]
        )

        # Direct get_detector() call with future transfer added must match 09:08 score exactly.
        detector = get_detector()
        base_rows = [
            NormalizedTransfer(
                transfer_id=f"T0{i}",
                sender_id=s,
                receiver_id=r,
                occurred_at=_utc(9, m),
                observed_at=_utc(9, m),
                paid_minor=a,
                paid_currency="INR",
                paid_currency_scale=2,
                received_minor=a,
                received_currency="INR",
                received_currency_scale=2,
                source_row_id=f"row:{i}",
            )
            for i, s, r, m, a in [
                (1, "P1", "A", 0, 250000),
                (2, "P2", "A", 0, 250000),
                (3, "P3", "A", 0, 250000),
                (4, "P4", "A", 0, 250000),
                (5, "A", "B", 3, 900000),
                (6, "B", "C", 8, 600000),
            ]
        ]
        future_row = NormalizedTransfer(
            transfer_id="T07",
            sender_id="C",
            receiver_id="A",
            occurred_at=_utc(9, 10),
            observed_at=_utc(9, 10),
            paid_minor=100000,
            paid_currency="INR",
            paid_currency_scale=2,
            received_minor=100000,
            received_currency="INR",
            received_currency_scale=2,
            source_row_id="row:7",
        )
        det_base = detector(base_rows, as_of=_utc(9, 8), method="model")
        det_plus = detector([*base_rows, future_row], as_of=_utc(9, 8), method="model")
        assert det_base.method == det_plus.method == "model"
        assert det_base.version == det_plus.version == version
        assert det_base.findings[0].score == det_plus.findings[0].score
        assert det_base.findings[0].reasons == det_plus.findings[0].reasons


def test_detector_and_api_fallback_on_missing_or_corrupt_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    bundle_dir = tmp_path / "bundle_corrupt"
    _train_synthetic_bundle(bundle_dir, objective="binary", model_version="synth-corrupt-v1")
    monkeypatch.setenv("FREEZEFRAME_DB", str(tmp_path / "fallback.duckdb"))

    with TestClient(app) as client:
        up = client.post(RUNS, files={"file": ("transfers.csv", TRANSFERS_CSV, "text/csv")})
        assert up.status_code == 202
        queue_url = f"{RUNS}/{up.json()['run_id']}/cases"

        # Case 1: missing directory
        monkeypatch.setenv("FREEZEFRAME_MODEL_DIR", str(tmp_path / "missing_dir"))
        res_missing = client.get(
            queue_url, params={"as_of": "2026-01-01T09:08:00Z", "method": "model"}
        )
        assert res_missing.status_code == 200
        body_missing = res_missing.json()
        assert body_missing["requested_method"] == "model"
        assert body_missing["method"] == "rules"
        assert body_missing["model_version"] == DETECTOR_VERSION
        assert any("unavailable" in w.lower() for w in body_missing["warnings"])
        assert all("missing_dir" not in w for w in body_missing["warnings"])

        # Case 2: tampered artifact (SHA-256 mismatch)
        (bundle_dir / "model.txt").write_text("corrupted artifact bytes", encoding="utf-8")
        monkeypatch.setenv("FREEZEFRAME_MODEL_DIR", str(bundle_dir))
        res_corrupt = client.get(
            queue_url, params={"as_of": "2026-01-01T09:08:00Z", "method": "model"}
        )
        assert res_corrupt.status_code == 200
        body_corrupt = res_corrupt.json()
        assert body_corrupt["requested_method"] == "model"
        assert body_corrupt["method"] == "rules"
        assert body_corrupt["model_version"] == DETECTOR_VERSION
        assert any("sha-256" in w.lower() for w in body_corrupt["warnings"])
