"""Tests for read-only aggregate IBM HI-Small preflight CLI (synthetic data only)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from data_tools.audit_hi_small import (
    ACCOUNTS_FILE,
    EXPECTED_ACCOUNTS_HEADER,
    PATTERNS_FILE,
    TRANS_FILE,
)
from data_tools.ibm_adapter import ACCOUNT_ID_SCHEME, EXPECTED_TRANS_HEADER, NAIVE_TZ_BASIS
from data_tools.ibm_preflight import (
    EXIT_BLOCKED,
    EXIT_OK,
    PREFLIGHT_SCHEMA_VERSION,
    main as preflight_main,
    run_preflight,
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_synthetic_ibm_dir(root: Path, *, include_protocol: bool = False) -> tuple[dict[str, str], Path | None]:
    root.mkdir(parents=True, exist_ok=True)

    trans_rows = [
        # Row 2: leading-zero bank alias ("001" vs "1", same account "000ABC") — NOT self-transfer!
        "2022/09/01 09:00,001,000ABC,1,000ABC,100.00,US Dollar,100.00,US Dollar,ACH,0",
        # Row 3: genuine same-bank self-transfer
        "2022/09/01 09:01,001,000ABC,001,000ABC,50.00,US Dollar,50.00,US Dollar,Wire,0",
        # Row 4: cross-currency USD -> Euro
        "2022/09/01 09:02,002,000777,003,000888,92.50,Euro,100.00,US Dollar,Wire,1",
        # Row 5: Bitcoin 8 decimals
        "2022/09/01 09:03,004,000999,005,000111,0.00012345,Bitcoin,0.00012345,Bitcoin,Bitcoin,0",
        # Row 6: exact duplicate of row 2 with flipped Is Laundering label
        "2022/09/01 09:00,001,000ABC,1,000ABC,100.00,US Dollar,100.00,US Dollar,ACH,1",
        # Row 7: invalid non-positive amount
        "2022/09/01 09:04,002,000777,003,000888,-5.00,US Dollar,-5.00,US Dollar,Cash,0",
        # Row 8: malformed ragged row
        "2022/09/01 09:05,002,000777",
    ]
    trans_path = root / TRANS_FILE
    trans_path.write_text(",".join(EXPECTED_TRANS_HEADER) + "\n" + "\n".join(trans_rows) + "\n", encoding="utf-8")

    acct_rows = [
        "SECRET_BANK_ALPHA,001,000ABC,ENTITY_99999,ACME_CORP_PRIVATE",
        "SECRET_BANK_BETA,1,000ABC,ENTITY_88888,BETA_HOLDINGS_PRIVATE",
        "SECRET_BANK_GAMMA,002,000777,ENTITY_77777,GAMMA_LLC_PRIVATE",
    ]
    accounts_path = root / ACCOUNTS_FILE
    accounts_path.write_text(
        ",".join(EXPECTED_ACCOUNTS_HEADER) + "\n" + "\n".join(acct_rows) + "\n",
        encoding="utf-8",
    )

    patterns_text = (
        "BEGIN LAUNDERING ATTEMPT - FAN-OUT: Max 2-degree\n"
        "2022/09/01 09:02,002,000777,003,000888,92.50,Euro,100.00,US Dollar,Wire,1\n"
        "END LAUNDERING ATTEMPT - FAN-OUT\n"
    )
    patterns_path = root / PATTERNS_FILE
    patterns_path.write_text(patterns_text, encoding="utf-8")

    checksums = {
        TRANS_FILE: _sha256(trans_path),
        ACCOUNTS_FILE: _sha256(accounts_path),
        PATTERNS_FILE: _sha256(patterns_path),
    }

    proto_path: Path | None = None
    if include_protocol:
        proto_path = root / "frozen_protocol_v1.md"
        proto_path.write_text("# Frozen synthetic protocol\n", encoding="utf-8")
        checksums[proto_path.name] = _sha256(proto_path)

    return checksums, proto_path


def test_missing_dir_and_missing_protocol_return_blocked_missing_inputs(tmp_path: Path) -> None:
    missing_dir = tmp_path / "does_not_exist"
    report, code = run_preflight(missing_dir)
    assert code == EXIT_BLOCKED
    assert report["schema_version"] == PREFLIGHT_SCHEMA_VERSION
    assert report["status"] == "blocked_missing_inputs"
    assert report["missing_prerequisites"] == [TRANS_FILE, ACCOUNTS_FILE, PATTERNS_FILE]
    serialized = json.dumps(report, allow_nan=False)
    assert str(missing_dir) not in serialized

    # Missing optional protocol file is explicitly reported when requested
    ibm_dir = tmp_path / "ibm"
    _write_synthetic_ibm_dir(ibm_dir)
    missing_proto = tmp_path / "missing_protocol.md"
    report2, code2 = run_preflight(ibm_dir, protocol_path=missing_proto)
    assert code2 == EXIT_BLOCKED
    assert report2["status"] == "blocked_missing_inputs"
    assert report2["missing_prerequisites"] == ["missing_protocol.md"]
    assert str(missing_proto) not in json.dumps(report2, allow_nan=False)


def test_synthetic_window_aggregate_only_no_leaks_and_read_only(tmp_path: Path) -> None:
    ibm_dir = tmp_path / "synthetic_ibm"
    before_hashes, proto_path = _write_synthetic_ibm_dir(ibm_dir, include_protocol=True)

    report, code = run_preflight(ibm_dir, protocol_path=proto_path)
    assert code == EXIT_OK
    assert report["status"] == "ok"
    assert report["read_only"] is True
    assert report["aggregate_only"] is True

    # Read-only guarantee: input SHA-256 unchanged
    for name, before in before_hashes.items():
        assert _sha256(ibm_dir / name) == before

    # File presence & matching checksums
    file_map = {entry["file_name"]: entry for entry in report["files"]}
    for name, digest in before_hashes.items():
        assert file_map[name]["present"] is True
        assert file_map[name]["sha256"] == digest

    tx = report["transactions"]
    acct = tx["accounting"]
    assert acct["received_rows"] == 7
    assert acct["valid_rows"] == 4
    assert acct["duplicate_rows"] == 1
    assert acct["rejected_rows"] == 2
    assert acct["accepted_rows"] == 4
    assert acct["accounting_identity_holds"] is True
    assert acct["rejection_reasons"] == {"malformed_row": 1, "non_positive_amount": 1}
    assert acct["exclusion_reasons"] == {"duplicate_row": 1, "malformed_row": 1, "non_positive_amount": 1}

    # Unique row ID check
    assert tx["row_id_check"]["source_row_id_unique"] is True
    assert tx["row_id_check"]["distinct_source_row_ids"] == 4

    # Leading-zero & false self-transfer detection (aggregate counts only)
    idc = tx["account_identity_check"]
    assert idc["operational_scheme"] == ACCOUNT_ID_SCHEME
    assert idc["rows_collapsed_to_false_self_transfer"] == 1
    assert idc["genuine_self_transfer_rows"] == 1
    assert idc["any_endpoint_differs_from_lstrip"] == 4

    # Timestamp basis stays explicitly naive (never silently UTC)
    tsc = tx["timestamp_check"]
    assert tsc["timezone_basis"] == NAIVE_TZ_BASIS
    assert tsc["is_tz_aware_detected"] is False
    assert tsc["utc_assumed_silently"] is False
    assert tsc["timestamp_min_naive"] == "2022/09/01 09:00"
    assert tsc["timestamp_max_naive"] == "2022/09/01 09:03"

    # Multi-currency & unscaled flags
    cur = tx["currency_check"]
    assert cur["fx_conversion_performed"] is False
    assert cur["cross_currency_sum_performed"] is False
    assert cur["cross_currency_rows"] == 1
    assert cur["unscaled_currencies"] == ["Bitcoin", "Euro", "US Dollar"]
    assert cur["paid_by_currency"]["US Dollar"] == {"row_count": 3, "exact_decimal_sum": "250.00"}
    assert cur["received_by_currency"]["Euro"] == {"row_count": 1, "exact_decimal_sum": "92.50"}
    assert cur["paid_by_currency"]["Bitcoin"] == {"row_count": 1, "exact_decimal_sum": "0.00012345"}

    # Strict label isolation confirmation
    assert tx["label_column_present"] is True
    lbl = tx["label_isolation"]
    assert lbl["record_has_label_attribute"] is False
    assert lbl["model_safe_dict_has_label_key"] is False
    assert lbl["transfer_id_signature_accepts_label"] is False
    assert lbl["labels_stripped"] is True

    # Accounts & patterns aggregate metadata
    assert report["accounts"]["header_valid"] is True
    assert report["accounts"]["row_count"] == 3
    assert report["accounts"]["leading_zero_bank_rows"] == 2
    assert report["accounts"]["leading_zero_account_rows"] == 3
    assert report["patterns"]["begin_blocks"] == 1
    assert report["patterns"]["blocks_balanced"] is True

    # Privacy check: ZERO raw bank names, account numbers, entity IDs, entity names, or paths
    serialized = json.dumps(report, allow_nan=False)
    for forbidden in (
        "SECRET_BANK_ALPHA",
        "SECRET_BANK_BETA",
        "SECRET_BANK_GAMMA",
        "ENTITY_99999",
        "ENTITY_88888",
        "ENTITY_77777",
        "ACME_CORP_PRIVATE",
        "BETA_HOLDINGS_PRIVATE",
        "GAMMA_LLC_PRIVATE",
        "000ABC",
        "000777",
        "000888",
        "000999",
        "000111",
        "Is Laundering",
        "is_laundering",
        str(ibm_dir),
    ):
        assert forbidden not in serialized, f"Leaked forbidden value in preflight report: {forbidden!r}"


def test_max_rows_and_cli_json_out(tmp_path: Path) -> None:
    ibm_dir = tmp_path / "synthetic_ibm"
    _write_synthetic_ibm_dir(ibm_dir)
    out_file = tmp_path / "out" / "preflight_report.json"

    exit_code = preflight_main(
        ["--ibm-dir", str(ibm_dir), "--max-rows", "2", "--json-out", str(out_file)]
    )
    assert exit_code == EXIT_OK
    assert out_file.is_file()
    data = json.loads(out_file.read_text(encoding="utf-8"))
    assert data["status"] == "ok"
    assert data["max_rows_applied"] == 2
    assert data["truncated_by_max_rows"] is True
    assert data["transactions"]["accounting"]["received_rows"] == 2
    assert data["accounts"]["truncated_by_max_rows"] is True
    assert data["accounts"]["row_count"] == 2


def test_json_out_never_overwrites_inputs_or_existing_reports(tmp_path):
    root = tmp_path / "input"
    _write_synthetic_ibm_dir(root)
    existing = tmp_path / "previous.json"
    existing.write_text("preserve this", encoding="utf-8")
    for target in (root / TRANS_FILE, existing):
        before = target.read_bytes()
        assert preflight_main(["--ibm-dir", str(root), "--json-out", str(target)]) == 1
        assert target.read_bytes() == before
