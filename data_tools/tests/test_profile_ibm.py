"""Unit tests for data_tools.profile_ibm using temporary generic CSV fixtures.

Note: All fixtures below are tiny synthetic format tests created in tmp_path.
They are NOT IBM AMLworld HI-Small data and do not validate real IBM access.
"""
from __future__ import annotations

import codecs
import hashlib
import json
from pathlib import Path

import pytest

from data_tools.profile_ibm import main as profile_main, profile_csv


def test_profile_handles_utf8_bom_and_aggregate_counts(tmp_path: Path):
    csv_path = tmp_path / "fixture_bom.csv"
    content = (
        "Timestamp,From Account,To Account,Amount,Payment Currency,Is Laundering\n"
        "2026/01/01 09:00,A1,B1,100,USD,0\n"
        "2026/01/01 10:30,A2,B2,250,EUR,1\n"
        "2026/01/01 11:15,A3,B3,300,USD,0\n"
    )
    csv_path.write_bytes(codecs.BOM_UTF8 + content.encode("utf-8"))

    report = profile_csv(csv_path, release="test-fixture-only")

    assert report["had_utf8_bom"] is True
    assert report["columns"][0] == "Timestamp"
    assert "\ufeff" not in report["columns"][0]
    assert report["duplicate_headers"] == []
    assert report["row_count"] == 3
    assert report["blank_lines"] == 0
    assert report["ragged_rows"] == 0
    assert report["sha256"] == hashlib.sha256(csv_path.read_bytes()).hexdigest()
    assert report["currencies_by_column"]["Payment Currency"] == {"USD": 2, "EUR": 1}
    assert report["labels_by_column"]["Is Laundering"] == {"0": 2, "1": 1}
    assert report["release"] == "test-fixture-only"

    # Confirm no raw account IDs or amounts leak into the aggregate report.
    serialized = json.dumps(report)
    assert "A1" not in serialized
    assert "B2" not in serialized


def test_profile_detects_duplicate_headers_without_overwriting(tmp_path: Path):
    csv_path = tmp_path / "fixture_dup_hdr.csv"
    csv_path.write_text(
        "Timestamp,Payment Currency,Payment Currency,Is Laundering\n"
        "2026/01/01 09:00,USD,EUR,0\n"
        "2026/01/01 09:05,USD,INR,1\n",
        encoding="utf-8",
    )

    report = profile_csv(csv_path)

    assert report["duplicate_headers"] == ["Payment Currency"]
    assert report["currencies_by_column"]["Payment Currency__dup1"] == {"USD": 2}
    assert report["currencies_by_column"]["Payment Currency__dup2"] == {"EUR": 1, "INR": 1}
    assert report["labels_by_column"]["Is Laundering"] == {"0": 1, "1": 1}


def test_profile_counts_missing_and_whitespace_values(tmp_path: Path):
    csv_path = tmp_path / "fixture_missing.csv"
    csv_path.write_text(
        "Timestamp,Sender,Amount,Currency,Label\n"
        "2026/01/01 09:00,,100,USD,0\n"
        "   ,A2,   ,   ,\n"
        "2026/01/01 09:10,A3,200,EUR,1\n",
        encoding="utf-8",
    )

    report = profile_csv(csv_path)

    assert report["row_count"] == 3
    assert report["missing_values_by_column"] == {
        "Timestamp": 1,
        "Sender": 1,
        "Amount": 1,
        "Currency": 1,
        "Label": 1,
    }
    assert report["currencies_by_column"]["Currency"]["<MISSING>"] == 1
    assert report["labels_by_column"]["Label"]["<MISSING>"] == 1
    assert report["timestamps_by_column"]["Timestamp"]["detected_formats"]["empty"] == 1


def test_profile_timestamps_naive_aware_and_unrecognized(tmp_path: Path):
    naive_csv = tmp_path / "fixture_naive_ts.csv"
    naive_csv.write_text(
        "Timestamp,Amount\n"
        "2026/01/02 14:30,100\n"
        "2026/01/01 08:05,200\n"
        "not-a-timestamp,300\n"
        "99-99-9999+05:30,400\n",
        encoding="utf-8",
    )
    naive_rep = profile_csv(naive_csv)
    ts_naive = naive_rep["timestamps_by_column"]["Timestamp"]
    assert ts_naive["tz_aware_detected"] is False
    assert ts_naive["min_raw"] == "2026/01/01 08:05"
    assert ts_naive["max_raw"] == "2026/01/02 14:30"
    assert ts_naive["parse_failures"] == 2
    assert ts_naive["detected_formats"]["YYYY/MM/DD HH:MM (no timezone)"] == 2
    assert ts_naive["detected_formats"]["unrecognized (no tz)"] == 1
    assert ts_naive["detected_formats"]["unrecognized (has tz suffix)"] == 1
    assert "DDDD/DD/DD DD:DD" in ts_naive["top_shapes"]

    aware_csv = tmp_path / "fixture_aware_ts.csv"
    aware_csv.write_text(
        "EventTime,Amount\n"
        "2026-01-01T14:30:00+05:30,100\n"  # 09:00 UTC
        "2026-01-01T08:45:00Z,200\n"       # 08:45 UTC (earliest)
        "2026-01-01T10:00:00Z,300\n",      # 10:00 UTC (latest)
        encoding="utf-8",
    )
    aware_rep = profile_csv(aware_csv)
    ts_aware = aware_rep["timestamps_by_column"]["EventTime"]
    assert ts_aware["tz_aware_detected"] is True
    assert ts_aware["min_raw"] == "2026-01-01T08:45:00Z"
    assert ts_aware["max_raw"] == "2026-01-01T10:00:00Z"
    assert ts_aware["parse_failures"] == 0
    assert ts_aware["detected_formats"]["ISO-8601 with explicit offset"] == 1
    assert ts_aware["detected_formats"]["ISO-8601 UTC (Z)"] == 2
    assert ts_aware["mixed_tz_detected"] is False

    mixed_csv = tmp_path / "fixture_mixed_ts.csv"
    mixed_csv.write_text(
        "EventTime,Amount\n"
        "2026-01-01T09:00:00Z,100\n"
        "2026/01/01 10:00,200\n",
        encoding="utf-8",
    )
    mixed_rep = profile_csv(mixed_csv)
    assert mixed_rep["timestamps_by_column"]["EventTime"]["mixed_tz_detected"] is True


def test_profile_handles_blank_lines_and_ragged_rows(tmp_path: Path):
    csv_path = tmp_path / "fixture_malformed.csv"
    csv_path.write_text(
        "Timestamp,Currency,Label\n"
        "\n"
        "2026/01/01 09:00,USD,0\n"
        "2026/01/01 09:01,USD\n"            # too short
        "2026/01/01 09:02,EUR,1,EXTRA\n"    # too long
        "\n"
        "2026/01/01 09:03,GBP,0\n",
        encoding="utf-8",
    )

    report = profile_csv(csv_path)

    assert report["blank_lines"] == 2
    assert report["row_count"] == 4
    assert report["ragged_rows"] == 2
    assert report["currencies_by_column"]["Currency"] == {"USD": 1, "GBP": 1}
    assert report["labels_by_column"]["Label"] == {"0": 2}


def test_profile_errors_and_cli_options(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    missing = tmp_path / "does_not_exist.csv"
    with pytest.raises(FileNotFoundError):
        profile_csv(missing)
    assert profile_main([str(missing)]) == 1
    assert "ERROR:" in capsys.readouterr().err

    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="empty or missing header"):
        profile_csv(empty)

    valid = tmp_path / "fixture_ok.csv"
    valid.write_text(
        "Timestamp,Currency,Label\n2026-01-01T09:00:00Z,INR,0\n",
        encoding="utf-8",
    )
    out_json = tmp_path / "sub" / "report.json"
    rc = profile_main([str(valid), "--out", str(out_json), "--skip-sha256", "--release", "unit-test"])
    assert rc == 0
    assert out_json.is_file()
    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert loaded["sha256"] is None
    assert loaded["release"] == "unit-test"
    assert loaded["row_count"] == 1
