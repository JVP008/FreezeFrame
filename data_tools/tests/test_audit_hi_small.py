"""Unit tests for data_tools.audit_hi_small using tiny generic temp fixtures.

Note: These fixtures only exercise the audit script's positional parsing,
duplicate-header safety, reconciliation, and aggregation logic. They are NOT
IBM HI-Small data.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from data_tools.audit_hi_small import (
    ACCOUNTS_FILE,
    PATTERNS_FILE,
    TRANS_FILE,
    main as audit_main,
    run_audit,
)


def _write_fixture(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    # Deliberately use leading-zero bank IDs and duplicate 'Account' header.
    (root / ACCOUNTS_FILE).write_text(
        "Bank Name,Bank ID,Account Number,Entity ID,Entity Name\n"
        "Bank Alpha,001,000A,E1,Corp One\n"
        "Bank Beta,020,000B,E2,Corp Two\n"
        "Bank Beta,020,000B,E2,Corp Two\n"  # duplicate key
        "Bank Gamma,030,000C,E3,Corp Three\n",
        encoding="utf-8",
    )
    (root / TRANS_FILE).write_text(
        "Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,Amount Paid,Payment Currency,Payment Format,Is Laundering\n"
        # Row 1: exact match to pattern, Sep 01 (train), self-transfer check=False
        "2022/09/01 09:00,001,000A,020,000B,100.00,US Dollar,100.00,US Dollar,ACH,1\n"
        # Row 2: exact duplicate of row 1
        "2022/09/01 09:00,001,000A,020,000B,100.00,US Dollar,100.00,US Dollar,ACH,1\n"
        # Row 3: same-currency diff (received > paid), Sep 07 (validation), in pattern
        "2022/09/07 10:00,020,000B,030,000C,95.00,US Dollar,90.00,US Dollar,Wire,1\n"
        # Row 4: laundering NOT in pattern, self-transfer, unmatched without zero-strip (bank "1" vs "001")
        "2022/09/09 11:00,1,000A,1,000A,50.00,Euro,50.00,Euro,Cash,1\n"
        # Row 5: cross-currency normal tx, past Sep 10 cutoff, unmatched account (999, ZZZ)
        "2022/09/11 12:00,001,000A,999,ZZZ,80.00,Euro,100.00,US Dollar,ACH,0\n"
        # Row 6: invalid timestamp + zero amount + ragged row
        "2022/09/02 13:00,001,000A\n",
        encoding="utf-8",
    )
    (root / PATTERNS_FILE).write_text(
        "BEGIN LAUNDERING ATTEMPT - FAN-OUT:  Test fan-out\n"
        "2022/09/01 09:00,001,000A,020,000B,100.00,US Dollar,100.00,US Dollar,ACH,1\n"
        "2022/09/07 10:00,020,000B,030,000C,95.00,US Dollar,90.00,US Dollar,Wire,1\n"
        # Unmatched pattern ref past Sep 10
        "2022/09/12 14:00,001,000A,020,000B,77.00,US Dollar,77.00,US Dollar,ACH,1\n"
        "END LAUNDERING ATTEMPT - FAN-OUT\n"
        "\n"
        "BEGIN LAUNDERING ATTEMPT - BIPARTITE\n"
        "2022/09/01 09:00,001,000A,020,000B,100.00,US Dollar,100.00,US Dollar,ACH,1\n"
        "END LAUNDERING ATTEMPT - BIPARTITE\n",
        encoding="utf-8",
    )
    return root


def test_audit_positional_headers_reconciliation_and_privacy(tmp_path: Path):
    data_dir = _write_fixture(tmp_path / "fixture")
    report = run_audit(data_dir)

    acct = report["files"][ACCOUNTS_FILE]
    assert acct["row_count"] == 4
    assert acct["distinct_account_keys"] == 3
    assert acct["duplicate_account_key_rows"] == 1
    assert acct["leading_zero_bank_id_rows"] == 4
    assert acct["leading_zero_account_rows"] == 4

    tx = report["files"][TRANS_FILE]
    assert tx["duplicate_headers"] == ["Account"]
    assert tx["renamed_positional_header"][2] == "From Account (pos 2)"
    assert tx["renamed_positional_header"][4] == "To Account (pos 4)"
    assert tx["row_count"] == 6
    assert tx["ragged_rows"] == 1
    assert tx["duplicates"]["exact_duplicate_excess_rows"] == 1
    assert tx["self_transfers"]["rows"] == 1
    assert tx["self_transfers"]["laundering_rows"] == 1
    assert tx["amounts"]["same_currency_received_gt_paid"] == 1
    assert tx["amounts"]["cross_currency_rows"] == 1

    # Leading-zero diagnostic: ("1", "000A") fails exact match, resolves after zero-strip!
    rec = tx["account_reconciliation"]
    assert rec["sender_unmatched_exact_rows"] == 1
    assert rec["sender_unmatched_after_zero_strip_rows"] == 0
    assert rec["receiver_unmatched_exact_rows"] == 2
    assert rec["receiver_unmatched_after_zero_strip_rows"] == 1
    assert rec["distinct_unmatched_resolved_by_zero_strip"] == 1

    # Pattern reconciliation (includes colon-less BIPARTITE block!)
    pat = report["files"][PATTERNS_FILE]
    assert pat["block_count"] == 2
    assert pat["orphan_end_lines"] == 0
    assert pat["unexpected_lines_outside_blocks"] == 0
    assert pat["blocks_by_type"]["BIPARTITE"] == 1
    assert pat["blocks_spanning_multiple_splits"] == 1
    assert pat["blocks_with_tx_after_2022_09_10"] == 1
    assert pat["references_after_2022_09_10"] == 1

    tx_pat = tx["pattern_reconciliation"]
    assert tx_pat["matched_pattern_exact_refs"] == 2
    assert tx_pat["unmatched_pattern_exact_refs"] == 1
    assert tx_pat["laundering_rows_in_pattern_exact"] == 3  # rows 1, 2 (dup), 3
    assert tx_pat["laundering_rows_not_in_pattern_exact"] == 1  # row 4

    # Privacy check: no raw bank names, entity IDs, or account numbers in aggregate JSON.
    serialized = json.dumps(report)
    for forbidden in ("Bank Alpha", "Bank Beta", "Corp One", "000A", "000B", "ZZZ"):
        assert forbidden not in serialized


def test_audit_cli_and_missing_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    assert audit_main([str(empty_dir)]) == 1
    assert "Missing required HI-Small file" in capsys.readouterr().err

    data_dir = _write_fixture(tmp_path / "fixture")
    out_json = tmp_path / "out.json"
    assert audit_main([str(data_dir), "--out", str(out_json)]) == 0
    loaded = json.loads(out_json.read_text(encoding="utf-8"))
    assert loaded["audit_version"] == "hi-small-audit-v2-complete-patterns"
