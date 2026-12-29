"""Unit, edge-case, invariant, and benchmark tests for custom CSV ingestion."""

from __future__ import annotations

import hashlib
import inspect
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from api.app.ingestion import (
    CsvIngestorProtocol,
    InvalidCSVError,
    PayloadTooLargeError,
    normalize_utc_timestamp,
    parse_amount_paise,
    parse_custom_csv,
    sanitize_filename,
)
from api.shared import (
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
    MAX_BIGINT,
    MAX_REPORTED_ERRORS,
    MAX_UPLOAD_BYTES,
    SCHEMA_VERSION,
)

HEADER = "transfer_id,sender_id,receiver_id,occurred_at,amount_paise,currency,observed_at"
CONTRACTS_CSV = Path(__file__).resolve().parents[4] / "contracts" / "transfers.csv"


def _csv_bytes(*lines: str, newline: str = "\n", bom: bool = False) -> bytes:
    payload = newline.join(lines).encode("utf-8")
    return (b"\xef\xbb\xbf" + payload) if bom else payload


def _make_synthetic_csv(count: int) -> bytes:
    base = datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
    lines = [HEADER]
    for i in range(count):
        ts = (base + timedelta(seconds=i)).strftime("%Y-%m-%dT%H:%M:%SZ")
        lines.append(f"TX{i:06d},ACC{i % 500:04d},ACC{(i + 1) % 500:04d},{ts},{1000 + i},INR,{ts}")
    return "\n".join(lines).encode("utf-8")


def test_protocol_conformance_and_signature() -> None:
    assert isinstance(parse_custom_csv, CsvIngestorProtocol)
    parser_sig = inspect.signature(parse_custom_csv)
    proto_sig = inspect.signature(CsvIngestorProtocol.__call__)
    proto_params = list(proto_sig.parameters.values())[1:]  # skip self
    parser_params = list(parser_sig.parameters.values())

    assert [(p.name, p.kind, p.default) for p in parser_params] == [
        (p.name, p.kind, p.default) for p in proto_params
    ]


def test_contracts_transfers_csv_parses_cleanly() -> None:
    data = CONTRACTS_CSV.read_bytes()
    result = parse_custom_csv(data, filename="transfers.csv")

    assert result.ok is True
    assert result.source == "custom_csv"
    assert result.source_name == "transfers.csv"
    assert result.file_sha256 == hashlib.sha256(data).hexdigest()
    assert result.schema_version == SCHEMA_VERSION
    assert result.counts.received_rows == 8
    assert result.counts.valid_rows == 8
    assert result.counts.duplicate_rows == 0
    assert result.counts.rejected_rows == 0
    assert result.counts.persisted_rows == 0
    assert result.counts.accepted_rows == 0
    assert len(result.transfers) == 8
    assert result.errors == []
    assert result.total_error_count == 0
    assert result.errors_truncated is False
    assert result.window_start == datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc)
    assert result.window_end == datetime(2026, 1, 1, 9, 12, 0, tzinfo=timezone.utc)

    first = result.transfers[0]
    assert first.transfer_id == "T01"
    assert first.paid_minor == 250000
    assert first.received_minor == 250000
    assert first.paid_currency == "INR"
    assert first.received_currency == "INR"
    assert first.paid_currency_scale == INR_CURRENCY_SCALE
    assert first.received_currency_scale == INR_CURRENCY_SCALE
    assert first.paid_raw is None
    assert first.received_raw is None
    assert first.observed_at_assumed is False
    assert first.source_row_id == "row:2"


def test_leading_zero_ids_preserved_as_exact_str() -> None:
    data = _csv_bytes(
        HEADER,
        "00123,00001,00042,2026-01-01T09:00:00Z,500,INR,2026-01-01T09:00:00Z",
    )
    result = parse_custom_csv(data)
    assert result.ok is True
    tx = result.transfers[0]
    assert tx.transfer_id == "00123"
    assert tx.sender_id == "00001"
    assert tx.receiver_id == "00042"
    assert isinstance(tx.transfer_id, str)
    assert isinstance(tx.sender_id, str)
    assert isinstance(tx.receiver_id, str)


def test_utf8_bom_and_invalid_utf8_and_line_endings() -> None:
    for nl in ("\n", "\r\n", "\r"):
        data = _csv_bytes(
            HEADER,
            "T1,A,B,2026-01-01T09:00:00Z,100,INR,2026-01-01T09:00:00Z",
            "T2,B,C,2026-01-01T09:01:00Z,200,INR,2026-01-01T09:01:00Z",
            newline=nl,
            bom=True,
        )
        result = parse_custom_csv(data)
        assert result.ok is True
        assert result.file_sha256 == hashlib.sha256(data).hexdigest()
        assert result.counts.valid_rows == 2
        assert any("UTF-8 BOM" in msg for msg in result.assumptions)

    bad_utf8 = b"\xff\xfe\x00\x01"
    result_bad = parse_custom_csv(bad_utf8)
    assert result_bad.ok is False
    assert result_bad.transfers == []
    assert result_bad.errors[0].row is None
    assert result_bad.errors[0].code == ERR_INVALID_UTF8


@pytest.mark.parametrize(
    ("raw", "expected_code"),
    [
        (b"", ERR_EMPTY_FILE),
        (b"   \r\n\t\n  ", ERR_EMPTY_FILE),
        ((HEADER + "\n").encode("utf-8"), ERR_NO_VALID_TRANSFERS),
    ],
)
def test_empty_whitespace_and_header_only_csv(raw: bytes, expected_code: str) -> None:
    result = parse_custom_csv(raw)
    assert result.ok is False
    assert result.transfers == []
    assert result.counts.received_rows == 0
    assert result.counts.persisted_rows == 0
    assert result.counts.accepted_rows == 0
    assert result.errors[0].code == expected_code


def test_duplicate_headers_missing_columns_and_malformed_csv() -> None:
    dup_header = _csv_bytes(
        "transfer_id,sender_id,sender_id,receiver_id,occurred_at,amount_paise,currency",
        "T1,A,A,B,2026-01-01T09:00:00Z,100,INR",
    )
    res_dup = parse_custom_csv(dup_header)
    assert res_dup.ok is False
    assert res_dup.errors[0].code == ERR_DUPLICATE_HEADER
    assert res_dup.errors[0].row == 1

    dup_empty_header = _csv_bytes(
        "transfer_id,sender_id,receiver_id,occurred_at,amount_paise,currency,,",
        "T1,A,B,2026-01-01T09:00:00Z,100,INR,x,y",
    )
    res_dup_empty = parse_custom_csv(dup_empty_header)
    assert res_dup_empty.ok is False
    assert res_dup_empty.errors[0].code == ERR_DUPLICATE_HEADER

    missing_col = _csv_bytes(
        "transfer_id,sender_id,receiver_id,occurred_at,currency",
        "T1,A,B,2026-01-01T09:00:00Z,INR",
    )
    res_missing = parse_custom_csv(missing_col)
    assert res_missing.ok is False
    assert res_missing.errors[0].code == ERR_MISSING_REQUIRED_COLUMNS
    assert "amount_paise" in res_missing.errors[0].message

    # Case mismatch must NOT be silently normalized.
    wrong_case = _csv_bytes(
        "TRANSFER_ID,sender_id,receiver_id,occurred_at,amount_paise,currency",
        "T1,A,B,2026-01-01T09:00:00Z,100,INR",
    )
    res_case = parse_custom_csv(wrong_case)
    assert res_case.ok is False
    assert res_case.errors[0].code == ERR_MISSING_REQUIRED_COLUMNS
    assert "transfer_id" in res_case.errors[0].message

    # Malformed quote syntax (strict=True).
    bad_quote = _csv_bytes(
        HEADER,
        'T1,"unterminated,B,2026-01-01T09:00:00Z,100,INR,2026-01-01T09:00:00Z',
    )
    res_quote = parse_custom_csv(bad_quote)
    assert res_quote.ok is False
    assert res_quote.errors[0].code == ERR_MALFORMED_CSV

    # Wrong column count per row.
    bad_row = _csv_bytes(
        HEADER,
        "T1,A",
        "T2,A,B,2026-01-01T09:00:00Z,100,INR,2026-01-01T09:00:00Z,EXTRA",
    )
    res_row = parse_custom_csv(bad_row)
    assert res_row.ok is False
    assert res_row.counts.received_rows == 2
    assert res_row.counts.rejected_rows == 2
    assert [e.code for e in res_row.errors] == [ERR_MALFORMED_ROW, ERR_MALFORMED_ROW]
    assert [e.row for e in res_row.errors] == [2, 3]


def test_extra_columns_ignored_with_warning_and_not_persisted() -> None:
    data = _csv_bytes(
        f"{HEADER},label,is_mule",
        "T1,A,B,2026-01-01T09:00:00Z,1000,INR,2026-01-01T09:00:00Z,fraud,1",
    )
    result = parse_custom_csv(data)
    assert result.ok is True
    assert len(result.warnings) == 1
    assert "label" in result.warnings[0]
    assert "is_mule" in result.warnings[0]
    assert "fraud" not in result.warnings[0]

    dumped = result.transfers[0].model_dump()
    assert "label" not in dumped
    assert "is_mule" not in dumped
    assert "fraud" not in repr(result.transfers[0])


def test_observed_at_absent_column_and_blank_cell_defaults() -> None:
    absent_col = _csv_bytes(
        "transfer_id,sender_id,receiver_id,occurred_at,amount_paise,currency",
        "T1,A,B,2026-01-01T09:00:00Z,500,INR",
        "T2,B,C,2026-01-01T09:05:00Z,600,INR",
    )
    res_absent = parse_custom_csv(absent_col)
    assert res_absent.ok is True
    assert all(t.observed_at_assumed is True for t in res_absent.transfers)
    assert all(t.observed_at == t.occurred_at == t.available_at for t in res_absent.transfers)
    assert any("observed_at column absent" in a and "2 rows" in a for a in res_absent.assumptions)

    blank_cell = _csv_bytes(
        HEADER,
        "T1,A,B,2026-01-01T09:00:00Z,500,INR,",
        "T2,B,C,2026-01-01T09:05:00Z,600,INR,2026-01-01T09:10:00Z",
    )
    res_blank = parse_custom_csv(blank_cell)
    assert res_blank.ok is True
    t1, t2 = res_blank.transfers
    assert t1.observed_at_assumed is True
    assert t1.observed_at == t1.occurred_at
    assert t1.available_at == t1.occurred_at
    assert t2.observed_at_assumed is False
    assert t2.observed_at == datetime(2026, 1, 1, 9, 10, 0, tzinfo=timezone.utc)
    assert t2.available_at == t2.observed_at
    assert any("1 rows" in a for a in res_blank.assumptions)


def test_timezone_normalization_and_rejected_timestamps() -> None:
    data = _csv_bytes(
        HEADER,
        "T1,A,B,2026-01-01T14:30:00+05:30,100,INR,2026-01-01T05:00:00-04:00",
        "T2,B,C,2026-01-01T09:00:00Z,200,INR,2026-01-01T09:15:00Z",
    )
    result = parse_custom_csv(data)
    assert result.ok is True
    assert result.transfers[0].occurred_at == datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc)
    assert result.transfers[0].observed_at == datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc)
    assert result.transfers[1].available_at == datetime(2026, 1, 1, 9, 15, 0, tzinfo=timezone.utc)

    bad_ts = _csv_bytes(
        HEADER,
        "T1,A,B,2026-01-01T09:00:00,100,INR,2026-01-01T09:00:00Z",
        "T2,A,B,2026-01-01,100,INR,2026-01-01T09:00:00Z",
        "T3,A,B,not-a-date,100,INR,2026-01-01T09:00:00Z",
        "T4,A,B,2026-01-01T09:05:00Z,100,INR,2026-01-01T09:00:00Z",
    )
    res_bad = parse_custom_csv(bad_ts)
    assert res_bad.ok is False
    assert [e.code for e in res_bad.errors] == [
        ERR_AMBIGUOUS_TIMESTAMP,
        ERR_INVALID_TIMESTAMP,
        ERR_INVALID_TIMESTAMP,
        ERR_OBSERVED_BEFORE_OCCURRED,
    ]
    assert [e.row for e in res_bad.errors] == [2, 3, 4, 5]

    assert normalize_utc_timestamp("2026-01-01 09:00:00+00:00") == datetime(
        2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc
    )
    with pytest.raises(InvalidCSVError) as exc_naive:
        normalize_utc_timestamp("2026-01-01T09:00:00")
    assert exc_naive.value.code == ERR_AMBIGUOUS_TIMESTAMP


@pytest.mark.parametrize(
    ("raw_amount", "expected_code"),
    [
        ("0", ERR_INVALID_AMOUNT),
        ("00", ERR_INVALID_AMOUNT),
        ("-100", ERR_INVALID_AMOUNT),
        ("+100", ERR_INVALID_AMOUNT),
        ("100.00", ERR_INVALID_AMOUNT),
        ("100.5", ERR_INVALID_AMOUNT),
        ("1,000", ERR_INVALID_AMOUNT),
        ("1e5", ERR_INVALID_AMOUNT),
        ("abc", ERR_INVALID_AMOUNT),
        ("100\n", ERR_INVALID_AMOUNT),
        ("", ERR_MISSING_FIELD),
        ("   ", ERR_MISSING_FIELD),
        (str(MAX_BIGINT + 1), ERR_INVALID_AMOUNT),
    ],
)
def test_invalid_amounts_rejected(raw_amount: str, expected_code: str) -> None:
    quoted = f'"{raw_amount}"' if "\n" in raw_amount or "," in raw_amount else raw_amount
    data = _csv_bytes(
        HEADER,
        f"T1,A,B,2026-01-01T09:00:00Z,{quoted},INR,2026-01-01T09:00:00Z",
    )
    result = parse_custom_csv(data)
    assert result.ok is False
    assert result.errors[0].code == expected_code
    assert result.errors[0].field == "amount_paise"


def test_amount_boundaries_and_boolean_rejected() -> None:
    data = _csv_bytes(
        HEADER,
        "T1,A,B,2026-01-01T09:00:00Z,1,INR,2026-01-01T09:00:00Z",
        f"T2,A,B,2026-01-01T09:01:00Z,{MAX_BIGINT},INR,2026-01-01T09:01:00Z",
    )
    result = parse_custom_csv(data)
    assert result.ok is True
    assert result.transfers[0].paid_minor == 1
    assert result.transfers[1].paid_minor == MAX_BIGINT
    assert type(result.transfers[0].paid_minor) is int

    with pytest.raises(InvalidCSVError):
        parse_amount_paise(True)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("currency", "expected_code"),
    [
        ("USD", ERR_UNSUPPORTED_CURRENCY),
        ("EUR", ERR_UNSUPPORTED_CURRENCY),
        ("inr", ERR_UNSUPPORTED_CURRENCY),
        ("", ERR_MISSING_FIELD),
        ("  ", ERR_MISSING_FIELD),
    ],
)
def test_invalid_currencies_rejected_without_conversion(currency: str, expected_code: str) -> None:
    data = _csv_bytes(
        HEADER,
        f"T1,A,B,2026-01-01T09:00:00Z,1000, {currency} ,2026-01-01T09:00:00Z",
    )
    result = parse_custom_csv(data)
    assert result.ok is False
    assert result.errors[0].code == expected_code
    assert result.errors[0].field == "currency"


def test_duplicates_conflicts_and_distinct_transfer_ids() -> None:
    # Exact duplicate collapses cleanly without doubling money.
    dup_ok = _csv_bytes(
        HEADER,
        "T1,A,B,2026-01-01T09:00:00Z,1000,INR,2026-01-01T09:00:00Z",
        "T1,A,B,2026-01-01T14:30:00+05:30,1000,INR,2026-01-01T09:00:00Z",
        # Distinct transfer_id with identical sender, receiver, amount, and time:
        "T2,A,B,2026-01-01T09:00:00Z,1000,INR,2026-01-01T09:00:00Z",
    )
    res_ok = parse_custom_csv(dup_ok)
    assert res_ok.ok is True
    assert res_ok.counts.received_rows == 3
    assert res_ok.counts.valid_rows == 2
    assert res_ok.counts.duplicate_rows == 1
    assert res_ok.counts.rejected_rows == 0
    assert res_ok.counts.persisted_rows == 0
    assert res_ok.counts.accepted_rows == 0
    assert [t.transfer_id for t in res_ok.transfers] == ["T1", "T2"]
    assert sum(t.paid_minor for t in res_ok.transfers) == 2000

    # Conflicting transfer_id fails atomically while keeping exact counts.
    conflict = _csv_bytes(
        HEADER,
        "T1,A,B,2026-01-01T09:00:00Z,1000,INR,2026-01-01T09:00:00Z",
        "T1,A,B,2026-01-01T09:00:00Z,1000,INR,2026-01-01T09:00:00Z",
        "T1,A,B,2026-01-01T09:00:00Z,9999,INR,2026-01-01T09:00:00Z",
        "T2,A,B,2026-01-01T09:00:00Z,abc,INR,2026-01-01T09:00:00Z",
    )
    res_conflict = parse_custom_csv(conflict)
    assert res_conflict.ok is False
    assert res_conflict.transfers == []
    assert res_conflict.counts.received_rows == 4
    assert res_conflict.counts.valid_rows == 1
    assert res_conflict.counts.duplicate_rows == 1
    assert res_conflict.counts.rejected_rows == 2
    assert res_conflict.counts.persisted_rows == 0
    assert res_conflict.counts.accepted_rows == 0
    assert res_conflict.counts.received_rows == (
        res_conflict.counts.valid_rows
        + res_conflict.counts.duplicate_rows
        + res_conflict.counts.rejected_rows
    )
    assert res_conflict.errors[0].code == ERR_CONFLICTING_TRANSFER_ID
    assert res_conflict.errors[0].transfer_id == "T1"
    assert "row 2" in res_conflict.errors[0].message
    assert "9999" not in res_conflict.errors[0].message
    assert res_conflict.errors[1].code == ERR_INVALID_AMOUNT


def test_error_truncation_at_max_reported_errors() -> None:
    rows = [HEADER] + [
        f"T{i},A,B,2026-01-01T09:00:00Z,0,INR,2026-01-01T09:00:00Z" for i in range(120)
    ]
    result = parse_custom_csv(_csv_bytes(*rows))
    assert result.ok is False
    assert result.counts.received_rows == 120
    assert result.counts.rejected_rows == 120
    assert len(result.errors) == MAX_REPORTED_ERRORS
    assert result.total_error_count == 120
    assert result.errors_truncated is True


def test_exact_max_upload_bytes_allowed_and_plus_one_rejected() -> None:
    base = _csv_bytes(
        HEADER,
        "T1,A,B,2026-01-01T09:00:00Z,1000,INR,2026-01-01T09:00:00Z",
    ) + b"\n"
    padded_exact = base + b"\n" * (MAX_UPLOAD_BYTES - len(base))
    assert len(padded_exact) == MAX_UPLOAD_BYTES

    result = parse_custom_csv(padded_exact)
    assert result.ok is True
    assert result.counts.valid_rows == 1

    with pytest.raises(PayloadTooLargeError):
        parse_custom_csv(padded_exact + b"\n")


def test_sanitize_filename() -> None:
    assert sanitize_filename("../../evil/path.csv") == "path.csv"
    assert sanitize_filename(r"C:\Users\alice\foo\bar.csv") == "bar.csv"
    assert sanitize_filename("bad\x00name\r\n.csv") == "badname.csv"
    assert sanitize_filename("") == "upload.csv"
    assert sanitize_filename("   ") == "upload.csv"
    assert sanitize_filename("..") == "upload.csv"
    long_name = "a" * 200 + ".csv"
    sanitized = sanitize_filename(long_name)
    assert len(sanitized) == 128
    assert sanitized.endswith(".csv")


def test_benchmark_1k_and_10k_rows() -> None:
    for row_count in (1_000, 10_000):
        payload = _make_synthetic_csv(row_count)
        start = time.perf_counter()
        result = parse_custom_csv(payload, filename=f"bench_{row_count}.csv")
        elapsed_ms = (time.perf_counter() - start) * 1000.0

        assert result.ok is True
        assert result.counts.received_rows == row_count
        assert result.counts.valid_rows == row_count
        assert result.counts.duplicate_rows == 0
        assert result.counts.rejected_rows == 0
        assert result.counts.persisted_rows == 0
        print(
            f"\n[benchmark] rows={row_count} bytes={len(payload)} elapsed_ms={elapsed_ms:.2f}"
        )
