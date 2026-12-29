"""Canonical exception hierarchy shared across ingestion, storage, and API."""

from .constants import (
    ERR_DATA_INTEGRITY,
    ERR_MALFORMED_CSV,
    ERR_PAYLOAD_TOO_LARGE,
    ERR_RUN_ALREADY_EXISTS,
    ERR_RUN_NOT_FOUND,
    ERR_STORAGE_ERROR,
)


class FreezeFrameError(Exception):
    """Base error carrying a stable machine code and safe user-facing message."""

    def __init__(
        self,
        message: str,
        *,
        code: str,
        field: str | None = None,
        row: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field
        self.row = row


class IngestionError(FreezeFrameError):
    """Raised when transaction ingestion cannot proceed."""

    def __init__(
        self,
        message: str,
        *,
        code: str = ERR_MALFORMED_CSV,
        field: str | None = None,
        row: int | None = None,
    ) -> None:
        super().__init__(message, code=code, field=field, row=row)


class PayloadTooLargeError(IngestionError):
    """Raised when an uploaded CSV exceeds the configured byte limit."""

    def __init__(
        self,
        message: str = "Uploaded file exceeds maximum allowed size.",
        *,
        field: str | None = "file",
    ) -> None:
        super().__init__(message, code=ERR_PAYLOAD_TOO_LARGE, field=field)


class InvalidCSVError(IngestionError):
    """Raised for unrecoverable CSV structure or encoding failures."""

    def __init__(
        self,
        message: str,
        *,
        code: str = ERR_MALFORMED_CSV,
        field: str | None = None,
        row: int | None = None,
    ) -> None:
        super().__init__(message, code=code, field=field, row=row)


class StorageError(FreezeFrameError):
    """Raised when a persistence operation fails."""

    def __init__(
        self,
        message: str,
        *,
        code: str = ERR_STORAGE_ERROR,
        field: str | None = None,
        row: int | None = None,
    ) -> None:
        super().__init__(message, code=code, field=field, row=row)


class RunNotFoundError(StorageError):
    """Raised when a requested run_id does not exist in storage."""

    def __init__(self, run_id: str) -> None:
        super().__init__(
            f"Run '{run_id}' was not found.",
            code=ERR_RUN_NOT_FOUND,
            field="run_id",
        )
        self.run_id = run_id


class RunAlreadyExistsError(StorageError):
    """Raised when attempting to insert a run_id that already exists."""

    def __init__(self, run_id: str) -> None:
        super().__init__(
            f"Run '{run_id}' already exists.",
            code=ERR_RUN_ALREADY_EXISTS,
            field="run_id",
        )
        self.run_id = run_id


class DataIntegrityError(StorageError):
    """Raised when storage constraints or accounting invariants are violated."""

    def __init__(
        self,
        message: str,
        *,
        field: str | None = None,
    ) -> None:
        super().__init__(message, code=ERR_DATA_INTEGRITY, field=field)
