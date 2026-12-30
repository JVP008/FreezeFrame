"""Label-free IBM AMLworld HI-Small transaction adapter for FreezeFrame.

Design principles (SRS IN-03, eval-protocol-v1, no unapproved shared-contract edits):
  - Positional CSV reading with exact 11-column header validation (handles the
    duplicate 'Account' header at column indices 2 and 4; never uses DictReader).
  - Preserves raw bank IDs, raw account numbers (leading zeros intact), raw
    decimal amount strings, exact original currency names (e.g. 'US Dollar',
    'Bitcoin', 'Rupee' — NEVER converts to INR and NEVER silently drops non-INR),
    and raw naive timestamps (NEVER silently pretends naive timestamps are UTC).
  - Provides derived normalized Bank IDs (`raw.lstrip('0') or '0'`) and composite
    `sender_id` / `receiver_id` (`f"{norm_bank}:{raw_account}"`) without mutating
    raw values.
  - Strictly excludes `Is Laundering` (column 10) from `IBMTransferRecord` and all
    public/model-facing outputs. A separate evaluation-only helper
    (`extract_ibm_labels_sidecar`) is provided for Anuja's independent scoring.
  - Keeps `date_start` / `date_end` inclusive filtering explicit so callers can
    restrict ingestion strictly to approved windows (e.g. Sep 1-2 or Sep 1-8).
  - Blocks silent conversion to `api.shared.models.NormalizedTransfer` unless the
    caller explicitly supplies BOTH an `assumed_timezone` (resolving naive
    timestamps) AND an explicit `currency_scale_map` (resolving integer minor
    units without rounding loss).
  - Zero raw bank names, entity IDs, or private paths embedded in manifests.
"""
from __future__ import annotations

import csv
import hashlib
import re
from dataclasses import dataclass
from datetime import datetime, tzinfo
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterator

EXPECTED_TRANS_HEADER: tuple[str, ...] = (
    "Timestamp",
    "From Bank",
    "Account",
    "To Bank",
    "Account",
    "Amount Received",
    "Receiving Currency",
    "Amount Paid",
    "Payment Currency",
    "Payment Format",
    "Is Laundering",
)
EXPECTED_ACCOUNTS_HEADER: tuple[str, ...] = (
    "Bank Name",
    "Bank ID",
    "Account Number",
    "Entity ID",
    "Entity Name",
)
NAIVE_TS_RE = re.compile(r"^\d{4}/\d{2}/\d{2} \d{2}:\d{2}$")
NAIVE_TZ_BASIS = "naive_dataset_clock_unknown_tz"
DATE_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_BIGINT = 9_223_372_036_854_775_807


class IBMAdapterError(ValueError):
    """Raised on malformed HI-Small inputs, missing files, or unresolved schema assumptions."""


@dataclass(frozen=True)
class IBMTransferRecord:
    """Label-free normalized HI-Small transaction record (NO label / Is Laundering field!)."""

    source_row_id: str
    transfer_id: str
    from_bank_raw: str
    from_bank_norm: str
    from_account_raw: str
    sender_id: str
    to_bank_raw: str
    to_bank_norm: str
    to_account_raw: str
    receiver_id: str
    is_self_transfer: bool
    timestamp_raw: str
    timestamp_naive_iso: str
    timezone_basis: str
    is_tz_aware: bool
    paid_amount_raw: str
    paid_currency: str
    received_amount_raw: str
    received_currency: str
    payment_format: str
    paid_currency_scale: int | None = None
    received_currency_scale: int | None = None
    paid_minor: int | None = None
    received_minor: int | None = None

    def to_model_safe_dict(self) -> dict[str, Any]:
        """Serialize without labels or raw bank/entity metadata."""
        return {
            "source_row_id": self.source_row_id,
            "transfer_id": self.transfer_id,
            "from_bank_raw": self.from_bank_raw,
            "from_bank_norm": self.from_bank_norm,
            "from_account_raw": self.from_account_raw,
            "sender_id": self.sender_id,
            "to_bank_raw": self.to_bank_raw,
            "to_bank_norm": self.to_bank_norm,
            "to_account_raw": self.to_account_raw,
            "receiver_id": self.receiver_id,
            "is_self_transfer": self.is_self_transfer,
            "timestamp_raw": self.timestamp_raw,
            "timestamp_naive_iso": self.timestamp_naive_iso,
            "timezone_basis": self.timezone_basis,
            "is_tz_aware": self.is_tz_aware,
            "paid_amount_raw": self.paid_amount_raw,
            "paid_currency": self.paid_currency,
            "paid_currency_scale": self.paid_currency_scale,
            "paid_minor": self.paid_minor,
            "received_amount_raw": self.received_amount_raw,
            "received_currency": self.received_currency,
            "received_currency_scale": self.received_currency_scale,
            "received_minor": self.received_minor,
            "payment_format": self.payment_format,
        }


@dataclass(frozen=True)
class IBMIngestionSummary:
    """Aggregate label-free ingestion accounting and provenance metadata."""

    source_file: str
    file_sha256: str
    date_start: str | None
    date_end: str | None
    rows_in_window: int
    rows_skipped_outside_window: int
    self_transfer_rows: int
    non_self_transfer_rows: int
    cross_currency_rows: int
    currencies_seen: tuple[str, ...]
    payment_formats_seen: tuple[str, ...]
    timestamp_min_naive: str | None
    timestamp_max_naive: str | None
    timezone_basis: str
    labels_stripped: bool
    assumptions: tuple[str, ...]


def normalize_bank_id(raw_bank_id: str) -> str:
    """Strip leading zeros while preserving '0' for all-zero bank IDs."""
    if not raw_bank_id or raw_bank_id.strip() == "":
        raise IBMAdapterError("Bank ID cannot be blank")
    if raw_bank_id != raw_bank_id.strip():
        raise IBMAdapterError(f"Bank ID contains leading/trailing whitespace: {raw_bank_id!r}")
    stripped = raw_bank_id.lstrip("0")
    return stripped if stripped != "" else "0"


def _validate_iso_date(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    if not DATE_ISO_RE.match(value):
        raise IBMAdapterError(f"{name} must be YYYY-MM-DD, got {value!r}")
    datetime.strptime(value, "%Y-%m-%d")
    return value


def _validate_naive_timestamp(ts_raw: str, line_no: int) -> tuple[str, str]:
    """Validate naive YYYY/MM/DD HH:MM string; return (date_iso, naive_iso). Never assigns UTC!"""
    if not NAIVE_TS_RE.match(ts_raw):
        raise IBMAdapterError(
            f"Row {line_no}: invalid timestamp format (expected YYYY/MM/DD HH:MM naive): {ts_raw!r}"
        )
    try:
        dt = datetime(
            int(ts_raw[0:4]),
            int(ts_raw[5:7]),
            int(ts_raw[8:10]),
            int(ts_raw[11:13]),
            int(ts_raw[14:16]),
        )
    except ValueError as exc:
        raise IBMAdapterError(f"Row {line_no}: invalid calendar timestamp {ts_raw!r}") from exc
    return dt.strftime("%Y-%m-%d"), dt.strftime("%Y-%m-%dT%H:%M:%S")


def _validate_positive_decimal(raw: str, field_name: str, line_no: int) -> Decimal:
    if not raw or raw != raw.strip():
        raise IBMAdapterError(f"Row {line_no}: blank or whitespace-padded {field_name}: {raw!r}")
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise IBMAdapterError(f"Row {line_no}: non-numeric {field_name}: {raw!r}") from exc
    if not dec.is_finite() or dec <= 0:
        raise IBMAdapterError(f"Row {line_no}: {field_name} must be finite and > 0, got {raw!r}")
    return dec


def _scale_to_minor(dec: Decimal, raw: str, currency: str, scale: int, line_no: int, field_name: str) -> int:
    if isinstance(scale, bool) or not isinstance(scale, int) or scale < 0:
        raise IBMAdapterError(f"Invalid currency scale {scale!r} for {currency!r}")
    scaled = dec * (Decimal(10) ** scale)
    if scaled != scaled.to_integral_value():
        raise IBMAdapterError(
            f"Row {line_no}: {field_name} {raw!r} ({currency}) cannot be represented exactly at scale={scale}"
        )
    val = int(scaled)
    if val <= 0 or val > MAX_BIGINT:
        raise IBMAdapterError(
            f"Row {line_no}: scaled {field_name} ({val}) out of valid BIGINT range for {currency!r}"
        )
    return val


def _sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


def _validate_non_empty(value: str, field_name: str, line_no: int) -> str:
    if not value or value.strip() == "":
        raise IBMAdapterError(f"Row {line_no}: {field_name} cannot be blank")
    if value != value.strip():
        raise IBMAdapterError(f"Row {line_no}: {field_name} has leading/trailing whitespace: {value!r}")
    return value


def _validate_header(header: list[str] | None, path: Path) -> None:
    if header is None:
        raise IBMAdapterError(f"{path.name}: CSV file is empty or missing header")
    if tuple(header) != EXPECTED_TRANS_HEADER:
        raise IBMAdapterError(
            f"{path.name}: unexpected header (expected positional HI-Small 11-column header "
            f"with duplicate 'Account' at indices 2 and 4), got {header!r}"
        )


def iter_ibm_transfers(
    trans_csv: str | Path,
    *,
    date_start: str | None = None,
    date_end: str | None = None,
    currency_scale_map: dict[str, int] | None = None,
) -> Iterator[IBMTransferRecord]:
    """Stream label-free `IBMTransferRecord` rows from HI-Small_Trans.csv positionally.

    - Never drops non-INR rows.
    - Never attaches UTC to naive timestamps.
    - Never exposes `Is Laundering` (column 10 is validated for presence/domain
      only and discarded immediately).
    - Leaves `paid_minor` / `received_minor` as `None` unless `currency_scale_map`
      explicitly supplies the integer scale for that exact currency string.
    """
    path = Path(trans_csv)
    if not path.is_file():
        raise FileNotFoundError(f"HI-Small transactions CSV not found: {path}")
    d_start = _validate_iso_date(date_start, "date_start")
    d_end = _validate_iso_date(date_end, "date_end")
    if d_start and d_end and d_start > d_end:
        raise IBMAdapterError(f"date_start ({d_start}) cannot be after date_end ({d_end})")

    with path.open("r", encoding="utf-8", newline="") as handle:
        raw_start = handle.read(1)
        if raw_start == "\ufeff":
            raise IBMAdapterError(f"{path.name}: unexpected UTF-8 BOM in HI-Small transactions CSV")
        handle.seek(0)
        reader = csv.reader(handle, strict=True)
        try:
            header = next(reader, None)
        except csv.Error as exc:
            raise IBMAdapterError(f"{path.name}: malformed CSV header: {exc}") from exc
        _validate_header(header, path)

        while True:
            line_no = reader.line_num + 1
            try:
                row = next(reader)
            except StopIteration:
                break
            except csv.Error as exc:
                raise IBMAdapterError(f"Row {line_no}: malformed CSV row: {exc}") from exc

            if row == []:
                raise IBMAdapterError(f"Row {line_no}: unexpected blank line in HI-Small CSV")
            if len(row) != 11:
                raise IBMAdapterError(f"Row {line_no}: expected 11 columns, got {len(row)}")

            ts_raw = row[0]
            date_iso, naive_iso = _validate_naive_timestamp(ts_raw, line_no)
            if (d_start is not None and date_iso < d_start) or (d_end is not None and date_iso > d_end):
                continue

            from_bank_raw = _validate_non_empty(row[1], "From Bank", line_no)
            from_acct_raw = _validate_non_empty(row[2], "From Account", line_no)
            to_bank_raw = _validate_non_empty(row[3], "To Bank", line_no)
            to_acct_raw = _validate_non_empty(row[4], "To Account", line_no)
            recv_amt_raw = row[5]
            recv_curr = _validate_non_empty(row[6], "Receiving Currency", line_no)
            paid_amt_raw = row[7]
            paid_curr = _validate_non_empty(row[8], "Payment Currency", line_no)
            pay_fmt = _validate_non_empty(row[9], "Payment Format", line_no)
            # Validate label field exists & has valid binary domain, then DROP it immediately!
            label_raw = row[10]
            if label_raw not in ("0", "1"):
                raise IBMAdapterError(f"Row {line_no}: unexpected Is Laundering value {label_raw!r}")

            recv_dec = _validate_positive_decimal(recv_amt_raw, "Amount Received", line_no)
            paid_dec = _validate_positive_decimal(paid_amt_raw, "Amount Paid", line_no)

            from_bank_norm = normalize_bank_id(from_bank_raw)
            to_bank_norm = normalize_bank_id(to_bank_raw)
            sender_id = f"{from_bank_norm}:{from_acct_raw}"
            receiver_id = f"{to_bank_norm}:{to_acct_raw}"

            paid_scale = currency_scale_map.get(paid_curr) if currency_scale_map is not None else None
            recv_scale = currency_scale_map.get(recv_curr) if currency_scale_map is not None else None
            paid_minor = (
                _scale_to_minor(paid_dec, paid_amt_raw, paid_curr, paid_scale, line_no, "Amount Paid")
                if paid_scale is not None
                else None
            )
            recv_minor = (
                _scale_to_minor(recv_dec, recv_amt_raw, recv_curr, recv_scale, line_no, "Amount Received")
                if recv_scale is not None
                else None
            )

            row_id = f"hi-small-row:{line_no}"
            yield IBMTransferRecord(
                source_row_id=row_id,
                transfer_id=row_id,
                from_bank_raw=from_bank_raw,
                from_bank_norm=from_bank_norm,
                from_account_raw=from_acct_raw,
                sender_id=sender_id,
                to_bank_raw=to_bank_raw,
                to_bank_norm=to_bank_norm,
                to_account_raw=to_acct_raw,
                receiver_id=receiver_id,
                is_self_transfer=(sender_id == receiver_id),
                timestamp_raw=ts_raw,
                timestamp_naive_iso=naive_iso,
                timezone_basis=NAIVE_TZ_BASIS,
                is_tz_aware=False,
                paid_amount_raw=paid_amt_raw,
                paid_currency=paid_curr,
                received_amount_raw=recv_amt_raw,
                received_currency=recv_curr,
                payment_format=pay_fmt,
                paid_currency_scale=paid_scale,
                received_currency_scale=recv_scale,
                paid_minor=paid_minor,
                received_minor=recv_minor,
            )


def load_ibm_window(
    trans_csv: str | Path,
    *,
    date_start: str | None = None,
    date_end: str | None = None,
    currency_scale_map: dict[str, int] | None = None,
) -> tuple[list[IBMTransferRecord], IBMIngestionSummary]:
    """Load an approved date window into memory alongside aggregate summary & provenance."""
    path = Path(trans_csv)
    d_start = _validate_iso_date(date_start, "date_start")
    d_end = _validate_iso_date(date_end, "date_end")
    if not path.is_file():
        raise FileNotFoundError(f"HI-Small transactions CSV not found: {path}")

    # Count skipped rows via a fast header-checked pass without storing outside-window rows.
    total_data_rows = 0
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        _validate_header(next(reader, None), path)
        for row in reader:
            if row == []:
                raise IBMAdapterError("Unexpected blank line in HI-Small CSV")
            total_data_rows += 1

    records = list(
        iter_ibm_transfers(
            path,
            date_start=d_start,
            date_end=d_end,
            currency_scale_map=currency_scale_map,
        )
    )
    currencies = tuple(sorted({c for r in records for c in (r.paid_currency, r.received_currency)}))
    formats = tuple(sorted({r.payment_format for r in records}))
    ts_vals = [r.timestamp_raw for r in records]
    self_cnt = sum(1 for r in records if r.is_self_transfer)
    cross_cnt = sum(1 for r in records if r.paid_currency != r.received_currency)

    assumptions = [
        "Timestamps in HI-Small_Trans.csv are naive (no timezone offset); UTC is NOT assumed.",
        "Duplicate 'Account' headers at positions 2 and 4 are loaded strictly positionally.",
        "Bank IDs normalized in derived columns via raw.lstrip('0') or '0'; raw values preserved.",
        "All currencies preserved verbatim (non-INR rows kept; no FX conversion or INR fabrication).",
        "Is Laundering label column is validated and stripped from all returned transfer records.",
    ]
    if currency_scale_map is None:
        assumptions.append(
            "No currency_scale_map supplied; paid_minor and received_minor left as None to avoid guessing scales."
        )

    summary = IBMIngestionSummary(
        source_file=path.name,
        file_sha256=_sha256_file(path),
        date_start=d_start,
        date_end=d_end,
        rows_in_window=len(records),
        rows_skipped_outside_window=total_data_rows - len(records),
        self_transfer_rows=self_cnt,
        non_self_transfer_rows=len(records) - self_cnt,
        cross_currency_rows=cross_cnt,
        currencies_seen=currencies,
        payment_formats_seen=formats,
        timestamp_min_naive=min(ts_vals) if ts_vals else None,
        timestamp_max_naive=max(ts_vals) if ts_vals else None,
        timezone_basis=NAIVE_TZ_BASIS,
        labels_stripped=True,
        assumptions=tuple(assumptions),
    )
    return records, summary


def to_normalized_transfer_dict(
    record: IBMTransferRecord,
    *,
    assumed_timezone: tzinfo | None = None,
) -> dict[str, Any]:
    """Convert to the `api.shared.models.NormalizedTransfer` dict shape ONLY when explicit assumptions exist.

    Raises `IBMAdapterError` rather than silently pretending naive timestamps are UTC
    or fabricating integer minor units when currency scales are unset.
    """
    if assumed_timezone is None:
        raise IBMAdapterError(
            "Cannot produce timezone-aware NormalizedTransfer from naive HI-Small timestamp "
            "without an explicitly approved `assumed_timezone`."
        )
    if record.paid_minor is None or record.received_minor is None:
        raise IBMAdapterError(
            "Cannot produce NormalizedTransfer without explicit integer `paid_minor`/`received_minor` "
            "(supply an approved `currency_scale_map`)."
        )
    aware_dt = datetime.fromisoformat(record.timestamp_naive_iso).replace(tzinfo=assumed_timezone)
    return {
        "transfer_id": record.transfer_id,
        "sender_id": record.sender_id,
        "receiver_id": record.receiver_id,
        "occurred_at": aware_dt,
        "observed_at": aware_dt,
        "observed_at_assumed": True,
        "paid_minor": record.paid_minor,
        "paid_currency": record.paid_currency,
        "paid_currency_scale": record.paid_currency_scale,
        "received_minor": record.received_minor,
        "received_currency": record.received_currency,
        "received_currency_scale": record.received_currency_scale,
        "paid_raw": record.paid_amount_raw,
        "received_raw": record.received_amount_raw,
        "source_row_id": record.source_row_id,
    }


def extract_ibm_labels_sidecar(
    trans_csv: str | Path,
    *,
    date_start: str,
    date_end: str,
) -> dict[str, int]:
    """Evaluation-ONLY helper (Anuja): extract `{source_row_id: 0|1}` separately from transfer inputs.

    Requires explicit `date_start` and `date_end` so holdout windows (e.g. Sep 9+)
    are never accidentally read.
    """
    path = Path(trans_csv)
    d_start = _validate_iso_date(date_start, "date_start")
    d_end = _validate_iso_date(date_end, "date_end")
    assert d_start is not None and d_end is not None
    if d_start > d_end:
        raise IBMAdapterError(f"date_start ({d_start}) cannot be after date_end ({d_end})")

    labels: dict[str, int] = {}
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        _validate_header(next(reader, None), path)
        while True:
            line_no = reader.line_num + 1
            try:
                row = next(reader)
            except StopIteration:
                break
            if len(row) != 11:
                raise IBMAdapterError(f"Row {line_no}: expected 11 columns, got {len(row)}")
            date_iso, _ = _validate_naive_timestamp(row[0], line_no)
            if d_start <= date_iso <= d_end:
                lbl = row[10]
                if lbl not in ("0", "1"):
                    raise IBMAdapterError(f"Row {line_no}: unexpected label {lbl!r}")
                labels[f"hi-small-row:{line_no}"] = int(lbl)
    return labels
