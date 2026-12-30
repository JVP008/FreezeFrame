"""Unit tests for data_tools.ibm_adapter using tiny synthetic temp fixtures.

Covers:
  - Positional loading of duplicate 'Account' headers (indices 2 and 4).
  - Exact preservation of non-INR currency names, raw decimal amounts, and cross-currency rows.
  - Raw vs normalized Bank IDs (leading zeros preserved; equal accounts at different banks distinct).
  - Naive timestamp preservation (never silently treated as UTC).
  - Explicit gating of conversion to NormalizedTransfer dict shape.
  - Strict label exclusion from IBMTransferRecord / model-safe dicts / summary.
  - Separate evaluation-only label sidecar helper with explicit date window bounds.
  - Malformed CSV rows, bad headers, BOM, invalid timestamps, non-positive amounts, bad labels.
"""
from __future__ import annotations

import codecs
from datetime import timezone
from pathlib import Path

import pytest

from data_tools.ibm_adapter import (
    EXPECTED_TRANS_HEADER,
    NAIVE_TZ_BASIS,
    IBMAdapterError,
    extract_ibm_labels_sidecar,
    iter_ibm_transfers,
    load_ibm_window,
    normalize_bank_id,
    to_normalized_transfer_dict,
)

HEADER = ",".join(EXPECTED_TRANS_HEADER) + "\n"


def _write_csv(path: Path, body: str) -> Path:
    path.write_text(HEADER + body, encoding="utf-8")
    return path


def test_currency_preservation_identity_and_label_stripping(tmp_path: Path):
    csv_path = _write_csv(
        tmp_path / "hi_small_fx.csv",
        # Row 2: cross-currency USD paid -> Euro received, zero-padded banks, leading-zero accounts
        "2022/09/01 09:05,001,000ABC,002,000ABC,90.25,Euro,100.50,US Dollar,Wire,1\n"
        # Row 3: Bitcoin with 8 decimal places (never dropped or rounded!)
        "2022/09/02 10:15,1,000ABC,00001,000ABC,0.00012345,Bitcoin,0.00012345,Bitcoin,Bitcoin,0\n"
        # Row 4: Rupee (non-ISO name preserved verbatim, NOT rewritten to INR)
        "2022/09/02 11:00,000,Z1,003,Z1,500.00,Rupee,500.00,Rupee,ACH,1\n"
        # Row 5: Outside requested window (Sep 9 — must be skipped!)
        "2022/09/09 00:00,001,A1,002,B1,10.00,US Dollar,10.00,US Dollar,ACH,1\n",
    )

    records, summary = load_ibm_window(csv_path, date_start="2022-09-01", date_end="2022-09-02")
    assert len(records) == 3
    assert summary.rows_in_window == 3
    assert summary.rows_skipped_outside_window == 1
    assert summary.cross_currency_rows == 1
    assert summary.self_transfer_rows == 1  # Row 3: 1:000ABC == 1:000ABC
    assert summary.non_self_transfer_rows == 2
    assert summary.currencies_seen == ("Bitcoin", "Euro", "Rupee", "US Dollar")
    assert summary.payment_formats_seen == ("ACH", "Bitcoin", "Wire")
    assert summary.labels_stripped is True
    assert summary.timezone_basis == NAIVE_TZ_BASIS

    r1, r2, r3 = records
    # Equal account strings '000ABC' at different normalized banks stay DISTINCT
    assert r1.sender_id == "1:000ABC"
    assert r1.receiver_id == "2:000ABC"
    assert r1.sender_id != r1.receiver_id
    assert r1.from_bank_raw == "001" and r1.from_bank_norm == "1"
    assert r1.from_account_raw == "000ABC"
    assert r1.paid_currency == "US Dollar" and r1.paid_amount_raw == "100.50"
    assert r1.received_currency == "Euro" and r1.received_amount_raw == "90.25"
    assert r1.paid_minor is None and r1.received_minor is None
    assert r1.source_row_id == "hi-small-row:2"

    # Self-transfer detected across zero-padding alias '1' vs '00001'
    assert r2.is_self_transfer is True
    assert r2.paid_amount_raw == "0.00012345" and r2.paid_currency == "Bitcoin"

    # All-zero bank ID normalizes to '0' (never empty string)
    assert r3.from_bank_norm == "0" and r3.sender_id == "0:Z1"
    assert r3.paid_currency == "Rupee"

    # Strict label isolation: NO label attribute or key in record or serialized dict!
    for rec in records:
        d = rec.to_model_safe_dict()
        assert not hasattr(rec, "label")
        assert not hasattr(rec, "is_laundering")
        assert "label" not in d and "is_laundering" not in d and "Is Laundering" not in d

    # Separate evaluation-only label sidecar returns exact rows in explicit window only
    sidecar = extract_ibm_labels_sidecar(csv_path, date_start="2022-09-01", date_end="2022-09-02")
    assert sidecar == {"hi-small-row:2": 1, "hi-small-row:3": 0, "hi-small-row:4": 1}
    assert "hi-small-row:5" not in sidecar


def test_naive_timestamps_never_silently_become_utc(tmp_path: Path):
    csv_path = _write_csv(
        tmp_path / "ts.csv",
        "2022/09/02 14:35,001,A1,002,B1,25.50,US Dollar,25.50,US Dollar,ACH,0\n",
    )
    rec = next(iter_ibm_transfers(csv_path))
    assert rec.is_tz_aware is False
    assert rec.timezone_basis == NAIVE_TZ_BASIS
    assert rec.timestamp_raw == "2022/09/02 14:35"
    assert rec.timestamp_naive_iso == "2022-09-02T14:35:00"
    assert "Z" not in rec.timestamp_naive_iso and "+" not in rec.timestamp_naive_iso

    # Conversion to NormalizedTransfer dict shape MUST refuse missing assumed_timezone
    with pytest.raises(IBMAdapterError, match="assumed_timezone"):
        to_normalized_transfer_dict(rec)

    # With explicit currency_scale_map but NO assumed_timezone -> still refused!
    rec_scaled = next(iter_ibm_transfers(csv_path, currency_scale_map={"US Dollar": 2}))
    assert rec_scaled.paid_minor == 2550 and rec_scaled.received_minor == 2550
    assert rec_scaled.paid_currency_scale == 2
    with pytest.raises(IBMAdapterError, match="assumed_timezone"):
        to_normalized_transfer_dict(rec_scaled)

    # With BOTH explicit assumptions -> succeeds and marks observed_at_assumed=True
    nd = to_normalized_transfer_dict(rec_scaled, assumed_timezone=timezone.utc)
    assert nd["occurred_at"].utcoffset().total_seconds() == 0
    assert nd["observed_at_assumed"] is True
    assert nd["paid_currency"] == "US Dollar"
    assert "is_laundering" not in nd and "label" not in nd


def test_scale_rejects_silent_rounding_loss(tmp_path: Path):
    csv_path = _write_csv(
        tmp_path / "btc.csv",
        "2022/09/02 10:00,1,A1,2,B1,0.001,Bitcoin,0.001,Bitcoin,Bitcoin,0\n",
    )
    with pytest.raises(IBMAdapterError, match="cannot be represented exactly"):
        list(iter_ibm_transfers(csv_path, currency_scale_map={"Bitcoin": 2}))


def test_malformed_rows_headers_bom_and_invalid_values(tmp_path: Path):
    # Wrong header (missing duplicate Account)
    bad_hdr = tmp_path / "bad_hdr.csv"
    bad_hdr.write_text("Timestamp,From Bank,From Account,To Bank,To Account\n", encoding="utf-8")
    with pytest.raises(IBMAdapterError, match="unexpected header"):
        list(iter_ibm_transfers(bad_hdr))

    # BOM rejected loudly
    bom_csv = tmp_path / "bom.csv"
    bom_csv.write_bytes(codecs.BOM_UTF8 + HEADER.encode("utf-8"))
    with pytest.raises(IBMAdapterError, match="UTF-8 BOM"):
        list(iter_ibm_transfers(bom_csv))

    # Ragged row
    ragged = _write_csv(tmp_path / "ragged.csv", "2022/09/02 10:00,1,A1,2\n")
    with pytest.raises(IBMAdapterError, match="expected 11 columns"):
        list(iter_ibm_transfers(ragged))

    # Timezone-bearing timestamp rejected by naive HI-Small parser
    tz_ts = _write_csv(
        tmp_path / "tz.csv",
        "2022/09/02 10:00Z,1,A1,2,B1,10.00,US Dollar,10.00,US Dollar,ACH,0\n",
    )
    with pytest.raises(IBMAdapterError, match="invalid timestamp format"):
        list(iter_ibm_transfers(tz_ts))

    # Non-positive amount
    zero_amt = _write_csv(
        tmp_path / "zero.csv",
        "2022/09/02 10:00,1,A1,2,B1,0.00,US Dollar,10.00,US Dollar,ACH,0\n",
    )
    with pytest.raises(IBMAdapterError, match="finite and > 0"):
        list(iter_ibm_transfers(zero_amt))

    # Invalid label domain
    bad_lbl = _write_csv(
        tmp_path / "bad_lbl.csv",
        "2022/09/02 10:00,1,A1,2,B1,10.00,US Dollar,10.00,US Dollar,ACH,MAYBE\n",
    )
    with pytest.raises(IBMAdapterError, match="unexpected Is Laundering"):
        list(iter_ibm_transfers(bad_lbl))

    # Blank / whitespace bank ID
    with pytest.raises(IBMAdapterError, match="blank"):
        normalize_bank_id("")
    with pytest.raises(IBMAdapterError, match="whitespace"):
        normalize_bank_id(" 001")
    assert normalize_bank_id("0000") == "0"
