"""Phase E experiment runner aligned strictly with phase-e-protocol-v2.1.

DO NOT execute on IBM HI-Small data until explicitly approved after code review.

Guarantees:
  - Validates exact frozen JSON blocks from PHASE_E_EXPERIMENT_PROTOCOL.md before
    loading any data; derives run counts and feature sets directly from the
    validated protocol rather than duplicating hard-coded ablation lists.
  - Positional CSV reading (duplicate 'Account' header at indices 2 and 4).
  - Derived Bank ID normalization (raw.lstrip('0') or '0'); raw columns untouched.
  - Hard temporal cutoff: Sep 1 is warm-up history ONLY; Sep 2-6 is training ONLY;
    Sep 7 and Sep 8 are validation (evaluated separately + pooled); Sep 9 and later
    are NEVER loaded into memory, state, or evaluation.
  - Self-transfers stay in training/prediction pools (Decision 5) but are excluded
    from all graph state (degrees, reverse edges, intervals, ratios, counters).
  - Strictly earlier-minute causality (occurred_minute < m); same-minute rows are
    batched after scoring.
  - Missing `recv_to_fwd_interval_min` is stored as NaN (never silently imputed to 0).
  - `same_curr_ratio_in_50_125` is excluded with status `excluded_for_invalid_evidence`
    and rejected if ever requested in a feature list.
  - Runs all frozen comparisons derived from the protocol (21 runs for v2.1:
    1 ACH-only rule + 10 Arm B primary + 10 Arm C) with identical frozen
    LGBMClassifier hyperparameters and seed.
  - Feature retention rule: retain if passes EITHER add-one OR remove-one; record
    which test(s) passed; Arm B (payment-format-free) is PRIMARY.
  - Stops loudly on unknown categories, invalid amounts, invalid timestamps, or
    missing values requiring an unspecified default.
  - Saves artifacts under ignored `local_data/` with NO raw account IDs or bank names.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import importlib.metadata
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

TRANS_FILE = "HI-Small_Trans.csv"
PATTERNS_FILE = "HI-Small_Patterns.txt"

WARMUP_DATE = "2022-09-01"
TRAIN_START = "2022-09-02"
TRAIN_END = "2022-09-06"
VAL_DAY_1 = "2022-09-07"
VAL_DAY_2 = "2022-09-08"
MAX_ALLOWED_DATE = VAL_DAY_2  # HARD STOP: Sep 9+ NEVER loaded!
EPOCH = datetime(2022, 9, 1, 0, 0)

TS_RE = re.compile(r"^\d{4}/\d{2}/\d{2} \d{2}:\d{2}$")
BEGIN_RE = re.compile(r"^BEGIN LAUNDERING ATTEMPT - ([^:]+?)(?::\s*(.*))?$")
END_RE = re.compile(r"^END LAUNDERING ATTEMPT - ([^:]+?)\s*$")

PROTOCOL_VERSION = "phase-e-protocol-v2.1"
EXPECTED_HYPERPARAMS: dict[str, Any] = {
    "objective": "binary",
    "boosting_type": "gbdt",
    "n_estimators": 200,
    "learning_rate": 0.05,
    "num_leaves": 31,
    "max_depth": 6,
    "min_child_samples": 100,
    "subsample": 0.8,
    "subsample_freq": 1,
    "colsample_bytree": 0.8,
    "reg_alpha": 0.0,
    "reg_lambda": 1.0,
    "random_state": 42,
    "n_jobs": 4,
    "deterministic": True,
    "force_row_wise": True,
    "importance_type": "gain",
    "class_weight": None,
    "verbose": -1,
}
EXPECTED_BUDGETS = {"primary_daily_top_k": 100, "secondary_daily_top_k": 500}
EXPECTED_KEEP_RULE = {
    "min_rel_pooled_pr_auc_gain": 0.05,
    "min_rel_pooled_pr_auc_degradation": 0.05,
    "require_non_negative_sep7": True,
    "require_non_negative_sep8": True,
}
COMPUTED_FEATURE_COLUMNS = frozenset(
    {
        "amount_paid",
        "payment_currency",
        "hour_of_day",
        "payment_format",
        "reverse_edge_prior_24h",
        "new_receiver_edge",
        "sender_in_to_out_ratio_6h",
        "no_earlier_receipt",
        "recv_to_fwd_interval_min",
    }
)
PRIMARY_ARM_LABEL = "arm_b (payment-format-free)"

PROHIBITED_ALWAYS = frozenset(
    {
        "same_curr_ratio_in_50_125",
        "is_cross_currency",
        "receiving_currency",
        "from_bank",
        "from_account",
        "to_bank",
        "to_account",
        "entity_id",
        "bank_name",
        "entity_name",
        "is_laundering",
        "pattern_type",
        "pattern_description",
        "pattern_block_id",
        "row_number",
    }
)
FORMAT_SHORTCUT_COLS = frozenset({"payment_format", "is_ach", "is_ach_control"})
REPO_ROOT = Path(__file__).resolve().parents[1]


class ProtocolError(ValueError):
    """Raised when protocol doc, feature sets, or data violate frozen rules."""


def _sha256_streaming(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            h.update(chunk)
    return h.hexdigest()


def _norm_bank(raw: str) -> str:
    s = raw.lstrip("0")
    return s if s != "" else "0"


def _to_minute_and_hour(ts_raw: str) -> tuple[int, int, str]:
    if not TS_RE.match(ts_raw):
        raise ProtocolError(f"Invalid timestamp format (expected YYYY/MM/DD HH:MM): {ts_raw!r}")
    try:
        dt = datetime(
            int(ts_raw[0:4]),
            int(ts_raw[5:7]),
            int(ts_raw[8:10]),
            int(ts_raw[11:13]),
            int(ts_raw[14:16]),
        )
    except ValueError as exc:
        raise ProtocolError(f"Invalid calendar timestamp: {ts_raw!r}") from exc
    m_idx = int((dt - EPOCH).total_seconds() // 60)
    return m_idx, dt.hour, dt.strftime("%Y-%m-%d")


def _parse_positive_amount(raw: str, field_name: str) -> float:
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise ProtocolError(f"Non-numeric {field_name}: {raw!r}") from exc
    if not dec.is_finite() or dec <= 0:
        raise ProtocolError(f"Non-positive or non-finite {field_name}: {raw!r}")
    return float(dec)


def _check_feature_list(
    features: list[str],
    *,
    allow_payment_format: bool,
    excluded_cols: frozenset[str] = frozenset(),
) -> None:
    forbidden = PROHIBITED_ALWAYS | frozenset(c.lower() for c in excluded_cols)
    for f in features:
        low = f.lower()
        if low in forbidden:
            raise ProtocolError(f"Prohibited/excluded column in feature list: {f}")
        if not allow_payment_format and low in FORMAT_SHORTCUT_COLS:
            raise ProtocolError(f"Format shortcut disallowed in payment-format-free arm: {f}")


def expected_total_runs(proto: dict[str, Any]) -> int:
    """Derive exact total comparison run count directly from the frozen protocol."""
    n_units = len(proto["feature_sets"]["graph_candidate_units"])
    runs_per_arm = 2 + 2 * n_units  # baseline + add-one + full + remove-one
    return 1 + 2 * runs_per_arm  # 1 ACH-only rule + Arm B + Arm C


def validate_manifest(manifest: dict[str, Any], proto: dict[str, Any]) -> None:
    """Validate run manifest consistency directly against the frozen protocol."""
    expected_runs = expected_total_runs(proto)
    if manifest.get("protocol_version") != proto["protocol_version"]:
        raise ProtocolError(
            f"Manifest protocol_version {manifest.get('protocol_version')!r} != {proto['protocol_version']!r}"
        )
    if manifest.get("protocol_sha256") != proto["protocol_sha256"]:
        raise ProtocolError("Manifest protocol_sha256 mismatch")
    if manifest.get("total_runs") != expected_runs:
        raise ProtocolError(f"Manifest total_runs {manifest.get('total_runs')} != expected {expected_runs}")
    if manifest.get("primary_arm") != PRIMARY_ARM_LABEL:
        raise ProtocolError(f"Manifest primary_arm {manifest.get('primary_arm')!r} != {PRIMARY_ARM_LABEL!r}")
    if manifest.get("excluded_for_invalid_evidence") != proto["feature_sets"].get("excluded_for_invalid_evidence", {}):
        raise ProtocolError("Manifest excluded_for_invalid_evidence mismatch")
    if manifest.get("excluded_failed_phase_d") != proto["feature_sets"].get("excluded_failed_phase_d", {}):
        raise ProtocolError("Manifest excluded_failed_phase_d mismatch")
    expected_unit_keys = set(proto["feature_sets"]["graph_candidate_units"].keys())
    if set(manifest.get("primary_retention_arm_b", {}).keys()) != expected_unit_keys:
        raise ProtocolError("Manifest primary_retention_arm_b keys mismatch protocol graph units")
    if set(manifest.get("comparison_retention_arm_c", {}).keys()) != expected_unit_keys:
        raise ProtocolError("Manifest comparison_retention_arm_c keys mismatch protocol graph units")


def _extract_json_blocks(text: str) -> list[dict[str, Any]]:
    return [json.loads(b) for b in re.findall(r"```json\s*(\{.*?\})\s*```", text, flags=re.DOTALL)]


def load_and_verify_protocol(proto_path: Path) -> dict[str, Any]:
    """Load and strictly verify all 4 frozen JSON blocks from PHASE_E_EXPERIMENT_PROTOCOL.md."""
    if not proto_path.is_file():
        raise ProtocolError(f"Protocol file not found: {proto_path}")
    text = proto_path.read_text(encoding="utf-8")
    if PROTOCOL_VERSION not in text:
        raise ProtocolError(f"Expected protocol version '{PROTOCOL_VERSION}' in {proto_path}")

    blocks = _extract_json_blocks(text)
    if len(blocks) != 4:
        raise ProtocolError(f"Expected 4 JSON blocks in {proto_path}, found {len(blocks)}")

    hyperparams, feature_sets, budgets, keep_rule = blocks
    if hyperparams != EXPECTED_HYPERPARAMS:
        raise ProtocolError("FROZEN_HYPERPARAMS mismatch against runner constants")
    if budgets != EXPECTED_BUDGETS:
        raise ProtocolError("FROZEN_BUDGETS mismatch against runner constants")
    if keep_rule != EXPECTED_KEEP_RULE:
        raise ProtocolError("FROZEN_KEEP_RULE mismatch against runner constants")

    base_b = feature_sets.get("non_graph_baseline_no_format")
    base_c = feature_sets.get("non_graph_baseline_with_format")
    graph_units = feature_sets.get("graph_candidate_units")
    excluded_invalid = feature_sets.get("excluded_for_invalid_evidence")
    excluded_failed = feature_sets.get("excluded_failed_phase_d")

    if not isinstance(base_b, list) or not base_b:
        raise ProtocolError("non_graph_baseline_no_format must be a non-empty list")
    if base_c != [*base_b, "payment_format"]:
        raise ProtocolError("non_graph_baseline_with_format must equal baseline_no_format + ['payment_format']")
    if not isinstance(graph_units, dict) or not graph_units:
        raise ProtocolError("graph_candidate_units must be a non-empty mapping")
    if not isinstance(excluded_invalid, dict) or "same_curr_ratio_in_50_125" not in excluded_invalid:
        raise ProtocolError("excluded_for_invalid_evidence must include same_curr_ratio_in_50_125")
    if not isinstance(excluded_failed, dict):
        raise ProtocolError("excluded_failed_phase_d must be a mapping")

    for unit_name, unit_cols in graph_units.items():
        if not isinstance(unit_cols, list) or not unit_cols or not all(isinstance(c, str) for c in unit_cols):
            raise ProtocolError(f"Invalid column list for graph unit {unit_name!r}")

    graph_cols = [c for cols in graph_units.values() for c in cols]
    if len(graph_cols) != len(set(graph_cols)):
        raise ProtocolError("Duplicate column across graph_candidate_units")
    if not set(base_b).isdisjoint(graph_cols):
        raise ProtocolError("non_graph_baseline_no_format overlaps graph_candidate_units")

    expected_full_b = [*base_b, *graph_cols]
    expected_full_c = [*base_c, *graph_cols]
    if feature_sets.get("full_model_no_format") != expected_full_b:
        raise ProtocolError("full_model_no_format mismatch against baseline + graph_candidate_units")
    if feature_sets.get("full_model_with_format") != expected_full_c:
        raise ProtocolError("full_model_with_format mismatch against baseline + graph_candidate_units")

    unknown_cols = set(expected_full_c) - COMPUTED_FEATURE_COLUMNS
    if unknown_cols:
        raise ProtocolError(f"Protocol requests unsupported feature columns: {sorted(unknown_cols)}")

    excluded_cols = frozenset(excluded_invalid.keys()) | frozenset(excluded_failed.keys())
    _check_feature_list(expected_full_b, allow_payment_format=False, excluded_cols=excluded_cols)
    _check_feature_list(expected_full_c, allow_payment_format=True, excluded_cols=excluded_cols)

    return {
        "protocol_version": PROTOCOL_VERSION,
        "protocol_sha256": _sha256_streaming(proto_path),
        "hyperparams": hyperparams,
        "feature_sets": feature_sets,
        "budgets": budgets,
        "keep_rule": keep_rule,
    }


def build_ablation_feature_sets(
    baseline: list[str],
    graph_units: dict[str, list[str]],
) -> list[tuple[str, list[str]]]:
    """Return ordered list of (2 + 2*len(graph_units)) (run_suffix, feature_cols) specs per arm."""
    all_graph_cols = [col for cols in graph_units.values() for col in cols]
    full = [*baseline, *all_graph_cols]
    runs: list[tuple[str, list[str]]] = [("baseline", list(baseline))]
    for unit_name, unit_cols in graph_units.items():
        runs.append((f"add_one:{unit_name}", [*baseline, *unit_cols]))
    runs.append(("full", full))
    for unit_name, unit_cols in graph_units.items():
        runs.append((f"remove_one:{unit_name}", [c for c in full if c not in unit_cols]))
    return runs


def _load_pattern_keys_upto_val(patterns_path: Path) -> set[tuple[str, ...]]:
    """Load ONLY pattern transaction tuples dated <= 2022-09-08 (never Sep 9+)."""
    keys: set[tuple[str, ...]] = set()
    cur_type: str | None = None
    with patterns_path.open("r", encoding="utf-8") as handle:
        for raw in handle:
            ln = raw.rstrip("\r\n")
            if not ln.strip():
                continue
            if BEGIN_RE.match(ln):
                cur_type = "active"
                continue
            if END_RE.match(ln):
                cur_type = None
                continue
            if cur_type is not None:
                row = next(csv.reader([ln]))
                if len(row) != 11:
                    raise ProtocolError(f"Malformed pattern row (expected 11 fields): got {len(row)}")
                d_iso = row[0][:10].replace("/", "-")
                if WARMUP_DATE <= d_iso <= MAX_ALLOWED_DATE:
                    keys.add(tuple(row))
    return keys


def build_feature_splits(
    data_dir: Path,
    proto: dict[str, Any],
) -> tuple[dict[str, pd.DataFrame], dict[str, Any]]:
    """Build strictly causal train (Sep 2-6), val_sep7, and val_sep8 DataFrames.

    Hard stops before loading any row dated >= 2022-09-09 into state or output.
    """
    trans_path = data_dir / TRANS_FILE
    patterns_path = data_dir / PATTERNS_FILE
    for p in (trans_path, patterns_path):
        if not p.is_file():
            raise FileNotFoundError(f"Missing required file: {p}")

    curr_cats: list[str] = proto["feature_sets"]["payment_currency_categories"]
    fmt_cats: list[str] = proto["feature_sets"]["payment_format_categories"]
    curr_cat_set = set(curr_cats)
    fmt_cat_set = set(fmt_cats)

    pat_keys = _load_pattern_keys_upto_val(patterns_path)

    # Read ONLY rows <= 2022-09-08.
    minute_cache: dict[str, tuple[int, int, str]] = {}
    acct_to_id: dict[tuple[str, str], int] = {}
    curr_to_id = {c: i for i, c in enumerate(curr_cats)}
    by_minute: dict[int, list[tuple[int, int, float, float, int, int, str, int, int, bool, bool, str]]] = defaultdict(list)
    minute_to_date: dict[int, str] = {}
    skipped_sep9_plus = 0
    rows_seen_le_sep8 = 0

    def _aid(nb: str, a: str) -> int:
        k = (nb, a)
        i = acct_to_id.get(k)
        if i is None:
            i = len(acct_to_id)
            acct_to_id[k] = i
        return i

    with trans_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader, None)
        if header is None or len(header) != 11:
            raise ProtocolError(f"Unexpected transactions header length: {header}")
        if header[2] != "Account" or header[4] != "Account":
            raise ProtocolError(f"Expected duplicate 'Account' headers at positions 2 and 4: {header}")

        for line_no, row in enumerate(reader, start=2):
            if len(row) != 11:
                raise ProtocolError(f"Malformed transaction row at line {line_no}: expected 11 fields, got {len(row)}")
            ts_raw = row[0]
            date_iso_fast = ts_raw[:10].replace("/", "-")
            if date_iso_fast > MAX_ALLOWED_DATE:
                skipped_sep9_plus += 1
                continue  # HARD ISOLATION: Sep 9+ never enters memory, state, or features!

            cached = minute_cache.get(ts_raw)
            if cached is None:
                cached = _to_minute_and_hour(ts_raw)
                minute_cache[ts_raw] = cached
                minute_to_date[cached[0]] = cached[2]
            m_idx, hour_of_day, date_iso = cached

            if date_iso < WARMUP_DATE:
                raise ProtocolError(f"Unexpected row before warm-up ({WARMUP_DATE}) at line {line_no}: {date_iso}")
            if date_iso > MAX_ALLOWED_DATE:
                skipped_sep9_plus += 1
                continue

            fb, fa, tb, ta = row[1], row[2], row[3], row[4]
            if not fb or not fa or not tb or not ta:
                raise ProtocolError(f"Blank bank/account field at line {line_no}")
            amt_recv = _parse_positive_amount(row[5], "Amount Received")
            curr_recv = row[6]
            amt_paid = _parse_positive_amount(row[7], "Amount Paid")
            curr_paid = row[8]
            pay_fmt = row[9]
            label_raw = row[10]

            if curr_paid not in curr_cat_set:
                raise ProtocolError(f"Unknown payment_currency {curr_paid!r} at line {line_no}")
            if curr_recv not in curr_cat_set:
                raise ProtocolError(f"Unknown receiving_currency {curr_recv!r} at line {line_no}")
            if pay_fmt not in fmt_cat_set:
                raise ProtocolError(f"Unknown payment_format {pay_fmt!r} at line {line_no}")
            if label_raw not in ("0", "1"):
                raise ProtocolError(f"Unexpected Is Laundering label {label_raw!r} at line {line_no}")

            rows_seen_le_sep8 += 1
            nfb = _norm_bank(fb)
            ntb = _norm_bank(tb)
            is_self = nfb == ntb and fa == ta
            is_l = 1 if label_raw == "1" else 0
            in_pat = bool(is_l and (tuple(row) in pat_keys))

            # Exclude the target from both ranking and duplicate sensitivity.
            transaction = json.dumps(row[:10], ensure_ascii=False, separators=(",", ":"))
            row_hash = hashlib.blake2b(transaction.encode("utf-8"), digest_size=12).hexdigest()
            by_minute[m_idx].append(
                (
                    _aid(nfb, fa),
                    _aid(ntb, ta),
                    amt_paid,
                    amt_recv,
                    curr_to_id[curr_paid],
                    curr_to_id[curr_recv],
                    pay_fmt,
                    hour_of_day,
                    is_l,
                    is_self,
                    in_pat,
                    row_hash,
                )
            )

    # Strictly earlier-minute causal replay (Sep 1 updates state only).
    last_in_min: dict[int, int] = {}
    in_history_6h: dict[int, deque[tuple[int, int]]] = defaultdict(deque)
    out_history_6h: dict[int, deque[tuple[int, int]]] = defaultdict(deque)
    prior_edges_all: set[tuple[int, int]] = set()
    prior_edges_24h: dict[tuple[int, int], int] = {}

    split_records: dict[str, list[dict[str, Any]]] = {
        "train": [],
        "val_sep7": [],
        "val_sep8": [],
    }
    warmup_rows = 0

    def _prune(dq: deque[tuple[int, int]], cutoff: int) -> None:
        while dq and dq[0][0] < cutoff:
            dq.popleft()

    for m in sorted(by_minute):
        txs = by_minute[m]
        cutoff_6h = m - 360
        cutoff_24h = m - 1440
        date_iso = minute_to_date[m]

        target_split: str | None
        if date_iso == WARMUP_DATE:
            target_split = None
            warmup_rows += len(txs)
        elif TRAIN_START <= date_iso <= TRAIN_END:
            target_split = "train"
        elif date_iso == VAL_DAY_1:
            target_split = "val_sep7"
        elif date_iso == VAL_DAY_2:
            target_split = "val_sep8"
        else:
            raise ProtocolError(f"Unexpected date inside causal loop: {date_iso}")

        # Step 1: Score using strictly earlier-minute state (<= m - 1).
        if target_split is not None:
            out_list = split_records[target_split]
            # Identical transactions share a timestamp, so counts need only span this minute.
            occurrences: Counter[str] = Counter()
            for sid, rid, amt_paid, amt_recv, cid_paid, cid_recv, pay_fmt, hour_d, is_l, is_self, in_pat, row_hash in txs:
                if is_self:
                    # Decision 5: self-transfers kept in pool, excluded from graph state.
                    # Their causal graph features still read sender's non-self history (reverse_edge=0).
                    has_rev = 0
                    is_new = 0
                else:
                    rev_m = prior_edges_24h.get((rid, sid))
                    has_rev = 1 if (rev_m is not None and rev_m >= cutoff_24h) else 0
                    is_new = 0 if (sid, rid) in prior_edges_all else 1

                li = last_in_min.get(sid)
                if li is None:
                    no_receipt = 1
                    interval_min = float("nan")
                else:
                    no_receipt = 0
                    interval_min = float(m - li)

                s_in_dq = in_history_6h.get(sid)
                if s_in_dq:
                    _prune(s_in_dq, cutoff_6h)
                    s_in_tx = len(s_in_dq)
                else:
                    s_in_tx = 0

                s_out_dq = out_history_6h.get(sid)
                if s_out_dq:
                    _prune(s_out_dq, cutoff_6h)
                    s_out_tx = len(s_out_dq)
                else:
                    s_out_tx = 0

                # Source order distinguishes repeated transactions only for tie-breaking.
                occurrences[row_hash] += 1
                occurrence = occurrences[row_hash]
                is_exact_dup = target_split != "train" and occurrence > 1

                out_list.append(
                    {
                        "amount_paid": amt_paid,
                        "payment_currency": curr_cats[cid_paid],
                        "hour_of_day": hour_d,
                        "payment_format": pay_fmt,
                        "reverse_edge_prior_24h": has_rev,
                        "new_receiver_edge": is_new,
                        "sender_in_to_out_ratio_6h": s_in_tx / (s_out_tx + 1.0),
                        "no_earlier_receipt": no_receipt,
                        "recv_to_fwd_interval_min": interval_min,
                        "_label": is_l,
                        "_in_pattern": in_pat,
                        "_occurred_minute": m,
                        "_canonical_key": f"{row_hash}:{occurrence:012d}",
                        "_is_exact_dup": is_exact_dup,
                    }
                )

        # Step 2: Update rolling state strictly AFTER scoring all rows in minute m (non-self only!).
        for sid, rid, _amt_paid, _amt_recv, _cid_paid, _cid_recv, _pay_fmt, _hour_d, _is_l, is_self, _in_pat, _row_hash in txs:
            if is_self:
                continue
            last_in_min[rid] = m
            in_history_6h[rid].append((m, sid))
            out_history_6h[sid].append((m, rid))
            prior_edges_all.add((sid, rid))
            prior_edges_24h[(sid, rid)] = m

    dfs: dict[str, pd.DataFrame] = {}
    for sp, records in split_records.items():
        df = pd.DataFrame(records)
        if not df.empty:
            df["payment_currency"] = pd.Categorical(df["payment_currency"], categories=curr_cats)
            df["payment_format"] = pd.Categorical(df["payment_format"], categories=fmt_cats)
        dfs[sp] = df

    meta = {
        "rows_seen_le_sep8": rows_seen_le_sep8,
        "rows_skipped_sep9_plus": skipped_sep9_plus,
        "warmup_sep1_rows": warmup_rows,
        "train_rows": len(dfs["train"]),
        "val_sep7_rows": len(dfs["val_sep7"]),
        "val_sep8_rows": len(dfs["val_sep8"]),
        "train_positives": int(dfs["train"]["_label"].sum()) if not dfs["train"].empty else 0,
        "val_sep7_positives": int(dfs["val_sep7"]["_label"].sum()) if not dfs["val_sep7"].empty else 0,
        "val_sep8_positives": int(dfs["val_sep8"]["_label"].sum()) if not dfs["val_sep8"].empty else 0,
        "trans_sha256": _sha256_streaming(trans_path),
        "patterns_sha256": _sha256_streaming(patterns_path),
    }
    return dfs, meta


def _top_k_metrics(
    scores: np.ndarray,
    labels: np.ndarray,
    minutes: np.ndarray,
    keys: np.ndarray,
    k: int,
) -> dict[str, Any]:
    order = sorted(range(len(scores)), key=lambda i: (-float(scores[i]), int(minutes[i]), str(keys[i])))
    sel = order[:k]
    tp = int(labels[sel].sum()) if sel else 0
    fp = len(sel) - tp
    total_pos = int(labels.sum())
    return {
        "k": k,
        "selected": len(sel),
        "tp": tp,
        "fp": fp,
        "precision": round(tp / len(sel), 6) if sel else None,
        "recall": round(tp / total_pos, 6) if total_pos else None,
        "pos_total": total_pos,
    }


def _score_split(
    scores: np.ndarray,
    df: pd.DataFrame,
    budgets: dict[str, int],
) -> dict[str, Any]:
    labels = df["_label"].to_numpy(dtype=int)
    minutes = df["_occurred_minute"].to_numpy(dtype=int)
    keys = df["_canonical_key"].to_numpy()
    in_pat = df["_in_pattern"].to_numpy(dtype=bool)
    pos_total = int(labels.sum())
    ap = float(average_precision_score(labels, scores)) if 0 < pos_total < len(labels) else None
    top_p = _top_k_metrics(scores, labels, minutes, keys, budgets["primary_daily_top_k"])
    top_s = _top_k_metrics(scores, labels, minutes, keys, budgets["secondary_daily_top_k"])
    pat_pos = int((labels & in_pat.astype(int)).sum())
    unassigned_pos = pos_total - pat_pos

    # Duplicate sensitivity (exclude exact dup rows on this validation day)
    keep_mask = ~df["_is_exact_dup"].to_numpy(dtype=bool)
    ap_no_dup = (
        float(average_precision_score(labels[keep_mask], scores[keep_mask]))
        if 0 < int(labels[keep_mask].sum()) < int(keep_mask.sum())
        else None
    )

    return {
        "rows": len(df),
        "pos_total": pos_total,
        "neg_total": len(df) - pos_total,
        "pattern_assigned_pos": pat_pos,
        "unassigned_pos": unassigned_pos,
        "base_rate": round(pos_total / len(df), 6) if len(df) else None,
        "pr_auc": ap,
        "pr_auc_without_exact_dups": ap_no_dup,
        "exact_dups_removed_for_sensitivity": int((~keep_mask).sum()),
        "top_primary": top_p,
        "top_secondary": top_s,
    }


def _evaluate_retention(
    arm_results: dict[str, dict[str, Any]],
    arm_prefix: str,
    graph_units: dict[str, list[str]],
    keep_rule: dict[str, Any],
) -> dict[str, Any]:
    """Retain a unit if it passes EITHER add-one OR remove-one; record which test(s) passed."""
    def checked_result(arm: str) -> dict[str, Any]:
        name = f"{arm_prefix}:{arm}"
        result = arm_results[name]
        for split in ("sep7", "sep8", "pooled"):
            if result[split]["pr_auc"] is None:
                raise ProtocolError(
                    f"Cannot evaluate retention for {name} on {split}: "
                    "average precision requires both positive and negative labels"
                )
        return result

    base = checked_result("baseline")
    full = checked_result("full")
    min_gain = Decimal(str(keep_rule["min_rel_pooled_pr_auc_gain"]))
    min_deg = Decimal(str(keep_rule["min_rel_pooled_pr_auc_degradation"]))

    decisions: dict[str, Any] = {}
    for unit_name in graph_units:
        add_r = checked_result(f"add_one:{unit_name}")
        rem_r = checked_result(f"remove_one:{unit_name}")

        # Add-one: gain relative to genuine non-graph baseline
        b_pool = Decimal(str(base["pooled"]["pr_auc"]))
        a_pool = Decimal(str(add_r["pooled"]["pr_auc"]))
        add_rel_gain = ((a_pool - b_pool) / b_pool) if b_pool > 0 else Decimal("0")
        add_d7 = add_r["sep7"]["pr_auc"] - base["sep7"]["pr_auc"]
        add_d8 = add_r["sep8"]["pr_auc"] - base["sep8"]["pr_auc"]
        add_pass = (add_rel_gain >= min_gain) and (add_d7 >= 0.0) and (add_d8 >= 0.0)

        # Remove-one: degradation relative to FULL; daily delta = AP(full) - AP(full without feature)
        f_pool = Decimal(str(full["pooled"]["pr_auc"]))
        w_pool = Decimal(str(rem_r["pooled"]["pr_auc"]))
        rem_rel_deg = ((f_pool - w_pool) / f_pool) if f_pool > 0 else Decimal("0")
        rem_d7 = full["sep7"]["pr_auc"] - rem_r["sep7"]["pr_auc"]
        rem_d8 = full["sep8"]["pr_auc"] - rem_r["sep8"]["pr_auc"]
        rem_pass = (rem_rel_deg >= min_deg) and (rem_d7 >= 0.0) and (rem_d8 >= 0.0)

        if add_pass and rem_pass:
            passed_by = "both"
        elif add_pass:
            passed_by = "add_one"
        elif rem_pass:
            passed_by = "remove_one"
        else:
            passed_by = "neither"

        decisions[unit_name] = {
            "retain": bool(add_pass or rem_pass),
            "passed_by": passed_by,
            "add_one": {
                "passed": bool(add_pass),
                "pooled_rel_gain": float(add_rel_gain),
                "sep7_delta": round(add_d7, 8),
                "sep8_delta": round(add_d8, 8),
            },
            "remove_one": {
                "passed": bool(rem_pass),
                "pooled_rel_degradation": float(rem_rel_deg),
                "sep7_delta_full_minus_without": round(rem_d7, 8),
                "sep8_delta_full_minus_without": round(rem_d8, 8),
            },
        }
    return decisions


def _package_versions() -> dict[str, str]:
    pkgs = ("lightgbm", "scikit-learn", "scipy", "numpy", "pandas", "narwhals", "joblib")
    out = {"python": sys.version.split()[0]}
    for p in pkgs:
        out[p] = importlib.metadata.version(p)
    return out


def _ensure_under_local_data(out_dir: Path) -> Path:
    resolved = out_dir.resolve()
    allowed_root = (REPO_ROOT / "local_data").resolve()
    try:
        resolved.relative_to(allowed_root)
    except ValueError as exc:
        raise ProtocolError(f"Output directory must be under ignored {allowed_root}, got {resolved}") from exc
    return resolved


def run_phase_e(
    data_dir: str | Path,
    proto_path: str | Path,
    out_dir: str | Path,
    *,
    hyperparams_override: dict[str, Any] | None = None,
    _allow_external_out_dir_for_tests: bool = False,
) -> dict[str, Any]:
    """Execute all frozen Phase E comparisons derived from the protocol and save artifacts."""
    proto = load_and_verify_protocol(Path(proto_path))
    out_path = Path(out_dir).resolve() if _allow_external_out_dir_for_tests else _ensure_under_local_data(Path(out_dir))
    scores_dir = out_path / "scores"
    scores_dir.mkdir(parents=True, exist_ok=True)

    dfs, data_meta = build_feature_splits(Path(data_dir), proto)
    train_df = dfs["train"]
    val7_df = dfs["val_sep7"]
    val8_df = dfs["val_sep8"]
    if train_df.empty or val7_df.empty or val8_df.empty:
        raise ProtocolError("One or more required splits (train, val_sep7, val_sep8) are empty")

    y_train = train_df["_label"].to_numpy(dtype=int)
    val_pool_df = pd.concat([val7_df, val8_df], ignore_index=True)
    y_pool = val_pool_df["_label"].to_numpy(dtype=int)
    budgets = proto["budgets"]
    params = hyperparams_override if hyperparams_override is not None else proto["hyperparams"]
    graph_units = proto["feature_sets"]["graph_candidate_units"]
    excluded_invalid = proto["feature_sets"].get("excluded_for_invalid_evidence", {})
    excluded_failed = proto["feature_sets"].get("excluded_failed_phase_d", {})
    excluded_cols = frozenset(excluded_invalid.keys()) | frozenset(excluded_failed.keys())
    expected_runs = expected_total_runs(proto)

    results: dict[str, dict[str, Any]] = {}

    def _save_and_record(run_name: str, feature_cols: list[str], s7: np.ndarray, s8: np.ndarray) -> None:
        safe_name = run_name.replace(":", "__")
        np.savez_compressed(scores_dir / f"{safe_name}.npz", sep7_scores=s7, sep8_scores=s8)
        s_pool = np.concatenate([s7, s8])
        pool_ap = float(average_precision_score(y_pool, s_pool)) if 0 < int(y_pool.sum()) < len(y_pool) else None
        keep_pool = ~val_pool_df["_is_exact_dup"].to_numpy(dtype=bool)
        pool_ap_nodup = (
            float(average_precision_score(y_pool[keep_pool], s_pool[keep_pool]))
            if 0 < int(y_pool[keep_pool].sum()) < int(keep_pool.sum())
            else None
        )
        results[run_name] = {
            "features": feature_cols,
            "score_file": f"scores/{safe_name}.npz",
            "sep7": _score_split(s7, val7_df, budgets),
            "sep8": _score_split(s8, val8_df, budgets),
            "pooled": {
                "rows": len(val_pool_df),
                "pos_total": int(y_pool.sum()),
                "pr_auc": pool_ap,
                "pr_auc_without_exact_dups": pool_ap_nodup,
            },
        }

    # Arm A: ACH-only rule baseline (1 run)
    s7_ach = (val7_df["payment_format"].astype(str) == "ACH").to_numpy(dtype=float)
    s8_ach = (val8_df["payment_format"].astype(str) == "ACH").to_numpy(dtype=float)
    _save_and_record("arm_a:ach_only_rule", ["payment_format==ACH"], s7_ach, s8_ach)

    # Arm B (PRIMARY, without payment_format)
    for suffix, cols in build_ablation_feature_sets(proto["feature_sets"]["non_graph_baseline_no_format"], graph_units):
        _check_feature_list(cols, allow_payment_format=False, excluded_cols=excluded_cols)
        clf = lgb.LGBMClassifier(**params)
        clf.fit(train_df[cols], y_train)
        s7 = clf.predict_proba(val7_df[cols])[:, 1]
        s8 = clf.predict_proba(val8_df[cols])[:, 1]
        _save_and_record(f"arm_b:{suffix}", cols, s7, s8)

    # Arm C (shortcut comparison, with payment_format)
    for suffix, cols in build_ablation_feature_sets(proto["feature_sets"]["non_graph_baseline_with_format"], graph_units):
        _check_feature_list(cols, allow_payment_format=True, excluded_cols=excluded_cols)
        clf = lgb.LGBMClassifier(**params)
        clf.fit(train_df[cols], y_train)
        s7 = clf.predict_proba(val7_df[cols])[:, 1]
        s8 = clf.predict_proba(val8_df[cols])[:, 1]
        _save_and_record(f"arm_c:{suffix}", cols, s7, s8)

    if len(results) != expected_runs:
        raise ProtocolError(f"Expected {expected_runs} runs from protocol, got {len(results)}")

    retention_arm_b = _evaluate_retention(results, "arm_b", graph_units, proto["keep_rule"])
    retention_arm_c = _evaluate_retention(results, "arm_c", graph_units, proto["keep_rule"])

    manifest = {
        "protocol_version": proto["protocol_version"],
        "protocol_sha256": proto["protocol_sha256"],
        "executed_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "primary_arm": PRIMARY_ARM_LABEL,
        "total_runs": len(results),
        "hyperparams_used": params,
        "package_versions": _package_versions(),
        "data_meta": data_meta,
        "retention_rule": "retain iff passes add_one OR remove_one; record which test(s) passed",
        "excluded_for_invalid_evidence": excluded_invalid,
        "excluded_failed_phase_d": excluded_failed,
        "primary_retention_arm_b": retention_arm_b,
        "comparison_retention_arm_c": retention_arm_c,
        "pre_run_flags": [
            "same_curr_ratio_in_50_125 excluded (excluded_for_invalid_evidence) due to paid-side incoming-flow key bug in Phase D; NOT tested and ineffective.",
            "Sep 9+ test data never loaded.",
        ],
    }
    validate_manifest(manifest, proto)

    (out_path / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (out_path / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return {"manifest": manifest, "results": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the frozen Phase E comparisons (DO NOT run on IBM data without approval)."
    )
    parser.add_argument("data_dir", type=Path, help="Local HI-Small directory.")
    parser.add_argument(
        "--protocol",
        type=Path,
        default=Path("local_data/ibm/HI-Small/PHASE_E_EXPERIMENT_PROTOCOL.md"),
        help="Path to frozen PHASE_E_EXPERIMENT_PROTOCOL.md.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("local_data/phase_e_runs/run_v2_1"),
        help="Output directory under ignored local_data/.",
    )
    args = parser.parse_args(argv)

    try:
        out = run_phase_e(args.data_dir, args.protocol, args.out_dir)
    except (FileNotFoundError, ProtocolError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(f"Completed {out['manifest']['total_runs']} runs -> {args.out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
