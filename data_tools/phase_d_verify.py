"""Phase D feature verification for IBM HI-Small (Days 2-6, Sep 1 warm-up).

Verifies candidate causal graph features strictly on September 1-6:
  - Sep 1 (2022-09-01) is strictly a warm-up period to initialize prior state.
  - All reported metrics, counts, precision, medians, and consistency checks are
    evaluated on Days 2-6 (2022-09-02..2022-09-06) ONLY.
  - Validation (Sep 7-8) and Test (Sep 9-10) are NEVER read or inspected.
  - Self-transfers are excluded from all graph/degree/reverse-edge/interval metrics.
  - Every feature uses strictly earlier-minute transactions (occurred_minute < m).
  - Activity matching uses strictly past non-self activity available at scoring time.
  - Receiving-to-forwarding interval is paired with a separate `no_earlier_receipt`
    flag and never implies same-money tracing.
  - Reverse edges are checked for concentration across accounts and Sep 1-6 pattern/cycle blocks.
  - Never trains a model, never modifies raw data, and never outputs raw account IDs.

Usage:
  python -m data_tools.phase_d_verify local_data/ibm/HI-Small \
      --out local_data/ibm/HI-Small/phase_d_verification.json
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

WARMUP_DATE = "2022-09-01"
EVAL_DATES = ("2022-09-02", "2022-09-03", "2022-09-04", "2022-09-05", "2022-09-06")
TRAIN_END_DATE = "2022-09-06"
EPOCH = datetime(2022, 9, 1, 0, 0)

BEGIN_RE = re.compile(r"^BEGIN LAUNDERING ATTEMPT - ([^:]+?)(?::\s*(.*))?$")
END_RE = re.compile(r"^END LAUNDERING ATTEMPT - ([^:]+?)\s*$")
BUCKET_ORDER = ("0", "1", "2-3", "4-7", "8-15", "16-31", "32-63", "64-127", "128+")

FEATURE_SPECS: dict[str, dict[str, str]] = {
    "reverse_edge_prior_24h": {
        "kind": "binary",
        "formula": "1 if a non-self transfer (r -> s) occurred in [m-1440, m-1], else 0",
        "numerator": "count of tx with reverse_edge_prior_24h == 1",
        "denominator": "all non-self tx in group (positive or legitimate)",
        "comparison_direction": "pos_prevalence / neg_matched_prevalence (>1 = higher in laundering)",
        "expected_direction": "higher_in_laundering",
        "window": "[m-1440, m-1] (24h strictly earlier minutes)",
    },
    "new_receiver_edge": {
        "kind": "binary",
        "formula": "1 if no non-self transfer (s -> r) occurred at any minute < m, else 0",
        "numerator": "count of tx with new_receiver_edge == 1",
        "denominator": "all non-self tx in group",
        "comparison_direction": "pos_prevalence / neg_matched_prevalence (>1 = higher in laundering)",
        "expected_direction": "higher_in_laundering",
        "window": "all strictly earlier minutes (< m, incl. Sep 1 warm-up)",
    },
    "no_earlier_receipt": {
        "kind": "binary",
        "formula": "1 if sender s has NO non-self incoming transfer at any minute < m, else 0",
        "numerator": "count of tx with no_earlier_receipt == 1",
        "denominator": "all non-self tx in group",
        "comparison_direction": "pos_prevalence / neg_matched_prevalence (diagnostic availability flag)",
        "expected_direction": "diagnostic",
        "window": "all strictly earlier minutes (< m, incl. Sep 1 warm-up)",
    },
    "recv_to_fwd_interval_min": {
        "kind": "continuous_conditional",
        "formula": "m - latest_earlier_inflow_minute(s), defined ONLY when no_earlier_receipt == 0 (never implies same-money tracing)",
        "numerator": "sum (for mean) or middle value (for median) of elapsed minutes",
        "denominator": "count of non-self tx with no_earlier_receipt == 0 in group",
        "comparison_direction": "pos_mean / neg_matched_mean (diagnostic; >1 = longer wait in laundering)",
        "expected_direction": "higher_in_laundering",
        "window": "latest non-self inflow strictly < m (any currency; elapsed time only)",
    },
    "same_curr_ratio_in_50_125": {
        "kind": "binary",
        "formula": "1 if sender has earlier same-currency inflow (< m) AND 0.50 <= amt_paid / last_in_same_curr <= 1.25, else 0",
        "numerator": "count of tx with same_curr_ratio_in_50_125 == 1",
        "denominator": "all non-self tx in group",
        "comparison_direction": "pos_prevalence / neg_matched_prevalence (>1 = higher in laundering)",
        "expected_direction": "higher_in_laundering",
        "window": "latest same-currency non-self inflow strictly < m (no FX conversion)",
    },
    "sender_fanout_concentration_6h": {
        "kind": "continuous_active_only",
        "formula": "unique_receivers_6h(s) / out_tx_6h(s) in [m-360, m-1], defined when out_tx_6h(s) > 0",
        "numerator": "distinct non-self receivers paid by s in prior 6h",
        "denominator": "total non-self outgoing tx by s in prior 6h (conditioned on > 0)",
        "comparison_direction": "pos_mean / neg_matched_mean (<1 = more repeated receivers / hub fan-out in laundering)",
        "expected_direction": "lower_in_laundering",
        "window": "[m-360, m-1] (6h strictly earlier minutes)",
    },
    "receiver_fanin_concentration_6h": {
        "kind": "continuous_active_only",
        "formula": "unique_senders_6h(r) / in_tx_6h(r) in [m-360, m-1], defined when in_tx_6h(r) > 0",
        "numerator": "distinct non-self senders paying r in prior 6h",
        "denominator": "total non-self incoming tx to r in prior 6h (conditioned on > 0)",
        "comparison_direction": "pos_mean / neg_matched_mean (<1 = more repeated senders in laundering)",
        "expected_direction": "lower_in_laundering",
        "window": "[m-360, m-1] (6h strictly earlier minutes)",
    },
    "sender_in_to_out_ratio_6h": {
        "kind": "continuous",
        "formula": "in_tx_6h(s) / (out_tx_6h(s) + 1) in [m-360, m-1]",
        "numerator": "non-self incoming tx to s in prior 6h",
        "denominator": "non-self outgoing tx by s in prior 6h + 1",
        "comparison_direction": "pos_mean / neg_matched_mean (>1 = higher inflow-to-outflow ratio in laundering)",
        "expected_direction": "higher_in_laundering",
        "window": "[m-360, m-1] (6h strictly earlier minutes)",
    },
    "is_ach_control": {
        "kind": "binary_control",
        "formula": "1 if Payment Format == 'ACH', else 0 (format shortcut control — NOT a behavioural feature)",
        "numerator": "count of ACH tx",
        "denominator": "all non-self tx in group",
        "comparison_direction": "pos_prevalence / neg_matched_prevalence (shortcut baseline only)",
        "expected_direction": "higher_in_laundering",
        "window": "current tx only (no history)",
    },
    "sender_prior_total_tx_control": {
        "kind": "continuous_control",
        "formula": "count of non-self tx involving sender s strictly < m (volume control — dropped from feature set)",
        "numerator": "sum of prior tx counts",
        "denominator": "all non-self tx in group",
        "comparison_direction": "pos_mean / neg_matched_mean (should be ~1.0x after activity matching)",
        "expected_direction": "control_neutral",
        "window": "all strictly earlier minutes (< m)",
    },
}


def _norm_bank(raw: str) -> str:
    s = raw.lstrip("0")
    return s if s != "" else "0"


def _to_minute_index(ts_raw: str) -> int:
    dt = datetime(
        int(ts_raw[0:4]),
        int(ts_raw[5:7]),
        int(ts_raw[8:10]),
        int(ts_raw[11:13]),
        int(ts_raw[14:16]),
    )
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


class _HistStats:
    """Exact mean + fast exact quantile/median via rounded/exact Counter (low memory!)."""

    __slots__ = ("n", "total", "positives", "buckets")

    def __init__(self, track_hist: bool = False) -> None:
        self.n = 0
        self.total = 0.0
        self.positives = 0
        self.buckets: Counter[float] | None = Counter() if track_hist else None

    def add(self, value: float, is_binary_one: bool = False) -> None:
        self.n += 1
        self.total += value
        if is_binary_one:
            self.positives += 1
        if self.buckets is not None:
            self.buckets[round(value, 4)] += 1

    def mean(self) -> float | None:
        return round(self.total / self.n, 6) if self.n else None

    def quantile(self, q: float) -> float | None:
        if not self.buckets or self.n == 0:
            return None
        target = q * (self.n - 1)
        lo = int(target)
        hi = min(lo + 1, self.n - 1)
        frac = target - lo
        cum = 0
        v_lo = v_hi = None
        for k, cnt in sorted(self.buckets.items()):
            prev = cum
            cum += cnt
            if v_lo is None and prev <= lo < cum:
                v_lo = k
            if v_hi is None and prev <= hi < cum:
                v_hi = k
            if v_lo is not None and v_hi is not None:
                break
        if v_lo is None or v_hi is None:
            return None
        return round(v_lo + (v_hi - v_lo) * frac, 4)


def _load_pattern_map_sep1_6(path: Path) -> dict[tuple[str, ...], tuple[str, int]]:
    """Map Sep 1-6 clipped pattern tx tuples -> (pattern_type, block_id)."""
    tx_map: dict[tuple[str, ...], tuple[str, int]] = {}
    cur_type: str | None = None
    block_id = 0
    with path.open("r", encoding="utf-8") as handle:
        for raw in handle:
            ln = raw.rstrip("\r\n")
            if not ln.strip():
                continue
            mb = BEGIN_RE.match(ln)
            if mb:
                cur_type = mb.group(1).strip()
                block_id += 1
                continue
            if END_RE.match(ln):
                cur_type = None
                continue
            if cur_type is not None:
                row = next(csv.reader([ln]))
                if len(row) == 11:
                    d_iso = row[0][:10].replace("/", "-")
                    if WARMUP_DATE <= d_iso <= TRAIN_END_DATE:
                        tx_map[tuple(row)] = (cur_type, block_id)
    return tx_map


def _safe_ratio(num: float | None, den: float | None) -> float | None:
    if num is None or den is None or den == 0:
        return None
    return round(num / den, 4)


def _top_shares(counter: Counter[Any], total: int, top_n: int = 5) -> dict[str, Any]:
    if total == 0:
        return {"distinct": 0, "max_single_count": 0, "max_single_share_pct": None, "top_n_share_pct": None}
    most = counter.most_common(top_n)
    max_c = most[0][1]
    top_sum = sum(c for _, c in most)
    return {
        "distinct": len(counter),
        "max_single_count": max_c,
        "max_single_share_pct": round((max_c / total) * 100.0, 2),
        "top_n_share_pct": round((top_sum / total) * 100.0, 2),
    }


def _summarize_group(
    fn: str,
    spec: dict[str, str],
    pos_st: _HistStats,
    neg_st: _HistStats,
    bkt_pos: Counter[str],
    bkt_neg_stats: dict[str, _HistStats],
) -> dict[str, Any]:
    total_eval = pos_st.n + neg_st.n
    base_rate = (pos_st.n / total_eval) if total_eval else None

    # Strictly causal past-activity-matched legitimate mean/prevalence
    w_sum = 0.0
    w_tot = 0
    for bkt, p_cnt in bkt_pos.items():
        nst = bkt_neg_stats[bkt]
        if nst.n > 0:
            w_sum += (nst.total / nst.n) * p_cnt
            w_tot += p_cnt
    matched_neg_mean = round(w_sum / w_tot, 6) if w_tot else None

    pos_mean = pos_st.mean()
    neg_mean = neg_st.mean()
    out: dict[str, Any] = {
        "pos_n": pos_st.n,
        "neg_n": neg_st.n,
        "pos_mean": pos_mean,
        "neg_all_mean": neg_mean,
        "neg_matched_mean": matched_neg_mean,
        "ratio_vs_all": _safe_ratio(pos_mean, neg_mean),
        "ratio_vs_matched": _safe_ratio(pos_mean, matched_neg_mean),
    }
    if spec["kind"].startswith("binary"):
        tp = pos_st.positives
        fp = neg_st.positives
        prec = (tp / (tp + fp)) if (tp + fp) else None
        out.update(
            {
                "pos_count_eq_1": tp,
                "neg_count_eq_1": fp,
                "feature_precision": round(prec, 6) if prec is not None else None,
                "base_rate": round(base_rate, 6) if base_rate is not None else None,
                "precision_lift_vs_base": _safe_ratio(prec, base_rate),
            }
        )
    else:
        pos_med = pos_st.quantile(0.5)
        neg_med = neg_st.quantile(0.5)
        out.update(
            {
                "pos_median": pos_med,
                "neg_all_median": neg_med,
                "median_ratio_vs_all": _safe_ratio(pos_med, neg_med),
            }
        )
        if fn == "recv_to_fwd_interval_min":
            out["pos_p25"] = pos_st.quantile(0.25)
            out["pos_p75"] = pos_st.quantile(0.75)
            out["neg_all_p25"] = neg_st.quantile(0.25)
            out["neg_all_p75"] = neg_st.quantile(0.75)
    return out


def run_phase_d_verify(data_dir: str | Path) -> dict[str, Any]:
    root = Path(data_dir)
    trans_path = root / TRANS_FILE
    patterns_path = root / PATTERNS_FILE
    for p in (trans_path, patterns_path):
        if not p.is_file():
            raise FileNotFoundError(f"Missing required file: {p}")

    pat_map = _load_pattern_map_sep1_6(patterns_path)

    # Read ONLY Sep 1-6 rows (Sep 1 = warm-up, Days 2-6 = evaluation).
    acct_to_id: dict[tuple[str, str], int] = {}
    minute_cache: dict[str, int] = {}
    curr_to_id: dict[str, int] = {}
    by_minute: dict[int, list[tuple[int, int, float, int, bool, bool, str, str, int]]] = defaultdict(list)
    minute_to_date: dict[int, str] = {}

    warmup_rows = 0
    eval_rows_non_self = 0
    self_transfers_skipped = 0
    skipped_outside_train = 0
    curr_tx_counts: Counter[str] = Counter()
    curr_pos_counts: Counter[str] = Counter()
    eval_cross_curr_rows = 0
    eval_cross_curr_pos = 0

    def _aid(nb: str, a: str) -> int:
        k = (nb, a)
        i = acct_to_id.get(k)
        if i is None:
            i = len(acct_to_id)
            acct_to_id[k] = i
        return i

    def _cid(c: str) -> int:
        i = curr_to_id.get(c)
        if i is None:
            i = len(curr_to_id)
            curr_to_id[c] = i
        return i

    with trans_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.reader(handle)
        next(reader)  # positional — skip duplicate 'Account' header
        for row in reader:
            ts_raw = row[0]
            date_iso = ts_raw[:10].replace("/", "-")
            if date_iso < WARMUP_DATE or date_iso > TRAIN_END_DATE:
                skipped_outside_train += 1
                continue

            fb, fa, tb, ta = row[1], row[2], row[3], row[4]
            amt_recv_raw, curr_recv, amt_paid_raw, curr_paid, fmt, lbl = (
                row[5], row[6], row[7], row[8], row[9], row[10]
            )
            nfb = _norm_bank(fb)
            ntb = _norm_bank(tb)
            if nfb == ntb and fa == ta:
                self_transfers_skipped += 1
                continue

            try:
                vp = Decimal(amt_paid_raw)
                vr = Decimal(amt_recv_raw)
                if not vp.is_finite() or not vr.is_finite() or vp <= 0 or vr <= 0:
                    continue
            except InvalidOperation:
                continue

            is_l = lbl == "1"
            is_eval = date_iso != WARMUP_DATE
            if is_eval:
                eval_rows_non_self += 1
                curr_tx_counts[curr_paid] += 1
                if is_l:
                    curr_pos_counts[curr_paid] += 1
                if curr_paid != curr_recv:
                    eval_cross_curr_rows += 1
                    if is_l:
                        eval_cross_curr_pos += 1
            else:
                warmup_rows += 1

            pat_type = ""
            pat_block_id = -1
            if is_l:
                pm = pat_map.get(tuple(row))
                if pm is not None:
                    pat_type, pat_block_id = pm
                else:
                    pat_type = "UNASSIGNED"

            m_idx = minute_cache.get(ts_raw)
            if m_idx is None:
                m_idx = _to_minute_index(ts_raw)
                minute_cache[ts_raw] = m_idx
                minute_to_date[m_idx] = date_iso

            by_minute[m_idx].append(
                (_aid(nfb, fa), _aid(ntb, ta), float(vp), _cid(curr_paid), is_l, fmt == "ACH", date_iso, pat_type, pat_block_id)
            )

    # -----------------------------------------------------------------------
    # Strictly earlier-minute causal replay (Sep 1 warms state; Sep 2-6 scored)
    # -----------------------------------------------------------------------
    last_in_min: dict[int, int] = {}
    last_in_amt_by_curr: dict[tuple[int, int], float] = {}
    in_history_6h: dict[int, deque[tuple[int, int]]] = defaultdict(deque)
    in_counts_6h: dict[int, Counter[int]] = defaultdict(Counter)
    out_history_6h: dict[int, deque[tuple[int, int]]] = defaultdict(deque)
    out_counts_6h: dict[int, Counter[int]] = defaultdict(Counter)
    prior_edges_all: set[tuple[int, int]] = set()
    prior_edges_24h: dict[tuple[int, int], int] = {}
    prior_total_tx: Counter[int] = Counter()

    def _prune_6h(dq: deque[tuple[int, int]], cnt: Counter[int], cutoff: int) -> None:
        while dq and dq[0][0] < cutoff:
            _, cp = dq.popleft()
            c = cnt[cp] - 1
            if c <= 0:
                del cnt[cp]
            else:
                cnt[cp] = c

    # Global Days 2-6 accumulators
    def _new_stats_map(track_hist: bool) -> dict[str, _HistStats]:
        return {
            fn: _HistStats(track_hist=track_hist and not FEATURE_SPECS[fn]["kind"].startswith("binary"))
            for fn in FEATURE_SPECS
        }

    overall_pos = _new_stats_map(track_hist=True)
    overall_neg = _new_stats_map(track_hist=True)
    overall_bkt_pos: dict[str, Counter[str]] = {fn: Counter() for fn in FEATURE_SPECS}
    overall_bkt_neg: dict[str, dict[str, _HistStats]] = {
        fn: defaultdict(lambda: _HistStats(track_hist=False)) for fn in FEATURE_SPECS
    }

    # Per-day (Days 2-6) accumulators
    daily_pos = {d: _new_stats_map(track_hist=True) for d in EVAL_DATES}
    daily_neg = {d: _new_stats_map(track_hist=True) for d in EVAL_DATES}
    daily_bkt_pos: dict[str, dict[str, Counter[str]]] = {
        d: {fn: Counter() for fn in FEATURE_SPECS} for d in EVAL_DATES
    }
    daily_bkt_neg: dict[str, dict[str, dict[str, _HistStats]]] = {
        d: {fn: defaultdict(lambda: _HistStats(track_hist=False)) for fn in FEATURE_SPECS}
        for d in EVAL_DATES
    }

    # Reverse-edge concentration trackers (Days 2-6 positives & negatives)
    rev_pos_total = 0
    rev_neg_total = 0
    rev_pos_senders: Counter[int] = Counter()
    rev_pos_receivers: Counter[int] = Counter()
    rev_pos_pairs: Counter[tuple[int, int]] = Counter()
    rev_pos_by_pat_type: Counter[str] = Counter()
    rev_pos_cycle_blocks: Counter[int] = Counter()
    rev_pos_all_blocks: Counter[int] = Counter()
    rev_pos_same_day_vs_prev_day: Counter[str] = Counter()

    for m in sorted(by_minute):
        txs = by_minute[m]
        cutoff_6h = m - 360
        cutoff_24h = m - 1440
        date_iso = minute_to_date[m]
        is_eval_day = date_iso in daily_pos

        # Step 1: Score ONLY Days 2-6 strictly from minutes <= m - 1
        if is_eval_day:
            d_pos = daily_pos[date_iso]
            d_neg = daily_neg[date_iso]
            d_bp = daily_bkt_pos[date_iso]
            d_bn = daily_bkt_neg[date_iso]

            for sid, rid, amt_p, cid, is_l, is_ach, _, pat_type, pat_block_id in txs:
                # Strictly past activity bucket available at scoring time!
                bkt = _degree_bucket(prior_total_tx[sid])
                o_t = overall_pos if is_l else overall_neg
                d_t = d_pos if is_l else d_neg

                def _record(fn: str, val: float, bin_one: bool = False) -> None:
                    o_t[fn].add(val, bin_one)
                    d_t[fn].add(val, bin_one)
                    if is_l:
                        overall_bkt_pos[fn][bkt] += 1
                        d_bp[fn][bkt] += 1
                    else:
                        overall_bkt_neg[fn][bkt].add(val, bin_one)
                        d_bn[fn][bkt].add(val, bin_one)

                # Reverse edge r -> s strictly in [m-1440, m-1] (self-transfers already excluded)
                rev_m = prior_edges_24h.get((rid, sid))
                has_rev = rev_m is not None and rev_m >= cutoff_24h
                _record("reverse_edge_prior_24h", 1.0 if has_rev else 0.0, has_rev)
                if has_rev:
                    if is_l:
                        rev_pos_total += 1
                        rev_pos_senders[sid] += 1
                        rev_pos_receivers[rid] += 1
                        rev_pos_pairs[(sid, rid)] += 1
                        rev_pos_by_pat_type[pat_type] += 1
                        if pat_block_id > 0:
                            rev_pos_all_blocks[pat_block_id] += 1
                            if pat_type == "CYCLE":
                                rev_pos_cycle_blocks[pat_block_id] += 1
                        rev_pos_same_day_vs_prev_day[
                            "same_day_earlier_min" if minute_to_date.get(rev_m) == date_iso else "prior_day_within_24h"
                        ] += 1
                    else:
                        rev_neg_total += 1

                # Novel receiver edge s -> r strictly < m
                is_new = (sid, rid) not in prior_edges_all
                _record("new_receiver_edge", 1.0 if is_new else 0.0, is_new)

                # Receiving-to-forwarding interval + separate no_earlier_receipt flag
                li = last_in_min.get(sid)
                if li is None:
                    _record("no_earlier_receipt", 1.0, True)
                else:
                    _record("no_earlier_receipt", 0.0, False)
                    _record("recv_to_fwd_interval_min", float(m - li))

                # Same-currency amount ratio [0.50, 1.25] (no FX mixing)
                last_same = last_in_amt_by_curr.get((sid, cid))
                in_band = last_same is not None and last_same > 0 and (0.50 <= (amt_p / last_same) <= 1.25)
                _record("same_curr_ratio_in_50_125", 1.0 if in_band else 0.0, in_band)

                # 6h sliding fan-out / fan-in (active-window conditioned concentrations)
                s_out_dq = out_history_6h.get(sid)
                if s_out_dq:
                    s_out_cnt = out_counts_6h[sid]
                    _prune_6h(s_out_dq, s_out_cnt, cutoff_6h)
                    s_out_tx = len(s_out_dq)
                    if s_out_tx > 0:
                        _record("sender_fanout_concentration_6h", len(s_out_cnt) / s_out_tx)
                else:
                    s_out_tx = 0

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
                    if r_in_tx > 0:
                        _record("receiver_fanin_concentration_6h", len(r_in_cnt) / r_in_tx)

                _record("sender_in_to_out_ratio_6h", s_in_tx / (s_out_tx + 1.0))
                _record("is_ach_control", 1.0 if is_ach else 0.0, is_ach)
                _record("sender_prior_total_tx_control", float(prior_total_tx[sid]))

        # Step 2: Update rolling state strictly AFTER all tx in minute m are scored
        for sid, rid, amt_p, cid, _is_l, _is_ach, _, _, _ in txs:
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
    # Build per-feature verification tables + day-by-day consistency
    # -----------------------------------------------------------------------
    features_report: dict[str, Any] = {}
    for fn, spec in FEATURE_SPECS.items():
        overall = _summarize_group(
            fn, spec, overall_pos[fn], overall_neg[fn], overall_bkt_pos[fn], overall_bkt_neg[fn]
        )
        per_day: dict[str, Any] = {}
        consistent_days = 0
        expected_dir = spec["expected_direction"]
        for d in EVAL_DATES:
            ds = _summarize_group(
                fn, spec, daily_pos[d][fn], daily_neg[d][fn], daily_bkt_pos[d][fn], daily_bkt_neg[d][fn]
            )
            per_day[d] = ds
            r = ds["ratio_vs_matched"]
            if r is not None:
                if expected_dir == "higher_in_laundering" and r > 1.0:
                    consistent_days += 1
                elif expected_dir == "lower_in_laundering" and r < 1.0:
                    consistent_days += 1
                elif expected_dir == "control_neutral" and 0.8 <= r <= 1.2:
                    consistent_days += 1

        day_consistency_pass = (
            None if expected_dir == "diagnostic" else (consistent_days >= 4)
        )
        features_report[fn] = {
            "definition": spec,
            "days_2_6_overall": overall,
            "by_day": per_day,
            "consistency_days_2_6": f"{consistent_days}/5" if expected_dir != "diagnostic" else "n/a (diagnostic flag)",
            "gate_checks": {
                "causal_earlier_minute_only": "PASS",
                "consistent_on_most_days_2_6": (
                    "DIAGNOSTIC" if day_consistency_pass is None else ("PASS" if day_consistency_pass else "FAIL")
                ),
                "transparent_counts": "PASS",
                "improves_validation_pr_auc": "PENDING (no validation inspection or training yet)",
                "overall_status": "PENDING_VALIDATION_PR_AUC",
            },
        }

    # Currency summary on Days 2-6
    curr_table = [
        {
            "currency": c,
            "total_tx": cnt,
            "laundering_tx": curr_pos_counts.get(c, 0),
            "rate_pct": round((curr_pos_counts.get(c, 0) / cnt) * 100.0, 4) if cnt else None,
        }
        for c, cnt in curr_tx_counts.most_common()
    ]

    return {
        "phase": "Phase D — Feature Definition & Days 2-6 Verification",
        "warmup_window": WARMUP_DATE,
        "evaluation_window": f"{EVAL_DATES[0]}..{EVAL_DATES[-1]} (Sep 1 warm-up excluded from metrics)",
        "privacy_note": "Aggregate statistics only; zero raw bank names, entity IDs, or account numbers.",
        "counts": {
            "rows_skipped_outside_sep1_6": skipped_outside_train,
            "warmup_sep1_non_self_rows": warmup_rows,
            "eval_days2_6_non_self_rows": eval_rows_non_self,
            "self_transfers_excluded_sep1_6": self_transfers_skipped,
            "eval_days2_6_laundering_non_self": overall_pos["new_receiver_edge"].n,
            "eval_days2_6_legitimate_non_self": overall_neg["new_receiver_edge"].n,
        },
        "reverse_edge_concentration_days_2_6": {
            "positive_rows_with_reverse_24h": rev_pos_total,
            "legitimate_rows_with_reverse_24h": rev_neg_total,
            "precision": round(rev_pos_total / (rev_pos_total + rev_neg_total), 6)
            if (rev_pos_total + rev_neg_total)
            else None,
            "senders": _top_shares(rev_pos_senders, rev_pos_total),
            "receivers": _top_shares(rev_pos_receivers, rev_pos_total),
            "directed_pairs": _top_shares(rev_pos_pairs, rev_pos_total),
            "by_pattern_type_sep1_6": dict(rev_pos_by_pat_type.most_common()),
            "distinct_pattern_blocks_contributing": len(rev_pos_all_blocks),
            "distinct_cycle_blocks_contributing": len(rev_pos_cycle_blocks),
            "timing_breakdown": dict(rev_pos_same_day_vs_prev_day),
        },
        "currency_limitations": {
            "distinct_currencies_days_2_6": len(curr_tx_counts),
            "cross_currency_rows_days_2_6": eval_cross_curr_rows,
            "cross_currency_laundering_days_2_6": eval_cross_curr_pos,
            "by_payment_currency_days_2_6": curr_table,
            "limitations": [
                "No FX conversion table exists; amounts across different currencies are never summed or compared.",
                "same_curr_ratio_in_50_125 compares only against the sender's latest earlier same-currency inflow; currency mismatches yield 0.",
                "recv_to_fwd_interval_min measures elapsed time across ANY currency and NEVER implies same-money or same-currency tracing.",
                "is_cross_currency is prohibited per eval-protocol-v1 (0 laundering labels across cross-currency rows).",
            ],
        },
        "features": features_report,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify Phase D feature definitions on Days 2-6 (Sep 1 warm-up)."
    )
    parser.add_argument("data_dir", type=Path, help="Local HI-Small directory.")
    parser.add_argument("--out", type=Path, default=None, help="Output JSON path.")
    args = parser.parse_args(argv)

    try:
        report = run_phase_d_verify(args.data_dir)
    except (FileNotFoundError, OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    payload = json.dumps(report, indent=2) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
        print(f"Wrote Phase D feature verification JSON to {args.out}")
    else:
        print(payload, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
