"""Reproducible Phases A-C audit script for IBM AMLworld HI-Small (stdlib only).

Reads all three HI-Small files read-only and positionally (never using DictReader
on duplicate 'Account' headers), preserving bank and account identifiers as strings
with leading zeros intact. Outputs ONLY aggregate statistics — never raw bank names,
entity IDs, account numbers, or transaction rows.

Usage:
  python -m data_tools.audit_hi_small local_data/ibm/HI-Small \
      --out local_data/ibm/HI-Small/hi_small_audit.json
"""
from __future__ import annotations

import argparse
import codecs
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

TRANS_FILE = "HI-Small_Trans.csv"
ACCOUNTS_FILE = "HI-Small_accounts.csv"
PATTERNS_FILE = "HI-Small_Patterns.txt"

EXPECTED_TRANS_HEADER = [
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
]
EXPECTED_ACCOUNTS_HEADER = [
    "Bank Name",
    "Bank ID",
    "Account Number",
    "Entity ID",
    "Entity Name",
]

# Handles both "BEGIN LAUNDERING ATTEMPT - FAN-OUT: Max ..." and colon-less
# forms such as "BEGIN LAUNDERING ATTEMPT - BIPARTITE" / "STACK" / "SCATTER-GATHER".
BEGIN_RE = re.compile(r"^BEGIN LAUNDERING ATTEMPT - ([^:]+?)(?::\s*(.*))?$")
END_RE = re.compile(r"^END LAUNDERING ATTEMPT - ([^:]+?)\s*$")
TS_RE = re.compile(r"^\d{4}/\d{2}/\d{2} \d{2}:\d{2}$")

# Proposed conditional split from HI-Small_Audit_Plan.md (checked against actual dates)
SPLIT_RANGES: dict[str, tuple[str, str]] = {
    "train": ("2022-09-01", "2022-09-06"),
    "validation": ("2022-09-07", "2022-09-08"),
    "test": ("2022-09-09", "2022-09-10"),
}


def _sha256_streaming(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _detect_bom(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(len(codecs.BOM_UTF8)) == codecs.BOM_UTF8


def _digest_fields(parts: tuple[str, ...] | list[str]) -> bytes:
    """Compact 16-byte BLAKE2b digest with unambiguous NUL-separated framing."""
    return hashlib.blake2b(
        "\x00".join(parts).encode("utf-8", errors="surrogatepass"),
        digest_size=16,
    ).digest()


def _strip_leading_zeros(val: str) -> str:
    s = val.lstrip("0")
    return s if s != "" else "0"


def _classify_split(iso_date: str) -> str:
    for split_name, (start_d, end_d) in SPLIT_RANGES.items():
        if start_d <= iso_date <= end_d:
            return split_name
    if iso_date < "2022-09-01":
        return "before_train"
    return "after_test_cutoff"


def _parse_amount(raw: str) -> tuple[Decimal | None, str]:
    s = raw.strip()
    if s == "":
        return None, "missing"
    try:
        val = Decimal(s)
    except InvalidOperation:
        return None, "non_numeric"
    if not val.is_finite():
        return None, "non_finite"
    if val < 0:
        return val, "negative"
    if val == 0:
        return val, "zero"
    return val, "positive"


def _parse_timestamp(raw: str) -> tuple[datetime | None, str | None, str]:
    s = raw.strip()
    if s == "":
        return None, None, "missing"
    if TS_RE.match(s):
        try:
            dt = datetime.strptime(s, "%Y/%m/%d %H:%M")
            return dt, dt.strftime("%Y-%m-%d"), "YYYY/MM/DD HH:MM (naive)"
        except ValueError:
            return None, None, "invalid_calendar_date"
    try:
        norm = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
        dt = datetime.fromisoformat(norm)
        label = (
            "ISO-8601 (aware)"
            if dt.tzinfo is not None and dt.utcoffset() is not None
            else "ISO-8601 (naive)"
        )
        return dt, dt.strftime("%Y-%m-%d"), label
    except ValueError:
        return None, None, "unrecognized"


def _audit_inventory(path: Path) -> dict[str, Any]:
    return {
        "file_name": path.name,
        "exists": path.is_file(),
        "size_bytes": path.stat().st_size,
        "sha256": _sha256_streaming(path),
        "had_utf8_bom": _detect_bom(path),
    }


def _audit_accounts(path: Path) -> tuple[dict[str, Any], set[tuple[str, str]], set[tuple[str, str]]]:
    had_bom = _detect_bom(path)
    encoding = "utf-8-sig" if had_bom else "utf-8"

    row_count = 0
    blank_lines = 0
    ragged_rows = 0
    missing_counts: Counter[str] = Counter()
    ws_padded_counts: Counter[str] = Counter()
    leading_zero_bank_id = 0
    leading_zero_acct = 0
    duplicate_key_rows = 0
    distinct_banks: set[str] = set()
    distinct_entities: set[str] = set()
    max_bank_id_len = 0

    accounts_exact: set[tuple[str, str]] = set()
    accounts_stripped: set[tuple[str, str]] = set()

    with path.open("r", encoding=encoding, newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        if header is None:
            raise ValueError(f"Empty accounts CSV: {path}")

        expected_width = len(header)
        for row in reader:
            if row == []:
                blank_lines += 1
                continue
            row_count += 1
            if len(row) != expected_width:
                ragged_rows += 1
                continue

            for idx, col in enumerate(header):
                val = row[idx]
                if val == "" or val.strip() == "":
                    missing_counts[col] += 1
                elif val != val.strip():
                    ws_padded_counts[col] += 1

            bank_id = row[1]
            acct_num = row[2]
            entity_id = row[3]
            if len(bank_id) > max_bank_id_len:
                max_bank_id_len = len(bank_id)
            if bank_id.startswith("0") and len(bank_id) > 1:
                leading_zero_bank_id += 1
            if acct_num.startswith("0") and len(acct_num) > 1:
                leading_zero_acct += 1

            distinct_banks.add(bank_id)
            distinct_entities.add(entity_id)

            key = (bank_id, acct_num)
            if key in accounts_exact:
                duplicate_key_rows += 1
            else:
                accounts_exact.add(key)
            accounts_stripped.add((_strip_leading_zeros(bank_id), _strip_leading_zeros(acct_num)))

    dup_headers = [c for c in dict.fromkeys(header) if header.count(c) > 1]
    summary = {
        "inventory": _audit_inventory(path),
        "header": header,
        "matches_expected_header": header == EXPECTED_ACCOUNTS_HEADER,
        "duplicate_headers": dup_headers,
        "row_count": row_count,
        "blank_lines": blank_lines,
        "ragged_rows": ragged_rows,
        "distinct_account_keys": len(accounts_exact),
        "duplicate_account_key_rows": duplicate_key_rows,
        "distinct_bank_ids": len(distinct_banks),
        "distinct_entity_ids": len(distinct_entities),
        "max_bank_id_length": max_bank_id_len,
        "leading_zero_bank_id_rows": leading_zero_bank_id,
        "leading_zero_account_rows": leading_zero_acct,
        "missing_or_blank_by_column": {c: missing_counts.get(c, 0) for c in header},
        "whitespace_padded_by_column": {c: ws_padded_counts.get(c, 0) for c in header},
    }
    return summary, accounts_exact, accounts_stripped


def _parse_patterns(
    path: Path,
) -> tuple[dict[str, Any], dict[bytes, set[str]], dict[bytes, set[str]]]:
    had_bom = _detect_bom(path)
    encoding = "utf-8-sig" if had_bom else "utf-8"

    block_count = 0
    blocks_by_type: Counter[str] = Counter()
    refs_by_type: Counter[str] = Counter()
    total_refs = 0
    malformed_refs = 0
    unclosed_blocks = 0
    orphan_end_lines = 0
    unexpected_lines = 0
    blank_lines = 0
    duplicate_refs_exact = 0
    blocks_spanning_multiple_splits = 0
    blocks_past_sep10 = 0
    refs_past_sep10 = 0
    non_laundering_tag_in_pattern = 0
    pattern_split_tx_counts: dict[str, Counter[str]] = defaultdict(Counter)
    pattern_split_block_counts: dict[str, Counter[str]] = defaultdict(Counter)
    description_counts: dict[str, Counter[str]] = defaultdict(Counter)
    crossing_breakdown: Counter[str] = Counter()
    date_min: str | None = None
    date_max: str | None = None

    exact_digest_to_types: dict[bytes, set[str]] = defaultdict(set)
    sig_digest_to_types: dict[bytes, set[str]] = defaultdict(set)
    seen_exact_refs: set[bytes] = set()

    current_type: str | None = None
    current_desc = ""
    current_dates: list[str] = []
    current_splits: set[str] = set()

    def _finalize_block(closed_cleanly: bool) -> None:
        nonlocal block_count, unclosed_blocks, blocks_spanning_multiple_splits, blocks_past_sep10
        if current_type is None:
            return
        block_count += 1
        blocks_by_type[current_type] += 1
        description_counts[current_type][current_desc or "<no description>"] += 1
        if not closed_cleanly:
            unclosed_blocks += 1
        ss = sorted(current_splits)
        if len(ss) > 1:
            blocks_spanning_multiple_splits += 1
            crossing_breakdown[" -> ".join(ss)] += 1
        if any(d > "2022-09-10" for d in current_dates):
            blocks_past_sep10 += 1
        for sp in ss:
            pattern_split_block_counts[sp][current_type] += 1

    with path.open("r", encoding=encoding, newline="") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\r\n")
            if line.strip() == "":
                blank_lines += 1
                continue

            m_begin = BEGIN_RE.match(line)
            if m_begin:
                if current_type is not None:
                    _finalize_block(closed_cleanly=False)
                current_type = m_begin.group(1).strip()
                current_desc = (m_begin.group(2) or "").strip()
                current_dates = []
                current_splits = set()
                continue

            m_end = END_RE.match(line)
            if m_end:
                end_type = m_end.group(1).strip()
                if current_type is None:
                    orphan_end_lines += 1
                else:
                    _finalize_block(closed_cleanly=(end_type == current_type))
                    current_type = None
                continue

            if current_type is None:
                unexpected_lines += 1
                continue

            row = next(csv.reader([line]))
            total_refs += 1
            if len(row) != 11:
                malformed_refs += 1
                continue

            refs_by_type[current_type] += 1
            ts_raw, from_bank, from_acct, to_bank, to_acct, amt_recv, curr_recv, amt_paid, curr_paid, fmt, label = row
            if label != "1":
                non_laundering_tag_in_pattern += 1

            _, iso_d, _ = _parse_timestamp(ts_raw)
            if iso_d is not None:
                current_dates.append(iso_d)
                sp = _classify_split(iso_d)
                current_splits.add(sp)
                pattern_split_tx_counts[sp][current_type] += 1
                if iso_d > "2022-09-10":
                    refs_past_sep10 += 1
                if date_min is None or iso_d < date_min:
                    date_min = iso_d
                if date_max is None or iso_d > date_max:
                    date_max = iso_d

            d_exact = _digest_fields(row)
            d_sig = _digest_fields(
                (ts_raw, from_bank, from_acct, to_bank, to_acct, amt_paid, curr_paid, amt_recv, curr_recv)
            )
            if d_exact in seen_exact_refs:
                duplicate_refs_exact += 1
            else:
                seen_exact_refs.add(d_exact)

            exact_digest_to_types[d_exact].add(current_type)
            sig_digest_to_types[d_sig].add(current_type)

    if current_type is not None:
        _finalize_block(closed_cleanly=False)

    summary = {
        "inventory": _audit_inventory(path),
        "block_count": block_count,
        "blocks_by_type": dict(blocks_by_type.most_common()),
        "description_variants_by_type": {
            k: dict(v.most_common(10)) for k, v in description_counts.items()
        },
        "total_transaction_references": total_refs,
        "unique_exact_references": len(seen_exact_refs),
        "duplicate_exact_references": duplicate_refs_exact,
        "unique_9field_signatures": len(sig_digest_to_types),
        "references_by_type": dict(refs_by_type.most_common()),
        "malformed_reference_rows": malformed_refs,
        "unclosed_blocks": unclosed_blocks,
        "orphan_end_lines": orphan_end_lines,
        "unexpected_lines_outside_blocks": unexpected_lines,
        "blank_lines": blank_lines,
        "non_1_label_references_in_patterns": non_laundering_tag_in_pattern,
        "min_date": date_min,
        "max_date": date_max,
        "references_after_2022_09_10": refs_past_sep10,
        "blocks_with_tx_after_2022_09_10": blocks_past_sep10,
        "blocks_spanning_multiple_splits": blocks_spanning_multiple_splits,
        "blocks_crossing_breakdown": dict(crossing_breakdown.most_common()),
        "pattern_tx_refs_by_split_and_type": {
            sp: dict(cnt.most_common()) for sp, cnt in sorted(pattern_split_tx_counts.items())
        },
        "pattern_blocks_touching_split_by_type": {
            sp: dict(cnt.most_common()) for sp, cnt in sorted(pattern_split_block_counts.items())
        },
    }
    return summary, exact_digest_to_types, sig_digest_to_types


def _audit_transactions(
    path: Path,
    accounts_exact: set[tuple[str, str]],
    accounts_stripped: set[tuple[str, str]],
    pattern_exact: dict[bytes, set[str]],
    pattern_sig: dict[bytes, set[str]],
) -> dict[str, Any]:
    had_bom = _detect_bom(path)
    encoding = "utf-8-sig" if had_bom else "utf-8"

    row_count = 0
    blank_lines = 0
    ragged_rows = 0
    missing_counts: Counter[str] = Counter()
    ws_padded_counts: Counter[str] = Counter()

    ts_cache: dict[str, tuple[datetime | None, str | None, str]] = {}
    ts_formats: Counter[str] = Counter()
    ts_invalid = 0
    ts_min: datetime | None = None
    ts_max: datetime | None = None
    ts_min_raw: str | None = None
    ts_max_raw: str | None = None

    amt_recv_issues: Counter[str] = Counter()
    amt_paid_issues: Counter[str] = Counter()
    same_currency_rows = 0
    cross_currency_rows = 0
    same_currency_equal = 0
    same_currency_recv_gt_paid = 0
    same_currency_recv_lt_paid = 0
    same_currency_max_abs_diff = Decimal("0")
    same_currency_diff_buckets: Counter[str] = Counter()

    label_counts: Counter[str] = Counter()
    self_transfer_rows = 0
    self_transfer_laundering = 0

    leading_zero_from_bank = 0
    leading_zero_from_acct = 0
    leading_zero_to_bank = 0
    leading_zero_to_acct = 0

    sender_unmatched_exact_rows = 0
    receiver_unmatched_exact_rows = 0
    sender_unmatched_stripped_rows = 0
    receiver_unmatched_stripped_rows = 0
    sender_unmatched_keys: set[tuple[str, str]] = set()
    receiver_unmatched_keys: set[tuple[str, str]] = set()
    sender_fixed_by_strip_keys: set[tuple[str, str]] = set()
    receiver_fixed_by_strip_keys: set[tuple[str, str]] = set()

    exact_seen: Counter[bytes] = Counter()
    sig_seen: Counter[bytes] = Counter()

    matched_pattern_exact_digests: set[bytes] = set()
    matched_pattern_sig_digests: set[bytes] = set()
    laundering_rows_in_pattern_exact = 0
    laundering_rows_not_in_pattern_exact = 0
    laundering_rows_in_pattern_sig = 0
    laundering_rows_not_in_pattern_sig = 0
    non_laundering_rows_in_pattern_exact = 0
    non_laundering_rows_in_pattern_sig = 0
    multi_type_laun = 0
    laundering_in_pattern_by_type: Counter[str] = Counter()

    daily_total: Counter[str] = Counter()
    daily_laundering: Counter[str] = Counter()
    format_total: Counter[str] = Counter()
    format_laundering: Counter[str] = Counter()
    paid_curr_total: Counter[str] = Counter()
    paid_curr_laundering: Counter[str] = Counter()
    recv_curr_total: Counter[str] = Counter()
    recv_curr_laundering: Counter[str] = Counter()
    cross_curr_pairs: Counter[str] = Counter()
    cross_curr_pairs_laundering: Counter[str] = Counter()
    split_total: Counter[str] = Counter()
    split_laundering: Counter[str] = Counter()
    split_pattern_type_laundering: dict[str, Counter[str]] = defaultdict(Counter)
    minute_counts: Counter[str] = Counter()

    with path.open("r", encoding=encoding, newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        if header is None:
            raise ValueError(f"Empty transactions CSV: {path}")

        expected_width = len(header)
        renamed_header = [
            "From Account (pos 2)" if i == 2 else "To Account (pos 4)" if i == 4 else c
            for i, c in enumerate(header)
        ]

        for row in reader:
            if row == []:
                blank_lines += 1
                continue
            row_count += 1
            if len(row) != expected_width:
                ragged_rows += 1
                continue

            for idx, cname in enumerate(renamed_header):
                val = row[idx]
                if val == "" or val.strip() == "":
                    missing_counts[cname] += 1
                elif val != val.strip():
                    ws_padded_counts[cname] += 1

            ts_raw, from_bank, from_acct, to_bank, to_acct, amt_recv_raw, curr_recv, amt_paid_raw, curr_paid, fmt, label = row

            cached_ts = ts_cache.get(ts_raw)
            if cached_ts is None:
                cached_ts = _parse_timestamp(ts_raw)
                ts_cache[ts_raw] = cached_ts
            dt, iso_d, ts_fmt = cached_ts
            ts_formats[ts_fmt] += 1
            if dt is None:
                ts_invalid += 1
            else:
                if ts_min is None or dt < ts_min:
                    ts_min = dt
                    ts_min_raw = ts_raw
                if ts_max is None or dt > ts_max:
                    ts_max = dt
                    ts_max_raw = ts_raw
                minute_counts[ts_raw] += 1

            amt_recv, recv_status = _parse_amount(amt_recv_raw)
            amt_paid, paid_status = _parse_amount(amt_paid_raw)
            amt_recv_issues[recv_status] += 1
            amt_paid_issues[paid_status] += 1

            if curr_recv == curr_paid:
                same_currency_rows += 1
                if amt_recv is not None and amt_paid is not None:
                    diff = amt_recv - amt_paid
                    if diff == 0:
                        same_currency_equal += 1
                    else:
                        if diff > 0:
                            same_currency_recv_gt_paid += 1
                        else:
                            same_currency_recv_lt_paid += 1
                        abs_diff = abs(diff)
                        if abs_diff > same_currency_max_abs_diff:
                            same_currency_max_abs_diff = abs_diff
                        if abs_diff <= Decimal("0.01"):
                            same_currency_diff_buckets["<=0.01"] += 1
                        elif abs_diff <= Decimal("1"):
                            same_currency_diff_buckets["(0.01, 1]"] += 1
                        else:
                            same_currency_diff_buckets[">1"] += 1
            else:
                cross_currency_rows += 1
                pair_key = f"{curr_paid} -> {curr_recv}"
                cross_curr_pairs[pair_key] += 1
                if label == "1":
                    cross_curr_pairs_laundering[pair_key] += 1

            label_counts[label] += 1
            is_laundering = label == "1"

            if from_bank.startswith("0") and len(from_bank) > 1:
                leading_zero_from_bank += 1
            if from_acct.startswith("0") and len(from_acct) > 1:
                leading_zero_from_acct += 1
            if to_bank.startswith("0") and len(to_bank) > 1:
                leading_zero_to_bank += 1
            if to_acct.startswith("0") and len(to_acct) > 1:
                leading_zero_to_acct += 1

            sender_key = (from_bank, from_acct)
            receiver_key = (to_bank, to_acct)
            if sender_key == receiver_key:
                self_transfer_rows += 1
                if is_laundering:
                    self_transfer_laundering += 1

            if sender_key not in accounts_exact:
                sender_unmatched_exact_rows += 1
                sender_unmatched_keys.add(sender_key)
                s_strip = (_strip_leading_zeros(from_bank), _strip_leading_zeros(from_acct))
                if s_strip not in accounts_stripped:
                    sender_unmatched_stripped_rows += 1
                else:
                    sender_fixed_by_strip_keys.add(sender_key)

            if receiver_key not in accounts_exact:
                receiver_unmatched_exact_rows += 1
                receiver_unmatched_keys.add(receiver_key)
                r_strip = (_strip_leading_zeros(to_bank), _strip_leading_zeros(to_acct))
                if r_strip not in accounts_stripped:
                    receiver_unmatched_stripped_rows += 1
                else:
                    receiver_fixed_by_strip_keys.add(receiver_key)

            d_exact = _digest_fields(row)
            d_sig = _digest_fields(
                (ts_raw, from_bank, from_acct, to_bank, to_acct, amt_paid_raw, curr_paid, amt_recv_raw, curr_recv)
            )
            exact_seen[d_exact] += 1
            sig_seen[d_sig] += 1

            in_pat_exact = d_exact in pattern_exact
            in_pat_sig = d_sig in pattern_sig
            if in_pat_exact:
                matched_pattern_exact_digests.add(d_exact)
            if in_pat_sig:
                matched_pattern_sig_digests.add(d_sig)

            if is_laundering:
                if in_pat_exact:
                    laundering_rows_in_pattern_exact += 1
                    pts = pattern_exact[d_exact]
                    if len(pts) > 1:
                        multi_type_laun += 1
                    for pt in pts:
                        laundering_in_pattern_by_type[pt] += 1
                        if iso_d is not None:
                            split_pattern_type_laundering[_classify_split(iso_d)][pt] += 1
                else:
                    laundering_rows_not_in_pattern_exact += 1
                if in_pat_sig:
                    laundering_rows_in_pattern_sig += 1
                else:
                    laundering_rows_not_in_pattern_sig += 1
            else:
                if in_pat_exact:
                    non_laundering_rows_in_pattern_exact += 1
                if in_pat_sig:
                    non_laundering_rows_in_pattern_sig += 1

            format_total[fmt] += 1
            paid_curr_total[curr_paid] += 1
            recv_curr_total[curr_recv] += 1
            if is_laundering:
                format_laundering[fmt] += 1
                paid_curr_laundering[curr_paid] += 1
                recv_curr_laundering[curr_recv] += 1

            if iso_d is not None:
                daily_total[iso_d] += 1
                sp = _classify_split(iso_d)
                split_total[sp] += 1
                if is_laundering:
                    daily_laundering[iso_d] += 1
                    split_laundering[sp] += 1

    exact_dup_groups = sum(1 for c in exact_seen.values() if c > 1)
    exact_dup_excess_rows = row_count - ragged_rows - len(exact_seen)
    sig_dup_groups = sum(1 for c in sig_seen.values() if c > 1)
    sig_dup_excess_rows = row_count - ragged_rows - len(sig_seen)

    missing_dates: list[str] = []
    if ts_min is not None and ts_max is not None:
        cur = ts_min.date()
        end = ts_max.date()
        while cur <= end:
            ds = cur.isoformat()
            if ds not in daily_total:
                missing_dates.append(ds)
            cur += timedelta(days=1)

    def _breakdown(totals: Counter[str], positives: Counter[str]) -> list[dict[str, Any]]:
        return [
            {
                "value": k,
                "total_rows": tot,
                "laundering_rows": positives.get(k, 0),
                "laundering_rate_pct": round((positives.get(k, 0) / tot) * 100, 4) if tot else None,
            }
            for k, tot in totals.most_common()
        ]

    daily_table = [
        {
            "date": d,
            "split": _classify_split(d),
            "total_rows": daily_total[d],
            "laundering_rows": daily_laundering.get(d, 0),
            "laundering_rate_pct": round((daily_laundering.get(d, 0) / daily_total[d]) * 100, 4)
            if daily_total[d]
            else None,
        }
        for d in sorted(daily_total)
    ]

    dup_headers = [c for c in dict.fromkeys(header) if header.count(c) > 1]
    all_unmatched_keys = sender_unmatched_keys | receiver_unmatched_keys
    all_fixed_by_strip_keys = sender_fixed_by_strip_keys | receiver_fixed_by_strip_keys

    return {
        "inventory": _audit_inventory(path),
        "header": header,
        "renamed_positional_header": renamed_header,
        "matches_expected_header": header == EXPECTED_TRANS_HEADER,
        "duplicate_headers": dup_headers,
        "row_count": row_count,
        "blank_lines": blank_lines,
        "ragged_rows": ragged_rows,
        "missing_or_blank_by_column": {c: missing_counts.get(c, 0) for c in renamed_header},
        "whitespace_padded_by_column": {c: ws_padded_counts.get(c, 0) for c in renamed_header},
        "timestamps": {
            "min_raw": ts_min_raw,
            "max_raw": ts_max_raw,
            "invalid_count": ts_invalid,
            "detected_formats": dict(ts_formats.most_common()),
            "distinct_minutes": len(minute_counts),
            "minutes_with_multiple_rows": sum(1 for c in minute_counts.values() if c > 1),
            "max_rows_in_single_minute": max(minute_counts.values()) if minute_counts else 0,
            "missing_dates_in_range": missing_dates,
        },
        "amounts": {
            "amount_received_status_counts": dict(amt_recv_issues.most_common()),
            "amount_paid_status_counts": dict(amt_paid_issues.most_common()),
            "same_currency_rows": same_currency_rows,
            "cross_currency_rows": cross_currency_rows,
            "same_currency_equal": same_currency_equal,
            "same_currency_received_gt_paid": same_currency_recv_gt_paid,
            "same_currency_received_lt_paid": same_currency_recv_lt_paid,
            "same_currency_max_abs_diff": str(same_currency_max_abs_diff),
            "same_currency_diff_buckets": dict(same_currency_diff_buckets.most_common()),
        },
        "labels": dict(label_counts.most_common()),
        "duplicates": {
            "unique_exact_rows": len(exact_seen),
            "exact_duplicate_groups": exact_dup_groups,
            "exact_duplicate_excess_rows": exact_dup_excess_rows,
            "unique_9field_signatures": len(sig_seen),
            "signature_repeat_groups": sig_dup_groups,
            "signature_repeat_excess_rows": sig_dup_excess_rows,
        },
        "self_transfers": {
            "rows": self_transfer_rows,
            "laundering_rows": self_transfer_laundering,
        },
        "leading_zeros": {
            "from_bank_rows": leading_zero_from_bank,
            "from_account_rows": leading_zero_from_acct,
            "to_bank_rows": leading_zero_to_bank,
            "to_account_rows": leading_zero_to_acct,
        },
        "account_reconciliation": {
            "sender_unmatched_exact_rows": sender_unmatched_exact_rows,
            "receiver_unmatched_exact_rows": receiver_unmatched_exact_rows,
            "distinct_sender_unmatched_exact": len(sender_unmatched_keys),
            "distinct_receiver_unmatched_exact": len(receiver_unmatched_keys),
            "distinct_all_unmatched_exact": len(all_unmatched_keys),
            "sender_unmatched_after_zero_strip_rows": sender_unmatched_stripped_rows,
            "receiver_unmatched_after_zero_strip_rows": receiver_unmatched_stripped_rows,
            "distinct_unmatched_resolved_by_zero_strip": len(all_fixed_by_strip_keys),
        },
        "pattern_reconciliation": {
            "unique_pattern_exact_refs": len(pattern_exact),
            "matched_pattern_exact_refs": len(matched_pattern_exact_digests),
            "unmatched_pattern_exact_refs": len(set(pattern_exact.keys()) - matched_pattern_exact_digests),
            "unique_pattern_9field_sigs": len(pattern_sig),
            "matched_pattern_9field_sigs": len(matched_pattern_sig_digests),
            "unmatched_pattern_9field_sigs": len(set(pattern_sig.keys()) - matched_pattern_sig_digests),
            "laundering_rows_in_pattern_exact": laundering_rows_in_pattern_exact,
            "laundering_rows_not_in_pattern_exact": laundering_rows_not_in_pattern_exact,
            "laundering_rows_in_pattern_sig": laundering_rows_in_pattern_sig,
            "laundering_rows_not_in_pattern_sig": laundering_rows_not_in_pattern_sig,
            "non_laundering_rows_in_pattern_exact": non_laundering_rows_in_pattern_exact,
            "non_laundering_rows_in_pattern_sig": non_laundering_rows_in_pattern_sig,
            "laundering_rows_matching_multiple_pattern_types": multi_type_laun,
            "laundering_rows_by_pattern_type": dict(laundering_in_pattern_by_type.most_common()),
        },
        "daily_stats": daily_table,
        "split_stats": {
            sp: {
                "total_rows": split_total.get(sp, 0),
                "laundering_rows": split_laundering.get(sp, 0),
                "laundering_rate_pct": (
                    round((split_laundering.get(sp, 0) / split_total[sp]) * 100, 4)
                    if split_total.get(sp, 0)
                    else None
                ),
                "laundering_by_pattern_type": dict(split_pattern_type_laundering.get(sp, Counter()).most_common()),
            }
            for sp in sorted(split_total)
        },
        "by_payment_format": _breakdown(format_total, format_laundering),
        "by_payment_currency": _breakdown(paid_curr_total, paid_curr_laundering),
        "by_receiving_currency": _breakdown(recv_curr_total, recv_curr_laundering),
        "cross_currency_pairs_top15": [
            {
                "pair": pair,
                "total_rows": cnt,
                "laundering_rows": cross_curr_pairs_laundering.get(pair, 0),
            }
            for pair, cnt in cross_curr_pairs.most_common(15)
        ],
    }


def run_audit(
    data_dir: str | Path,
    *,
    source_note: str = "Local directory supplied by user; verify exact Kaggle URL/release/licence separately.",
) -> dict[str, Any]:
    root = Path(data_dir)
    trans_path = root / TRANS_FILE
    accounts_path = root / ACCOUNTS_FILE
    patterns_path = root / PATTERNS_FILE

    missing = [p.name for p in (trans_path, accounts_path, patterns_path) if not p.is_file()]
    if missing:
        raise FileNotFoundError(f"Missing required HI-Small file(s) in {root}: {', '.join(missing)}")

    accounts_summary, accounts_exact, accounts_stripped = _audit_accounts(accounts_path)
    patterns_summary, pattern_exact, pattern_sig = _parse_patterns(patterns_path)
    trans_summary = _audit_transactions(
        trans_path,
        accounts_exact,
        accounts_stripped,
        pattern_exact,
        pattern_sig,
    )

    return {
        "audit_version": "hi-small-audit-v2-complete-patterns",
        "source_note": source_note,
        "privacy_note": "Aggregate statistics only. Contains no raw bank names, entity IDs, account numbers, or transaction rows.",
        "files": {
            TRANS_FILE: trans_summary,
            ACCOUNTS_FILE: accounts_summary,
            PATTERNS_FILE: patterns_summary,
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Phases A-C audit on local IBM HI-Small dataset (aggregate JSON only)."
    )
    parser.add_argument(
        "data_dir",
        type=Path,
        help="Directory containing HI-Small_Trans.csv, HI-Small_accounts.csv, HI-Small_Patterns.txt.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output path for aggregate JSON report (prints to stdout if omitted).",
    )
    args = parser.parse_args(argv)

    try:
        report = run_audit(args.data_dir)
    except (FileNotFoundError, OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    payload = json.dumps(report, indent=2) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
        print(f"Wrote aggregate audit JSON to {args.out}")
    else:
        print(payload, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
