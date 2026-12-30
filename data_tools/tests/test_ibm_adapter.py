"""Unified regression tests for data_tools.ibm_adapter using synthetic fixtures only.

Merges coverage from origin/main (ae1c1c6) and sprint/integration (26cf3f2).

SUPERSEDED LEGACY EXPECTATIONS (explicitly documented):
  - In ae1c1c6, ``sender_id`` / ``receiver_id`` used stripped bank IDs
    (``f"{norm_bank}:{raw_account}"``), so ``("1", "000ABC")`` and
    ``("00001", "000ABC")`` collapsed to ``"1:000ABC"`` and set
    ``is_self_transfer=True``; similarly ``("000", "Z1")`` became ``"0:Z1"``.
  - Per docs/SRS.md IN-03, operational graph identity now preserves exact raw
    bank + raw account strings via injective length-prefixed encoding
    ``ibm:{len(bank)}:{bank}:{account}`` (``ACCOUNT_ID_SCHEME``).
    Accordingly, leading-zero bank aliases stay DISTINCT and are NOT marked
    as self-transfers. Historical ``from_bank_norm`` / ``to_bank_norm`` remain
    informational fields only (never mix evidence across identifier schemes).
"""
from __future__ import annotations

import codecs
import json
from datetime import timezone
from pathlib import Path

import pytest

from data_tools.ibm_adapter import (
    ACCOUNT_ID_SCHEME,
    ADAPTER_SCHEMA_VERSION,
    EXPECTED_TRANS_HEADER,
    EXPECTED_TRANS_LABEL_FREE_HEADER,
    MAX_BIGINT,
    NAIVE_TZ_BASIS,
    IBMAdapter,
    IBMAdapterError,
    LabelIsolationError,
    encode_ibm_account_id,
    extract_ibm_labels_sidecar,
    iter_evaluation_labels,
    iter_ibm_batches,
    iter_ibm_transfers,
    load_ibm_batches,
    load_ibm_window,
    normalize_bank_id,
    parse_ibm_account_id,
    to_normalized_transfer_dict,
)

HEADER = ",".join(EXPECTED_TRANS_HEADER) + "\n"
FIXTURE_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "synthetic_ibm_hi_small_sample.csv"
FULL_SCALE_MAP = {
    "US Dollar": 2,
    "Euro": 2,
    "Rupee": 2,
    "Bitcoin": 8,
}
EXPECTED_NORMALIZED_KEYS = frozenset(
    {
        "transfer_id",
        "sender_id",
        "receiver_id",
        "occurred_at",
        "observed_at",
        "available_at",
        "observed_at_assumed",
        "paid_minor",
        "paid_currency",
        "paid_currency_scale",
        "received_minor",
        "received_currency",
        "received_currency_scale",
        "paid_raw",
        "received_raw",
        "source_row_id",
    }
)


def _write_csv(path: Path, body: str, *, header: tuple[str, ...] = EXPECTED_TRANS_HEADER) -> Path:
    path.write_text(",".join(header) + "\n" + body, encoding="utf-8")
    return path


def test_account_id_encoding_preserves_leading_zeros_and_avoids_collisions() -> None:
    cases = [
        ("001", "000ABC"),
        ("1", "000ABC"),
        ("001", "000123"),
        ("1", "123"),
        ("01", "000123"),
        ("01:0", "0123"),
        ("01", "0:0123"),
        ("0", "0"),
        ("00", "00"),
    ]
    encoded = [encode_ibm_account_id(bank, acct) for bank, acct in cases]
    assert len(set(encoded)) == len(cases)
    for (bank, acct), key in zip(cases, encoded, strict=True):
        assert parse_ibm_account_id(key) == (bank, acct)


def test_leading_zero_bank_alias_is_distinct_not_self_transfer(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "bank_alias.csv",
        # Exact SRS regression case: bank "001" vs "1" with same account "000ABC"
        "2022/09/01 09:00,001,000ABC,1,000ABC,100.00,US Dollar,100.00,US Dollar,ACH,0\n"
        # Genuine same-bank, same-account self-transfer
        "2022/09/01 09:00,001,000ABC,001,000ABC,100.00,US Dollar,100.00,US Dollar,ACH,0\n",
    )
    records, summary = load_ibm_window(csv_path)
    alias_row, genuine_self = records

    assert alias_row.sender_id == "ibm:3:001:000ABC"
    assert alias_row.receiver_id == "ibm:1:1:000ABC"
    assert alias_row.sender_id != alias_row.receiver_id
    assert alias_row.is_self_transfer is False
    # Derived historical Phase E fields remain informational only
    assert alias_row.from_bank_norm == "1" and alias_row.to_bank_norm == "1"

    assert genuine_self.sender_id == "ibm:3:001:000ABC"
    assert genuine_self.receiver_id == "ibm:3:001:000ABC"
    assert genuine_self.is_self_transfer is True

    assert summary.self_transfer_rows == 1
    assert summary.non_self_transfer_rows == 1
    assert summary.account_id_scheme == ACCOUNT_ID_SCHEME


def test_currency_preservation_identity_and_label_stripping(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "hi_small_fx.csv",
        "2022/09/01 09:05,001,000ABC,002,000ABC,90.25,Euro,100.50,US Dollar,Wire,1\n"
        # Superseded legacy expectation: "1" vs "00001" now remain DISTINCT (NOT self-transfer).
        "2022/09/02 10:15,1,000ABC,00001,000ABC,0.00012345,Bitcoin,0.00012345,Bitcoin,Bitcoin,0\n"
        # All-zero bank "000" stays "ibm:3:000:Z1" operationally; norm stays "0" info-only.
        "2022/09/02 11:00,000,Z1,003,Z1,500.00,Rupee,500.00,Rupee,ACH,1\n"
        "2022/09/09 00:00,001,A1,002,B1,10.00,US Dollar,10.00,US Dollar,ACH,1\n",
    )

    records, summary = load_ibm_window(csv_path, date_start="2022-09-01", date_end="2022-09-02")
    assert len(records) == 3
    assert summary.rows_in_window == 3
    assert summary.rows_skipped_outside_window == 1
    assert summary.received_rows == 4
    assert summary.valid_rows == 3
    assert summary.rejected_rows == 1
    assert summary.rejection_reasons == {"outside_window": 1}
    assert summary.cross_currency_rows == 1
    assert summary.self_transfer_rows == 0
    assert summary.non_self_transfer_rows == 3
    assert summary.currencies_seen == ("Bitcoin", "Euro", "Rupee", "US Dollar")
    assert summary.payment_formats_seen == ("ACH", "Bitcoin", "Wire")
    assert summary.labels_stripped is True
    assert summary.timezone_basis == NAIVE_TZ_BASIS

    r1, r2, r3 = records
    assert r1.sender_id == "ibm:3:001:000ABC"
    assert r1.receiver_id == "ibm:3:002:000ABC"
    assert r1.from_bank_raw == "001" and r1.from_bank_norm == "1"
    assert r1.from_account_raw == "000ABC"
    assert r1.paid_currency == "US Dollar" and r1.paid_amount_raw == "100.50"
    assert r1.received_currency == "Euro" and r1.received_amount_raw == "90.25"
    assert r1.paid_minor is None and r1.received_minor is None
    assert r1.source_row_id == "hi-small-row:2"

    # Superseded legacy alias-collapse expectation: 1 != 00001 operationally
    assert r2.sender_id == "ibm:1:1:000ABC"
    assert r2.receiver_id == "ibm:5:00001:000ABC"
    assert r2.is_self_transfer is False
    assert r2.paid_amount_raw == "0.00012345" and r2.paid_currency == "Bitcoin"

    assert r3.from_bank_norm == "0"
    assert r3.sender_id == "ibm:3:000:Z1"
    assert r3.paid_currency == "Rupee"

    for rec in records:
        d = rec.to_model_safe_dict()
        assert not hasattr(rec, "label")
        assert not hasattr(rec, "is_laundering")
        assert "label" not in d and "is_laundering" not in d and "Is Laundering" not in d

    sidecar = extract_ibm_labels_sidecar(csv_path, date_start="2022-09-01", date_end="2022-09-02")
    assert sidecar == {"hi-small-row:2": 1, "hi-small-row:3": 0, "hi-small-row:4": 1}
    assert "hi-small-row:5" not in sidecar


def test_naive_timestamps_and_currency_scale_gates(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "ts.csv",
        "2022/09/02 14:35,001,A1,002,B1,25.50,US Dollar,25.50,US Dollar,ACH,0\n",
    )
    rec = next(iter_ibm_transfers(csv_path))
    assert rec.is_tz_aware is False
    assert rec.timezone_basis == NAIVE_TZ_BASIS
    assert rec.timestamp_naive_iso == "2022-09-02T14:35:00"
    assert "Z" not in rec.timestamp_naive_iso and "+" not in rec.timestamp_naive_iso

    with pytest.raises(IBMAdapterError, match="assumed_timezone"):
        to_normalized_transfer_dict(rec)

    rec_scaled = next(iter_ibm_transfers(csv_path, currency_scale_map={"US Dollar": 2}))
    assert rec_scaled.paid_minor == 2550 and rec_scaled.received_minor == 2550
    assert rec_scaled.paid_currency_scale == 2
    with pytest.raises(IBMAdapterError, match="assumed_timezone"):
        to_normalized_transfer_dict(rec_scaled)

    nd = to_normalized_transfer_dict(rec_scaled, assumed_timezone=timezone.utc)
    assert frozenset(nd.keys()) == EXPECTED_NORMALIZED_KEYS
    assert nd["occurred_at"].utcoffset().total_seconds() == 0
    assert nd["observed_at"] == nd["occurred_at"]
    assert nd["available_at"] == nd["occurred_at"]
    assert nd["observed_at_assumed"] is True
    assert nd["paid_currency"] == "US Dollar"
    assert "is_laundering" not in nd and "label" not in nd


def test_scale_rejects_silent_rounding_loss_and_bigint_overflow(tmp_path: Path) -> None:
    btc_csv = _write_csv(
        tmp_path / "btc.csv",
        "2022/09/02 10:00,1,A1,2,B1,0.001,Bitcoin,0.001,Bitcoin,Bitcoin,0\n",
    )
    with pytest.raises(IBMAdapterError, match="cannot be represented exactly"):
        list(iter_ibm_transfers(btc_csv, currency_scale_map={"Bitcoin": 2}))

    huge = str(MAX_BIGINT + 1)
    huge_csv = _write_csv(
        tmp_path / "huge.csv",
        f"2022/09/02 10:00,1,A1,2,B1,{huge},US Dollar,{huge},US Dollar,Wire,0\n",
    )
    with pytest.raises(IBMAdapterError, match="BIGINT"):
        list(iter_ibm_transfers(huge_csv, currency_scale_map={"US Dollar": 0}))

    _, summary = load_ibm_batches(huge_csv, currency_scale_map={"US Dollar": 0}, on_invalid_row="collect")
    assert summary.valid_rows == 0
    assert summary.rejected_rows == 1
    assert summary.rejection_reasons == {"amount_exceeds_bigint": 1}


def test_batch_vs_window_loader_parity(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "parity.csv",
        "2022/09/01 09:00,001,000ABC,1,000ABC,100.00,US Dollar,100.00,US Dollar,ACH,0\n"
        "2022/09/01 09:01,001,000ABC,001,000ABC,0.10,US Dollar,0.10,US Dollar,Wire,0\n"
        "2022/09/01 09:02,001,000ABC,002,000DEF,0.20,US Dollar,0.20,US Dollar,Wire,0\n"
        "2022/09/01 09:03,001,000ABC,003,000GHI,90.25,Euro,100.50,US Dollar,Wire,1\n"
        "2022/09/01 09:00,001,000ABC,1,000ABC,100.00,US Dollar,100.00,US Dollar,ACH,1\n"
        "2022/09/09 00:00,001,000ABC,002,000DEF,5.00,US Dollar,5.00,US Dollar,ACH,0\n",
    )

    win_records, win_summary = load_ibm_window(
        csv_path,
        date_start="2022-09-01",
        date_end="2022-09-02",
        currency_scale_map=FULL_SCALE_MAP,
        deduplicate=True,
        on_invalid_row="raise",
        release="parity-test-v1",
    )
    batches, batch_summary = load_ibm_batches(
        csv_path,
        batch_size=2,
        date_start="2022-09-01",
        date_end="2022-09-02",
        currency_scale_map=FULL_SCALE_MAP,
        deduplicate=True,
        on_invalid_row="raise",
        release="parity-test-v1",
    )
    batch_records = [rec for batch in batches for rec in batch.records]

    assert batch_records == win_records
    assert batch_summary.batches_emitted == 2
    assert win_summary.batches_emitted == 1
    assert batch_summary.received_rows == win_summary.received_rows == 6
    assert batch_summary.valid_rows == win_summary.valid_rows == 4
    assert batch_summary.duplicate_rows == win_summary.duplicate_rows == 1
    assert batch_summary.rejected_rows == win_summary.rejected_rows == 1
    assert batch_summary.rows_skipped_outside_window == win_summary.rows_skipped_outside_window == 1
    assert batch_summary.self_transfer_rows == win_summary.self_transfer_rows == 1
    assert batch_summary.paid_by_currency == win_summary.paid_by_currency
    assert batch_summary.received_by_currency == win_summary.received_by_currency
    assert batch_summary.file_sha256 == win_summary.file_sha256
    assert batch_summary.exclusion_reasons == win_summary.exclusion_reasons == {
        "duplicate_row": 1,
        "outside_window": 1,
    }


def test_synthetic_fixture_streaming_collect_mode_and_accounting() -> None:
    batches, summary = load_ibm_batches(
        FIXTURE_PATH,
        batch_size=3,
        currency_scale_map=FULL_SCALE_MAP,
        assumed_timezone=timezone.utc,
        deduplicate=True,
        on_invalid_row="collect",
        release="synthetic-test-v2",
    )
    records = [rec for batch in batches for rec in batch.records]

    assert summary.received_rows == 16
    assert summary.valid_rows == 9
    assert summary.duplicate_rows == 2  # row 7 exact dup + row 17 label-flipped dup
    assert summary.rejected_rows == 5
    assert summary.accepted_rows == 9
    assert summary.received_rows == summary.valid_rows + summary.duplicate_rows + summary.rejected_rows
    assert summary.batches_emitted == 3
    assert summary.schema_version == ADAPTER_SCHEMA_VERSION
    assert summary.file_sha256 is not None and len(summary.file_sha256) == 64
    assert summary.rejection_reasons == {
        "invalid_timestamp": 1,
        "malformed_row": 1,
        "non_numeric_amount": 1,
        "non_positive_amount": 2,
    }
    assert summary.exclusion_reasons == {
        **summary.rejection_reasons,
        "duplicate_row": 2,
    }

    # Exact Decimal precision without float rounding (0.10 + 0.20 + 0.30 == 0.60)
    assert summary.paid_by_currency["US Dollar"].exact_decimal_sum == "3511.80"
    assert summary.received_by_currency["US Dollar"].exact_decimal_sum == "2511.65"
    assert summary.received_by_currency["Euro"].exact_decimal_sum == "920.25"
    assert summary.paid_by_currency["Bitcoin"].exact_decimal_sum == "0.00012345"

    # NormalizedTransfer dicts validate shape with explicit timezone & scale
    for batch in batches:
        for norm in batch.to_normalized_transfer_dicts():
            assert frozenset(norm.keys()) == EXPECTED_NORMALIZED_KEYS
            assert "is_laundering" not in norm
    assert summary.to_ingestion_counts_dict(persisted_rows=len(records)) == {
        "received_rows": 16,
        "valid_rows": 9,
        "duplicate_rows": 2,
        "rejected_rows": 5,
        "persisted_rows": 9,
        "accepted_rows": 9,
    }
    assert "is_laundering" not in json.dumps(summary.to_dict()).lower()


def test_label_isolation_and_gated_export(tmp_path: Path) -> None:
    csv_a = _write_csv(
        tmp_path / "a.csv",
        "2022/09/01 10:00,001,0001,002,0002,50.00,US Dollar,50.00,US Dollar,Wire,0\n",
    )
    csv_b = _write_csv(
        tmp_path / "b.csv",
        "2022/09/01 10:00,001,0001,002,0002,50.00,US Dollar,50.00,US Dollar,Wire,1\n",
    )
    summaries: list = []
    ba = list(iter_ibm_batches(csv_a, summary_out=summaries))
    bb, _ = load_ibm_batches(csv_b)
    assert ba[0].records[0].transfer_id == bb[0].records[0].transfer_id
    assert summaries[0].labels_stripped is True

    with pytest.raises(LabelIsolationError):
        list(iter_evaluation_labels(FIXTURE_PATH))

    labels = list(iter_evaluation_labels(FIXTURE_PATH, acknowledge_evaluation_only=True))
    by_row = {item.source_row_number: item for item in labels}
    assert by_row[2].is_laundering is False
    assert by_row[17].is_laundering is True
    assert by_row[2].transfer_id == by_row[17].transfer_id
    assert by_row[13].transfer_id is None


def test_malformed_rows_headers_bom_and_invalid_values(tmp_path: Path) -> None:
    bad_hdr = tmp_path / "bad_hdr.csv"
    bad_hdr.write_text("Timestamp,From Bank,From Account,To Bank,To Account\n", encoding="utf-8")
    with pytest.raises(IBMAdapterError, match="unexpected header"):
        list(iter_ibm_transfers(bad_hdr))

    # Label-free 10-column header rejected by default, allowed only explicitly
    lbl_free = _write_csv(
        tmp_path / "lbl_free.csv",
        "2022/09/02 10:00,001,A1,002,B1,10.00,US Dollar,10.00,US Dollar,ACH\n",
        header=EXPECTED_TRANS_LABEL_FREE_HEADER,
    )
    with pytest.raises(IBMAdapterError, match="unexpected header"):
        list(iter_ibm_transfers(lbl_free))
    recs, sm = load_ibm_window(lbl_free, allow_label_free_header=True)
    assert len(recs) == 1 and sm.label_column_present is False

    bom_csv = tmp_path / "bom.csv"
    bom_csv.write_bytes(codecs.BOM_UTF8 + HEADER.encode("utf-8"))
    with pytest.raises(IBMAdapterError, match="UTF-8 BOM"):
        list(iter_ibm_transfers(bom_csv))

    ragged = _write_csv(tmp_path / "ragged.csv", "2022/09/02 10:00,1,A1,2\n")
    with pytest.raises(IBMAdapterError, match="expected 11 columns"):
        list(iter_ibm_transfers(ragged))

    tz_ts = _write_csv(
        tmp_path / "tz.csv",
        "2022/09/02 10:00Z,1,A1,2,B1,10.00,US Dollar,10.00,US Dollar,ACH,0\n",
    )
    with pytest.raises(IBMAdapterError, match="invalid timestamp format"):
        list(iter_ibm_transfers(tz_ts))

    zero_amt = _write_csv(
        tmp_path / "zero.csv",
        "2022/09/02 10:00,1,A1,2,B1,0.00,US Dollar,10.00,US Dollar,ACH,0\n",
    )
    with pytest.raises(IBMAdapterError, match="finite and > 0"):
        list(iter_ibm_transfers(zero_amt))

    bad_lbl = _write_csv(
        tmp_path / "bad_lbl.csv",
        "2022/09/02 10:00,1,A1,2,B1,10.00,US Dollar,10.00,US Dollar,ACH,MAYBE\n",
    )
    with pytest.raises(IBMAdapterError, match="unexpected Is Laundering"):
        list(iter_ibm_transfers(bad_lbl))

    # Error truncation cap in collect mode
    errs_csv = _write_csv(
        tmp_path / "errs.csv",
        "".join(
            "2022/09/02 10:00,1,A1,2,B1,-1.00,US Dollar,-1.00,US Dollar,ACH,0\n"
            for _ in range(5)
        ),
    )
    adapter = IBMAdapter(on_invalid_row="collect", max_reported_errors=2)
    assert list(adapter.iter_batches(errs_csv)) == []
    assert adapter.last_summary is not None
    assert adapter.last_summary.rejected_rows == 5
    assert len(adapter.last_summary.errors) == 2
    assert adapter.last_summary.total_error_count == 5
    assert adapter.last_summary.errors_truncated is True

    with pytest.raises(IBMAdapterError, match="blank"):
        normalize_bank_id("")
    with pytest.raises(IBMAdapterError, match="whitespace"):
        normalize_bank_id(" 001")
    assert normalize_bank_id("0000") == "0"
