"""Canonical constants for FreezeFrame transaction ingestion and storage."""

from typing import Final

# Upload & parsing limits
MAX_UPLOAD_BYTES: Final[int] = 10 * 1024 * 1024  # 10 MiB exact CSV payload limit
MAX_MULTIPART_OVERHEAD_BYTES: Final[int] = 256 * 1024  # 256 KiB multipart header/boundary allowance
MAX_REQUEST_BODY_BYTES: Final[int] = MAX_UPLOAD_BYTES + MAX_MULTIPART_OVERHEAD_BYTES
UPLOAD_CHUNK_BYTES: Final[int] = 64 * 1024  # 64 KiB bounded read chunks

# Error & warning caps (exact total count is always preserved separately)
MAX_REPORTED_ERRORS: Final[int] = 100
MAX_REPORTED_WARNINGS: Final[int] = 50

# Schema metadata
SCHEMA_VERSION: Final[str] = "ingestion-v1"

# Custom CSV schema
REQUIRED_CSV_COLUMNS: Final[tuple[str, ...]] = (
    "transfer_id",
    "sender_id",
    "receiver_id",
    "occurred_at",
    "amount_paise",
    "currency",
)
OPTIONAL_CSV_COLUMNS: Final[tuple[str, ...]] = ("observed_at",)
KNOWN_CSV_COLUMNS: Final[frozenset[str]] = frozenset(REQUIRED_CSV_COLUMNS + OPTIONAL_CSV_COLUMNS)

# Currency & arithmetic constraints
ALLOWED_CUSTOM_CURRENCY: Final[str] = "INR"
INR_CURRENCY_SCALE: Final[int] = 2
MAX_BIGINT: Final[int] = 9_223_372_036_854_775_807

# Run identifier constraints
RESERVED_RUN_IDS: Final[frozenset[str]] = frozenset({"demo"})
MAX_RUN_ID_LENGTH: Final[int] = 64
RUN_ID_PATTERN: Final[str] = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$"

# Canonical machine-readable error codes
ERR_PAYLOAD_TOO_LARGE: Final[str] = "payload_too_large"
ERR_INVALID_UTF8: Final[str] = "invalid_utf8"
ERR_EMPTY_FILE: Final[str] = "empty_file"
ERR_MISSING_REQUIRED_COLUMNS: Final[str] = "missing_required_columns"
ERR_DUPLICATE_HEADER: Final[str] = "duplicate_header"
ERR_MALFORMED_CSV: Final[str] = "malformed_csv"
ERR_MALFORMED_ROW: Final[str] = "malformed_row"
ERR_NO_VALID_TRANSFERS: Final[str] = "no_valid_transfers"
ERR_MISSING_FIELD: Final[str] = "missing_field"
ERR_INVALID_AMOUNT: Final[str] = "invalid_amount"
ERR_UNSUPPORTED_CURRENCY: Final[str] = "unsupported_currency"
ERR_AMBIGUOUS_TIMESTAMP: Final[str] = "ambiguous_timestamp"
ERR_INVALID_TIMESTAMP: Final[str] = "invalid_timestamp"
ERR_OBSERVED_BEFORE_OCCURRED: Final[str] = "observed_before_occurred"
ERR_CONFLICTING_TRANSFER_ID: Final[str] = "conflicting_transfer_id"
ERR_VALIDATION_FAILED: Final[str] = "validation_failed"
ERR_RUN_NOT_FOUND: Final[str] = "run_not_found"
ERR_RESERVED_RUN_ID: Final[str] = "reserved_run_id"
ERR_RUN_ALREADY_EXISTS: Final[str] = "run_already_exists"
ERR_DATA_INTEGRITY: Final[str] = "data_integrity_error"
ERR_RUN_PROCESSING: Final[str] = "run_processing"
ERR_STORAGE_ERROR: Final[str] = "storage_error"
