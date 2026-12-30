"""Reproducible SYNTHETIC LightGBM development demo CLI and API verifier.

IMPORTANT:
  - Generates ONLY clearly labeled SYNTHETIC development inputs
    (``data_source_label="synthetic_dev_demo_only"``, ``is_synthetic_dev=True``).
  - Zero predictive accuracy, precision, recall, or benchmark claims.
  - Refuses to write model artifacts inside the git repository by default so
    trained binaries are never accidentally committed.
  - Security note: ``lightgbm 4.7.0`` is flagged by ``pip-audit``
    (``CVE-2026-92786``, no fix listed as of Sprint 4). Never load untrusted
    or user-uploaded model bundles.

Usage:
  python -m api.model.dev_demo --out-dir <external_dir> [--objective binary|lambdarank] [--seed 42] [--verify]
"""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import math
import os
import re
import sys
import tempfile
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .features import FEATURE_NAMES, FEATURE_SCHEMA_VERSION
from .lgbm_ranker import LightGBMUnavailableError
from .metadata import ModelMetadata
from .train import TrainingRecord, train_ranker

DATA_SOURCE_LABEL = "synthetic_dev_demo_only"
DEFAULT_OBJECTIVE = "binary"
DEFAULT_SEED = 42
LIGHTGBM_CVE_WARNING = (
    "SECURITY ADVISORY: lightgbm 4.7.0 is flagged by pip-audit "
    "(CVE-2026-92786, no fix listed as of Sprint 4). "
    "Use only trusted local server-side bundles; never accept user-uploaded models."
)
SYNTHETIC_DISCLAIMER = (
    "SYNTHETIC smoke fixture only; zero predictive accuracy/precision/recall claim."
)

_WINDOWS_PATH_RE = re.compile(r"[A-Za-z]:[\\/][^\s'\"),;]+")
_POSIX_ABS_PATH_RE = re.compile(r"(?:(?<=^)|(?<=[\s'\"(]))/(?:[^\s'\"),;]+/)+[^\s'\"),;]+")


def _utc(hour: int, minute: int, *, day: int = 1) -> datetime:
    return datetime(2026, 1, day, hour, minute, 0, tzinfo=timezone.utc)


def _find_repo_root() -> Path:
    here = Path(__file__).resolve()
    for parent in (here, *here.parents):
        if (parent / ".git").exists():
            return parent
    return here.parents[2]


def ensure_outside_repo(out_dir: Path, *, allow_in_repo: bool = False) -> Path:
    """Resolve ``out_dir`` and reject paths inside the git repository unless overridden."""
    resolved = out_dir.expanduser().resolve()
    if allow_in_repo:
        return resolved
    repo_root = _find_repo_root().resolve()
    try:
        resolved.relative_to(repo_root)
    except ValueError:
        return resolved
    raise ValueError(
        "Refusing to write trained model artifacts inside the git repository. "
        "Provide an external --out-dir outside the repo (or omit --out-dir to use a temp dir)."
    )


def _redact_paths(text: str) -> str:
    redacted = _WINDOWS_PATH_RE.sub("<local-path-redacted>", text)
    redacted = _POSIX_ABS_PATH_RE.sub("<local-path-redacted>", redacted)
    return redacted


def _contains_local_path(text: str) -> bool:
    return bool(_WINDOWS_PATH_RE.search(text) or _POSIX_ABS_PATH_RE.search(text))


def collect_library_versions() -> dict[str, str | None]:
    """Return installed library version strings (None when absent)."""
    dist_map = {
        "lightgbm": "lightgbm",
        "numpy": "numpy",
        "pandas": "pandas",
        "sklearn": "scikit-learn",
        "duckdb": "duckdb",
        "pydantic": "pydantic",
        "fastapi": "fastapi",
    }
    versions: dict[str, str | None] = {"python": sys.version.split()[0]}
    for key, dist_name in dist_map.items():
        try:
            versions[key] = importlib.metadata.version(dist_name)
        except importlib.metadata.PackageNotFoundError:
            versions[key] = None
    return versions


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


def build_synthetic_dev_split() -> tuple[list[TrainingRecord], list[TrainingRecord]]:
    """Build strictly separated SYNTHETIC dev train and holdout/dev-check splits.

    - Train window: 2026-01-01T00:00Z .. 2026-01-01T07:59Z (8 groups, 32 rows)
    - Holdout/dev-check window: 2026-01-02T00:00Z .. 2026-01-02T01:59Z (2 groups, 8 rows)
    - Zero raw account IDs, labels, answer keys, or future transfers in features.
    """
    train: list[TrainingRecord] = []
    for g in range(8):
        ws = _utc(g, 0, day=1)
        we = _utc(g, 59, day=1)
        gid = f"synth-demo-train-g{g}"
        train.extend(
            [
                TrainingRecord(
                    f"demo-tr-{g}-p1",
                    gid,
                    ws,
                    we,
                    _synth_features(
                        senders=4, circular=1, fwd_ratio=0.90, rev_edge=1, min_sec=180.0, hour=g
                    ),
                    1,
                ),
                TrainingRecord(
                    f"demo-tr-{g}-p2",
                    gid,
                    ws,
                    we,
                    _synth_features(
                        senders=3, circular=1, fwd_ratio=0.78, rev_edge=0, min_sec=240.0, hour=g
                    ),
                    1,
                ),
                TrainingRecord(
                    f"demo-tr-{g}-n1",
                    gid,
                    ws,
                    we,
                    _synth_features(
                        senders=1, circular=0, fwd_ratio=0.12, rev_edge=0, min_sec=None, hour=g
                    ),
                    0,
                ),
                TrainingRecord(
                    f"demo-tr-{g}-n2",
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

    holdout: list[TrainingRecord] = []
    for g in range(2):
        ws = _utc(g, 0, day=2)
        we = _utc(g, 59, day=2)
        gid = f"synth-demo-holdout-g{g}"
        holdout.extend(
            [
                TrainingRecord(
                    f"demo-ho-{g}-p1",
                    gid,
                    ws,
                    we,
                    _synth_features(
                        senders=4, circular=1, fwd_ratio=0.92, rev_edge=1, min_sec=120.0, hour=g
                    ),
                    1,
                ),
                TrainingRecord(
                    f"demo-ho-{g}-p2",
                    gid,
                    ws,
                    we,
                    _synth_features(
                        senders=3, circular=0, fwd_ratio=0.75, rev_edge=1, min_sec=300.0, hour=g
                    ),
                    1,
                ),
                TrainingRecord(
                    f"demo-ho-{g}-n1",
                    gid,
                    ws,
                    we,
                    _synth_features(
                        senders=1, circular=0, fwd_ratio=0.10, rev_edge=0, min_sec=None, hour=g
                    ),
                    0,
                ),
                TrainingRecord(
                    f"demo-ho-{g}-n2",
                    gid,
                    ws,
                    we,
                    _synth_features(
                        senders=2, circular=0, fwd_ratio=None, rev_edge=0, min_sec=1500.0, hour=g
                    ),
                    0,
                ),
            ]
        )
    return train, holdout


def train_dev_demo_bundle(
    out_dir: Path | str,
    *,
    objective: str = DEFAULT_OBJECTIVE,
    seed: int = DEFAULT_SEED,
    model_version: str | None = None,
    allow_in_repo: bool = False,
) -> tuple[Path, ModelMetadata]:
    """Train and persist a SYNTHETIC dev-demo LightGBM bundle outside the repo."""
    target_dir = ensure_outside_repo(Path(out_dir), allow_in_repo=allow_in_repo)
    train_recs, holdout_recs = build_synthetic_dev_split()
    version = model_version or f"synth-dev-demo-{objective}-s{seed}"
    metadata = train_ranker(
        train_recs,
        holdout_recs,
        out_dir=target_dir,
        model_version=version,
        data_source_label=DATA_SOURCE_LABEL,
        is_synthetic_dev=True,
        objective=objective,
        hyperparams={
            "n_estimators": 10,
            "num_leaves": 4,
            "max_depth": 2,
            "min_child_samples": 2,
        },
        seed=seed,
    )
    return target_dir, metadata


def _summarize_endpoint(
    payload: dict[str, Any],
    *,
    expected_version: str | None = None,
    is_report: bool = False,
) -> dict[str, Any]:
    case_obj = payload["case"] if is_report else payload
    warnings = list(case_obj.get("warnings") or [])
    if not warnings and not is_report:
        warnings = list(payload.get("warnings") or [])
    reasons: list[str] = []
    if is_report or "reasons" in case_obj:
        reasons = list(case_obj.get("reasons") or [])
    elif case_obj.get("cases"):
        reasons = list(case_obj["cases"][0].get("reasons") or [])

    score_val: Any = None
    if is_report or "score" in case_obj:
        score_val = case_obj.get("score")
    elif case_obj.get("cases"):
        score_val = case_obj["cases"][0].get("score")

    model_version = payload.get("model_version") if is_report else case_obj.get("model_version")
    case_model_version = case_obj.get("model_version")
    score_is_finite = (
        not isinstance(score_val, bool)
        and isinstance(score_val, (int, float))
        and math.isfinite(float(score_val))
    )
    leaked_path = any(_contains_local_path(str(w)) for w in warnings)

    return {
        "requested_method": case_obj.get("requested_method"),
        "method": case_obj.get("method"),
        "model_version": model_version,
        "case_model_version": case_model_version,
        "version_matches_expected": (
            model_version == expected_version if expected_version is not None else None
        ),
        "synthetic_warning_present": any("SYNTHETIC" in str(w) for w in warnings),
        "unavailable_warning_present": any("unavailable" in str(w).lower() for w in warnings),
        "contribution_note_present": any(
            "ranking contributions" in str(r).lower()
            and "not a fraud probability" in str(r).lower()
            for r in reasons
        ),
        "score_is_finite_float": score_is_finite,
        "local_path_leaked_in_warnings": leaked_path,
        "warnings_redacted": [_redact_paths(str(w)) for w in warnings],
    }


def _probe_three_endpoints(
    client: Any,
    run_id: str,
    *,
    as_of: str,
    expected_version: str | None = None,
) -> dict[str, Any]:
    queue_url = f"/api/v1/runs/{run_id}/cases"
    q_res = client.get(queue_url, params={"as_of": as_of, "method": "model"})
    if q_res.status_code != 200:
        raise RuntimeError(f"Queue probe failed with HTTP {q_res.status_code}.")
    q_body = q_res.json()
    case_id = q_body["cases"][0]["case_id"]

    d_res = client.get(f"{queue_url}/{case_id}", params={"as_of": as_of, "method": "model"})
    if d_res.status_code != 200:
        raise RuntimeError(f"Detail probe failed with HTTP {d_res.status_code}.")
    d_body = d_res.json()

    r_res = client.get(f"{queue_url}/{case_id}/report", params={"as_of": as_of, "method": "model"})
    if r_res.status_code != 200:
        raise RuntimeError(f"Report probe failed with HTTP {r_res.status_code}.")
    r_body = r_res.json()

    return {
        "queue": _summarize_endpoint(q_body, expected_version=expected_version),
        "detail": _summarize_endpoint(d_body, expected_version=expected_version),
        "report": _summarize_endpoint(r_body, expected_version=expected_version, is_report=True),
        "case_id_consistent": (
            case_id == d_body.get("case_id") == r_body.get("case", {}).get("case_id")
        ),
        "evidence_ids_consistent": (
            d_body.get("evidence_ids") == r_body.get("case", {}).get("evidence_ids")
        ),
    }


def verify_dev_demo_api(
    model_dir: Path | str,
    *,
    metadata: ModelMetadata,
    as_of: str = "2026-01-01T09:08:00Z",
) -> dict[str, Any]:
    """Verify queue, detail, and report endpoints for both active model and fallback."""
    from fastapi.testclient import TestClient

    from api.app.main import ROOT, app

    transfers_csv = (ROOT / "contracts" / "transfers.csv").read_text(encoding="utf-8")
    prev_db = os.environ.get("FREEZEFRAME_DB")
    prev_model_dir = os.environ.get("FREEZEFRAME_MODEL_DIR")

    try:
        with tempfile.TemporaryDirectory(prefix="freezeframe-dev-verify-") as tmp:
            os.environ["FREEZEFRAME_DB"] = str(Path(tmp) / "verify.duckdb")
            os.environ["FREEZEFRAME_MODEL_DIR"] = str(Path(model_dir).resolve())

            with TestClient(app) as client:
                up = client.post(
                    "/api/v1/runs",
                    files={"file": ("transfers.csv", transfers_csv, "text/csv")},
                )
                if up.status_code != 202:
                    raise RuntimeError(f"Upload failed with HTTP {up.status_code}.")
                run_id = up.json()["run_id"]

                active = _probe_three_endpoints(
                    client,
                    run_id,
                    as_of=as_of,
                    expected_version=metadata.model_version,
                )

                # Always test a missing bundle, even on machines with a default model.
                os.environ["FREEZEFRAME_MODEL_DIR"] = str(Path(tmp) / "missing-bundle")
                fallback = _probe_three_endpoints(
                    client,
                    run_id,
                    as_of=as_of,
                    expected_version=None,
                )
    finally:
        if prev_db is None:
            os.environ.pop("FREEZEFRAME_DB", None)
        else:
            os.environ["FREEZEFRAME_DB"] = prev_db
        if prev_model_dir is None:
            os.environ.pop("FREEZEFRAME_MODEL_DIR", None)
        else:
            os.environ["FREEZEFRAME_MODEL_DIR"] = prev_model_dir

    endpoints = ("queue", "detail", "report")
    all_selected_model = all(
        active[name]["method"] == "model"
        and active[name]["requested_method"] == "model"
        and active[name]["version_matches_expected"] is True
        and active[name]["synthetic_warning_present"] is True
        and active[name]["score_is_finite_float"] is True
        for name in endpoints
    )
    all_fell_back = all(
        fallback[name]["method"] == "rules"
        and fallback[name]["requested_method"] == "model"
        and fallback[name]["unavailable_warning_present"] is True
        for name in endpoints
    )
    local_path_leaked = any(fallback[name]["local_path_leaked_in_warnings"] for name in endpoints)

    verified = (
        all_selected_model and all_fell_back and not local_path_leaked
        and all(check["case_id_consistent"] and check["evidence_ids_consistent"]
                for check in (active, fallback))
        and not any(active[name]["local_path_leaked_in_warnings"] for name in endpoints)
    )
    fallback_note = (
        "All endpoints fell back to rules without exposing local paths."
        if all_fell_back and not local_path_leaked
        else "Fallback verification failed. Check the individual endpoint results."
    )

    return {
        "verification_passed": verified,
        "library_versions": collect_library_versions(),
        "security_advisory": LIGHTGBM_CVE_WARNING,
        "disclaimer": SYNTHETIC_DISCLAIMER,
        "is_synthetic_dev": True,
        "data_source_label": DATA_SOURCE_LABEL,
        "model_version": metadata.model_version,
        "objective": metadata.objective,
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "split_summary": metadata.split_summary,
        "active_model_check": {
            **active,
            "all_selected_model": all_selected_model,
        },
        "fallback_check": {
            **fallback,
            "all_fell_back_to_rules": all_fell_back,
            "local_path_leaked_in_fallback_warnings": local_path_leaked,
            "note": fallback_note,
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Train a reproducible SYNTHETIC LightGBM dev-demo bundle outside the git repo "
            "(zero predictive accuracy claims)."
        )
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=None,
        help="External output directory (outside git repo). Defaults to a temp directory.",
    )
    parser.add_argument(
        "--objective",
        choices=("binary", "lambdarank"),
        default=DEFAULT_OBJECTIVE,
        help="Training objective.",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Deterministic seed.")
    parser.add_argument(
        "--model-version",
        type=str,
        default=None,
        help="Optional model version string.",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Verify queue, detail, and report endpoints for both active model and fallback.",
    )
    parser.add_argument(
        "--allow-in-repo",
        action="store_true",
        help="Explicitly override the safety check prohibiting writes inside the git repo.",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    out_dir = (
        args.out_dir
        if args.out_dir is not None
        else Path(tempfile.mkdtemp(prefix="freezeframe-dev-demo-"))
    )

    try:
        target_dir, metadata = train_dev_demo_bundle(
            out_dir,
            objective=args.objective,
            seed=args.seed,
            model_version=args.model_version,
            allow_in_repo=args.allow_in_repo,
        )
        if args.verify:
            summary = verify_dev_demo_api(target_dir, metadata=metadata)
        else:
            summary = {
                "library_versions": collect_library_versions(),
                "security_advisory": LIGHTGBM_CVE_WARNING,
                "disclaimer": SYNTHETIC_DISCLAIMER,
                "is_synthetic_dev": metadata.is_synthetic_dev,
                "data_source_label": metadata.data_source_label,
                "model_version": metadata.model_version,
                "objective": metadata.objective,
                "feature_schema_version": metadata.feature_schema_version,
                "training_sha256": metadata.training_sha256,
                "artifact_sha256": metadata.artifact_sha256,
                "split_summary": metadata.split_summary,
            }
    except (LightGBMUnavailableError, ValueError, RuntimeError, OSError) as exc:
        print(f"ERROR: {_redact_paths(str(exc))}", file=sys.stderr)
        return 1

    print(json.dumps(summary, indent=2, sort_keys=True))
    return 1 if args.verify and not summary["verification_passed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
