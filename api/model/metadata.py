"""Versioned model artifact metadata schema and SHA-256 verification helpers."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from .features import validate_feature_names

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def compute_sha256_bytes(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def compute_sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    """Return lowercase hex SHA-256 digest of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


class ModelMetadata(BaseModel):
    """Strict, versioned metadata describing a trained ranking artifact."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    model_version: str = Field(min_length=1)
    feature_names: tuple[str, ...] = Field(min_length=1)
    feature_schema_version: str = Field(min_length=1)
    trained_at_utc: AwareDatetime
    data_source_label: str = Field(min_length=1)
    is_synthetic_dev: bool = False
    library: str = Field(min_length=1)
    library_version: str = Field(min_length=1)
    objective: str = Field(min_length=1)
    hyperparams: dict[str, Any] = Field(default_factory=dict)
    seed: int
    training_sha256: str
    artifact_sha256: str
    artifact_filename: str = Field(min_length=1)
    split_summary: dict[str, Any] = Field(default_factory=dict)
    fallback_reason: str | None = None

    @field_validator("trained_at_utc", mode="after")
    @classmethod
    def _normalize_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("trained_at_utc must include an explicit timezone offset.")
        return value.astimezone(timezone.utc)

    @field_validator("feature_names", mode="after")
    @classmethod
    def _guard_feature_names(cls, names: tuple[str, ...]) -> tuple[str, ...]:
        validate_feature_names(names)
        return names

    @field_validator("training_sha256", "artifact_sha256", mode="after")
    @classmethod
    def _validate_sha256(cls, value: str) -> str:
        low = value.lower()
        if not _SHA256_RE.match(low):
            raise ValueError(f"Expected 64-char lowercase hex SHA-256 digest, got {value!r}.")
        return low

    @field_validator("artifact_filename", mode="after")
    @classmethod
    def _validate_artifact_filename(cls, value: str) -> str:
        # Reject directory traversal or absolute paths.
        p = Path(value)
        if p.is_absolute() or p.name != value or value in (".", ".."):
            raise ValueError(f"artifact_filename must be a plain filename, got {value!r}.")
        return value


def save_metadata(path: Path, metadata: ModelMetadata) -> None:
    """Persist validated metadata as deterministic UTF-8 JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = metadata.model_dump(mode="json")
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def load_metadata(path: Path) -> ModelMetadata:
    """Load and strictly validate metadata JSON from disk."""
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    return ModelMetadata.model_validate(data)
