"""Typed exceptions for the independent FreezeFrame evaluation engine."""


class EvaluationError(Exception):
    """Base error for all evaluation failures."""


class EvaluationConfigError(EvaluationError):
    """Raised when evaluation configuration violates SRS rules (e.g. budget > 5 without override)."""


class EvaluationIntegrityError(EvaluationError):
    """Raised when comparison fairness, window alignment, or schema invariants fail."""


class AnswerKeyLeakageError(EvaluationIntegrityError):
    """Raised when prohibited label or answer-key fields appear in ranker inputs or candidates."""
