"""Read-only aggregate preflight CLI for local IBM AMLworld HI-Small inputs.

Usage:
  python -m data_tools.ibm_preflight --ibm-dir <local_dir> \
      [--protocol <path>] [--max-rows <n>] [--json-out <external_path>]

Safety guarantees:
  - Read-only: never modifies, creates, or deletes files under ``--ibm-dir``.
  - Aggregate only: NEVER emits raw bank names, account numbers, entity IDs,
    entity names, transaction rows, raw error strings, or local directory paths.
  - Honest blocking: when required local files are absent, exits with code ``2``
    and emits ``"status": "blocked_missing_inputs"`` listing exact missing
    prerequisite filenames (never fabricates dataset availability).
  - Reuses ``data_tools.ibm_adapter`` (``ibm-adapter-v2``) and
    ``data_tools.audit_hi_small`` header/hash helpers.
"""
from __future__ import annotations

import argparse
import csv
import inspect
import json
import sys
from collections import Counter, defaultdict
from dataclasses import fields
from decimal import Decimal
from pathlib import Path
from typing import Any

from data_tools.audit_hi_small import (
    ACCOUNTS_FILE,
    BEGIN_RE,
    END_RE,
    EXPECTED_ACCOUNTS_HEADER,
    PATTERNS_FILE,
    TRANS_FILE,
    _detect_bom,
    _sha256_streaming,
)
from data_tools.ibm_adapter import (
    ACCOUNT_ID_SCHEME,
    ADAPTER_SCHEMA_VERSION,
    EXPECTED_TRANS_HEADER,
    HISTORICAL_BANK_NORM_SCHEME,
    IDX_IS_LAUNDERING,
    NAIVE_TZ_BASIS,
    IBMAdapterError,
    IBMTransferRecord,
    _canonical_content_signature,
    _classify_error_code,
    _normalize_trans_row,
    _validate_header,
)

PREFLIGHT_SCHEMA_VERSION = "ibm-preflight-v1"
FORBIDDEN_LABEL_KEYS = frozenset({"label", "is_laundering", "Is Laundering"})
EXIT_OK = 0
EXIT_ERROR = 1
EXIT_BLOCKED = 2


def _inspect_file_entry(path: Path, *, required: bool, role: str) -> dict[str, Any]:
    exists = path.is_file()
    entry: dict[str, Any] = {
        "file_name": path.name,
        "role": role,
        "required": required,
        "present": exists,
        "size_bytes": None,
        "sha256": None,
        "had_utf8_bom": None,
    }
    if exists:
        entry["size_bytes"] = path.stat().st_size
        entry["sha256"] = _sha256_streaming(path)
        entry["had_utf8_bom"] = _detect_bom(path)
    return entry


def _preflight_accounts(path: Path, *, max_rows: int | None) -> dict[str, Any]:
    """Read-only aggregate check of HI-Small_accounts.csv (zero raw names/IDs emitted)."""
    had_bom = _detect_bom(path)
    encoding = "utf-8-sig" if had_bom else "utf-8"
    row_count = 0
    blank_lines = 0
    ragged_rows = 0
    truncated = False
    leading_zero_bank_rows = 0
    leading_zero_account_rows = 0

    with path.open("r", encoding=encoding, newline="") as handle:
        reader = csv.reader(handle, strict=True)
        header = next(reader, None)
        header_matches = header == EXPECTED_ACCOUNTS_HEADER
        expected_width = len(EXPECTED_ACCOUNTS_HEADER)
        if not header_matches:
            return {
                "header_valid": False,
                "had_utf8_bom": had_bom,
                "row_count": 0,
                "blank_lines": 0,
                "ragged_rows": 0,
                "truncated_by_max_rows": False,
                "leading_zero_bank_rows": 0,
                "leading_zero_account_rows": 0,
            }

        for row in reader:
            if row == []:
                blank_lines += 1
                continue
            if max_rows is not None and row_count >= max_rows:
                truncated = True
                break
            row_count += 1
            if len(row) != expected_width:
                ragged_rows += 1
                continue
            bank_id = row[1]
            acct_num = row[2]
            if bank_id.startswith("0") and len(bank_id) > 1:
                leading_zero_bank_rows += 1
            if acct_num.startswith("0") and len(acct_num) > 1:
                leading_zero_account_rows += 1

    return {
        "header_valid": True,
        "had_utf8_bom": had_bom,
        "row_count": row_count,
        "blank_lines": blank_lines,
        "ragged_rows": ragged_rows,
        "truncated_by_max_rows": truncated,
        "leading_zero_bank_rows": leading_zero_bank_rows,
        "leading_zero_account_rows": leading_zero_account_rows,
    }


def _preflight_patterns(path: Path) -> dict[str, Any]:
    """Read-only aggregate block count of HI-Small_Patterns.txt (zero raw lines emitted)."""
    had_bom = _detect_bom(path)
    encoding = "utf-8-sig" if had_bom else "utf-8"
    non_empty_lines = 0
    begin_blocks = 0
    end_blocks = 0
    with path.open("r", encoding=encoding, newline="") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\r\n")
            if not line.strip():
                continue
            non_empty_lines += 1
            if BEGIN_RE.match(line):
                begin_blocks += 1
            elif END_RE.match(line):
                end_blocks += 1
    return {
        "had_utf8_bom": had_bom,
        "non_empty_lines": non_empty_lines,
        "begin_blocks": begin_blocks,
        "end_blocks": end_blocks,
        "blocks_balanced": begin_blocks == end_blocks,
    }


def _check_label_isolation_contract() -> tuple[bool, bool]:
    """Verify statically that neither IBMTransferRecord nor transfer_id accepts labels."""
    record_field_names = {f.name for f in fields(IBMTransferRecord)}
    record_has_label = bool(record_field_names & FORBIDDEN_LABEL_KEYS)
    sig_params = set(inspect.signature(_canonical_content_signature).parameters.keys())
    sig_has_label = bool(sig_params & FORBIDDEN_LABEL_KEYS)
    return record_has_label, sig_has_label


def run_preflight(
    ibm_dir: str | Path,
    *,
    protocol_path: str | Path | None = None,
    max_rows: int | None = None,
) -> tuple[dict[str, Any], int]:
    """Execute read-only aggregate IBM HI-Small preflight; returns ``(report, exit_code)``."""
    if max_rows is not None and (isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows <= 0):
        raise ValueError(f"max_rows must be a positive integer or None, got {max_rows!r}")

    base_dir = Path(ibm_dir)
    trans_path = base_dir / TRANS_FILE
    accounts_path = base_dir / ACCOUNTS_FILE
    patterns_path = base_dir / PATTERNS_FILE
    proto_path = Path(protocol_path) if protocol_path is not None else None

    files: list[dict[str, Any]] = [
        _inspect_file_entry(trans_path, required=True, role="transactions"),
        _inspect_file_entry(accounts_path, required=True, role="accounts"),
        _inspect_file_entry(patterns_path, required=True, role="patterns"),
    ]
    if proto_path is not None:
        files.append(_inspect_file_entry(proto_path, required=True, role="protocol"))

    missing_prerequisites = [entry["file_name"] for entry in files if entry["required"] and not entry["present"]]
    if missing_prerequisites:
        report: dict[str, Any] = {
            "schema_version": PREFLIGHT_SCHEMA_VERSION,
            "adapter_schema_version": ADAPTER_SCHEMA_VERSION,
            "status": "blocked_missing_inputs",
            "read_only": True,
            "aggregate_only": True,
            "missing_prerequisites": missing_prerequisites,
            "files": files,
            "notes": [
                "Required local IBM HI-Small input file(s) are missing; no dataset availability is fabricated.",
                "Place files locally outside version control and re-run python -m data_tools.ibm_preflight.",
            ],
        }
        return report, EXIT_BLOCKED

    # Confirm static label isolation contract before streaming data.
    record_has_label_attr, sig_has_label_param = _check_label_isolation_contract()

    # Single-pass streaming preflight of HI-Small_Trans.csv via unified ibm_adapter normalizer.
    received_rows = 0
    valid_rows = 0
    duplicate_rows = 0
    rejected_rows = 0
    blank_lines_skipped = 0
    truncated_by_max_rows = False
    header_valid = False
    label_column_present = False
    had_utf8_bom = False
    label_key_seen_in_model_safe_dict = False

    sender_bank_differs_from_lstrip = 0
    receiver_bank_differs_from_lstrip = 0
    any_endpoint_differs_from_lstrip = 0
    rows_collapsed_to_false_self_transfer = 0
    genuine_self_transfer_rows = 0
    leading_zero_sender_bank_rows = 0
    leading_zero_sender_account_rows = 0
    leading_zero_receiver_bank_rows = 0
    leading_zero_receiver_account_rows = 0

    cross_currency_rows = 0
    paid_differs_from_received_rows = 0
    tz_aware_rows_detected = 0
    ts_min_naive: str | None = None
    ts_max_naive: str | None = None

    rejection_reasons: Counter[str] = Counter()
    paid_counts: Counter[str] = Counter()
    paid_sums: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    recv_counts: Counter[str] = Counter()
    recv_sums: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    unscaled_currencies: set[str] = set()
    payment_formats: Counter[str] = Counter()
    seen_signatures: set[bytes] = set()
    seen_source_row_ids: set[str] = set()
    source_row_id_collisions = 0
    fatal_error_code: str | None = None

    with trans_path.open("r", encoding="utf-8", newline="") as handle:
        raw_start = handle.read(1)
        if raw_start == "\ufeff":
            had_utf8_bom = True
            fatal_error_code = "unexpected_utf8_bom"
        else:
            handle.seek(0)
            reader = csv.reader(handle, strict=True)
            try:
                header = next(reader, None)
                label_column_present = _validate_header(header, trans_path, allow_label_free_header=False)
                header_valid = True
            except (csv.Error, IBMAdapterError):
                fatal_error_code = "invalid_header"

            if header_valid:
                expected_width = len(EXPECTED_TRANS_HEADER)
                while True:
                    line_no = reader.line_num + 1
                    try:
                        row = next(reader)
                    except StopIteration:
                        break
                    except csv.Error:
                        if max_rows is not None and received_rows >= max_rows:
                            truncated_by_max_rows = True
                            break
                        received_rows += 1
                        rejected_rows += 1
                        rejection_reasons["malformed_csv"] += 1
                        continue

                    if row == []:
                        blank_lines_skipped += 1
                        continue
                    if max_rows is not None and received_rows >= max_rows:
                        truncated_by_max_rows = True
                        break

                    received_rows += 1
                    try:
                        record, dedup_digest, paid_dec, recv_dec, _ = _normalize_trans_row(
                            row,
                            line_no,
                            expected_width=expected_width,
                            label_present=label_column_present,
                            d_start=None,
                            d_end=None,
                            currency_scale_map=None,
                        )
                    except IBMAdapterError as exc:
                        _, err_code = _classify_error_code(str(exc))
                        rejected_rows += 1
                        rejection_reasons[err_code] += 1
                        continue

                    assert record is not None and dedup_digest is not None
                    assert paid_dec is not None and recv_dec is not None

                    if dedup_digest in seen_signatures:
                        duplicate_rows += 1
                        continue
                    seen_signatures.add(dedup_digest)

                    valid_rows += 1
                    if record.source_row_id in seen_source_row_ids:
                        source_row_id_collisions += 1
                    else:
                        seen_source_row_ids.add(record.source_row_id)

                    safe_dict = record.to_model_safe_dict()
                    if FORBIDDEN_LABEL_KEYS & set(safe_dict.keys()):
                        label_key_seen_in_model_safe_dict = True

                    if record.is_tz_aware:
                        tz_aware_rows_detected += 1
                    if ts_min_naive is None or record.timestamp_raw < ts_min_naive:
                        ts_min_naive = record.timestamp_raw
                    if ts_max_naive is None or record.timestamp_raw > ts_max_naive:
                        ts_max_naive = record.timestamp_raw

                    # Leading-zero & historical-scheme drift counts (aggregate only, zero raw IDs).
                    s_diff = record.from_bank_raw != record.from_bank_norm
                    r_diff = record.to_bank_raw != record.to_bank_norm
                    if s_diff:
                        sender_bank_differs_from_lstrip += 1
                    if r_diff:
                        receiver_bank_differs_from_lstrip += 1
                    if s_diff or r_diff:
                        any_endpoint_differs_from_lstrip += 1
                    if record.from_bank_raw.startswith("0") and len(record.from_bank_raw) > 1:
                        leading_zero_sender_bank_rows += 1
                    if record.from_account_raw.startswith("0") and len(record.from_account_raw) > 1:
                        leading_zero_sender_account_rows += 1
                    if record.to_bank_raw.startswith("0") and len(record.to_bank_raw) > 1:
                        leading_zero_receiver_bank_rows += 1
                    if record.to_account_raw.startswith("0") and len(record.to_account_raw) > 1:
                        leading_zero_receiver_account_rows += 1

                    if record.is_self_transfer:
                        genuine_self_transfer_rows += 1
                    elif (
                        record.from_bank_norm == record.to_bank_norm
                        and record.from_account_raw == record.to_account_raw
                    ):
                        rows_collapsed_to_false_self_transfer += 1

                    # Multi-currency aggregate counts & exact decimal sums (zero FX conversion).
                    if record.paid_currency != record.received_currency:
                        cross_currency_rows += 1
                    if record.paid_currency != record.received_currency or paid_dec != recv_dec:
                        paid_differs_from_received_rows += 1
                    paid_counts[record.paid_currency] += 1
                    paid_sums[record.paid_currency] += paid_dec
                    recv_counts[record.received_currency] += 1
                    recv_sums[record.received_currency] += recv_dec
                    if record.paid_minor is None:
                        unscaled_currencies.add(record.paid_currency)
                    if record.received_minor is None:
                        unscaled_currencies.add(record.received_currency)
                    payment_formats[record.payment_format] += 1

    exclusion_reasons = dict(sorted(rejection_reasons.items()))
    if duplicate_rows > 0:
        exclusion_reasons["duplicate_row"] = duplicate_rows

    accounting_identity_holds = received_rows == valid_rows + duplicate_rows + rejected_rows
    accounts_summary = _preflight_accounts(accounts_path, max_rows=max_rows)
    patterns_summary = _preflight_patterns(patterns_path)

    status = "ok"
    exit_code = EXIT_OK
    if fatal_error_code is not None or not accounting_identity_holds or not accounts_summary["header_valid"]:
        status = "failed_validation"
        exit_code = EXIT_ERROR

    report = {
        "schema_version": PREFLIGHT_SCHEMA_VERSION,
        "adapter_schema_version": ADAPTER_SCHEMA_VERSION,
        "status": status,
        "read_only": True,
        "aggregate_only": True,
        "fatal_error_code": fatal_error_code,
        "max_rows_applied": max_rows,
        "truncated_by_max_rows": truncated_by_max_rows,
        "files": files,
        "transactions": {
            "header_valid": header_valid,
            "had_utf8_bom": had_utf8_bom,
            "label_column_present": label_column_present,
            "label_column_index": IDX_IS_LAUNDERING if label_column_present else None,
            "blank_lines_skipped": blank_lines_skipped,
            "accounting": {
                "received_rows": received_rows,
                "valid_rows": valid_rows,
                "duplicate_rows": duplicate_rows,
                "rejected_rows": rejected_rows,
                "accepted_rows": valid_rows,
                "accounting_identity_holds": accounting_identity_holds,
                "rejection_reasons": dict(sorted(rejection_reasons.items())),
                "exclusion_reasons": exclusion_reasons,
            },
            "row_id_check": {
                "format": "hi-small-row:{line_no}",
                "distinct_source_row_ids": len(seen_source_row_ids),
                "source_row_id_collisions": source_row_id_collisions,
                "source_row_id_unique": source_row_id_collisions == 0,
            },
            "account_identity_check": {
                "operational_scheme": ACCOUNT_ID_SCHEME,
                "historical_scheme": HISTORICAL_BANK_NORM_SCHEME,
                "sender_bank_differs_from_lstrip": sender_bank_differs_from_lstrip,
                "receiver_bank_differs_from_lstrip": receiver_bank_differs_from_lstrip,
                "any_endpoint_differs_from_lstrip": any_endpoint_differs_from_lstrip,
                "rows_collapsed_to_false_self_transfer": rows_collapsed_to_false_self_transfer,
                "genuine_self_transfer_rows": genuine_self_transfer_rows,
                "leading_zero_sender_bank_rows": leading_zero_sender_bank_rows,
                "leading_zero_sender_account_rows": leading_zero_sender_account_rows,
                "leading_zero_receiver_bank_rows": leading_zero_receiver_bank_rows,
                "leading_zero_receiver_account_rows": leading_zero_receiver_account_rows,
            },
            "timestamp_check": {
                "expected_format": "YYYY/MM/DD HH:MM (naive)",
                "timezone_basis": NAIVE_TZ_BASIS,
                "is_tz_aware_detected": tz_aware_rows_detected > 0,
                "tz_aware_rows_detected": tz_aware_rows_detected,
                "utc_assumed_silently": False,
                "timestamp_min_naive": ts_min_naive,
                "timestamp_max_naive": ts_max_naive,
            },
            "currency_check": {
                "fx_conversion_performed": False,
                "cross_currency_sum_performed": False,
                "cross_currency_rows": cross_currency_rows,
                "paid_differs_from_received_rows": paid_differs_from_received_rows,
                "unscaled_currencies": sorted(unscaled_currencies),
                "paid_by_currency": {
                    curr: {
                        "row_count": paid_counts[curr],
                        "exact_decimal_sum": format(paid_sums[curr], "f"),
                    }
                    for curr in sorted(paid_counts)
                },
                "received_by_currency": {
                    curr: {
                        "row_count": recv_counts[curr],
                        "exact_decimal_sum": format(recv_sums[curr], "f"),
                    }
                    for curr in sorted(recv_counts)
                },
                "payment_format_counts": dict(sorted(payment_formats.items())),
            },
            "label_isolation": {
                "record_has_label_attribute": record_has_label_attr,
                "model_safe_dict_has_label_key": label_key_seen_in_model_safe_dict,
                "transfer_id_signature_accepts_label": sig_has_label_param,
                "labels_stripped": not record_has_label_attr
                and not label_key_seen_in_model_safe_dict
                and not sig_has_label_param,
            },
        },
        "accounts": accounts_summary,
        "patterns": patterns_summary,
        "notes": [
            "Aggregate diagnostics only; zero raw bank names, account numbers, entity IDs, or transaction rows emitted.",
            "Naive HI-Small timestamps are never silently relabeled as UTC.",
            "Operational IDs preserve exact raw bank + account leading zeros; never combine evidence with phase_e_lstrip_zero_v1.",
            "No currency_scale_map is applied during preflight; all currencies are flagged as unscaled until explicitly approved.",
        ],
    }
    return report, exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only aggregate preflight for local IBM AMLworld HI-Small CSVs."
    )
    parser.add_argument(
        "--ibm-dir",
        type=Path,
        required=True,
        help="Directory containing local HI-Small files (read-only).",
    )
    parser.add_argument(
        "--protocol",
        type=Path,
        default=None,
        help="Optional local frozen protocol file path to checksum.",
    )
    parser.add_argument(
        "--max-rows",
        type=int,
        default=None,
        help="Optional cap on non-empty transaction/account rows scanned.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        default=None,
        help="New output file outside the IBM directory. Existing files are never overwritten.",
    )
    args = parser.parse_args(argv)

    try:
        if args.json_out is not None:
            output = args.json_out.resolve()
            if (output.is_relative_to(args.ibm_dir.resolve()) or output.exists()
                    or (args.protocol and output == args.protocol.resolve())):
                raise ValueError("Choose a new report file outside the input directory.")
        report, exit_code = run_preflight(
            args.ibm_dir,
            protocol_path=args.protocol,
            max_rows=args.max_rows,
        )
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(json.dumps({"schema_version": PREFLIGHT_SCHEMA_VERSION, "status": "error", "error_type": type(exc).__name__}))
        return EXIT_ERROR

    payload = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.json_out is not None:
        try:
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("x", encoding="utf-8") as stream:
                stream.write(payload)
        except OSError:
            print(json.dumps({"schema_version": PREFLIGHT_SCHEMA_VERSION, "status": "output_error"}))
            return EXIT_ERROR
    else:
        print(payload, end="")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
