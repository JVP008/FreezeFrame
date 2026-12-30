"""Unified streaming, label-free IBM AMLworld HI-Small transaction adapter.

Reconciles ``origin/main`` (``ae1c1c6``) and ``sprint/integration`` (``26cf3f2``)
into one pure-stdlib module with a single shared per-row normalization helper.

Design invariants (docs/SRS.md IN-03, IN-04, IN-05, EV-04):
  - Positional CSV reading with exact 11-column header validation (handles the
    duplicate ``Account`` header at indices 2 and 4; never uses ``DictReader``).
    Optional 10-column label-free header requires ``allow_label_free_header=True``.
  - Exact raw bank + account strings form operational graph identity via injective
    length-prefixed encoding ``ibm:{len(bank)}:{bank}:{account}`` (leading zeros
    preserved; ``("001", "000ABC")`` and ``("1", "000ABC")`` stay DISTINCT and are
    NEVER treated as a self-transfer). Derived ``from_bank_norm`` / ``to_bank_norm``
    (``raw.lstrip("0") or "0"``) are kept purely as informational historical metadata
    matching ``phase_e_runner.py`` and must NEVER be mixed with operational graph IDs.
  - Preserves exact raw decimal amount strings, exact non-scientific Decimal strings,
    and original currency names (never converts to INR, never sums across currencies).
  - Explicit gates prevent silent assumptions:
      * Naive ``YYYY/MM/DD HH:MM`` timestamps NEVER silently become UTC; callers
        must supply an explicit ``assumed_timezone`` to ``to_normalized_transfer_dict``
        (or ``IBMAdapter`` / ``iter_normalized_dicts``).
      * Integer ``paid_minor`` / ``received_minor`` stay ``None`` unless callers
        explicitly supply ``currency_scale_map``; rounding loss and ``BIGINT``
        overflow are rejected loudly.
  - Deterministic, label-free ``transfer_id = "ibm-tx-" + sha256(canonical_json)[:24]``
    derived strictly from raw operational fields (never ``Is Laundering``).
    ``source_row_id`` stays ``"hi-small-row:{line_no}"`` (1-indexed CSV line number).
  - Streaming single-pass batching with configurable ``batch_size`` and compact
    16-byte BLAKE2b digest deduplication (when ``deduplicate=True``).
  - Strict label isolation: ``Is Laundering`` is never attached to
    ``IBMTransferRecord``, model-safe dicts, ``NormalizedTransfer`` dicts, or
    summaries. Separate evaluation-only helpers: ``extract_ibm_labels_sidecar``
    (requires explicit ``date_start``/``date_end``) and ``iter_evaluation_labels``
    (requires ``acknowledge_evaluation_only=True``).
"""
from __future__ import annotations

import csv
import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import datetime, tzinfo
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Literal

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
EXPECTED_TRANS_LABEL_FREE_HEADER: tuple[str, ...] = EXPECTED_TRANS_HEADER[:10]
EXPECTED_ACCOUNTS_HEADER: tuple[str, ...] = (
    "Bank Name",
    "Bank ID",
    "Account Number",
    "Entity ID",
    "Entity Name",
)

NAIVE_TS_RE_FMT = "YYYY/MM/DD HH:MM"
NAIVE_TZ_BASIS = "naive_dataset_clock_unknown_tz"
ACCOUNT_ID_SCHEME = "ibm_exact_length_prefixed_v1"
HISTORICAL_BANK_NORM_SCHEME = "phase_e_lstrip_zero_v1"
ADAPTER_SCHEMA_VERSION = "ibm-adapter-v2"
MAX_BIGINT = 9_223_372_036_854_775_807
DEFAULT_BATCH_SIZE = 1000
DEFAULT_MAX_REPORTED_ERRORS = 100

InvalidRowMode = Literal["raise", "collect"]

# Canonical positional column indices (never DictReader on duplicate 'Account').
IDX_TIMESTAMP = 0
IDX_FROM_BANK = 1
IDX_FROM_ACCOUNT = 2
IDX_TO_BANK = 3
IDX_TO_ACCOUNT = 4
IDX_AMOUNT_RECEIVED = 5
IDX_RECEIVING_CURRENCY = 6
IDX_AMOUNT_PAID = 7
IDX_PAYMENT_CURRENCY = 8
IDX_PAYMENT_FORMAT = 9
IDX_IS_LAUNDERING = 10


class IBMAdapterError(ValueError):
    """Raised on malformed HI-Small inputs, missing files, or unresolved schema assumptions."""


class LabelIsolationError(IBMAdapterError):
    """Raised when evaluation-only label access is attempted without explicit acknowledgement."""


def normalize_bank_id(raw_bank_id: str) -> str:
    """Historical Phase E bank-ID helper (strips leading zeros, preserving ``'0'``).

    WARNING: Do NOT use for operational graph identity, deduplication, or
    ``is_self_transfer``. SRS ``IN-03`` requires exact raw bank + account identity
    via ``encode_ibm_account_id(bank_raw, account_raw)``. Never combine evidence
    across ``ACCOUNT_ID_SCHEME`` and ``HISTORICAL_BANK_NORM_SCHEME``.
    """
    if not raw_bank_id or raw_bank_id.strip() == "":
        raise IBMAdapterError("Bank ID cannot be blank")
    if raw_bank_id != raw_bank_id.strip():
        raise IBMAdapterError(f"Bank ID contains leading/trailing whitespace: {raw_bank_id!r}")
    stripped = raw_bank_id.lstrip("0")
    return stripped if stripped != "" else "0"


def encode_ibm_account_id(bank_raw: str, account_raw: str) -> str:
    """Build an injective, collision-proof operational account key preserving leading zeros.

    Format: ``ibm:{len(bank_raw)}:{bank_raw}:{account_raw}``
    Examples:
        ("001", "000ABC") -> "ibm:3:001:000ABC"
        ("1", "000ABC")   -> "ibm:1:1:000ABC"
        ("01:0", "0123")  -> "ibm:4:01:0:0123"
        ("01", "0:0123")  -> "ibm:2:01:0:0123"
    """
    return f"ibm:{len(bank_raw)}:{bank_raw}:{account_raw}"


def parse_ibm_account_id(account_key: str) -> tuple[str, str]:
    """Inverse of ``encode_ibm_account_id``; returns ``(bank_raw, account_raw)`` verbatim."""
    prefix = "ibm:"
    if not account_key.startswith(prefix):
        raise ValueError(f"Not an encoded IBM account key: {account_key!r}")
    rest = account_key[len(prefix) :]
    sep = rest.find(":")
    if sep <= 0:
        raise ValueError(f"Malformed IBM account key length prefix: {account_key!r}")
    bank_len_str = rest[:sep]
    if not bank_len_str.isdigit():
        raise ValueError(f"Malformed IBM account key bank length: {account_key!r}")
    bank_len = int(bank_len_str)
    payload = rest[sep + 1 :]
    if len(payload) <= bank_len or payload[bank_len] != ":":
        raise ValueError(f"Malformed IBM account key payload: {account_key!r}")
    return payload[:bank_len], payload[bank_len + 1 :]


@dataclass(frozen=True)
class IBMRowError:
    """Structured row-level exclusion error safe to expose to API/logs."""

    row: int
    field: str | None
    code: str
    message: str


@dataclass(frozen=True)
class CurrencyTotals:
    """Per-currency aggregate without any FX conversion or cross-currency summing."""

    row_count: int
    exact_decimal_sum: str


@dataclass(frozen=True)
class IBMTransferRecord:
    """Label-free normalized HI-Small transaction record (NO ``Is Laundering`` / label field)."""

    source_row_id: str
    source_row_number: int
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
    paid_decimal: str
    paid_currency: str
    received_amount_raw: str
    received_decimal: str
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
            "source_row_number": self.source_row_number,
            "transfer_id": self.transfer_id,
            "account_id_scheme": ACCOUNT_ID_SCHEME,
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
            "paid_decimal": self.paid_decimal,
            "paid_currency": self.paid_currency,
            "paid_currency_scale": self.paid_currency_scale,
            "paid_minor": self.paid_minor,
            "received_amount_raw": self.received_amount_raw,
            "received_decimal": self.received_decimal,
            "received_currency": self.received_currency,
            "received_currency_scale": self.received_currency_scale,
            "received_minor": self.received_minor,
            "payment_format": self.payment_format,
        }


@dataclass(frozen=True)
class IBMBatchResult:
    """One streamed batch of validated, label-free IBM transfer records."""

    batch_index: int
    records: tuple[IBMTransferRecord, ...]
    assumed_timezone: tzinfo | None = None

    def to_normalized_transfer_dicts(
        self,
        *,
        assumed_timezone: tzinfo | None = None,
    ) -> list[dict[str, Any]]:
        tz = assumed_timezone if assumed_timezone is not None else self.assumed_timezone
        return [to_normalized_transfer_dict(record, assumed_timezone=tz) for record in self.records]


@dataclass(frozen=True)
class IBMLabelRecord:
    """Evaluation-only label record strictly isolated from operational transfers."""

    source_row_id: str
    source_row_number: int
    transfer_id: str | None
    is_laundering: bool | None
    is_laundering_raw: str
    is_evaluation_only: bool = True


@dataclass(frozen=True)
class IBMIngestionSummary:
    """Aggregate label-free ingestion accounting and provenance metadata.

    Row accounting invariant:
        received_rows == valid_rows + duplicate_rows + rejected_rows
        accepted_rows == valid_rows == rows_in_window
        rows_skipped_outside_window == rejection_reasons.get("outside_window", 0)
    """

    source_file: str
    file_sha256: str | None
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
    source: str = "ibm_amlworld"
    schema_version: str = ADAPTER_SCHEMA_VERSION
    release: str = "unspecified"
    file_size_bytes: int = 0
    account_id_scheme: str = ACCOUNT_ID_SCHEME
    label_column_present: bool = True
    batch_size: int | None = None
    batches_emitted: int = 0
    received_rows: int = 0
    valid_rows: int = 0
    duplicate_rows: int = 0
    rejected_rows: int = 0
    accepted_rows: int = 0
    paid_differs_from_received_rows: int = 0
    rejection_reasons: dict[str, int] | None = None
    exclusion_reasons: dict[str, int] | None = None
    paid_by_currency: dict[str, CurrencyTotals] | None = None
    received_by_currency: dict[str, CurrencyTotals] | None = None
    warnings: tuple[str, ...] = ()
    errors: tuple[IBMRowError, ...] = ()
    total_error_count: int = 0
    errors_truncated: bool = False

    def to_ingestion_counts_dict(self, *, persisted_rows: int = 0) -> dict[str, int]:
        """Return a dict matching ``api.shared.models.IngestionCounts``."""
        if persisted_rows < 0 or persisted_rows > self.valid_rows:
            raise ValueError(
                f"persisted_rows ({persisted_rows}) must be between 0 and valid_rows ({self.valid_rows})."
            )
        return {
            "received_rows": self.received_rows,
            "valid_rows": self.valid_rows,
            "duplicate_rows": self.duplicate_rows,
            "rejected_rows": self.rejected_rows,
            "persisted_rows": persisted_rows,
            "accepted_rows": persisted_rows,
        }

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _is_iso_date(value: str | None, name: str) -> str | None:
    if value is None:
        return None
    if len(value) != 10 or value[4] != "-" or value[7] != "-":
        raise IBMAdapterError(f"{name} must be YYYY-MM-DD, got {value!r}")
    if not (value[0:4].isdigit() and value[5:7].isdigit() and value[8:10].isdigit()):
        raise IBMAdapterError(f"{name} must be YYYY-MM-DD, got {value!r}")
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError as exc:
        raise IBMAdapterError(f"{name} must be a valid calendar date (YYYY-MM-DD), got {value!r}") from exc
    return value


def _validate_naive_timestamp(ts_raw: str, line_no: int) -> tuple[str, str]:
    """Validate naive ``YYYY/MM/DD HH:MM`` string; return ``(date_iso, naive_iso)``. Never assigns UTC."""
    valid_shape = (
        len(ts_raw) == 16
        and ts_raw[4] == "/"
        and ts_raw[7] == "/"
        and ts_raw[10] == " "
        and ts_raw[13] == ":"
        and ts_raw[0:4].isdigit()
        and ts_raw[5:7].isdigit()
        and ts_raw[8:10].isdigit()
        and ts_raw[11:13].isdigit()
        and ts_raw[14:16].isdigit()
    )
    if not valid_shape:
        raise IBMAdapterError(
            f"Row {line_no}: invalid timestamp format (expected {NAIVE_TS_RE_FMT} naive): {ts_raw!r}"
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


def _scale_to_minor(
    dec: Decimal,
    raw: str,
    currency: str,
    scale: int,
    line_no: int,
    field_name: str,
) -> int:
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


def _validate_non_empty(value: str, field_name: str, line_no: int) -> str:
    if not value or value.strip() == "":
        raise IBMAdapterError(f"Row {line_no}: {field_name} cannot be blank")
    if value != value.strip():
        raise IBMAdapterError(f"Row {line_no}: {field_name} has leading/trailing whitespace: {value!r}")
    return value


def _sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_header(
    header: list[str] | None,
    path: Path,
    *,
    allow_label_free_header: bool = False,
) -> bool:
    """Validate positional header; returns ``True`` if ``Is Laundering`` column is present."""
    if header is None:
        raise IBMAdapterError(f"{path.name}: CSV file is empty or missing header")
    hdr = tuple(header)
    if hdr == EXPECTED_TRANS_HEADER:
        return True
    if allow_label_free_header and hdr == EXPECTED_TRANS_LABEL_FREE_HEADER:
        return False
    expected_msg = (
        f"positional HI-Small 11-column header {EXPECTED_TRANS_HEADER!r}"
        if not allow_label_free_header
        else f"11-column header {EXPECTED_TRANS_HEADER!r} or 10-column label-free header {EXPECTED_TRANS_LABEL_FREE_HEADER!r}"
    )
    raise IBMAdapterError(f"{path.name}: unexpected header (expected {expected_msg}), got {header!r}")


def _canonical_content_signature(
    *,
    timestamp_naive_iso: str,
    from_bank_raw: str,
    from_account_raw: str,
    to_bank_raw: str,
    to_account_raw: str,
    paid_decimal: str,
    paid_currency: str,
    received_decimal: str,
    received_currency: str,
    payment_format: str,
) -> tuple[str, bytes]:
    """Return ``(transfer_id, dedup_digest)`` strictly from raw label-free operational fields."""
    payload = json.dumps(
        [
            ACCOUNT_ID_SCHEME,
            timestamp_naive_iso,
            from_bank_raw,
            from_account_raw,
            to_bank_raw,
            to_account_raw,
            paid_decimal,
            paid_currency,
            received_decimal,
            received_currency,
            payment_format,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    transfer_id = f"ibm-tx-{hashlib.sha256(payload).hexdigest()[:24]}"
    dedup_digest = hashlib.blake2b(payload, digest_size=16).digest()
    return transfer_id, dedup_digest


def _classify_error_code(message: str) -> tuple[str | None, str]:
    if "expected 11 columns" in message or "expected 10 columns" in message:
        return "row", "malformed_row"
    if "invalid timestamp format" in message or "invalid calendar timestamp" in message:
        return "Timestamp", "invalid_timestamp"
    if "non-numeric" in message:
        return None, "non_numeric_amount"
    if "finite and > 0" in message:
        return None, "non_positive_amount"
    if "cannot be represented exactly" in message:
        return None, "currency_scale_loss"
    if "out of valid BIGINT range" in message:
        return None, "amount_exceeds_bigint"
    if "unexpected Is Laundering" in message:
        return "Is Laundering", "invalid_label_domain"
    if "cannot be blank" in message or "blank or whitespace-padded" in message:
        return None, "missing_field"
    if "whitespace" in message:
        return None, "whitespace_padded_field"
    return None, "invalid_row"


def _normalize_trans_row(
    row: list[str],
    line_no: int,
    *,
    expected_width: int,
    label_present: bool,
    d_start: str | None,
    d_end: str | None,
    currency_scale_map: dict[str, int] | None,
) -> tuple[IBMTransferRecord | None, bytes | None, Decimal | None, Decimal | None, str | None]:
    """Single shared per-row normalization helper used by ALL window and batch loaders.

    Returns ``(record, dedup_digest, paid_dec, recv_dec, skip_reason)``.
    - Raises ``IBMAdapterError`` on malformed/invalid rows.
    - Returns ``skip_reason="outside_window"`` when valid timestamp falls outside
      ``[d_start, d_end]``.
    - Validates label domain when present and immediately discards ``Is Laundering``.
    """
    if len(row) != expected_width:
        raise IBMAdapterError(f"Row {line_no}: expected {expected_width} columns, got {len(row)}")

    ts_raw = row[IDX_TIMESTAMP]
    date_iso, naive_iso = _validate_naive_timestamp(ts_raw, line_no)
    if (d_start is not None and date_iso < d_start) or (d_end is not None and date_iso > d_end):
        return None, None, None, None, "outside_window"

    from_bank_raw = _validate_non_empty(row[IDX_FROM_BANK], "From Bank", line_no)
    from_acct_raw = _validate_non_empty(row[IDX_FROM_ACCOUNT], "From Account", line_no)
    to_bank_raw = _validate_non_empty(row[IDX_TO_BANK], "To Bank", line_no)
    to_acct_raw = _validate_non_empty(row[IDX_TO_ACCOUNT], "To Account", line_no)
    recv_amt_raw = row[IDX_AMOUNT_RECEIVED]
    recv_curr = _validate_non_empty(row[IDX_RECEIVING_CURRENCY], "Receiving Currency", line_no)
    paid_amt_raw = row[IDX_AMOUNT_PAID]
    paid_curr = _validate_non_empty(row[IDX_PAYMENT_CURRENCY], "Payment Currency", line_no)
    pay_fmt = _validate_non_empty(row[IDX_PAYMENT_FORMAT], "Payment Format", line_no)

    if label_present:
        # Validate label field exists & has valid binary domain, then DROP it immediately.
        label_raw = row[IDX_IS_LAUNDERING]
        if label_raw not in ("0", "1"):
            raise IBMAdapterError(f"Row {line_no}: unexpected Is Laundering value {label_raw!r}")

    recv_dec = _validate_positive_decimal(recv_amt_raw, "Amount Received", line_no)
    paid_dec = _validate_positive_decimal(paid_amt_raw, "Amount Paid", line_no)

    # Derived Phase E bank normalization kept strictly informational.
    from_bank_norm = normalize_bank_id(from_bank_raw)
    to_bank_norm = normalize_bank_id(to_bank_raw)

    # Operational graph identity preserves EXACT raw bank + raw account (leading zeros intact).
    sender_id = encode_ibm_account_id(from_bank_raw, from_acct_raw)
    receiver_id = encode_ibm_account_id(to_bank_raw, to_acct_raw)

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

    paid_decimal = format(paid_dec, "f")
    recv_decimal = format(recv_dec, "f")
    transfer_id, dedup_digest = _canonical_content_signature(
        timestamp_naive_iso=naive_iso,
        from_bank_raw=from_bank_raw,
        from_account_raw=from_acct_raw,
        to_bank_raw=to_bank_raw,
        to_account_raw=to_acct_raw,
        paid_decimal=paid_decimal,
        paid_currency=paid_curr,
        received_decimal=recv_decimal,
        received_currency=recv_curr,
        payment_format=pay_fmt,
    )

    row_id = f"hi-small-row:{line_no}"
    record = IBMTransferRecord(
        source_row_id=row_id,
        source_row_number=line_no,
        transfer_id=transfer_id,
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
        paid_decimal=paid_decimal,
        paid_currency=paid_curr,
        received_amount_raw=recv_amt_raw,
        received_decimal=recv_decimal,
        received_currency=recv_curr,
        payment_format=pay_fmt,
        paid_currency_scale=paid_scale,
        received_currency_scale=recv_scale,
        paid_minor=paid_minor,
        received_minor=recv_minor,
    )
    return record, dedup_digest, paid_dec, recv_dec, None


def _stream_ibm_file(
    trans_csv: str | Path,
    *,
    batch_size: int | None,
    date_start: str | None = None,
    date_end: str | None = None,
    currency_scale_map: dict[str, int] | None = None,
    assumed_timezone: tzinfo | None = None,
    deduplicate: bool = False,
    on_invalid_row: InvalidRowMode = "raise",
    release: str = "unspecified",
    max_reported_errors: int = DEFAULT_MAX_REPORTED_ERRORS,
    compute_sha256: bool = True,
    allow_label_free_header: bool = False,
    summary_out: list[IBMIngestionSummary] | None = None,
) -> Iterator[IBMBatchResult]:
    """Single-pass streaming core powering BOTH window and batch loaders."""
    if on_invalid_row not in ("raise", "collect"):
        raise ValueError(f"on_invalid_row must be 'raise' or 'collect', got {on_invalid_row!r}")
    if batch_size is not None and (
        isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size <= 0
    ):
        raise ValueError(f"batch_size must be a positive integer or None, got {batch_size!r}")
    if (
        isinstance(max_reported_errors, bool)
        or not isinstance(max_reported_errors, int)
        or max_reported_errors < 0
    ):
        raise ValueError(
            f"max_reported_errors must be a non-negative integer, got {max_reported_errors!r}"
        )

    path = Path(trans_csv)
    if not path.is_file():
        raise FileNotFoundError(f"HI-Small transactions CSV not found: {path}")

    d_start = _is_iso_date(date_start, "date_start")
    d_end = _is_iso_date(date_end, "date_end")
    if d_start is not None and d_end is not None and d_start > d_end:
        raise IBMAdapterError(f"date_start ({d_start}) cannot be after date_end ({d_end})")

    file_size = path.stat().st_size
    file_sha256 = _sha256_file(path) if compute_sha256 else None

    received_rows = 0
    valid_rows = 0
    duplicate_rows = 0
    rejected_rows = 0
    rows_skipped_outside_window = 0
    self_transfer_rows = 0
    cross_currency_rows = 0
    paid_differs_from_received_rows = 0
    batches_emitted = 0

    currencies_seen: set[str] = set()
    formats_seen: set[str] = set()
    ts_min: str | None = None
    ts_max: str | None = None
    rejection_reasons: Counter[str] = Counter()
    paid_counts: Counter[str] = Counter()
    paid_sums: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    recv_counts: Counter[str] = Counter()
    recv_sums: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    errors: list[IBMRowError] = []
    total_error_count = 0
    warnings: list[str] = []
    seen_signatures: set[bytes] = set()
    batch: list[IBMTransferRecord] = []
    label_present = True

    def _record_error(err: IBMRowError) -> None:
        nonlocal total_error_count
        total_error_count += 1
        if len(errors) < max_reported_errors:
            errors.append(err)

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
        label_present = _validate_header(
            header,
            path,
            allow_label_free_header=allow_label_free_header,
        )
        assert header is not None
        expected_width = len(header)

        while True:
            line_no = reader.line_num + 1
            try:
                row = next(reader)
            except StopIteration:
                break
            except csv.Error as exc:
                if on_invalid_row == "raise":
                    raise IBMAdapterError(f"Row {line_no}: malformed CSV row: {exc}") from exc
                received_rows += 1
                rejected_rows += 1
                rejection_reasons["malformed_csv"] += 1
                _record_error(IBMRowError(row=line_no, field="row", code="malformed_csv", message=str(exc)))
                continue

            if row == []:
                if on_invalid_row == "raise":
                    raise IBMAdapterError(f"Row {line_no}: unexpected blank line in HI-Small CSV")
                warnings.append(f"Row {line_no}: skipped blank line.")
                continue

            received_rows += 1
            try:
                record, dedup_digest, paid_dec, recv_dec, skip_reason = _normalize_trans_row(
                    row,
                    line_no,
                    expected_width=expected_width,
                    label_present=label_present,
                    d_start=d_start,
                    d_end=d_end,
                    currency_scale_map=currency_scale_map,
                )
            except IBMAdapterError as exc:
                if on_invalid_row == "raise":
                    raise
                field_name, err_code = _classify_error_code(str(exc))
                rejected_rows += 1
                rejection_reasons[err_code] += 1
                _record_error(IBMRowError(row=line_no, field=field_name, code=err_code, message=str(exc)))
                continue

            if skip_reason == "outside_window":
                rows_skipped_outside_window += 1
                rejected_rows += 1
                rejection_reasons["outside_window"] += 1
                continue

            assert record is not None and dedup_digest is not None
            assert paid_dec is not None and recv_dec is not None

            if deduplicate:
                if dedup_digest in seen_signatures:
                    duplicate_rows += 1
                    continue
                seen_signatures.add(dedup_digest)

            valid_rows += 1
            if record.is_self_transfer:
                self_transfer_rows += 1
            if record.paid_currency != record.received_currency:
                cross_currency_rows += 1
            if record.paid_currency != record.received_currency or paid_dec != recv_dec:
                paid_differs_from_received_rows += 1

            currencies_seen.add(record.paid_currency)
            currencies_seen.add(record.received_currency)
            formats_seen.add(record.payment_format)
            paid_counts[record.paid_currency] += 1
            paid_sums[record.paid_currency] += paid_dec
            recv_counts[record.received_currency] += 1
            recv_sums[record.received_currency] += recv_dec
            if ts_min is None or record.timestamp_raw < ts_min:
                ts_min = record.timestamp_raw
            if ts_max is None or record.timestamp_raw > ts_max:
                ts_max = record.timestamp_raw

            batch.append(record)
            if batch_size is not None and len(batch) >= batch_size:
                yield IBMBatchResult(
                    batch_index=batches_emitted,
                    records=tuple(batch),
                    assumed_timezone=assumed_timezone,
                )
                batches_emitted += 1
                batch = []

    if batch:
        yield IBMBatchResult(
            batch_index=batches_emitted,
            records=tuple(batch),
            assumed_timezone=assumed_timezone,
        )
        batches_emitted += 1

    assumptions = [
        "Timestamps in HI-Small_Trans.csv are naive (no timezone offset); UTC is NOT assumed implicitly.",
        "Duplicate 'Account' headers at positions 2 and 4 are loaded strictly positionally.",
        f"Operational account IDs preserve exact raw bank + account leading zeros via {ACCOUNT_ID_SCHEME} "
        "(ibm:{len(bank)}:{bank}:{account}); derived from_bank_norm/to_bank_norm are informational only.",
        "All currencies preserved verbatim (non-INR rows kept; no FX conversion or cross-currency sums).",
        "Transfer IDs are deterministic label-free content hashes (excluding Is Laundering).",
    ]
    if label_present:
        assumptions.append(
            "Is Laundering label column is validated for binary domain and stripped from all operational outputs."
        )
    else:
        warnings.append("Input CSV uses the 10-column label-free header (no Is Laundering column).")
    if currency_scale_map is None:
        assumptions.append(
            "No currency_scale_map supplied; paid_minor and received_minor left as None to avoid guessing scales."
        )
    if file_sha256 is None:
        warnings.append("SHA-256 hashing skipped.")
    if cross_currency_rows > 0:
        warnings.append(
            f"{cross_currency_rows} accepted row(s) involve differing paid/received currencies; no FX conversion performed."
        )

    exclusion_reasons: dict[str, int] = dict(sorted(rejection_reasons.items()))
    if duplicate_rows > 0:
        exclusion_reasons["duplicate_row"] = duplicate_rows

    assert received_rows == valid_rows + duplicate_rows + rejected_rows

    summary = IBMIngestionSummary(
        source_file=path.name,
        file_sha256=file_sha256,
        date_start=d_start,
        date_end=d_end,
        rows_in_window=valid_rows,
        rows_skipped_outside_window=rows_skipped_outside_window,
        self_transfer_rows=self_transfer_rows,
        non_self_transfer_rows=valid_rows - self_transfer_rows,
        cross_currency_rows=cross_currency_rows,
        currencies_seen=tuple(sorted(currencies_seen)),
        payment_formats_seen=tuple(sorted(formats_seen)),
        timestamp_min_naive=ts_min,
        timestamp_max_naive=ts_max,
        timezone_basis=NAIVE_TZ_BASIS,
        labels_stripped=True,
        assumptions=tuple(assumptions),
        source="ibm_amlworld",
        schema_version=ADAPTER_SCHEMA_VERSION,
        release=release,
        file_size_bytes=file_size,
        account_id_scheme=ACCOUNT_ID_SCHEME,
        label_column_present=label_present,
        batch_size=batch_size,
        batches_emitted=batches_emitted,
        received_rows=received_rows,
        valid_rows=valid_rows,
        duplicate_rows=duplicate_rows,
        rejected_rows=rejected_rows,
        accepted_rows=valid_rows,
        paid_differs_from_received_rows=paid_differs_from_received_rows,
        rejection_reasons=dict(sorted(rejection_reasons.items())),
        exclusion_reasons=exclusion_reasons,
        paid_by_currency={
            curr: CurrencyTotals(
                row_count=paid_counts[curr],
                exact_decimal_sum=format(paid_sums[curr], "f"),
            )
            for curr in sorted(paid_counts)
        },
        received_by_currency={
            curr: CurrencyTotals(
                row_count=recv_counts[curr],
                exact_decimal_sum=format(recv_sums[curr], "f"),
            )
            for curr in sorted(recv_counts)
        },
        warnings=tuple(warnings),
        errors=tuple(errors),
        total_error_count=total_error_count,
        errors_truncated=total_error_count > len(errors),
    )
    if summary_out is not None:
        summary_out.append(summary)


def iter_ibm_transfers(
    trans_csv: str | Path,
    *,
    date_start: str | None = None,
    date_end: str | None = None,
    currency_scale_map: dict[str, int] | None = None,
    deduplicate: bool = False,
    on_invalid_row: InvalidRowMode = "raise",
    allow_label_free_header: bool = False,
) -> Iterator[IBMTransferRecord]:
    """Stream label-free ``IBMTransferRecord`` rows from ``HI-Small_Trans.csv`` positionally."""
    for batch in _stream_ibm_file(
        trans_csv,
        batch_size=1,
        date_start=date_start,
        date_end=date_end,
        currency_scale_map=currency_scale_map,
        deduplicate=deduplicate,
        on_invalid_row=on_invalid_row,
        compute_sha256=False,
        allow_label_free_header=allow_label_free_header,
    ):
        yield from batch.records


def load_ibm_window(
    trans_csv: str | Path,
    *,
    date_start: str | None = None,
    date_end: str | None = None,
    currency_scale_map: dict[str, int] | None = None,
    deduplicate: bool = False,
    on_invalid_row: InvalidRowMode = "raise",
    release: str = "unspecified",
    allow_label_free_header: bool = False,
) -> tuple[list[IBMTransferRecord], IBMIngestionSummary]:
    """Load an approved date window in a single streaming pass with full summary accounting."""
    summaries: list[IBMIngestionSummary] = []
    records: list[IBMTransferRecord] = []
    for batch in _stream_ibm_file(
        trans_csv,
        batch_size=None,
        date_start=date_start,
        date_end=date_end,
        currency_scale_map=currency_scale_map,
        deduplicate=deduplicate,
        on_invalid_row=on_invalid_row,
        release=release,
        compute_sha256=True,
        allow_label_free_header=allow_label_free_header,
        summary_out=summaries,
    ):
        records.extend(batch.records)
    assert len(summaries) == 1
    return records, summaries[0]


class IBMAdapter:
    """Streaming batched IBM HI-Small adapter using the shared normalization helper."""

    def __init__(
        self,
        *,
        batch_size: int = DEFAULT_BATCH_SIZE,
        date_start: str | None = None,
        date_end: str | None = None,
        currency_scale_map: dict[str, int] | None = None,
        assumed_timezone: tzinfo | None = None,
        deduplicate: bool = True,
        on_invalid_row: InvalidRowMode = "collect",
        release: str = "unspecified",
        max_reported_errors: int = DEFAULT_MAX_REPORTED_ERRORS,
        compute_sha256: bool = True,
        allow_label_free_header: bool = False,
    ) -> None:
        if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size <= 0:
            raise ValueError(f"batch_size must be a positive integer, got {batch_size!r}")
        self.batch_size = batch_size
        self.date_start = date_start
        self.date_end = date_end
        self.currency_scale_map = currency_scale_map
        self.assumed_timezone = assumed_timezone
        self.deduplicate = deduplicate
        self.on_invalid_row = on_invalid_row
        self.release = release
        self.max_reported_errors = max_reported_errors
        self.compute_sha256 = compute_sha256
        self.allow_label_free_header = allow_label_free_header
        self._last_summary: IBMIngestionSummary | None = None

    @property
    def last_summary(self) -> IBMIngestionSummary | None:
        return self._last_summary

    def iter_batches(self, trans_csv: str | Path) -> Iterator[IBMBatchResult]:
        self._last_summary = None
        summaries: list[IBMIngestionSummary] = []
        yield from _stream_ibm_file(
            trans_csv,
            batch_size=self.batch_size,
            date_start=self.date_start,
            date_end=self.date_end,
            currency_scale_map=self.currency_scale_map,
            assumed_timezone=self.assumed_timezone,
            deduplicate=self.deduplicate,
            on_invalid_row=self.on_invalid_row,
            release=self.release,
            max_reported_errors=self.max_reported_errors,
            compute_sha256=self.compute_sha256,
            allow_label_free_header=self.allow_label_free_header,
            summary_out=summaries,
        )
        if summaries:
            self._last_summary = summaries[0]

    def iter_normalized_dicts(
        self,
        trans_csv: str | Path,
        *,
        assumed_timezone: tzinfo | None = None,
    ) -> Iterator[list[dict[str, Any]]]:
        tz = assumed_timezone if assumed_timezone is not None else self.assumed_timezone
        for batch in self.iter_batches(trans_csv):
            yield batch.to_normalized_transfer_dicts(assumed_timezone=tz)


def iter_ibm_batches(
    trans_csv: str | Path,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    date_start: str | None = None,
    date_end: str | None = None,
    currency_scale_map: dict[str, int] | None = None,
    assumed_timezone: tzinfo | None = None,
    deduplicate: bool = True,
    on_invalid_row: InvalidRowMode = "collect",
    release: str = "unspecified",
    max_reported_errors: int = DEFAULT_MAX_REPORTED_ERRORS,
    compute_sha256: bool = True,
    allow_label_free_header: bool = False,
    summary_out: list[IBMIngestionSummary] | None = None,
) -> Iterator[IBMBatchResult]:
    """Functional streaming batch interface; optionally appends final summary into ``summary_out``."""
    adapter = IBMAdapter(
        batch_size=batch_size,
        date_start=date_start,
        date_end=date_end,
        currency_scale_map=currency_scale_map,
        assumed_timezone=assumed_timezone,
        deduplicate=deduplicate,
        on_invalid_row=on_invalid_row,
        release=release,
        max_reported_errors=max_reported_errors,
        compute_sha256=compute_sha256,
        allow_label_free_header=allow_label_free_header,
    )
    yield from adapter.iter_batches(trans_csv)
    if summary_out is not None and adapter.last_summary is not None:
        summary_out.append(adapter.last_summary)


def load_ibm_batches(
    trans_csv: str | Path,
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
    date_start: str | None = None,
    date_end: str | None = None,
    currency_scale_map: dict[str, int] | None = None,
    assumed_timezone: tzinfo | None = None,
    deduplicate: bool = True,
    on_invalid_row: InvalidRowMode = "collect",
    release: str = "unspecified",
    max_reported_errors: int = DEFAULT_MAX_REPORTED_ERRORS,
    compute_sha256: bool = True,
    allow_label_free_header: bool = False,
) -> tuple[list[IBMBatchResult], IBMIngestionSummary]:
    """Convenience loader for small files/tests; prefer ``IBMAdapter.iter_batches`` for large CSVs."""
    adapter = IBMAdapter(
        batch_size=batch_size,
        date_start=date_start,
        date_end=date_end,
        currency_scale_map=currency_scale_map,
        assumed_timezone=assumed_timezone,
        deduplicate=deduplicate,
        on_invalid_row=on_invalid_row,
        release=release,
        max_reported_errors=max_reported_errors,
        compute_sha256=compute_sha256,
        allow_label_free_header=allow_label_free_header,
    )
    batches = list(adapter.iter_batches(trans_csv))
    assert adapter.last_summary is not None
    return batches, adapter.last_summary


def to_normalized_transfer_dict(
    record: IBMTransferRecord,
    *,
    assumed_timezone: tzinfo | None = None,
) -> dict[str, Any]:
    """Convert to the exact 16-field ``api.shared.models.NormalizedTransfer`` dict shape.

    Raises ``IBMAdapterError`` rather than silently pretending naive timestamps are UTC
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
        "available_at": aware_dt,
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
    """Evaluation-ONLY helper (Anuja): extract ``{source_row_id: 0|1}`` separately from transfer inputs.

    Requires explicit ``date_start`` and ``date_end`` so holdout windows (e.g. Sep 9+)
    are never accidentally read.
    """
    path = Path(trans_csv)
    d_start = _is_iso_date(date_start, "date_start")
    d_end = _is_iso_date(date_end, "date_end")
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
            date_iso, _ = _validate_naive_timestamp(row[IDX_TIMESTAMP], line_no)
            if d_start <= date_iso <= d_end:
                lbl = row[IDX_IS_LAUNDERING]
                if lbl not in ("0", "1"):
                    raise IBMAdapterError(f"Row {line_no}: unexpected label {lbl!r}")
                labels[f"hi-small-row:{line_no}"] = int(lbl)
    return labels


def iter_evaluation_labels(
    trans_csv: str | Path,
    *,
    acknowledge_evaluation_only: bool = False,
    date_start: str | None = None,
    date_end: str | None = None,
) -> Iterator[IBMLabelRecord]:
    """Strictly gated, evaluation-only streaming reader for ``Is Laundering``.

    NEVER call from operational ingestion, graph detection, or model feature extraction.
    """
    if acknowledge_evaluation_only is not True:
        raise LabelIsolationError(
            "Evaluation-only label export refused: pass acknowledge_evaluation_only=True "
            "only inside isolated evaluation tooling."
        )
    path = Path(trans_csv)
    if not path.is_file():
        raise FileNotFoundError(f"HI-Small transactions CSV not found: {path}")
    d_start = _is_iso_date(date_start, "date_start")
    d_end = _is_iso_date(date_end, "date_end")
    if d_start is not None and d_end is not None and d_start > d_end:
        raise IBMAdapterError(f"date_start ({d_start}) cannot be after date_end ({d_end})")

    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        _validate_header(next(reader, None), path)
        while True:
            line_no = reader.line_num + 1
            try:
                row = next(reader)
            except StopIteration:
                break
            except csv.Error:
                continue
            if row == []:
                continue

            row_id = f"hi-small-row:{line_no}"
            if len(row) != 11:
                yield IBMLabelRecord(
                    source_row_id=row_id,
                    source_row_number=line_no,
                    transfer_id=None,
                    is_laundering=None,
                    is_laundering_raw="",
                )
                continue

            label_raw = row[IDX_IS_LAUNDERING]
            label_bool: bool | None = True if label_raw == "1" else False if label_raw == "0" else None
            try:
                record, _, _, _, skip_reason = _normalize_trans_row(
                    row,
                    line_no,
                    expected_width=11,
                    label_present=True,
                    d_start=d_start,
                    d_end=d_end,
                    currency_scale_map=None,
                )
            except IBMAdapterError:
                yield IBMLabelRecord(
                    source_row_id=row_id,
                    source_row_number=line_no,
                    transfer_id=None,
                    is_laundering=label_bool,
                    is_laundering_raw=label_raw,
                )
                continue

            if skip_reason == "outside_window":
                continue
            assert record is not None
            yield IBMLabelRecord(
                source_row_id=row_id,
                source_row_number=line_no,
                transfer_id=record.transfer_id,
                is_laundering=label_bool,
                is_laundering_raw=label_raw,
            )
