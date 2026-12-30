"""Validate custom FreezeFrame transfer CSVs against the SRS contract.

Contract reference: contracts/transfers.csv and docs/SRS.md (IN-01, IN-02, IN-05).
Required columns:
  transfer_id, sender_id, receiver_id, occurred_at, amount_paise, currency
Optional column:
  observed_at (defaults to occurred_at with an explicit assumption recorded)
"""
from __future__ import annotations

import argparse
import codecs
import csv
import io
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REQUIRED_COLUMNS: tuple[str, ...] = (
    "transfer_id",
    "sender_id",
    "receiver_id",
    "occurred_at",
    "amount_paise",
    "currency",
)
OPTIONAL_COLUMNS: tuple[str, ...] = ("observed_at",)
ALLOWED_COLUMNS: tuple[str, ...] = REQUIRED_COLUMNS + OPTIONAL_COLUMNS
POSITIVE_INT_RE = re.compile(r"^[0-9]+$")
MAX_AMOUNT_PAISE: int = 2**63 - 1  # Signed 64-bit BIGINT ceiling for DuckDB


@dataclass(frozen=True)
class NormalizedTransfer:
    transfer_id: str
    sender_id: str
    receiver_id: str
    occurred_at: str
    amount_paise: int
    currency: str
    observed_at: str


@dataclass(frozen=True)
class ValidationError:
    row_number: int
    field: str
    message: str
    transfer_id: str | None = None


@dataclass
class ValidationResult:
    valid: bool
    path: str
    accepted_count: int = 0
    duplicate_count: int = 0
    rejected_count: int = 0
    total_amount_paise: int = 0
    window_start: str | None = None
    window_end: str | None = None
    availability_window_start: str | None = None
    availability_window_end: str | None = None
    assumptions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[ValidationError] = field(default_factory=list)
    rows: list[NormalizedTransfer] = field(default_factory=list)

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "path": self.path,
            "accepted_count": self.accepted_count,
            "duplicate_count": self.duplicate_count,
            "rejected_count": self.rejected_count,
            "total_amount_paise": self.total_amount_paise,
            "window_start": self.window_start,
            "window_end": self.window_end,
            "availability_window_start": self.availability_window_start,
            "availability_window_end": self.availability_window_end,
            "assumptions": self.assumptions,
            "warnings": self.warnings,
            "errors": [asdict(err) for err in self.errors],
        }


def parse_aware_utc(raw: str) -> str:
    """Parse an ISO-8601 timestamp with explicit offset and format as UTC 'Z'.

    Preserves fractional seconds (trimmed of trailing zeros) so sub-second
    ordering and conflicts are never silently collapsed.
    """
    if raw == "":
        raise ValueError("timestamp is empty")
    if raw != raw.strip():
        raise ValueError("timestamp must not contain leading/trailing whitespace")

    normalized = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("timestamp must include an explicit timezone offset (e.g. Z or +05:30)")

    utc_dt = dt.astimezone(timezone.utc)
    if utc_dt.microsecond:
        frac = f"{utc_dt.microsecond:06d}".rstrip("0")
        return f"{utc_dt.strftime('%Y-%m-%dT%H:%M:%S')}.{frac}Z"
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_positive_int(raw: str) -> int:
    if raw == "":
        raise ValueError("amount_paise is empty")
    if raw != raw.strip():
        raise ValueError(f"amount_paise must not contain leading/trailing whitespace, got {raw!r}")
    if not POSITIVE_INT_RE.match(raw):
        raise ValueError(f"amount_paise must be a positive integer string, got {raw!r}")
    amount = int(raw)
    if amount <= 0:
        raise ValueError("amount_paise must be strictly greater than zero")
    if amount > MAX_AMOUNT_PAISE:
        raise ValueError(
            f"amount_paise exceeds signed 64-bit BIGINT maximum ({MAX_AMOUNT_PAISE}), got {raw!r}"
        )
    return amount


def _validate_non_empty_text(value: str, field_name: str, row_number: int, errors: list[ValidationError]) -> str:
    if value == "":
        errors.append(ValidationError(row_number, field_name, f"{field_name} is required and cannot be blank"))
        return ""
    if value.strip() == "":
        errors.append(ValidationError(row_number, field_name, f"{field_name} must not be whitespace-only"))
        return ""
    if value != value.strip():
        errors.append(
            ValidationError(
                row_number,
                field_name,
                f"{field_name} must not contain leading/trailing whitespace, got {value!r}",
            )
        )
        return ""
    return value


def _clear_accepted_state(result: ValidationResult) -> None:
    """Ensure callers cannot consume partial rows/totals from an invalid file (IN-02)."""
    result.rows = []
    result.accepted_count = 0
    result.total_amount_paise = 0
    result.window_start = None
    result.window_end = None
    result.availability_window_start = None
    result.availability_window_end = None


def validate_csv(csv_path: str | Path) -> ValidationResult:
    """Validate a UTF-8 custom transfer CSV and return normalized rows and diagnostics."""
    path = Path(csv_path)
    result = ValidationResult(valid=False, path=str(path))

    try:
        raw_bytes = path.read_bytes()
    except OSError as exc:
        result.errors.append(ValidationError(0, "file", f"could not read file: {exc}"))
        return result

    had_bom = raw_bytes.startswith(codecs.BOM_UTF8)
    if had_bom:
        raw_bytes = raw_bytes[len(codecs.BOM_UTF8) :]
        result.assumptions.append("Stripped UTF-8 BOM from start of file.")

    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        result.errors.append(ValidationError(0, "file", f"file is not valid UTF-8: {exc}"))
        return result

    stream = io.StringIO(text, newline="")
    reader = csv.reader(stream, strict=True)

    try:
        header = next(reader, None)
    except csv.Error as exc:
        result.errors.append(ValidationError(1, "header", f"malformed CSV header: {exc}"))
        return result

    if header is None:
        result.errors.append(ValidationError(1, "header", "CSV file is empty or missing header"))
        return result

    if any(col != col.strip() for col in header):
        result.errors.append(
            ValidationError(1, "header", "column names must not contain leading/trailing whitespace")
        )
        return result

    if any(col == "" for col in header):
        result.errors.append(ValidationError(1, "header", "header contains an empty column name"))
        return result

    seen_headers: set[str] = set()
    duplicate_headers: list[str] = []
    for col in header:
        if col in seen_headers and col not in duplicate_headers:
            duplicate_headers.append(col)
        seen_headers.add(col)
    if duplicate_headers:
        result.errors.append(
            ValidationError(
                1,
                "header",
                f"duplicate column names are not allowed: {', '.join(duplicate_headers)}",
            )
        )
        return result

    missing = [col for col in REQUIRED_COLUMNS if col not in header]
    if missing:
        result.errors.append(
            ValidationError(1, "header", f"missing required columns: {', '.join(missing)}")
        )
        return result

    unexpected = [col for col in header if col not in ALLOWED_COLUMNS]
    if unexpected:
        result.errors.append(
            ValidationError(
                1,
                "header",
                f"unexpected columns (keep labels/annotations separate from input CSVs): "
                f"{', '.join(unexpected)}",
            )
        )
        return result

    has_observed_col = "observed_at" in header
    copied_observed_count = 0
    if not has_observed_col:
        result.assumptions.append(
            "observed_at column absent; copied occurred_at to observed_at for all rows."
        )

    expected_width = len(header)
    col_index = {name: idx for idx, name in enumerate(header)}
    seen_by_id: dict[str, NormalizedTransfer] = {}
    poisoned_ids: dict[str, int] = {}

    while True:
        row_start_line = reader.line_num + 1
        try:
            row = next(reader)
        except StopIteration:
            break
        except csv.Error as exc:
            result.errors.append(ValidationError(row_start_line, "row", f"malformed CSV row: {exc}"))
            result.rejected_count += 1
            continue

        if row == []:
            result.warnings.append(f"Row {row_start_line}: skipped blank line.")
            continue

        if len(row) != expected_width:
            result.errors.append(
                ValidationError(
                    row_start_line,
                    "row",
                    f"expected {expected_width} columns, got {len(row)}",
                )
            )
            result.rejected_count += 1
            continue

        row_errors_before = len(result.errors)

        raw_tid = row[col_index["transfer_id"]]
        raw_sender = row[col_index["sender_id"]]
        raw_receiver = row[col_index["receiver_id"]]
        raw_occurred = row[col_index["occurred_at"]]
        raw_amount = row[col_index["amount_paise"]]
        raw_currency = row[col_index["currency"]]
        raw_observed = row[col_index["observed_at"]] if has_observed_col else ""

        transfer_id = _validate_non_empty_text(raw_tid, "transfer_id", row_start_line, result.errors)
        sender_id = _validate_non_empty_text(raw_sender, "sender_id", row_start_line, result.errors)
        receiver_id = _validate_non_empty_text(raw_receiver, "receiver_id", row_start_line, result.errors)

        occurred_at = ""
        if raw_occurred == "":
            result.errors.append(
                ValidationError(row_start_line, "occurred_at", "occurred_at is required and cannot be blank", transfer_id or None)
            )
        else:
            try:
                occurred_at = parse_aware_utc(raw_occurred)
            except ValueError as exc:
                result.errors.append(
                    ValidationError(row_start_line, "occurred_at", str(exc), transfer_id or None)
                )

        observed_at = ""
        if not has_observed_col or raw_observed == "":
            if occurred_at:
                observed_at = occurred_at
                if has_observed_col:
                    copied_observed_count += 1
        elif raw_observed.strip() == "":
            result.errors.append(
                ValidationError(
                    row_start_line,
                    "observed_at",
                    "observed_at must not be whitespace-only",
                    transfer_id or None,
                )
            )
        else:
            try:
                observed_at = parse_aware_utc(raw_observed)
            except ValueError as exc:
                result.errors.append(
                    ValidationError(row_start_line, "observed_at", str(exc), transfer_id or None)
                )

        # Compare instants, since fractional seconds vary in width in normalized UTC text.
        if occurred_at and observed_at and datetime.fromisoformat(observed_at) < datetime.fromisoformat(occurred_at):
            result.errors.append(
                ValidationError(
                    row_start_line, "observed_at",
                    "observed_at cannot be earlier than occurred_at", transfer_id or None,
                )
            )

        amount_paise = 0
        if raw_amount == "":
            result.errors.append(
                ValidationError(row_start_line, "amount_paise", "amount_paise is required and cannot be blank", transfer_id or None)
            )
        else:
            try:
                amount_paise = _parse_positive_int(raw_amount)
            except ValueError as exc:
                result.errors.append(
                    ValidationError(row_start_line, "amount_paise", str(exc), transfer_id or None)
                )

        currency = _validate_non_empty_text(raw_currency, "currency", row_start_line, result.errors)
        if currency and currency != "INR":
            result.errors.append(
                ValidationError(
                    row_start_line,
                    "currency",
                    f"currency must be 'INR', got {currency!r}",
                    transfer_id or None,
                )
            )

        if len(result.errors) > row_errors_before:
            if transfer_id:
                poisoned_ids.setdefault(transfer_id, row_start_line)
            result.rejected_count += 1
            continue

        if transfer_id in poisoned_ids:
            result.errors.append(
                ValidationError(
                    row_start_line,
                    "transfer_id",
                    f"transfer_id {transfer_id!r} previously failed validation on row {poisoned_ids[transfer_id]}",
                    transfer_id,
                )
            )
            result.rejected_count += 1
            continue

        record = NormalizedTransfer(
            transfer_id=transfer_id,
            sender_id=sender_id,
            receiver_id=receiver_id,
            occurred_at=occurred_at,
            amount_paise=amount_paise,
            currency=currency,
            observed_at=observed_at,
        )

        existing = seen_by_id.get(transfer_id)
        if existing is not None:
            if existing == record:
                result.duplicate_count += 1
                continue
            poisoned_ids.setdefault(transfer_id, row_start_line)
            result.errors.append(
                ValidationError(
                    row_start_line,
                    "transfer_id",
                    f"conflicting duplicate transfer_id {transfer_id!r}",
                    transfer_id,
                )
            )
            result.rejected_count += 1
            continue

        seen_by_id[transfer_id] = record
        result.rows.append(record)

    if copied_observed_count > 0:
        result.assumptions.append(
            f"observed_at was blank in {copied_observed_count} row(s); copied occurred_at."
        )

    if result.errors:
        result.valid = False
        _clear_accepted_state(result)
        return result

    result.valid = True
    result.accepted_count = len(result.rows)
    result.total_amount_paise = sum(r.amount_paise for r in result.rows)
    if result.rows:
        occurred_times = [datetime.fromisoformat(r.occurred_at.replace("Z", "+00:00")) for r in result.rows]
        avail_times = [
            max(
                datetime.fromisoformat(r.occurred_at.replace("Z", "+00:00")),
                datetime.fromisoformat(r.observed_at.replace("Z", "+00:00")),
            )
            for r in result.rows
        ]
        result.window_start = _fmt_utc_dt(min(occurred_times))
        result.window_end = _fmt_utc_dt(max(occurred_times))
        result.availability_window_start = _fmt_utc_dt(min(avail_times))
        result.availability_window_end = _fmt_utc_dt(max(avail_times))

    return result


def _fmt_utc_dt(dt: datetime) -> str:
    utc_dt = dt.astimezone(timezone.utc)
    if utc_dt.microsecond:
        frac = f"{utc_dt.microsecond:06d}".rstrip("0")
        return f"{utc_dt.strftime('%Y-%m-%dT%H:%M:%S')}.{frac}Z"
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a FreezeFrame custom transfer CSV.")
    parser.add_argument("csv_path", type=Path, help="Path to CSV file to validate.")
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print validation summary as JSON.",
    )
    args = parser.parse_args(argv)

    result = validate_csv(args.csv_path)
    if args.json:
        print(json.dumps(result.to_summary_dict(), indent=2))
    else:
        status = "VALID" if result.valid else "INVALID"
        print(
            f"{status}: {result.path} "
            f"(accepted={result.accepted_count}, duplicates={result.duplicate_count}, "
            f"rejected={result.rejected_count}, total_paise={result.total_amount_paise})"
        )
        for assumption in result.assumptions:
            print(f"  assumption: {assumption}")
        for warning in result.warnings:
            print(f"  warning: {warning}")
        for err in result.errors:
            tid = f" [{err.transfer_id}]" if err.transfer_id else ""
            print(f"  error row {err.row_number} ({err.field}){tid}: {err.message}")
    return 0 if result.valid else 1


if __name__ == "__main__":
    sys.exit(main())
