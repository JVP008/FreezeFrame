"""Validate custom FreezeFrame transfer CSVs against the SRS contract.

Contract reference: contracts/transfers.csv and docs/SRS.md (IN-01, IN-02, IN-05).
Required columns:
  transfer_id, sender_id, receiver_id, occurred_at, amount_paise, currency
Optional column:
  observed_at (defaults to occurred_at with an explicit assumption recorded)
"""
from __future__ import annotations

import argparse
import csv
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
    assumptions: list[str] = field(default_factory=list)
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
            "assumptions": self.assumptions,
            "errors": [asdict(err) for err in self.errors],
        }


def parse_aware_utc(raw: str) -> str:
    """Parse an ISO-8601 timestamp with explicit offset and format as UTC 'Z'."""
    value = raw.strip()
    if not value:
        raise ValueError("timestamp is empty")
    normalized = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("timestamp must include an explicit timezone offset (e.g. Z or +05:30)")
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_positive_int(raw: str) -> int:
    value = raw.strip()
    if not POSITIVE_INT_RE.match(value):
        raise ValueError(f"amount_paise must be a positive integer string, got {raw!r}")
    amount = int(value)
    if amount <= 0:
        raise ValueError("amount_paise must be strictly greater than zero")
    return amount


def validate_csv(csv_path: str | Path) -> ValidationResult:
    """Validate a UTF-8 custom transfer CSV and return normalized rows and diagnostics."""
    path = Path(csv_path)
    result = ValidationResult(valid=False, path=str(path))

    try:
        text = path.read_text(encoding="utf-8", newline="")
    except UnicodeDecodeError as exc:
        result.errors.append(ValidationError(0, "file", f"file is not valid UTF-8: {exc}"))
        return result
    except OSError as exc:
        result.errors.append(ValidationError(0, "file", f"could not read file: {exc}"))
        return result

    reader = csv.DictReader(text.splitlines())
    if reader.fieldnames is None:
        result.errors.append(ValidationError(1, "header", "CSV file is empty or missing header"))
        return result

    header = [col.strip() for col in reader.fieldnames]
    if header != reader.fieldnames:
        result.errors.append(
            ValidationError(1, "header", "column names must not contain leading/trailing whitespace")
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

    seen_by_id: dict[str, NormalizedTransfer] = {}

    for row_number, raw_row in enumerate(reader, start=2):
        # Guard against extra unheadered columns
        if None in raw_row and raw_row[None]:
            result.errors.append(
                ValidationError(row_number, "row", "row has more values than header columns")
            )
            result.rejected_count += 1
            continue

        row_errors_before = len(result.errors)

        def get_required(col: str) -> str:
            val = raw_row.get(col)
            if val is None or val == "":
                result.errors.append(
                    ValidationError(row_number, col, f"{col} is required and cannot be blank")
                )
                return ""
            return val

        transfer_id = get_required("transfer_id")
        sender_id = get_required("sender_id")
        receiver_id = get_required("receiver_id")
        raw_occurred = get_required("occurred_at")
        raw_amount = get_required("amount_paise")
        currency = get_required("currency")

        occurred_at = ""
        if raw_occurred:
            try:
                occurred_at = parse_aware_utc(raw_occurred)
            except ValueError as exc:
                result.errors.append(
                    ValidationError(row_number, "occurred_at", str(exc), transfer_id or None)
                )

        observed_at = ""
        raw_observed = raw_row.get("observed_at") if has_observed_col else None
        if not has_observed_col or raw_observed is None or raw_observed == "":
            if occurred_at:
                observed_at = occurred_at
                if has_observed_col:
                    copied_observed_count += 1
        else:
            try:
                observed_at = parse_aware_utc(raw_observed)
            except ValueError as exc:
                result.errors.append(
                    ValidationError(row_number, "observed_at", str(exc), transfer_id or None)
                )

        amount_paise = 0
        if raw_amount:
            try:
                amount_paise = _parse_positive_int(raw_amount)
            except ValueError as exc:
                result.errors.append(
                    ValidationError(row_number, "amount_paise", str(exc), transfer_id or None)
                )

        if currency and currency != "INR":
            result.errors.append(
                ValidationError(
                    row_number,
                    "currency",
                    f"currency must be 'INR', got {currency!r}",
                    transfer_id or None,
                )
            )

        if len(result.errors) > row_errors_before:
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
            result.errors.append(
                ValidationError(
                    row_number,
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

    result.accepted_count = len(result.rows)
    result.total_amount_paise = sum(r.amount_paise for r in result.rows)
    if result.rows:
        times = [r.occurred_at for r in result.rows]
        result.window_start = min(times)
        result.window_end = max(times)

    result.valid = len(result.errors) == 0
    return result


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
        for err in result.errors:
            tid = f" [{err.transfer_id}]" if err.transfer_id else ""
            print(f"  error row {err.row_number} ({err.field}){tid}: {err.message}")
    return 0 if result.valid else 1


if __name__ == "__main__":
    sys.exit(main())
