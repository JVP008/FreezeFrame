"""FreezeFrame ML feature extraction, baselines, metadata, training, and inference."""

from .baselines import GraphRuleRanker, RankedCandidate, SenderCountRanker
from .features import (
    FEATURE_NAMES,
    FEATURE_SCHEMA_VERSION,
    HOP_LIMIT,
    PROHIBITED_FEATURES,
    RELAY_WINDOW,
    SCAN_LIMIT,
    CandidateFeatures,
    CandidateInput,
    ProhibitedFeatureError,
    TemporalLeakageError,
    extract_candidate_features,
    feature_vector,
    filter_visible_transfers,
    validate_feature_names,
)
from .inference import (
    DEFAULT_MODEL_DIR,
    RankingResult,
    load_model_bundle,
    rank_candidates,
)
from .lgbm_ranker import (
    LightGBMUnavailableError,
    ModelArtifactError,
    ModelBackend,
    RealLightGBMBackend,
    is_lightgbm_available,
)
from .metadata import ModelMetadata, compute_sha256_bytes, load_metadata, save_metadata
from .train import SplitLeakageError, TrainingRecord, train_ranker, validate_train_holdout_split

__all__ = [
    "CandidateFeatures",
    "CandidateInput",
    "DEFAULT_MODEL_DIR",
    "FEATURE_NAMES",
    "FEATURE_SCHEMA_VERSION",
    "GraphRuleRanker",
    "HOP_LIMIT",
    "LightGBMUnavailableError",
    "ModelArtifactError",
    "ModelBackend",
    "ModelMetadata",
    "PROHIBITED_FEATURES",
    "ProhibitedFeatureError",
    "RELAY_WINDOW",
    "RankedCandidate",
    "RankingResult",
    "RealLightGBMBackend",
    "SCAN_LIMIT",
    "SenderCountRanker",
    "SplitLeakageError",
    "TemporalLeakageError",
    "TrainingRecord",
    "compute_sha256_bytes",
    "extract_candidate_features",
    "feature_vector",
    "filter_visible_transfers",
    "is_lightgbm_available",
    "load_metadata",
    "load_model_bundle",
    "rank_candidates",
    "save_metadata",
    "train_ranker",
    "validate_feature_names",
    "validate_train_holdout_split",
]
