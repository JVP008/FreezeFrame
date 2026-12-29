"""Strict, deterministic, offline custom CSV parser and validator.

Conforms to ``api.shared.protocols.CsvIngestorProtocol``.
Never uses floating-point arithmetic for monetary values and never logs
uploaded CSV contents or raw account/amount values.

Note on persistence counts:
    This parser never touches storage. On ``ok=True``, ``persisted_rows`` and
    ``accepted_rows`` are always ``0``; storage/API routes must set
    ``persisted_rows=len(result.transfers)`` and
    ``accepted_rows=len(result.transfers)`` when atomically committing a run
    with ``status="ready"``.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
from datetime import datetime, timezone
from typing import Final

from api.shared import (
    ALLOWED_CUSTOM_CURRENCY,
    ERR_AMBIGUOUS_TIMESTAMP,
    ERR_CONFLICTING_TRANSFER_ID,
    ERR_DUPLICATE_HEADER,
    ERR_EMPTY_FILE,
    ERR_INVALID_AMOUNT,
    ERR_INVALID_TIMESTAMP,
    ERR_INVALID_UTF8,
    ERR_MALFORMED_CSV,
    ERR_MALFORMED_ROW,
    ERR_MISSING_FIELD,
    ERR_MISSING_REQUIRED_COLUMNS,
    ERR_NO_VALID_TRANSFERS,
    ERR_OBSERVED_BEFORE_OCCURRED,
    ERR_UNSUPPORTED_CURRENCY,
    INR_CURRENCY_SCALE,
    KNOWN_CSV_COLUMNS,
    MAX_BIGINT,
    MAX_REPORTED_ERRORS,
    MAX_REPORTED_WARNINGS,
    MAX_UPLOAD_BYTES,
    REQUIRED_CSV_COLUMNS,
    SCHEMA_VERSION,
    IngestionCounts,
    IngestionResult,
    InvalidCSVError,
    NormalizedTransfer,
    PayloadTooLargeError,
    RowError,
)

_UTF8_BOM: Final[bytes] = b"\xef\xbb\xbf"
_DEFAULT_FILENAME: Final[str] = "upload.csv"
_MAX_FILENAME_LENGTH: Final[int] = 128
_MAX_BIGINT_DIGITS: Final[int] = len(str(MAX_BIGINT))

_CONTROL_CHARS_RE: Final[re.Pattern[str]] = re.compile(r"[\x00-\x1f\x7f]")
_UNSAFE_FILENAME_CHARS_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9._-]+")
_POSITIVE_INT_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9]+\Z", re.ASCII)
_ISO_DATETIME_PREFIX_RE: Final[re.Pattern[str]] = re.compile(
    r"^\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}",
    re.ASCII,
)

_CanonicalTransferKey = tuple[str, str, datetime, datetime, int, str]


def sanitize_filename(filename: str) -> str:
    """Return a safe basename without directory components or control characters."""
    if not isinstance(filename, str):
        return _DEFAULT_FILENAME

    # Normalize both Windows and POSIX separators before stripping directories.
    base = filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not base or base in {".", ".."}:
        return _DEFAULT_FILENAME

    cleaned = _CONTROL_CHARS_RE.sub("", base)
    cleaned = _UNSAFE_FILENAME_CHARS_RE.sub("_", cleaned).strip("._")
    if not cleaned:
        return _DEFAULT_FILENAME

    if len(cleaned) > _MAX_FILENAME_LENGTH:
        stem, dot, ext = cleaned.rpartition(".")
        if dot and stem and len(ext) <= 15:
            ext_part = f".{ext}"
            cleaned = f"{stem[: _MAX_FILENAME_LENGTH - len(ext_part)]}{ext_part}"
        else:
            cleaned = cleaned[:_MAX_FILENAME_LENGTH]
        cleaned = cleaned.strip("._")
        if not cleaned:
            return _DEFAULT_FILENAME

    return cleaned


def parse_amount_paise(raw: str) -> int:
    """Parse a strict ASCII positive integer amount in minor units (paise).

    Rejects booleans, non-strings, signs, decimals, commas, scientific notation,
    internal whitespace, newlines, zero, and values exceeding ``MAX_BIGINT``.
    """
    if isinstance(raw, bool) or not isinstance(raw, str):
        raise InvalidCSVError(
            "Amount must be a positive integer string in paise.",
            code=ERR_INVALID_AMOUNT,
            field="amount_paise",
        )

    candidate = raw.strip(" \t")
    if not candidate:
        raise InvalidCSVError(
            "Amount is missing.",
            code=ERR_MISSING_FIELD,
            field="amount_paise",
        )

    if not _POSITIVE_INT_RE.match(candidate):
        raise InvalidCSVError(
            "Amount must be a positive integer in paise (digits only).",
            code=ERR_INVALID_AMOUNT,
            field="amount_paise",
        )

    significant = candidate.lstrip("0")
    if not significant:
        raise InvalidCSVError(
            "Amount must be greater than zero paise.",
            code=ERR_INVALID_AMOUNT,
            field="amount_paise",
        )

    if len(significant) > _MAX_BIGINT_DIGITS:
        raise InvalidCSVError(
            f"Amount exceeds maximum supported integer ({MAX_BIGINT} paise).",
            code=ERR_INVALID_AMOUNT,
            field="amount_paise",
        )

    value = int(significant)
    if value <= 0 or value > MAX_BIGINT:
        raise InvalidCSVError(
            f"Amount must be between 1 and {MAX_BIGINT} paise.",
            code=ERR_INVALID_AMOUNT,
            field="amount_paise",
        )
    return value


def normalize_utc_timestamp(raw: str) -> datetime:
    """Parse a strict ISO-8601 datetime with explicit timezone and normalize to UTC.

    Rejects date-only strings and naive timestamps lacking a timezone offset.
    """
    if not isinstance(raw, str):
        raise InvalidCSVError(
            "Timestamp must be an ISO-8601 string with timezone offset.",
            code=ERR_INVALID_TIMESTAMP,
        )

    candidate = raw.strip()
    if not candidate:
        raise InvalidCSVError("Timestamp is missing.", code=ERR_MISSING_FIELD)

    if not _ISO_DATETIME_PREFIX_RE.match(candidate):
        raise InvalidCSVError(
            "Timestamp must be an ISO-8601 datetime including date and time.",
            code=ERR_INVALID_TIMESTAMP,
        )

    iso_str = f"{candidate[:-1]}+00:00" if candidate[-1] in {"Z", "z"} else candidate
    try:
        parsed = datetime.fromisoformat(iso_str)
    except ValueError as exc:
        raise InvalidCSVError(
            "Timestamp is not a valid ISO-8601 datetime.",
            code=ERR_INVALID_TIMESTAMP,
        ) from exc

    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InvalidCSVError(
            "Timestamp must include an explicit timezone offset (e.g., 'Z' or '+05:30').",
            code=ERR_AMBIGUOUS_TIMESTAMP,
        )

    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError as exc:
        raise InvalidCSVError("Timestamp outside supported UTC range.", code=ERR_INVALID_TIMESTAMP) from exc


def parse_custom_csv(
    data: bytes,
    *,
    filename: str = "upload.csv",
    max_bytes: int = MAX_UPLOAD_BYTES,
) -> IngestionResult:
    """Parse and atomically validate a custom INR CSV upload payload.

    Args:
        data: Raw uploaded CSV bytes.
        filename: Caller-supplied filename (sanitized before storage/reporting).
        max_bytes: Maximum allowed payload size in bytes (inclusive boundary).

    Raises:
        PayloadTooLargeError: Immediately if ``len(data) > max_bytes``.

    Returns:
        An ``IngestionResult`` with exact row accounting. On ``ok=True``, valid
        normalized transfers are returned in deterministic first-seen order with
        ``persisted_rows=0`` and ``accepted_rows=0`` (to be updated on storage
        commit). On ``ok=False``, ``transfers`` is empty.
    """
    if len(data) > max_bytes:
        raise PayloadTooLargeError(
            f"Uploaded CSV exceeds maximum allowed size of {max_bytes} bytes.",
            field="file",
        )

    source_name = sanitize_filename(filename)
    file_sha256 = hashlib.sha256(data).hexdigest()

    assumptions: list[str] = []
    warnings: list[str] = []
    errors: list[RowError] = []
    total_error_count = 0

    received_rows = 0
    valid_rows = 0
    duplicate_rows = 0
    rejected_rows = 0

    def add_error(err: RowError) -> None:
        nonlocal total_error_count
        total_error_count += 1
        if len(errors) < MAX_REPORTED_ERRORS:
            errors.append(err)

    def add_warning(message: str) -> None:
        if len(warnings) < MAX_REPORTED_WARNINGS:
            warnings.append(message)

    def build_failure() -> IngestionResult:
        return IngestionResult(
            ok=False,
            source="custom_csv",
            source_name=source_name,
            file_sha256=file_sha256,
            schema_version=SCHEMA_VERSION,
            transfers=[],
            counts=IngestionCounts(
                received_rows=received_rows,
                valid_rows=valid_rows,
                duplicate_rows=duplicate_rows,
                rejected_rows=rejected_rows,
                persisted_rows=0,
                accepted_rows=0,
            ),
            window_start=None,
            window_end=None,
            assumptions=assumptions,
            warnings=warnings,
            errors=errors,
            total_error_count=total_error_count,
            errors_truncated=total_error_count > len(errors),
        )

    payload = data
    if payload.startswith(_UTF8_BOM):
        payload = payload[len(_UTF8_BOM) :]
        assumptions.append("Stripped UTF-8 BOM from uploaded file.")

    try:
        text = payload.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        add_error(
            RowError(
                row=None,
                field="file",
                code=ERR_INVALID_UTF8,
                message="Uploaded file is not valid UTF-8.",
            )
        )
        return build_failure()

    if not text.strip():
        add_error(
            RowError(
                row=None,
                field="file",
                code=ERR_EMPTY_FILE,
                message="Uploaded CSV file is empty.",
            )
        )
        return build_failure()

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)

    try:
        raw_header_row = next(reader)
    except StopIteration:
        add_error(
            RowError(
                row=None,
                field="file",
                code=ERR_EMPTY_FILE,
                message="Uploaded CSV file is empty.",
            )
        )
        return build_failure()
    except csv.Error as exc:
        add_error(
            RowError(
                row=1,
                field="header",
                code=ERR_MALFORMED_CSV,
                message=f"Malformed CSV header: {exc}",
            )
        )
        return build_failure()

    header_line_num = 1
    headers = [col.strip() for col in raw_header_row]

    seen_headers: set[str] = set()
    duplicate_headers: list[str] = []
    for col in headers:
        if col.casefold() in seen_headers:
            if col not in duplicate_headers:
                duplicate_headers.append(col)
        else:
            seen_headers.add(col.casefold())

    if duplicate_headers:
        dup_display = ", ".join(col if col else "<empty>" for col in duplicate_headers)
        add_error(
            RowError(
                row=header_line_num,
                field="header",
                code=ERR_DUPLICATE_HEADER,
                message=f"Duplicate CSV header column(s): {dup_display}.",
            )
        )
        return build_failure()

    header_index = {col: idx for idx, col in enumerate(headers)}
    missing_cols = [col for col in REQUIRED_CSV_COLUMNS if col not in header_index]
    if missing_cols:
        add_error(
            RowError(
                row=header_line_num,
                field="header",
                code=ERR_MISSING_REQUIRED_COLUMNS,
                message=f"Missing required CSV column(s): {', '.join(missing_cols)}.",
            )
        )
        return build_failure()

    extra_cols = [col for col in headers if col not in KNOWN_CSV_COLUMNS]
    if extra_cols:
        extra_display = ", ".join(col if col else "<empty>" for col in extra_cols)
        add_warning(f"Ignored extra columns (not persisted): {extra_display}")

    expected_len = len(headers)
    transfer_id_idx = header_index["transfer_id"]
    sender_id_idx = header_index["sender_id"]
    receiver_id_idx = header_index["receiver_id"]
    occurred_at_idx = header_index["occurred_at"]
    amount_idx = header_index["amount_paise"]
    currency_idx = header_index["currency"]
    has_observed_at_col = "observed_at" in header_index
    observed_at_idx = header_index["observed_at"] if has_observed_at_col else -1

    observed_at_col_absent_count = 0
    observed_at_blank_cell_count = 0

    seen_transfers: dict[str, tuple[int, int, _CanonicalTransferKey]] = {}
    transfers: list[NormalizedTransfer] = []

    while True:
        prev_line_num = reader.line_num
        try:
            row = next(reader)
        except StopIteration:
            break
        except csv.Error as exc:
            err_line = reader.line_num if reader.line_num > prev_line_num else prev_line_num + 1
            received_rows += 1
            rejected_rows += 1
            add_error(
                RowError(
                    row=err_line,
                    field="row",
                    code=ERR_MALFORMED_CSV,
                    message=f"Malformed CSV syntax: {exc}",
                )
            )
            continue

        # Skip completely blank lines (preserving column-count errors on short rows).
        if not row or (len(row) == 1 and not row[0].strip()):
            continue

        row_num = prev_line_num + 1
        received_rows += 1

        if len(row) != expected_len:
            rejected_rows += 1
            add_error(
                RowError(
                    row=row_num,
                    field="row",
                    code=ERR_MALFORMED_ROW,
                    message=f"Expected {expected_len} columns, found {len(row)}.",
                )
            )
            continue

        # Keep IDs strictly as strings to preserve leading zeros.
        transfer_id = row[transfer_id_idx].strip()
        if not transfer_id:
            rejected_rows += 1
            add_error(
                RowError(
                    row=row_num,
                    field="transfer_id",
                    code=ERR_MISSING_FIELD,
                    message="transfer_id is required.",
                )
            )
            continue

        sender_id = row[sender_id_idx].strip()
        if not sender_id:
            rejected_rows += 1
            add_error(
                RowError(
                    row=row_num,
                    field="sender_id",
                    code=ERR_MISSING_FIELD,
                    message="sender_id is required.",
                    transfer_id=transfer_id,
                )
            )
            continue

        receiver_id = row[receiver_id_idx].strip()
        if not receiver_id:
            rejected_rows += 1
            add_error(
                RowError(
                    row=row_num,
                    field="receiver_id",
                    code=ERR_MISSING_FIELD,
                    message="receiver_id is required.",
                    transfer_id=transfer_id,
                )
            )
            continue

        try:
            amount_paise = parse_amount_paise(row[amount_idx])
        except InvalidCSVError as exc:
            rejected_rows += 1
            add_error(
                RowError(
                    row=row_num,
                    field="amount_paise",
                    code=exc.code,
                    message=exc.message,
                    transfer_id=transfer_id,
                )
            )
            continue

        currency = row[currency_idx].strip()
        if not currency:
            rejected_rows += 1
            add_error(
                RowError(
                    row=row_num,
                    field="currency",
                    code=ERR_MISSING_FIELD,
                    message="currency is required.",
                    transfer_id=transfer_id,
                )
            )
            continue
        if currency != ALLOWED_CUSTOM_CURRENCY:
            rejected_rows += 1
            add_error(
                RowError(
                    row=row_num,
                    field="currency",
                    code=ERR_UNSUPPORTED_CURRENCY,
                    message=(
                        "Unsupported currency. "
                        f"Custom CSV uploads only accept exact '{ALLOWED_CUSTOM_CURRENCY}' "
                        "(foreign currencies are never converted)."
                    ),
                    transfer_id=transfer_id,
                )
            )
            continue

        try:
            occurred_at = normalize_utc_timestamp(row[occurred_at_idx])
        except InvalidCSVError as exc:
            rejected_rows += 1
            add_error(
                RowError(
                    row=row_num,
                    field="occurred_at",
                    code=exc.code,
                    message=exc.message,
                    transfer_id=transfer_id,
                )
            )
            continue

        if not has_observed_at_col:
            observed_at = occurred_at
            observed_at_assumed = True
            observed_at_col_absent_count += 1
        else:
            raw_observed = row[observed_at_idx]
            if not raw_observed.strip():
                observed_at = occurred_at
                observed_at_assumed = True
                observed_at_blank_cell_count += 1
            else:
                try:
                    observed_at = normalize_utc_timestamp(raw_observed)
                except InvalidCSVError as exc:
                    rejected_rows += 1
                    add_error(
                        RowError(
                            row=row_num,
                            field="observed_at",
                            code=exc.code,
                            message=exc.message,
                            transfer_id=transfer_id,
                        )
                    )
                    continue
                observed_at_assumed = False

        if observed_at < occurred_at:
            rejected_rows += 1
            add_error(
                RowError(
                    row=row_num,
                    field="observed_at",
                    code=ERR_OBSERVED_BEFORE_OCCURRED,
                    message="observed_at cannot be earlier than occurred_at.",
                    transfer_id=transfer_id,
                )
            )
            continue

        canonical: _CanonicalTransferKey = (
            sender_id,
            receiver_id,
            occurred_at,
            observed_at,
            amount_paise,
            ALLOWED_CUSTOM_CURRENCY,
        )

        existing = seen_transfers.get(transfer_id)
        if existing is not None:
            first_row_num, index, first_canonical = existing
            if canonical == first_canonical:
                # Prefer the row with direct evidence, regardless of input order.
                if transfers[index].observed_at_assumed and not observed_at_assumed:
                    transfers[index] = transfers[index].model_copy(update={
                        "observed_at_assumed": False, "source_row_id": f"row:{row_num}",
                    })
                duplicate_rows += 1
                continue
            rejected_rows += 1
            add_error(
                RowError(
                    row=row_num,
                    field="transfer_id",
                    code=ERR_CONFLICTING_TRANSFER_ID,
                    message=(
                        f"Conflicting transfer_id '{transfer_id}' differs from row {first_row_num}."
                    ),
                    transfer_id=transfer_id,
                )
            )
            continue

        seen_transfers[transfer_id] = (row_num, len(transfers), canonical)
        valid_rows += 1
        transfers.append(
            NormalizedTransfer(
                transfer_id=transfer_id,
                sender_id=sender_id,
                receiver_id=receiver_id,
                occurred_at=occurred_at,
                observed_at=observed_at,
                available_at=observed_at,
                observed_at_assumed=observed_at_assumed,
                paid_minor=amount_paise,
                paid_currency=ALLOWED_CUSTOM_CURRENCY,
                paid_currency_scale=INR_CURRENCY_SCALE,
                received_minor=amount_paise,
                received_currency=ALLOWED_CUSTOM_CURRENCY,
                received_currency_scale=INR_CURRENCY_SCALE,
                paid_raw=None,
                received_raw=None,
                source_row_id=f"row:{row_num}",
            )
        )

    if not has_observed_at_col and observed_at_col_absent_count > 0:
        assumptions.append(
            f"observed_at column absent; defaulted observed_at to occurred_at for {observed_at_col_absent_count} rows."
        )
    if observed_at_blank_cell_count > 0:
        assumptions.append(
            f"observed_at cell blank; defaulted observed_at to occurred_at for {observed_at_blank_cell_count} rows."
        )

    if received_rows == 0 or (valid_rows == 0 and total_error_count == 0):
        add_error(
            RowError(
                row=None,
                field="file",
                code=ERR_NO_VALID_TRANSFERS,
                message="Uploaded CSV contains no valid transfer rows.",
            )
        )

    if total_error_count > 0:
        return build_failure()

    window_start = min(t.occurred_at for t in transfers)
    window_end = max(t.available_at for t in transfers if t.available_at is not None)

    return IngestionResult(
        ok=True,
        source="custom_csv",
        source_name=source_name,
        file_sha256=file_sha256,
        schema_version=SCHEMA_VERSION,
        transfers=transfers,
        counts=IngestionCounts(
            received_rows=received_rows,
            valid_rows=valid_rows,
            duplicate_rows=duplicate_rows,
            rejected_rows=0,
            persisted_rows=0,
            accepted_rows=0,
        ),
        window_start=window_start,
        window_end=window_end,
        assumptions=assumptions,
        warnings=warnings,
        errors=[],
        total_error_count=0,
        errors_truncated=False,
    )
