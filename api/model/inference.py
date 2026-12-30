"""Unified ranking inference interface with strict artifact verification and explicit fallback.

Guarantees:
  - Identical candidate pool and cutoff ``as_of`` across ``sender_count``, ``rules``,
    and ``model``.
  - Never leaks future transfers (re-filters via ``filter_visible_transfers``).
  - Missing, corrupt, SHA-256-mismatched, prohibited-feature, or schema-mismatched
    model artifacts ALWAYS fall back explicitly to ``rules`` with ``fallback_used=True``,
    a concrete ``fallback_reason``, a warning entry, and a Python warning log.
  - Never silently substitutes a fake model when ``lightgbm`` is unavailable.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from api.shared.models import NormalizedTransfer

from .baselines import GraphRuleRanker, RankedCandidate, SenderCountRanker, sort_and_assign_ranks
from .features import (
    FEATURE_NAMES,
    FEATURE_SCHEMA_VERSION,
    CandidateFeatures,
    CandidateInput,
    ProhibitedFeatureError,
    ensure_utc,
    extract_candidate_features,
    feature_vector,
    filter_visible_transfers,
    validate_feature_names,
)
from .lgbm_ranker import (
    LightGBMUnavailableError,
    ModelArtifactError,
    ModelBackend,
    RealLightGBMBackend,
)
from .metadata import ModelMetadata, compute_sha256_file, load_metadata

LOGGER = logging.getLogger(__name__)

RankingMethod = Literal["sender_count", "rules", "model"]
DEFAULT_MODEL_DIR = Path(__file__).resolve().parent / "artifacts" / "current"
METADATA_FILENAME = "metadata.json"


@dataclass(frozen=True)
class RankingResult:
    """Structured ranking output returned by ``rank_candidates``."""

    requested_method: str
    actual_method: str
    model_available: bool
    model_version: str
    fallback_used: bool
    fallback_reason: str | None
    feature_schema_version: str
    as_of: datetime
    warnings: tuple[str, ...] = field(default_factory=tuple)
    ranked: tuple[RankedCandidate, ...] = field(default_factory=tuple)
    metadata: ModelMetadata | None = None


def load_model_bundle(
    model_dir: Path | str,
    *,
    backend: ModelBackend | None = None,
) -> tuple[ModelMetadata, Any, ModelBackend]:
    """Load and strictly verify a versioned model bundle from disk.

    Verifies:
      - ``metadata.json`` exists and validates against ``ModelMetadata`` (including
        prohibited-feature checks).
      - ``feature_schema_version`` matches current ``FEATURE_SCHEMA_VERSION``.
      - ``feature_names`` match current ``FEATURE_NAMES`` exactly in name and order.
      - Artifact file exists and matches ``metadata.artifact_sha256``.
      - Backend library is available and loads the artifact cleanly.
    """
    resolved_dir = Path(model_dir)
    meta_path = resolved_dir / METADATA_FILENAME
    if not meta_path.is_file():
        raise ModelArtifactError(f"Model metadata not found at {meta_path}.")

    try:
        metadata = load_metadata(meta_path)
    except (OSError, ValueError, ValidationError, ProhibitedFeatureError) as exc:
        raise ModelArtifactError(f"Invalid or corrupt model metadata: {exc}") from exc

    try:
        validate_feature_names(metadata.feature_names)
    except ProhibitedFeatureError as exc:
        raise ModelArtifactError(f"Model metadata declares prohibited features: {exc}") from exc

    if metadata.feature_schema_version != FEATURE_SCHEMA_VERSION:
        raise ModelArtifactError(
            f"Feature schema version mismatch: model expects "
            f"{metadata.feature_schema_version!r}, runtime provides {FEATURE_SCHEMA_VERSION!r}."
        )
    if tuple(metadata.feature_names) != FEATURE_NAMES:
        raise ModelArtifactError(
            "Model feature_names do not match runtime FEATURE_NAMES in name or order."
        )

    artifact_path = resolved_dir / metadata.artifact_filename
    if not artifact_path.is_file():
        raise ModelArtifactError(f"Model artifact file not found: {artifact_path}.")

    try:
        actual_sha = compute_sha256_file(artifact_path)
    except OSError as exc:
        raise ModelArtifactError(f"Unable to read model artifact: {exc}") from exc

    if actual_sha != metadata.artifact_sha256:
        raise ModelArtifactError(
            f"Model artifact SHA-256 mismatch: expected {metadata.artifact_sha256}, "
            f"computed {actual_sha}."
        )

    active_backend = backend if backend is not None else RealLightGBMBackend()
    model = active_backend.load_model(artifact_path, objective=metadata.objective)
    return metadata, model, active_backend


def _extract_all_features(
    candidates: Sequence[CandidateInput | Any],
    transfers: Sequence[NormalizedTransfer],
    as_of: datetime,
) -> list[CandidateFeatures]:
    safe_txs = filter_visible_transfers(transfers, as_of)
    return [
        extract_candidate_features(cand, safe_txs, as_of=as_of)
        for cand in candidates
    ]


def rank_candidates(
    candidates: Sequence[CandidateInput | Any],
    transfers: Sequence[NormalizedTransfer],
    *,
    as_of: datetime,
    method: RankingMethod = "rules",
    model_dir: Path | str | None = None,
    backend: ModelBackend | None = None,
) -> RankingResult:
    """Rank an identical candidate pool at cutoff ``as_of`` with explicit fallback.

    Args:
        candidates: Candidate objects (``CandidateInput`` or duck-typed findings).
        transfers: Ledger transfers (defensively filtered strictly to ``<= as_of``).
        as_of: Timezone-aware evaluation cutoff timestamp.
        method: One of ``"sender_count"``, ``"rules"``, or ``"model"``.
        model_dir: Directory containing ``metadata.json`` and model artifact.
        backend: Optional injected ``ModelBackend`` (for testing without LightGBM).
    """
    if method not in ("sender_count", "rules", "model"):
        raise ValueError(f"Unsupported ranking method: {method!r}")

    cutoff = ensure_utc(as_of, field_name="as_of")
    features = _extract_all_features(candidates, transfers, cutoff)
    common_warnings: list[str] = []
    if any(feat.values.get("multi_currency_or_unscaled") == 1 for feat in features):
        common_warnings.append(
            "One or more candidates include mixed currencies or unknown scales; cross-currency sums suppressed."
        )
    if any(feat.values.get("hop_search_truncated") == 1 for feat in features):
        common_warnings.append(
            "One or more candidates hit the bounded graph search limit; coverage is partial."
        )

    if method == "sender_count":
        ranker = SenderCountRanker()
        ranked = ranker.rank(features)
        return RankingResult(
            requested_method=method,
            actual_method=ranker.method,
            model_available=False,
            model_version=ranker.version,
            fallback_used=False,
            fallback_reason=None,
            feature_schema_version=FEATURE_SCHEMA_VERSION,
            as_of=cutoff,
            warnings=tuple(common_warnings),
            ranked=tuple(ranked),
        )

    if method == "rules":
        ranker = GraphRuleRanker()
        ranked = ranker.rank(features)
        return RankingResult(
            requested_method=method,
            actual_method=ranker.method,
            model_available=False,
            model_version=ranker.version,
            fallback_used=False,
            fallback_reason=None,
            feature_schema_version=FEATURE_SCHEMA_VERSION,
            as_of=cutoff,
            warnings=tuple(["Rules-only ranking (transparent graph heuristics).", *common_warnings]),
            ranked=tuple(ranked),
        )

    # method == "model": load & verify bundle, or fall back explicitly to rules.
    target_dir = Path(model_dir) if model_dir is not None else DEFAULT_MODEL_DIR
    try:
        metadata, model, active_backend = load_model_bundle(target_dir, backend=backend)
    except (LightGBMUnavailableError, ModelArtifactError) as exc:
        reason = str(exc)
        LOGGER.warning("Model unavailable (%s); explicitly falling back to 'rules'.", reason)
        fallback_ranker = GraphRuleRanker()
        ranked = fallback_ranker.rank(features)
        # The raw exception can include local paths or model metadata. Keep
        # diagnostics in the log and expose only a fixed message to clients.
        if reason.startswith("Model artifact SHA-256 mismatch"):
            public_reason = "Model artifact SHA-256 mismatch"
        elif isinstance(exc, LightGBMUnavailableError):
            public_reason = "LightGBM is unavailable"
        else:
            public_reason = "Model files are missing or invalid"
        warnings = [
            f"Trained model unavailable; explicitly fell back to rules ({public_reason}).",
            "Rules-only ranking (transparent graph heuristics). AI acceptance remains incomplete.",
            *common_warnings,
        ]
        return RankingResult(
            requested_method="model",
            actual_method=fallback_ranker.method,
            model_available=False,
            model_version=fallback_ranker.version,
            fallback_used=True,
            fallback_reason=reason,
            feature_schema_version=FEATURE_SCHEMA_VERSION,
            as_of=cutoff,
            warnings=tuple(warnings),
            ranked=tuple(ranked),
        )

    # Score with verified model.
    if not features:
        warnings = list(common_warnings)
        if metadata.is_synthetic_dev:
            warnings.append(
                "SYNTHETIC development model bundle (is_synthetic_dev=True); "
                "not validated for production accuracy."
            )
        return RankingResult(
            requested_method="model",
            actual_method="model",
            model_available=True,
            model_version=metadata.model_version,
            fallback_used=False,
            fallback_reason=None,
            feature_schema_version=metadata.feature_schema_version,
            as_of=cutoff,
            warnings=tuple(warnings),
            ranked=(),
            metadata=metadata,
        )

    matrix = [feature_vector(feat.values, metadata.feature_names) for feat in features]
    try:
        scores = active_backend.predict(model, matrix, objective=metadata.objective)
        if len(scores) != len(features) or any(
            isinstance(s, bool) or not isinstance(s, (int, float)) or not math.isfinite(float(s))
            for s in scores
        ):
            raise ModelArtifactError("Model returned invalid or non-finite prediction scores.")
        contribs_list, biases = active_backend.predict_contrib(
            model, matrix, n_features=len(metadata.feature_names)
        )
        if len(contribs_list) != len(features) or len(biases) != len(features):
            raise ModelArtifactError("Model returned mismatched contribution count.")
    except (LightGBMUnavailableError, ModelArtifactError, ValueError, RuntimeError) as exc:
        reason = f"Model inference failed: {exc}"
        LOGGER.warning("Model inference failed (%s); explicitly falling back to 'rules'.", reason)
        fallback_ranker = GraphRuleRanker()
        ranked = fallback_ranker.rank(features)
        return RankingResult(
            requested_method="model",
            actual_method=fallback_ranker.method,
            model_available=False,
            model_version=fallback_ranker.version,
            fallback_used=True,
            fallback_reason=reason,
            feature_schema_version=FEATURE_SCHEMA_VERSION,
            as_of=cutoff,
            warnings=tuple(
                [
                    "Trained model inference failed; explicitly fell back to rules.",
                    "Rules-only ranking (transparent graph heuristics). AI acceptance remains incomplete.",
                    *common_warnings,
                ]
            ),
            ranked=tuple(ranked),
        )

    contrib_method = (
        "lightgbm_pred_contrib"
        if metadata.library == "lightgbm"
        else "backend_pred_contrib"
    )
    raw_ranked: list[RankedCandidate] = []
    for feat, score, contrib_row, bias in zip(features, scores, contribs_list, biases, strict=True):
        contrib_map = {
            name: float(val)
            for name, val in zip(metadata.feature_names, contrib_row, strict=True)
        }
        raw_ranked.append(
            RankedCandidate(
                case_id=feat.case_id,
                rank=0,
                score=float(score),
                first_alert_at=feat.first_alert_at,
                feature_contributions=contrib_map,
                contribution_method=contrib_method,
                contrib_bias=float(bias),
                explanation=(
                    f"Scored by model {metadata.model_version} ({metadata.objective}); "
                    f"contributions computed via {metadata.library} pred_contrib.",
                ),
                warnings=feat.warnings,
            )
        )

    model_warnings = list(common_warnings)
    if metadata.is_synthetic_dev:
        model_warnings.append(
            "SYNTHETIC development model bundle (is_synthetic_dev=True); "
            "not validated for production accuracy."
        )
    if metadata.fallback_reason:
        model_warnings.append(f"Artifact note: {metadata.fallback_reason}")

    return RankingResult(
        requested_method="model",
        actual_method="model",
        model_available=True,
        model_version=metadata.model_version,
        fallback_used=False,
        fallback_reason=None,
        feature_schema_version=metadata.feature_schema_version,
        as_of=cutoff,
        warnings=tuple(model_warnings),
        ranked=tuple(sort_and_assign_ranks(raw_ranked)),
        metadata=metadata,
    )
