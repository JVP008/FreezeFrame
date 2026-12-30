"""Reproducible training pipeline & CLI with strict split/leakage enforcement.

Guarantees:
  - Enforces strict train/holdout separation (rejects overlapping case IDs,
    overlapping group IDs, overlapping or inverted time windows).
  - Enforces prohibited-feature validation on every record (no raw IDs, labels,
    answer keys, pattern IDs, scenario names, complaint outcomes, or future keys).
  - Never fabricates accuracy/precision/recall/benchmark metrics. Evaluation stays
    exclusively in ``evaluation/``.
  - Raises ``LightGBMUnavailableError`` honestly if ``lightgbm`` is missing and no
    explicit test backend is supplied.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .features import (
    FEATURE_NAMES,
    FEATURE_SCHEMA_VERSION,
    ensure_utc,
    feature_vector,
    validate_feature_names,
)
from .inference import METADATA_FILENAME
from .lgbm_ranker import (
    DEFAULT_LGBM_HYPERPARAMS,
    LightGBMUnavailableError,
    ModelBackend,
    RealLightGBMBackend,
)
from .metadata import ModelMetadata, compute_sha256_bytes, compute_sha256_file, save_metadata

DEFAULT_ARTIFACT_FILENAME = "model.txt"


class SplitLeakageError(ValueError):
    """Raised when train/holdout splits overlap or contain prohibited leakage keys."""


@dataclass(frozen=True)
class TrainingRecord:
    """One labeled candidate record for supervised ranking model training."""

    case_id: str
    group_id: str
    window_start: datetime
    window_end: datetime
    features: dict[str, float | int | None]
    label: int


def _validate_record_features(
    record: TrainingRecord,
    feature_names: tuple[str, ...],
) -> None:
    # Check EVERY key present in record.features (catches extra sneaky labels/IDs!).
    validate_feature_names(list(record.features.keys()))
    expected = set(feature_names)
    actual = set(record.features.keys())
    missing = expected - actual
    extra = actual - expected
    if missing:
        raise SplitLeakageError(
            f"Record {record.case_id!r} missing required feature(s): {sorted(missing)}"
        )
    if extra:
        raise SplitLeakageError(
            f"Record {record.case_id!r} contains unexpected feature(s): {sorted(extra)}"
        )
    if isinstance(record.label, bool) or not isinstance(record.label, int) or record.label < 0:
        raise SplitLeakageError(
            f"Record {record.case_id!r} label must be a non-negative int, got {record.label!r}."
        )


def validate_train_holdout_split(
    train_records: Sequence[TrainingRecord],
    holdout_records: Sequence[TrainingRecord],
    *,
    feature_names: Sequence[str] = FEATURE_NAMES,
    objective: str = "binary",
) -> dict[str, Any]:
    """Validate strict split separation and return privacy-safe aggregate split_summary."""
    names = tuple(feature_names)
    validate_feature_names(names)
    if objective not in ("binary", "lambdarank"):
        raise ValueError(f"Unsupported objective: {objective!r}")
    if not train_records:
        raise SplitLeakageError("Training split must not be empty.")
    if not holdout_records:
        raise SplitLeakageError("Holdout split must not be empty.")

    train_cases: set[str] = set()
    train_groups: set[str] = set()
    train_min_start: datetime | None = None
    train_max_end: datetime | None = None
    train_labels: list[int] = []

    for rec in train_records:
        _validate_record_features(rec, names)
        ws = ensure_utc(rec.window_start, field_name=f"{rec.case_id}.window_start")
        we = ensure_utc(rec.window_end, field_name=f"{rec.case_id}.window_end")
        if we < ws:
            raise SplitLeakageError(
                f"Record {rec.case_id!r} has window_end before window_start."
            )
        if rec.case_id in train_cases:
            raise SplitLeakageError(f"Duplicate case_id {rec.case_id!r} inside train split.")
        train_cases.add(rec.case_id)
        train_groups.add(rec.group_id)
        train_labels.append(rec.label)
        train_min_start = ws if train_min_start is None else min(train_min_start, ws)
        train_max_end = we if train_max_end is None else max(train_max_end, we)

    holdout_cases: set[str] = set()
    holdout_groups: set[str] = set()
    holdout_min_start: datetime | None = None
    holdout_max_end: datetime | None = None
    holdout_labels: list[int] = []

    for rec in holdout_records:
        _validate_record_features(rec, names)
        ws = ensure_utc(rec.window_start, field_name=f"{rec.case_id}.window_start")
        we = ensure_utc(rec.window_end, field_name=f"{rec.case_id}.window_end")
        if we < ws:
            raise SplitLeakageError(
                f"Record {rec.case_id!r} has window_end before window_start."
            )
        if rec.case_id in holdout_cases:
            raise SplitLeakageError(f"Duplicate case_id {rec.case_id!r} inside holdout split.")
        if rec.case_id in train_cases:
            raise SplitLeakageError(
                f"Overlapping case_id {rec.case_id!r} between train and holdout splits."
            )
        if rec.group_id in train_groups:
            raise SplitLeakageError(
                f"Overlapping group_id {rec.group_id!r} between train and holdout splits."
            )
        holdout_cases.add(rec.case_id)
        holdout_groups.add(rec.group_id)
        holdout_labels.append(rec.label)
        holdout_min_start = ws if holdout_min_start is None else min(holdout_min_start, ws)
        holdout_max_end = we if holdout_max_end is None else max(holdout_max_end, we)

    assert train_min_start and train_max_end and holdout_min_start and holdout_max_end
    if holdout_min_start <= train_max_end:
        raise SplitLeakageError(
            f"Temporal window overlap/inversion: holdout starts at "
            f"{holdout_min_start.isoformat()} while train ends at {train_max_end.isoformat()}."
        )

    if objective == "binary":
        if any(lbl not in (0, 1) for lbl in train_labels + holdout_labels):
            raise SplitLeakageError("objective='binary' requires labels strictly in {0, 1}.")
        if len(set(train_labels)) < 2:
            raise SplitLeakageError(
                "Training split must contain both positive (1) and negative (0) examples."
            )
    else:
        if len(set(train_labels)) < 2:
            raise SplitLeakageError(
                "Training split must contain at least 2 distinct relevance labels for lambdarank."
            )

    return {
        "train_rows": len(train_records),
        "train_groups": len(train_groups),
        "train_positives": sum(1 for lbl in train_labels if lbl > 0),
        "train_window_start": train_min_start.isoformat(),
        "train_window_end": train_max_end.isoformat(),
        "holdout_rows": len(holdout_records),
        "holdout_groups": len(holdout_groups),
        "holdout_positives": sum(1 for lbl in holdout_labels if lbl > 0),
        "holdout_window_start": holdout_min_start.isoformat(),
        "holdout_window_end": holdout_max_end.isoformat(),
    }


def _build_deterministic_matrix(
    records: Sequence[TrainingRecord],
    feature_names: tuple[str, ...],
) -> tuple[list[list[float]], list[int], list[int]]:
    """Sort records deterministically by (window_start, window_end, group_id, case_id)."""
    ordered = sorted(
        records,
        key=lambda r: (
            ensure_utc(r.window_start),
            ensure_utc(r.window_end),
            r.group_id,
            r.case_id,
        ),
    )
    matrix = [feature_vector(r.features, feature_names) for r in ordered]
    labels = [int(r.label) for r in ordered]

    # Build contiguous group sizes ordered by group_id appearance.
    groups: list[int] = []
    seen_groups: dict[str, int] = {}
    grouped_rows: dict[str, list[tuple[list[float], int]]] = {}
    for rec, vec, lbl in zip(ordered, matrix, labels, strict=True):
        if rec.group_id not in grouped_rows:
            seen_groups[rec.group_id] = len(seen_groups)
            grouped_rows[rec.group_id] = []
        grouped_rows[rec.group_id].append((vec, lbl))

    final_matrix: list[list[float]] = []
    final_labels: list[int] = []
    for gid in sorted(grouped_rows, key=lambda g: seen_groups[g]):
        rows = grouped_rows[gid]
        groups.append(len(rows))
        for vec, lbl in rows:
            final_matrix.append(vec)
            final_labels.append(lbl)

    return final_matrix, final_labels, groups


def _compute_training_sha256(
    *,
    feature_names: tuple[str, ...],
    matrix: Sequence[Sequence[float]],
    labels: Sequence[int],
    groups: Sequence[int],
    objective: str,
    seed: int,
    hyperparams: dict[str, Any],
) -> str:
    payload = {
        "feature_schema_version": FEATURE_SCHEMA_VERSION,
        "feature_names": list(feature_names),
        "matrix": [list(row) for row in matrix],
        "labels": list(labels),
        "groups": list(groups),
        "objective": objective,
        "seed": seed,
        "hyperparams": hyperparams,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=True).encode(
        "utf-8"
    )
    return compute_sha256_bytes(encoded)


def train_ranker(
    train_records: Sequence[TrainingRecord],
    holdout_records: Sequence[TrainingRecord],
    *,
    out_dir: Path | str,
    model_version: str,
    data_source_label: str,
    is_synthetic_dev: bool = False,
    objective: str = "binary",
    hyperparams: dict[str, Any] | None = None,
    seed: int = 42,
    feature_names: Sequence[str] = FEATURE_NAMES,
    backend: ModelBackend | None = None,
    artifact_filename: str = DEFAULT_ARTIFACT_FILENAME,
) -> ModelMetadata:
    """Validate splits, train a ranking model reproducibly, and persist artifact + metadata.

    NOTE: Does NOT evaluate or fabricate accuracy/precision/recall metrics.
    """
    names = tuple(feature_names)
    split_summary = validate_train_holdout_split(
        train_records,
        holdout_records,
        feature_names=names,
        objective=objective,
    )

    matrix, labels, groups = _build_deterministic_matrix(train_records, names)
    merged_params = dict(DEFAULT_LGBM_HYPERPARAMS)
    if hyperparams:
        merged_params.update(hyperparams)

    training_sha = _compute_training_sha256(
        feature_names=names,
        matrix=matrix,
        labels=labels,
        groups=groups,
        objective=objective,
        seed=seed,
        hyperparams=merged_params,
    )

    active_backend = backend if backend is not None else RealLightGBMBackend()
    # Check library version early so missing LightGBM fails before creating partial output dirs.
    lib_version = active_backend.library_version()

    model = active_backend.fit(
        matrix,
        labels,
        groups=groups if objective == "lambdarank" else None,
        objective=objective,
        hyperparams=merged_params,
        seed=seed,
    )

    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    artifact_path = target_dir / artifact_filename
    active_backend.save_model(model, artifact_path)
    artifact_sha = compute_sha256_file(artifact_path)

    metadata = ModelMetadata(
        model_version=model_version,
        feature_names=names,
        feature_schema_version=FEATURE_SCHEMA_VERSION,
        trained_at_utc=datetime.now(timezone.utc),
        data_source_label=data_source_label,
        is_synthetic_dev=is_synthetic_dev,
        library=active_backend.library_name,
        library_version=lib_version,
        objective=objective,
        hyperparams=merged_params,
        seed=seed,
        training_sha256=training_sha,
        artifact_sha256=artifact_sha,
        artifact_filename=artifact_filename,
        split_summary=split_summary,
        fallback_reason=None,
    )
    save_metadata(target_dir / METADATA_FILENAME, metadata)
    return metadata


def _parse_iso_utc(raw: str) -> datetime:
    normalized = raw.replace("Z", "+00:00") if raw.endswith("Z") else raw
    return ensure_utc(datetime.fromisoformat(normalized), field_name="dataset timestamp")


def _load_records_from_json(path: Path) -> tuple[list[TrainingRecord], list[TrainingRecord]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if "train" not in payload or "holdout" not in payload:
        raise ValueError("Dataset JSON must contain top-level 'train' and 'holdout' lists.")

    def _convert(rows: list[dict[str, Any]]) -> list[TrainingRecord]:
        out: list[TrainingRecord] = []
        for row in rows:
            out.append(
                TrainingRecord(
                    case_id=str(row["case_id"]),
                    group_id=str(row["group_id"]),
                    window_start=_parse_iso_utc(row["window_start"]),
                    window_end=_parse_iso_utc(row["window_end"]),
                    features=dict(row["features"]),
                    label=row["label"],
                )
            )
        return out

    return _convert(payload["train"]), _convert(payload["holdout"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Train a versioned FreezeFrame LightGBM ranking artifact."
    )
    parser.add_argument("--dataset", type=Path, required=True, help="Split dataset JSON path.")
    parser.add_argument("--out-dir", type=Path, required=True, help="Artifact output directory.")
    parser.add_argument("--model-version", type=str, required=True, help="Version identifier.")
    parser.add_argument(
        "--data-source-label",
        type=str,
        required=True,
        help="Explicit provenance label (never confuse synthetic dev with real IBM data).",
    )
    parser.add_argument(
        "--is-synthetic-dev",
        action="store_true",
        help="Mark artifact as trained on a synthetic development fixture.",
    )
    parser.add_argument(
        "--objective",
        choices=("binary", "lambdarank"),
        default="binary",
        help="Training objective.",
    )
    parser.add_argument("--seed", type=int, default=42, help="Deterministic random seed.")
    args = parser.parse_args(argv)

    try:
        train_recs, holdout_recs = _load_records_from_json(args.dataset)
        metadata = train_ranker(
            train_recs,
            holdout_recs,
            out_dir=args.out_dir,
            model_version=args.model_version,
            data_source_label=args.data_source_label,
            is_synthetic_dev=args.is_synthetic_dev,
            objective=args.objective,
            seed=args.seed,
        )
    except (LightGBMUnavailableError, SplitLeakageError, ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(
        f"Saved model artifact {metadata.model_version} "
        f"(schema={metadata.feature_schema_version}, sha256={metadata.artifact_sha256[:12]}...) "
        f"-> {args.out_dir}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
