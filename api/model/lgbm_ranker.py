"""Genuine LightGBM ranker/classifier backend with clean lazy import.

IMPORTANT:
  - Never fakes a LightGBM prediction or silently substitutes another scorer
    when ``lightgbm`` is not installed in the Python environment.
  - During training, missing ``lightgbm`` raises ``LightGBMUnavailableError``.
  - During inference, missing ``lightgbm`` or an invalid/corrupt artifact
    triggers the explicit documented fallback to ``rules`` in ``inference.py``.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


class LightGBMUnavailableError(ImportError):
    """Raised when the optional ``lightgbm`` package is required but unavailable."""


class ModelArtifactError(ValueError):
    """Raised when a model artifact or its metadata is missing, corrupt, or incompatible."""


def is_lightgbm_available() -> bool:
    """Return True if ``lightgbm`` is importable in the current environment."""
    return importlib.util.find_spec("lightgbm") is not None


def get_lightgbm_version() -> str | None:
    """Return installed ``lightgbm`` version string, or None if unavailable."""
    if not is_lightgbm_available():
        return None
    try:
        return importlib.metadata.version("lightgbm")
    except importlib.metadata.PackageNotFoundError:
        return None


@runtime_checkable
class ModelBackend(Protocol):
    """Injectable training/inference backend contract for ranker tests and LightGBM."""

    library_name: str

    def library_version(self) -> str: ...

    def fit(
        self,
        matrix: Sequence[Sequence[float]],
        labels: Sequence[int],
        *,
        groups: Sequence[int] | None,
        objective: str,
        hyperparams: dict[str, Any],
        seed: int,
    ) -> Any: ...

    def predict(self, model: Any, matrix: Sequence[Sequence[float]], *, objective: str) -> list[float]: ...

    def predict_contrib(
        self,
        model: Any,
        matrix: Sequence[Sequence[float]],
        *,
        n_features: int,
    ) -> tuple[list[list[float]], list[float]]:
        """Return (per_row_feature_contribs, per_row_bias)."""
        ...

    def save_model(self, model: Any, path: Path) -> None: ...

    def load_model(self, path: Path, *, objective: str) -> Any: ...


DEFAULT_LGBM_HYPERPARAMS: dict[str, Any] = {
    "boosting_type": "gbdt",
    "n_estimators": 100,
    "learning_rate": 0.05,
    "num_leaves": 15,
    "max_depth": 5,
    "min_child_samples": 10,
    "subsample": 0.8,
    "subsample_freq": 1,
    "colsample_bytree": 0.8,
    "reg_alpha": 0.0,
    "reg_lambda": 1.0,
    "n_jobs": 1,
    "deterministic": True,
    "force_row_wise": True,
    "verbose": -1,
}


class RealLightGBMBackend:
    """Real ``lightgbm`` Booster backend using lazy imports."""

    library_name = "lightgbm"

    def _import_lgb(self) -> tuple[Any, Any]:
        if not is_lightgbm_available():
            raise LightGBMUnavailableError(
                "Optional dependency 'lightgbm' is not installed in this environment. "
                "Install lightgbm (plus numpy/scikit-learn) to train or run the LightGBM model; "
                "inference will explicitly fall back to 'rules' when unavailable."
            )
        if importlib.util.find_spec("numpy") is None:
            raise LightGBMUnavailableError(
                "Optional dependency 'numpy' is required alongside 'lightgbm' for 2D array inputs. "
                "Install numpy and lightgbm to train or run the LightGBM model."
            )
        import lightgbm as lgb  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]

        return lgb, np

    def _to_2d(self, np: Any, matrix: Sequence[Sequence[float]]) -> Any:
        arr = np.asarray(matrix, dtype=np.float64)
        if arr.ndim != 2:
            raise ModelArtifactError(f"Expected 2D feature matrix, got shape {arr.shape}.")
        return arr

    def library_version(self) -> str:
        ver = get_lightgbm_version()
        if ver is None:
            raise LightGBMUnavailableError("Package 'lightgbm' is not installed.")
        return ver

    def fit(
        self,
        matrix: Sequence[Sequence[float]],
        labels: Sequence[int],
        *,
        groups: Sequence[int] | None,
        objective: str,
        hyperparams: dict[str, Any],
        seed: int,
    ) -> Any:
        lgb, np = self._import_lgb()
        if objective not in ("binary", "lambdarank"):
            raise ValueError(f"Unsupported LightGBM objective: {objective!r}")

        x_arr = self._to_2d(np, matrix)
        y_arr = np.asarray(labels, dtype=np.int32)

        params = dict(DEFAULT_LGBM_HYPERPARAMS)
        params.update(hyperparams)
        params["objective"] = objective
        params["random_state"] = seed
        params["seed"] = seed
        params["deterministic"] = True
        params["force_row_wise"] = True
        params["n_jobs"] = 1

        if objective == "lambdarank":
            if not groups or sum(groups) != len(matrix):
                raise ValueError(
                    "objective='lambdarank' requires group sizes summing to len(matrix)."
                )
            model = lgb.LGBMRanker(**params)
            model.fit(x_arr, y_arr, group=np.asarray(groups, dtype=np.int32))
            return model.booster_

        model = lgb.LGBMClassifier(**params)
        model.fit(x_arr, y_arr)
        return model.booster_

    def predict(
        self,
        model: Any,
        matrix: Sequence[Sequence[float]],
        *,
        objective: str,
    ) -> list[float]:
        _lgb, np = self._import_lgb()
        x_arr = self._to_2d(np, matrix)
        raw = model.predict(x_arr)
        return [float(x) for x in raw]

    def predict_contrib(
        self,
        model: Any,
        matrix: Sequence[Sequence[float]],
        *,
        n_features: int,
    ) -> tuple[list[list[float]], list[float]]:
        _lgb, np = self._import_lgb()
        x_arr = self._to_2d(np, matrix)
        raw = model.predict(x_arr, pred_contrib=True)
        contribs: list[list[float]] = []
        biases: list[float] = []
        for row in raw:
            vals = [float(x) for x in row]
            if len(vals) != n_features + 1:
                raise ModelArtifactError(
                    f"Expected {n_features + 1} contribution values (features + bias), "
                    f"got {len(vals)}."
                )
            contribs.append(vals[:n_features])
            biases.append(vals[-1])
        return contribs, biases

    def save_model(self, model: Any, path: Path) -> None:
        self._import_lgb()
        path.parent.mkdir(parents=True, exist_ok=True)
        model.save_model(str(path))

    def load_model(self, path: Path, *, objective: str) -> Any:
        lgb, _np = self._import_lgb()
        try:
            return lgb.Booster(model_file=str(path))
        except Exception as exc:
            raise ModelArtifactError(
                f"Failed to load LightGBM booster from {path.name}: {exc}"
            ) from exc
