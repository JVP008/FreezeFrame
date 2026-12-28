"""Phase D training-only graph profiler for IBM HI-Small (2022-09-01..2022-09-06).

Strictly follows the frozen evaluation protocol (eval-protocol-v1):
  - Processes ONLY September 1-6 transactions; never reads validation/test graphs.
  - Positional CSV reading (duplicate 'Account' header at indices 2 and 4).
  - Derives normalized Bank ID (raw.lstrip('0') or '0') and verifies zero collapses
    and zero unmatched senders/receivers against HI-Small_accounts.csv.
  - Excludes self-transfers from all counterparty, degree, fan-in/fan-out, and
    causal-graph metrics (while still reporting their count).
  - Every transaction-level feature uses ONLY strictly earlier-minute transactions
    (occurred_minute < current_minute); same-minute rows are batched after scoring.
  - Uses ONLY Sep 1-6 portions of HI-Small_Patterns.txt for training pattern stats
    and reports boundary crossings (6/7, 8/9, beyond Sep 10) from pattern metadata only.
  - Evaluates laundering vs legitimate accounts BOTH overall and activity-matched
    (same non-self degree / prior-volume bucket).
  - Never trains a model, never modifies raw data, and never outputs raw account IDs.

Usage:
  python -m data_tools.phase_d_profile local_data/ibm/HI-Small \
      --out local_data/ibm/HI-Small/phase_d_profile.json
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict, deque
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

TRANS_FILE = "HI-Small_Trans.csv"
ACCOUNTS_FILE = "HI-Small_accounts.csv"
PATTERNS_FILE = "HI-Small_Patterns.txt"

TRAIN_START_DATE = "2022-09-01"
TRAIN_END_DATE = "2022-09-06"
EPOCH = datetime(2022, 9, 1, 0, 0)

BEGIN_RE = re.compile(r"^BEGIN LAUNDERING ATTEMPT - ([^:]+?)(?::\s*(.*))?$")
END_RE = re.compile(r"^END LAUNDERING ATTEMPT - ([^:]+?)\s*$")


def _norm_bank(raw: str) -> str:
    s = raw.lstrip("0")
    return s if s != "" else "0"


def _to_minute_index(ts_raw: str) -> int:
    # Fast exact conversion for YYYY/MM/DD HH:MM inside Sep 2022
    year = int(ts_raw[0:4])
    month = int(ts_raw[5:7])
    day = int(ts_raw[8:10])
    hour = int(ts_raw[11:13])
    minute = int(ts_raw[14:16])
    dt = datetime(year, month, day, hour, minute)
    return int((dt - EPOCH).total_seconds() // 60)


def _degree_bucket(val: int) -> str:
    if val <= 0:
        return "0"
    if val == 1:
        return "1"
    if val <= 3:
        return "2-3"
    if val <= 7:
        return "4-7"
    if val <= 15:
        return "8-15"
    if val <= 31:
        return "16-31"
    if val <= 63:
        return "32-63"
    if val <= 127:
        return "64-127"
    return "128+"


BUCKET_ORDER = ("0", "1", "2-3", "4-7", "8-15", "16-31", "32-63", "64-127", "128+")


def _load_accounts(path: Path) -> tuple[set[tuple[str, str]], dict[str, int]]:
    keys_norm: set[tuple[str, str]] = set()
    raw_banks: dict[str, set[str]] = defaultdict(set)
    key_collapses = 0
    seen_raw_keys: set[tuple[str, str]] = set()
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        next(reader)
        for row in reader:
            nb = _norm_bank(row[1])
            raw_banks[nb].add(row[1])
            rk = (row[1], row[2])
            nk = (nb, row[2])
            if rk not in seen_raw_keys:
                if nk in keys_norm:
                    key_collapses += 1
                seen_raw_keys.add(rk)
                keys_norm.add(nk)
    stats = {
        "accounts_distinct_keys": len(keys_norm),
        "accounts_bank_collapses": sum(1 for v in raw_banks.values() if len(v) > 1),
        "accounts_key_collapses": key_collapses,
    }
    return keys_norm, stats


def _audit_patterns_train_and_boundaries(
    path: Path,
) -> tuple[dict[str, Any], set[tuple[str, ...]]]:
    """Read HI-Small_Patterns.txt metadata for boundary crossings; clip refs to Sep 1-6 ONLY."""
    total_blocks = 0
    cross_6_7 = 0
    cross_8_9 = 0
    cross_10_11 = 0
    crossing_total = 0
    boundary_combos: Counter[str] = Counter()

    train_blocks_by_type: Counter[str] = Counter()
    train_refs_by_type: Counter[str] = Counter()
    train_block_lengths: dict[str, list[int]] = defaultdict(list)
    train_pattern_tx_keys: set[tuple[str, ...]] = set()

    cur_type: str | None = None
    cur_rows: list[list[str]] = []

    with path.open("r", encoding="utf-8") as handle:
        for raw in handle:
            ln = raw.rstrip("\r\n")
            if not ln.strip():
                continue
            m_b = BEGIN_RE.match(ln)
            if m_b:
                cur_type = m_b.group(1).strip()
                cur_rows = []
                continue
            m_e = END_RE.match(ln)
            if m_e:
                if cur_type is not None:
                    total_blocks += 1
                    dates = [r[0][:10].replace("/", "-") for r in cur_rows]
                    c67 = any(d <= "2022-09-06" for d in dates) and any(d >= "2022-09-07" for d in dates)
                    c89 = any(d <= "2022-09-08" for d in dates) and any(d >= "2022-09-09" for d in dates)
                    c1011 = any(d <= "2022-09-10" for d in dates) and any(d >= "2022-09-11" for d in dates)
                    flags = []
                    if c67:
                        cross_6_7 += 1
                        flags.append("6/7")
                    if c89:
                        cross_8_9 += 1
                        flags.append("8/9")
                    if c1011:
                        cross_10_11 += 1
                        flags.append("beyond_Sep10")
                    if flags:
                        crossing_total += 1
                        boundary_combos[" + ".join(flags)] += 1

                    train_rows = [
                        r for r in cur_rows if TRAIN_START_DATE <= r[0][:10].replace("/", "-") <= TRAIN_END_DATE
                    ]
                    if train_rows:
                        train_blocks_by_type[cur_type] += 1
                        train_refs_by_type[cur_type] += len(train_rows)
                        train_block_lengths[cur_type].append(len(train_rows))
                        for r in train_rows:
                            train_pattern_tx_keys.add(tuple(r))
                cur_type = None
                continue
            if cur_type is not None:
                cur_rows.append(next(csv.reader([ln])))

    summary = {
        "total_pattern_blocks_in_file": total_blocks,
        "crossing_blocks_total": crossing_total,
        "crosses_6_7": cross_6_7,
        "crosses_8_9": cross_8_9,
        "crosses_beyond_sep10": cross_10_11,
        "mutually_exclusive_combos": dict(boundary_combos.most_common()),
        "train_only_blocks_touching_sep1_6": sum(train_blocks_by_type.values()),
        "train_only_refs_in_sep1_6": sum(train_refs_by_type.values()),
        "train_only_blocks_by_type": dict(train_blocks_by_type.most_common()),
        "train_only_refs_by_type": dict(train_refs_by_type.most_common()),
        "train_only_median_clipped_length_by_type": {
            t: round(sorted(vals)[len(vals) // 2], 2)
            for t, vals in sorted(train_block_lengths.items())
        },
        "note": (
            "Boundary crossings are counted from HI-Small_Patterns.txt metadata only. "
            "All pattern transaction statistics use ONLY the Sep 1-6 clipped portion. "
            "Annotations are incomplete (unassigned laundering rows are kept as positives)."
        ),
    }
    return summary, train_pattern_tx_keys


class _RunningStats:
    """Compact running summary statistics (count, sum, mean, rate/buckets)."""

    __slots__ = ("n", "total", "positives", "sum_sq")

    def __init__(self) -> None:
        self.n = 0
        self.total = 0.0
        self.positives = 0
        self.sum_sq = 0.0

    def add(self, value: float, is_pos: bool = False) -> None:
        self.n += 1
        self.total += value
        self.sum_sq += value * value
        if is_pos:
            self.positives += 1

    def mean(self) -> float | None:
        return round(self.total / self.n, 6) if self.n else None

    def rate_pct(self) -> float | None:
        return round((self.positives / self.n) * 100.0, 4) if self.n else None


def run_phase_d(data_dir: str | Path) -> dict[str, Any]:
    """Build training-only (Sep 1-6) causal graph profile and candidate feature report."""
    root = Path(data_dir)
    trans_path = root / TRANS_FILE
    accounts_path = root / ACCOUNTS_FILE
    patterns_path = root / PATTERNS_FILE

    for p in (trans_path, accounts_path, patterns_path):
        if not p.is_file():
            raise FileNotFoundError(f"Missing required file: {p}")

    acct_keys_norm, acct_stats = _load_accounts(accounts_path)
    pattern_summary, train_pat_keys = _audit_patterns_train_and_boundaries(patterns_path)

    # Phase D strictly reads ONLY 2022/09/01..2022/09/06; skips all other rows immediately.
    tx_rows_total = 0
    tx_skipped_outside_train = 0
    tx_self_transfers = 0
    tx_self_laundering = 0
    tx_invalid_amt = 0
    tx_unmatched_sender = 0
    tx_unmatched_receiver = 0
    tx_laundering_total = 0
    tx_laundering_assigned = 0
    tx_laundering_unassigned = 0

    acct_to_id: dict[tuple[str, str], int] = {}
    acct_key_raw_bank: dict[tuple[str, str], str] = {}
    tx_key_collapses = 0
    curr_to_id: dict[str, int] = {}

    def _get_acct_id(norm_b: str, raw_a: str, raw_b: str) -> int:
        nonlocal tx_key_collapses
        k = (norm_b, raw_a)
        prev_b = acct_key_raw_bank.get(k)
        if prev_b is None:
            acct_key_raw_bank[k] = raw_b
            aid = len(acct_to_id)
            acct_to_id[k] = aid
            return aid
        if prev_b != raw_b:
            tx_key_collapses += 1
        return acct_to_id[k]

    def _get_curr_id(c: str) -> int:
        cid = curr_to_id.get(c)
        if cid is None:
            cid = len(curr_to_id)
            curr_to_id[c] = cid
        return cid

    # Group non-self training transactions strictly by occurred_minute (bucketed list).
    # Compact tuple: (sender_id, recv_id, paid_float, curr_paid_id, is_laundering, is_ach)
    by_minute: dict[int, list[tuple[int, int, float, int, bool, bool]]] = defaultdict(list)

    # Account-level non-self degree & label accumulators
    acct_in_deg: Counter[int] = Counter()
    acct_out_deg: Counter[int] = Counter()
    acct_senders: dict[int, set[int]] = defaultdict(set)
    acct_receivers: dict[int, set[int]] = defaultdict(set)
    acct_is_laun: set[int] = set()
    acct_is_pat: set[int] = set()
    acct_first_in_min: dict[int, int] = {}
    acct_last_in_min: dict[int, int] = {}
    acct_min_fwd_interval: dict[int, int] = {}

    minute_cache: dict[str, int] = {}
    with trans_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        next(reader)  # positional — skip header with duplicate 'Account'
        for row in reader:
            ts_raw = row[0]
            date_iso = ts_raw[:10].replace("/", "-")
            if date_iso < TRAIN_START_DATE or date_iso > TRAIN_END_DATE:
                tx_skipped_outside_train += 1
                continue

            tx_rows_total += 1
            fb, fa, tb, ta = row[1], row[2], row[3], row[4]
            amt_recv_raw, amt_paid_raw, curr_paid, fmt, lbl = row[5], row[7], row[8], row[9], row[10]
            is_l = lbl == "1"
            if is_l:
                tx_laundering_total += 1
                if tuple(row) in train_pat_keys:
                    tx_laundering_assigned += 1
                    in_pat = True
                else:
                    tx_laundering_unassigned += 1
                    in_pat = False
            else:
                in_pat = False

            try:
                vp = Decimal(amt_paid_raw)
                vr = Decimal(amt_recv_raw)
                if not vp.is_finite() or not vr.is_finite() or vp <= 0 or vr <= 0:
                    tx_invalid_amt += 1
                    continue
            except InvalidOperation:
                tx_invalid_amt += 1
                continue

            nfb = _norm_bank(fb)
            ntb = _norm_bank(tb)
            if (nfb, fa) not in acct_keys_norm:
                tx_unmatched_sender += 1
            if (ntb, ta) not in acct_keys_norm:
                tx_unmatched_receiver += 1

            # Keep self-transfers in tx_rows_total, exclude from all graph/degree/fan metrics.
            if nfb == ntb and fa == ta:
                tx_self_transfers += 1
                if is_l:
                    tx_self_laundering += 1
                continue

            sid = _get_acct_id(nfb, fa, fb)
            rid = _get_acct_id(ntb, ta, tb)
            cid = _get_curr_id(curr_paid)
            m_idx = minute_cache.get(ts_raw)
            if m_idx is None:
                m_idx = _to_minute_index(ts_raw)
                minute_cache[ts_raw] = m_idx
            by_minute[m_idx].append((sid, rid, float(vp), cid, is_l, fmt == "ACH"))

            acct_out_deg[sid] += 1
            acct_in_deg[rid] += 1
            acct_senders[rid].add(sid)
            acct_receivers[sid].add(rid)
            if is_l:
                acct_is_laun.add(sid)
                acct_is_laun.add(rid)
            if in_pat:
                acct_is_pat.add(sid)
                acct_is_pat.add(rid)

    # -----------------------------------------------------------------------
    # Strictly earlier-minute causal replay across sorted training minutes
    # -----------------------------------------------------------------------
    # Per-account rolling state updated ONLY AFTER every tx in minute m is scored.
    last_in_min: dict[int, int] = {}
    last_in_amt_by_curr: dict[tuple[int, int], float] = {}
    last_in_2hop_min: dict[int, int] = {}  # sender had an upstream node that itself had an inflow <= m-1
    in_history_6h: dict[int, deque[tuple[int, int]]] = defaultdict(deque)   # (min, sender_id)
    in_counts_6h: dict[int, Counter[int]] = defaultdict(Counter)
    out_history_6h: dict[int, deque[tuple[int, int]]] = defaultdict(deque)  # (min, recv_id)
    out_counts_6h: dict[int, Counter[int]] = defaultdict(Counter)
    prior_edges_all: set[tuple[int, int]] = set()
    prior_edges_24h: dict[tuple[int, int], int] = {}  # (u, v) -> latest minute seen
    prior_total_tx: Counter[int] = Counter()  # sender prior total non-self tx

    # Feature accumulators: overall (laun vs legit) AND matched by sender_prior_total_tx bucket
    FEATURE_NAMES = (
        "has_prior_inflow",
        "recv_to_fwd_interval_min",
        "rapid_fwd_le_60m",
        "new_receiver_edge",
        "reverse_edge_prior_24h",
        "two_hop_chain_prior_24h",
        "same_curr_ratio_in_50_125",
        "sender_unique_receivers_6h",
        "sender_fanout_concentration_6h",
        "receiver_unique_senders_6h",
        "receiver_fanin_concentration_6h",
        "sender_in_to_out_ratio_6h",
        "is_ach_control",
        "sender_prior_total_tx_control",
    )

    overall_pos = {fn: _RunningStats() for fn in FEATURE_NAMES}
    overall_neg = {fn: _RunningStats() for fn in FEATURE_NAMES}
    by_bucket_pos: dict[str, dict[str, _RunningStats]] = defaultdict(lambda: {fn: _RunningStats() for fn in FEATURE_NAMES})
    by_bucket_neg: dict[str, dict[str, _RunningStats]] = defaultdict(lambda: {fn: _RunningStats() for fn in FEATURE_NAMES})
    tx_bucket_pos: Counter[str] = Counter()
    tx_bucket_neg: Counter[str] = Counter()

    def _prune_6h(dq: deque[tuple[int, int]], cnt: Counter[int], cutoff: int) -> None:
        while dq and dq[0][0] < cutoff:
            _, cp = dq.popleft()
            c = cnt[cp] - 1
            if c <= 0:
                del cnt[cp]
            else:
                cnt[cp] = c

    for m in sorted(by_minute):
        txs = by_minute[m]
        cutoff_6h = m - 360
        cutoff_24h = m - 1440

        # ---- Step 1: SCORE every tx in minute m using strictly <= m-1 state ----
        for sid, rid, amt_p, cid, is_l, is_ach in txs:
            p_tot = prior_total_tx[sid]
            bkt = _degree_bucket(p_tot)
            target = overall_pos if is_l else overall_neg
            b_target = by_bucket_pos[bkt] if is_l else by_bucket_neg[bkt]
            if is_l:
                tx_bucket_pos[bkt] += 1
            else:
                tx_bucket_neg[bkt] += 1

            # Receiving-to-forwarding interval
            li = last_in_min.get(sid)
            if li is not None:
                delta = m - li
                has_in = 1.0
                rapid_60 = 1.0 if delta <= 60 else 0.0
                target["recv_to_fwd_interval_min"].add(delta)
                b_target["recv_to_fwd_interval_min"].add(delta)
            else:
                has_in = 0.0
                rapid_60 = 0.0

            # Novel counterparty edge (strictly earlier minutes)
            is_new_edge = 0.0 if (sid, rid) in prior_edges_all else 1.0

            # Reverse edge r -> s within prior 24h
            rev_m = prior_edges_24h.get((rid, sid))
            has_rev_24h = 1.0 if (rev_m is not None and rev_m >= cutoff_24h) else 0.0

            # 2-hop chain proxy: sender received from an account that had its own prior inflow within 24h
            h2_m = last_in_2hop_min.get(sid)
            has_2hop = 1.0 if (h2_m is not None and h2_m >= cutoff_24h) else 0.0

            # Same-currency rapid-relay amount ratio [0.50, 1.25] (never mixes currencies!)
            last_same_amt = last_in_amt_by_curr.get((sid, cid))
            if last_same_amt is not None and last_same_amt > 0:
                ratio = amt_p / last_same_amt
                in_band = 1.0 if 0.50 <= ratio <= 1.25 else 0.0
            else:
                in_band = 0.0

            # 6h sliding fan-out / fan-in metrics (pruned strictly < m, O(1) unique count!)
            s_out_dq = out_history_6h.get(sid)
            if s_out_dq:
                s_out_cnt = out_counts_6h[sid]
                _prune_6h(s_out_dq, s_out_cnt, cutoff_6h)
                s_out_tx = len(s_out_dq)
                s_uniq_recv = len(s_out_cnt)
                s_conc = s_uniq_recv / s_out_tx if s_out_tx else 0.0
            else:
                s_out_tx = 0
                s_uniq_recv = 0
                s_conc = 0.0

            s_in_dq = in_history_6h.get(sid)
            if s_in_dq:
                _prune_6h(s_in_dq, in_counts_6h[sid], cutoff_6h)
                s_in_tx = len(s_in_dq)
            else:
                s_in_tx = 0

            r_in_dq = in_history_6h.get(rid)
            if r_in_dq:
                r_in_cnt = in_counts_6h[rid]
                _prune_6h(r_in_dq, r_in_cnt, cutoff_6h)
                r_in_tx = len(r_in_dq)
                r_uniq_send = len(r_in_cnt)
                r_conc = r_uniq_send / r_in_tx if r_in_tx else 0.0
            else:
                r_in_tx = 0
                r_uniq_send = 0
                r_conc = 0.0

            in_to_out = s_in_tx / (s_out_tx + 1.0)

            vals = {
                "has_prior_inflow": has_in,
                "rapid_fwd_le_60m": rapid_60,
                "new_receiver_edge": is_new_edge,
                "reverse_edge_prior_24h": has_rev_24h,
                "two_hop_chain_prior_24h": has_2hop,
                "same_curr_ratio_in_50_125": in_band,
                "sender_unique_receivers_6h": float(s_uniq_recv),
                "sender_fanout_concentration_6h": s_conc,
                "receiver_unique_senders_6h": float(r_uniq_send),
                "receiver_fanin_concentration_6h": r_conc,
                "sender_in_to_out_ratio_6h": in_to_out,
                "is_ach_control": 1.0 if is_ach else 0.0,
                "sender_prior_total_tx_control": float(p_tot),
            }
            for fn, v in vals.items():
                target[fn].add(v)
                b_target[fn].add(v)

        # ---- Step 2: UPDATE state with ALL txs from minute m (batch end) ----
        for sid, rid, amt_p, cid, _is_l, _is_ach in txs:
            # Propagate 2-hop marker strictly from pre-minute state of sid
            if last_in_min.get(sid) is not None and last_in_min[sid] >= cutoff_24h:
                last_in_2hop_min[rid] = m
            last_in_min[rid] = m
            last_in_amt_by_curr[(rid, cid)] = amt_p
            in_history_6h[rid].append((m, sid))
            in_counts_6h[rid][sid] += 1
            out_history_6h[sid].append((m, rid))
            out_counts_6h[sid][rid] += 1
            prior_edges_all.add((sid, rid))
            prior_edges_24h[(sid, rid)] = m
            prior_total_tx[sid] += 1
            prior_total_tx[rid] += 1

    # -----------------------------------------------------------------------
    # Activity-matched transaction-level comparison (weighted by positive buckets)
    # -----------------------------------------------------------------------
    total_pos_tx = sum(tx_bucket_pos.values())
    feature_comparison: dict[str, Any] = {}
    for fn in FEATURE_NAMES:
        p_mean = overall_pos[fn].mean()
        n_mean = overall_neg[fn].mean()
        # Weight legitimate bucket means by the laundering bucket distribution!
        w_sum = 0.0
        w_tot = 0
        for bkt, p_cnt in tx_bucket_pos.items():
            neg_st = by_bucket_neg[bkt][fn]
            if neg_st.n > 0:
                w_sum += (neg_st.total / neg_st.n) * p_cnt
                w_tot += p_cnt
        matched_neg_mean = round(w_sum / w_tot, 6) if w_tot else None
        ratio_overall = round(p_mean / n_mean, 3) if (p_mean is not None and n_mean and n_mean > 0) else None
        ratio_matched = (
            round(p_mean / matched_neg_mean, 3)
            if (p_mean is not None and matched_neg_mean and matched_neg_mean > 0)
            else None
        )
        feature_comparison[fn] = {
            "laundering_n": overall_pos[fn].n,
            "laundering_mean": p_mean,
            "legitimate_all_mean": n_mean,
            "legitimate_matched_mean": matched_neg_mean,
            "ratio_vs_all": ratio_overall,
            "ratio_vs_matched": ratio_matched,
        }

    # -----------------------------------------------------------------------
    # Account-level degree & fan-in/fan-out matched comparison
    # -----------------------------------------------------------------------
    acct_buckets: dict[str, dict[str, _RunningStats]] = {
        b: {
            "pos_in": _RunningStats(), "neg_in": _RunningStats(),
            "pos_out": _RunningStats(), "neg_out": _RunningStats(),
            "pos_fan_in": _RunningStats(), "neg_fan_in": _RunningStats(),
            "pos_fan_out": _RunningStats(), "neg_fan_out": _RunningStats(),
        }
        for b in BUCKET_ORDER
    }
    pos_acct_count = 0
    neg_acct_count = 0
    for aid in range(len(acct_to_id)):
        ind = acct_in_deg[aid]
        outd = acct_out_deg[aid]
        tot = ind + outd
        bkt = _degree_bucket(tot)
        fin = len(acct_senders.get(aid, ()))
        fout = len(acct_receivers.get(aid, ()))
        if aid in acct_is_laun:
            pos_acct_count += 1
            acct_buckets[bkt]["pos_in"].add(ind)
            acct_buckets[bkt]["pos_out"].add(outd)
            acct_buckets[bkt]["pos_fan_in"].add(fin)
            acct_buckets[bkt]["pos_fan_out"].add(fout)
        else:
            neg_acct_count += 1
            acct_buckets[bkt]["neg_in"].add(ind)
            acct_buckets[bkt]["neg_out"].add(outd)
            acct_buckets[bkt]["neg_fan_in"].add(fin)
            acct_buckets[bkt]["neg_fan_out"].add(fout)

    acct_bucket_table = []
    for bkt in BUCKET_ORDER:
        bs = acct_buckets[bkt]
        if bs["pos_in"].n == 0 and bs["neg_in"].n == 0:
            continue
        acct_bucket_table.append(
            {
                "total_degree_bucket": bkt,
                "laundering_accounts": bs["pos_in"].n,
                "legitimate_accounts": bs["neg_in"].n,
                "pos_mean_in_deg": bs["pos_in"].mean(),
                "neg_mean_in_deg": bs["neg_in"].mean(),
                "pos_mean_out_deg": bs["pos_out"].mean(),
                "neg_mean_out_deg": bs["neg_out"].mean(),
                "pos_mean_unique_senders": bs["pos_fan_in"].mean(),
                "neg_mean_unique_senders": bs["neg_fan_in"].mean(),
                "pos_mean_unique_receivers": bs["pos_fan_out"].mean(),
                "neg_mean_unique_receivers": bs["neg_fan_out"].mean(),
            }
        )

    return {
        "phase": "Phase D — Training-Only Graph Profile",
        "window": f"{TRAIN_START_DATE}..{TRAIN_END_DATE} (strictly no validation/test rows inspected)",
        "privacy_note": "Aggregate statistics only; zero raw bank names, entity IDs, or account numbers.",
        "verification": {
            **acct_stats,
            "train_rows_processed": tx_rows_total,
            "rows_skipped_outside_train_window": tx_skipped_outside_train,
            "train_self_transfer_rows_excluded_from_graph": tx_self_transfers,
            "train_self_transfer_laundering_rows": tx_self_laundering,
            "train_non_self_graph_edges": tx_rows_total - tx_self_transfers - tx_invalid_amt,
            "train_invalid_or_nonpos_amounts": tx_invalid_amt,
            "train_unmatched_sender_rows_after_norm": tx_unmatched_sender,
            "train_unmatched_receiver_rows_after_norm": tx_unmatched_receiver,
            "train_tx_bank_acct_key_collapses": tx_key_collapses,
            "train_laundering_total": tx_laundering_total,
            "train_laundering_pattern_assigned_sep1_6": tx_laundering_assigned,
            "train_laundering_unassigned_kept_as_pos": tx_laundering_unassigned,
            "distinct_non_self_active_accounts": len(acct_to_id),
            "laundering_active_accounts": pos_acct_count,
            "legitimate_only_active_accounts": neg_acct_count,
            "pattern_linked_accounts_sep1_6": len(acct_is_pat),
            "distinct_minutes_with_non_self_tx": len(by_minute),
        },
        "pattern_summary_and_crossings": pattern_summary,
        "activity_matched_account_table": acct_bucket_table,
        "tx_prior_volume_bucket_distribution": {
            b: {"laundering_tx": tx_bucket_pos[b], "legitimate_tx": tx_bucket_neg[b]}
            for b in BUCKET_ORDER
            if tx_bucket_pos[b] or tx_bucket_neg[b]
        },
        "causal_feature_comparison": feature_comparison,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run Phase D training-only (Sep 1-6) graph profiling on local HI-Small."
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
        help="Optional path for aggregate JSON output (prints to stdout if omitted).",
    )
    args = parser.parse_args(argv)

    try:
        report = run_phase_d(args.data_dir)
    except (FileNotFoundError, OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    payload = json.dumps(report, indent=2) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
        print(f"Wrote Phase D aggregate profile to {args.out}")
    else:
        print(payload, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
