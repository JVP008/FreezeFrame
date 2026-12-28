"""Seeded synthetic scenario generator for FreezeFrame.

Generates three separate, label-free input CSVs matching contracts/transfers.csv:
  1. legitimate_merchant.csv    - busy merchant receiving payments and retaining funds
  2. fast_settling_merchant.csv - legitimate merchant settling rapidly in one hop (hard negative)
  3. mule_relay.csv             - rapid two-hop forwarding relay with optional later loop

Privacy & anti-leakage guarantees:
  - Input CSVs contain opaque, seed-scoped, leading-zero numeric account IDs and neutral
    transaction IDs with overlapping timestamps and amount ranges (no label/class prefixes).
  - Account sets are disjoint across scenarios AND across different seeds (EV-01).
  - Ground truth (expected_behavior.json) is written OUTSIDE the repository by default
    (and refused if pointed inside the repository root).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import hmac
import json
import random
import secrets
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any

from data_tools.validator import ALLOWED_COLUMNS, validate_csv

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT_DIR = Path("local_data/synthetic")
DEFAULT_EXPECTED_PATH = Path(tempfile.gettempdir()) / "freezeframe-expected" / "expected_behavior.json"
DEFAULT_SALT_PATH = Path(tempfile.gettempdir()) / "freezeframe-expected" / "id_salt.key"
MIN_SALT_BYTES = 16
DEFAULT_BASE_TIME = datetime(2026, 1, 2, 10, 0, 0, tzinfo=timezone.utc)


def _fmt_utc(dt: datetime) -> str:
    utc_dt = dt.astimezone(timezone.utc)
    if utc_dt.microsecond:
        frac = f"{utc_dt.microsecond:06d}".rstrip("0")
        return f"{utc_dt.strftime('%Y-%m-%dT%H:%M:%S')}.{frac}Z"
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _require_valid_seed(seed: int) -> None:
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError(f"seed must be a non-negative integer, got {seed!r}")


def _require_aware_utc(base_time: datetime | None, default: datetime = DEFAULT_BASE_TIME) -> datetime:
    if base_time is None:
        return default
    if base_time.tzinfo is None or base_time.utcoffset() is None:
        raise ValueError("base_time must be timezone-aware (e.g. tzinfo=timezone.utc)")
    return base_time.astimezone(timezone.utc)


def _ensure_outside_repo(path: Path, *, label: str = "expected_out") -> Path:
    resolved = path.resolve()
    repo_resolved = REPO_ROOT.resolve()
    try:
        resolved.relative_to(repo_resolved)
    except ValueError:
        return resolved
    raise ValueError(
        f"{label} must be outside the repository ({repo_resolved}), got {resolved}"
    )


def _load_or_create_salt(salt_file: str | Path) -> bytes:
    """Load a secret HMAC salt stored outside the repo, creating one if absent."""
    path = _ensure_outside_repo(Path(salt_file), label="salt_file")
    if path.exists():
        raw = path.read_text(encoding="utf-8").strip()
        try:
            salt = bytes.fromhex(raw)
        except ValueError as exc:
            raise ValueError(f"salt_file must contain hex-encoded secret bytes: {exc}") from exc
        if len(salt) < MIN_SALT_BYTES:
            raise ValueError(
                f"salt_file must contain at least {MIN_SALT_BYTES} bytes, got {len(salt)}"
            )
        return salt

    path.parent.mkdir(parents=True, exist_ok=True)
    salt = secrets.token_bytes(32)
    path.write_text(salt.hex() + "\n", encoding="utf-8")
    return salt


def _opaque_account_id(seed: int, namespace: int, slot: int, salt: bytes) -> str:
    """Return a deterministic 10-digit leading-zero account ID via keyed HMAC-SHA256."""
    msg = f"acct:{seed}:{namespace}:{slot}".encode("utf-8")
    digest = hmac.new(salt, msg, hashlib.sha256).digest()
    numeric = int.from_bytes(digest[:4], "big") % 90_000_000 + 10_000_000
    return f"00{numeric:08d}"


def _opaque_transfer_id(seed: int, namespace: int, seq: int, salt: bytes) -> str:
    """Return a deterministic neutral transfer ID via keyed HMAC-SHA256."""
    msg = f"tx:{seed}:{namespace}:{seq}".encode("utf-8")
    digest = hmac.new(salt, msg, hashlib.sha256).hexdigest()[:10].upper()
    return f"TX{digest}"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ALLOWED_COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _sort_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda r: (r["occurred_at"], r["transfer_id"]))


def generate_legitimate_merchant(
    seed: int,
    base_time: datetime | None = None,
    customer_count: int = 6,
    salt_file: str | Path = DEFAULT_SALT_PATH,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Generate a busy legitimate merchant that retains incoming payments (0 outflows)."""
    _require_valid_seed(seed)
    if customer_count < 2:
        raise ValueError(f"customer_count must be >= 2, got {customer_count}")
    start = _require_aware_utc(base_time)
    salt = _load_or_create_salt(salt_file)

    ns = 1
    rng = random.Random(f"merchant:{seed}")
    start = start + timedelta(seconds=rng.randint(0, 300))
    merchant_id = _opaque_account_id(seed, ns, 0, salt)

    # Overlapping realistic ticket range (no mod-500 / class fingerprint).
    shared_ticket_paise = rng.randint(150_000, 320_000)
    rows: list[dict[str, Any]] = []
    total_in_paise = 0

    for idx in range(1, customer_count + 1):
        sender_id = _opaque_account_id(seed, ns, idx, salt)
        tid = _opaque_transfer_id(seed, ns, idx, salt)
        if idx in (1, 2):
            ts = start
            amount_paise = shared_ticket_paise
        else:
            ts = start + timedelta(minutes=idx - 2, seconds=rng.randint(5, 55))
            amount_paise = rng.randint(120_000, 360_000)
        total_in_paise += amount_paise
        ts_str = _fmt_utc(ts)
        rows.append(
            {
                "transfer_id": tid,
                "sender_id": sender_id,
                "receiver_id": merchant_id,
                "occurred_at": ts_str,
                "amount_paise": amount_paise,
                "currency": "INR",
                "observed_at": ts_str,
            }
        )

    rows = _sort_rows(rows)
    equal_pair = [
        _opaque_transfer_id(seed, ns, 1, salt),
        _opaque_transfer_id(seed, ns, 2, salt),
    ]
    expected = {
        "scenario": "legitimate_merchant",
        "seed": seed,
        "input_file": "legitimate_merchant.csv",
        "expected_relay_alert": False,
        "expected_loop": False,
        "expected_single_hop_rapid_settlement": False,
        "merchant_account": merchant_id,
        "distinct_senders": customer_count,
        "total_inflow_paise": total_in_paise,
        "total_outflow_paise": 0,
        "retained_ratio": "1/1",
        "equal_amount_distinct_id_pair": equal_pair,
        "notes": (
            "Busy merchant receives more distinct senders than a 4-payer relay, includes two "
            "equal-value payments with unique transfer_ids, and retains all funds within the window."
        ),
    }
    return rows, expected


def generate_fast_settling_merchant(
    seed: int,
    base_time: datetime | None = None,
    customer_count: int = 6,
    salt_file: str | Path = DEFAULT_SALT_PATH,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Generate a legitimate fast-settling merchant (hard negative: 1 rapid hop, no 2nd hop)."""
    _require_valid_seed(seed)
    if customer_count < 2:
        raise ValueError(f"customer_count must be >= 2, got {customer_count}")
    start = _require_aware_utc(base_time)
    salt = _load_or_create_salt(salt_file)

    ns = 2
    rng = random.Random(f"fast_merchant:{seed}")
    start = start + timedelta(seconds=rng.randint(0, 300))
    merchant_id = _opaque_account_id(seed, ns, 0, salt)
    settlement_id = _opaque_account_id(seed, ns, customer_count + 1, salt)

    shared_ticket_paise = rng.randint(150_000, 320_000)
    rows: list[dict[str, Any]] = []
    total_in_paise = 0
    last_in_ts = start

    for idx in range(1, customer_count + 1):
        sender_id = _opaque_account_id(seed, ns, idx, salt)
        tid = _opaque_transfer_id(seed, ns, idx, salt)
        if idx in (1, 2):
            ts = start
            amount_paise = shared_ticket_paise
        else:
            ts = start + timedelta(seconds=rng.randint(15, 180))
            amount_paise = rng.randint(120_000, 360_000)
        if ts > last_in_ts:
            last_in_ts = ts
        total_in_paise += amount_paise
        ts_str = _fmt_utc(ts)
        rows.append(
            {
                "transfer_id": tid,
                "sender_id": sender_id,
                "receiver_id": merchant_id,
                "occurred_at": ts_str,
                "amount_paise": amount_paise,
                "currency": "INR",
                "observed_at": ts_str,
            }
        )

    # Single rapid settlement hop (80%-95%) within 2-5 min; settlement account holds all funds.
    settlement_bps = rng.randint(8000, 9500)
    settlement_paise = (total_in_paise * settlement_bps) // 10_000
    settlement_delay_sec = rng.randint(120, 300)
    settlement_ts = last_in_ts + timedelta(seconds=settlement_delay_sec)
    settlement_tid = _opaque_transfer_id(seed, ns, customer_count + 1, salt)
    settlement_ts_str = _fmt_utc(settlement_ts)
    rows.append(
        {
            "transfer_id": settlement_tid,
            "sender_id": merchant_id,
            "receiver_id": settlement_id,
            "occurred_at": settlement_ts_str,
            "amount_paise": settlement_paise,
            "currency": "INR",
            "observed_at": settlement_ts_str,
        }
    )

    rows = _sort_rows(rows)
    ratio_frac = Fraction(settlement_paise, total_in_paise)
    expected = {
        "scenario": "fast_settling_merchant",
        "seed": seed,
        "input_file": "fast_settling_merchant.csv",
        "expected_relay_alert": False,
        "expected_loop": False,
        "expected_single_hop_rapid_settlement": True,
        "merchant_account": merchant_id,
        "settlement_account": settlement_id,
        "settlement_transfer_id": settlement_tid,
        "distinct_senders": customer_count,
        "total_inflow_paise": total_in_paise,
        "total_outflow_paise": settlement_paise,
        "settlement_ratio_fraction": f"{ratio_frac.numerator}/{ratio_frac.denominator}",
        "settlement_delay_seconds": settlement_delay_sec,
        "equal_amount_distinct_id_pair": [
            _opaque_transfer_id(seed, ns, 1, salt),
            _opaque_transfer_id(seed, ns, 2, salt),
        ],
        "notes": (
            "Hard negative: legitimate merchant receives multiple customer payments and rapidly "
            "settles 80%-95% to a single settlement account in one hop. Because the settlement "
            "account does not forward onward, this must NOT trigger a two-hop relay alert (DET-01)."
        ),
    }
    return rows, expected


def generate_mule_relay(
    seed: int,
    base_time: datetime | None = None,
    payer_count: int = 4,
    include_later_loop: bool = True,
    salt_file: str | Path = DEFAULT_SALT_PATH,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Generate a rapid two-hop mule relay with opaque, salt-keyed account/transfer IDs.

    Timing & ratios follow SRS DET-01 (rolling 15-minute window, 50%-125% forwarding):
      - payers -> anchor_a (staggered within first 60-120s)
      - anchor_a -> anchor_b (within 2-4 min, 75%-95% of inflows via exact integer bps)
      - anchor_b -> node_c (within 3-6 min after hop 1, 60%-85% of hop 1 via exact integer bps)
      - optional later loop edge: node_c -> anchor_a (after first relay alert)
      - optional exit edge: node_c -> exit_node (retaining 0%-5% at node_c)
    """
    _require_valid_seed(seed)
    if payer_count < 1:
        raise ValueError(f"payer_count must be >= 1, got {payer_count}")
    start = _require_aware_utc(base_time)
    salt = _load_or_create_salt(salt_file)

    ns = 3
    rng = random.Random(f"relay:{seed}")
    start = start + timedelta(seconds=rng.randint(0, 300))

    anchor_a = _opaque_account_id(seed, ns, 0, salt)
    anchor_b = _opaque_account_id(seed, ns, 1, salt)
    node_c = _opaque_account_id(seed, ns, 2, salt)
    exit_node = _opaque_account_id(seed, ns, 3, salt)

    rows: list[dict[str, Any]] = []
    payer_transfer_ids: list[str] = []
    total_inflow_paise = 0
    last_payer_ts = start

    for idx in range(1, payer_count + 1):
        sender_id = _opaque_account_id(seed, ns, 10 + idx, salt)
        tid = _opaque_transfer_id(seed, ns, idx, salt)
        amount_paise = rng.randint(150_000, 360_000)
        ts = start + timedelta(seconds=0 if idx == 1 else rng.randint(5, 90))
        if ts > last_payer_ts:
            last_payer_ts = ts
        total_inflow_paise += amount_paise
        payer_transfer_ids.append(tid)
        ts_str = _fmt_utc(ts)
        rows.append(
            {
                "transfer_id": tid,
                "sender_id": sender_id,
                "receiver_id": anchor_a,
                "occurred_at": ts_str,
                "amount_paise": amount_paise,
                "currency": "INR",
                "observed_at": ts_str,
            }
        )

    hop1_delay_sec = rng.randint(120, 240)
    hop1_time = last_payer_ts + timedelta(seconds=hop1_delay_sec)
    hop1_bps = rng.randint(7500, 9500)
    hop1_paise = (total_inflow_paise * hop1_bps) // 10_000
    hop1_id = _opaque_transfer_id(seed, ns, payer_count + 1, salt)
    rows.append(
        {
            "transfer_id": hop1_id,
            "sender_id": anchor_a,
            "receiver_id": anchor_b,
            "occurred_at": _fmt_utc(hop1_time),
            "amount_paise": hop1_paise,
            "currency": "INR",
            "observed_at": _fmt_utc(hop1_time),
        }
    )

    hop2_delay_sec = rng.randint(180, 360)
    hop2_time = hop1_time + timedelta(seconds=hop2_delay_sec)
    hop2_bps = rng.randint(6000, 8500)
    hop2_paise = (hop1_paise * hop2_bps) // 10_000
    hop2_id = _opaque_transfer_id(seed, ns, payer_count + 2, salt)
    rows.append(
        {
            "transfer_id": hop2_id,
            "sender_id": anchor_b,
            "receiver_id": node_c,
            "occurred_at": _fmt_utc(hop2_time),
            "amount_paise": hop2_paise,
            "currency": "INR",
            "observed_at": _fmt_utc(hop2_time),
        }
    )

    later_evidence_ids: list[str] = []
    loop_info: dict[str, Any] | None = None
    next_seq = payer_count + 3

    if include_later_loop:
        loop_time = hop2_time + timedelta(seconds=rng.randint(90, 180))
        loop_bps = rng.randint(1500, 2500)
        loop_paise = (hop2_paise * loop_bps) // 10_000
        loop_id = _opaque_transfer_id(seed, ns, next_seq, salt)
        next_seq += 1
        rows.append(
            {
                "transfer_id": loop_id,
                "sender_id": node_c,
                "receiver_id": anchor_a,
                "occurred_at": _fmt_utc(loop_time),
                "amount_paise": loop_paise,
                "currency": "INR",
                "observed_at": _fmt_utc(loop_time),
            }
        )
        later_evidence_ids.append(loop_id)

        retain_bps = rng.randint(0, 500)
        retain_paise = (hop2_paise * retain_bps) // 10_000
        exit_paise = hop2_paise - loop_paise - retain_paise
        exit_time = loop_time + timedelta(seconds=rng.randint(90, 180))
        exit_id = _opaque_transfer_id(seed, ns, next_seq, salt)
        rows.append(
            {
                "transfer_id": exit_id,
                "sender_id": node_c,
                "receiver_id": exit_node,
                "occurred_at": _fmt_utc(exit_time),
                "amount_paise": exit_paise,
                "currency": "INR",
                "observed_at": _fmt_utc(exit_time),
            }
        )
        later_evidence_ids.append(exit_id)
        loop_info = {
            "cycle_accounts": [anchor_a, anchor_b, node_c, anchor_a],
            "closing_transfer_id": loop_id,
            "closed_at": _fmt_utc(loop_time),
        }

    rows = _sort_rows(rows)
    ratio_a = Fraction(hop1_paise, total_inflow_paise)
    ratio_b = Fraction(hop2_paise, hop1_paise)
    expected: dict[str, Any] = {
        "scenario": "mule_relay",
        "seed": seed,
        "input_file": "mule_relay.csv",
        "expected_relay_alert": True,
        "expected_loop": include_later_loop,
        "core_accounts": [anchor_a, anchor_b, node_c],
        "anchor_accounts": [anchor_a, anchor_b],
        "first_alert_at": _fmt_utc(hop2_time),
        "first_alert_evidence_ids": payer_transfer_ids + [hop1_id, hop2_id],
        "later_evidence_ids": later_evidence_ids,
        "loop": loop_info,
        "ratios_evaluated_as_of": _fmt_utc(hop2_time),
        "forwarding_ratios": {
            anchor_a: f"{ratio_a.numerator}/{ratio_a.denominator}",
            anchor_b: f"{ratio_b.numerator}/{ratio_b.denominator}",
        },
        "total_inflow_to_anchor_a_paise": total_inflow_paise,
        "hop1_paise": hop1_paise,
        "hop2_paise": hop2_paise,
        "elapsed_hop1_seconds": hop1_delay_sec,
        "elapsed_hop2_seconds": hop2_delay_sec,
        "notes": (
            "Two-hop rapid relay within a 15-minute rolling window with both forwarding ratios "
            "inside 50%-125% (measured at first_alert_at before any closing cycle edge). "
            "If include_later_loop is true, the closing cycle edge occurs strictly after first_alert_at."
        ),
    }
    return rows, expected


def generate_bundle(
    out_dir: str | Path = DEFAULT_OUT_DIR,
    expected_out: str | Path = DEFAULT_EXPECTED_PATH,
    seed: int = 42,
    include_later_loop: bool = True,
    salt_file: str | Path = DEFAULT_SALT_PATH,
) -> dict[str, Path]:
    """Write separate label-free input CSVs and external expected-behaviour metadata."""
    _require_valid_seed(seed)
    inputs_dir = Path(out_dir)
    expected_path = _ensure_outside_repo(Path(expected_out), label="expected_out")
    # Ensure secret salt exists outside the repo before generating scenarios.
    _load_or_create_salt(salt_file)
    inputs_dir.mkdir(parents=True, exist_ok=True)
    expected_path.parent.mkdir(parents=True, exist_ok=True)

    merchant_rows, merchant_expected = generate_legitimate_merchant(seed=seed, salt_file=salt_file)
    fast_rows, fast_expected = generate_fast_settling_merchant(seed=seed, salt_file=salt_file)
    relay_rows, relay_expected = generate_mule_relay(
        seed=seed, include_later_loop=include_later_loop, salt_file=salt_file
    )

    # Assert strict account & transfer ID disjointness across all scenarios in this bundle.
    all_scenarios = [
        ("legitimate_merchant", merchant_rows),
        ("fast_settling_merchant", fast_rows),
        ("mule_relay", relay_rows),
    ]
    seen_accts: set[str] = set()
    seen_txs: set[str] = set()
    for name, s_rows in all_scenarios:
        s_accts = {r["sender_id"] for r in s_rows} | {r["receiver_id"] for r in s_rows}
        s_txs = {r["transfer_id"] for r in s_rows}
        if not seen_accts.isdisjoint(s_accts):
            raise RuntimeError(f"Account ID collision detected in scenario {name} for seed {seed}")
        if not seen_txs.isdisjoint(s_txs):
            raise RuntimeError(f"Transfer ID collision detected in scenario {name} for seed {seed}")
        seen_accts |= s_accts
        seen_txs |= s_txs

    merchant_csv = inputs_dir / "legitimate_merchant.csv"
    fast_csv = inputs_dir / "fast_settling_merchant.csv"
    relay_csv = inputs_dir / "mule_relay.csv"

    _write_csv(merchant_csv, merchant_rows)
    _write_csv(fast_csv, fast_rows)
    _write_csv(relay_csv, relay_rows)

    for csv_path, exp in (
        (merchant_csv, merchant_expected),
        (fast_csv, fast_expected),
        (relay_csv, relay_expected),
    ):
        check = validate_csv(csv_path)
        if not check.valid:
            raise ValueError(f"Generated CSV failed validation ({csv_path}): {check.errors}")
        exp["sha256"] = _sha256_file(csv_path)
        exp["row_count"] = check.accepted_count
        exp["total_amount_paise"] = check.total_amount_paise

    expected_payload = {
        "schema_version": "day1-v2",
        "seed": seed,
        "source": "synthetic_seeded_generator",
        "ibm_hi_small_access": "unverified",
        "scenarios": {
            "legitimate_merchant": merchant_expected,
            "fast_settling_merchant": fast_expected,
            "mule_relay": relay_expected,
        },
        "note": (
            "Ground truth kept outside the repository. Never pass this file into detector or "
            "model features."
        ),
    }
    expected_path.write_text(json.dumps(expected_payload, indent=2) + "\n", encoding="utf-8")

    return {
        "legitimate_merchant_csv": merchant_csv,
        "fast_settling_merchant_csv": fast_csv,
        "mule_relay_csv": relay_csv,
        "expected_behavior_json": expected_path,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate seeded merchant, fast-settling merchant, and mule-relay CSVs."
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic non-negative random seed (default: 42).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"Output directory for label-free input CSVs (default: {DEFAULT_OUT_DIR}).",
    )
    parser.add_argument(
        "--expected-out",
        type=Path,
        default=DEFAULT_EXPECTED_PATH,
        help=(
            "Output path for expected_behavior.json; must be outside the repository "
            f"(default: {DEFAULT_EXPECTED_PATH})."
        ),
    )
    parser.add_argument(
        "--salt-file",
        type=Path,
        default=DEFAULT_SALT_PATH,
        help=(
            "Path to secret hex salt file for HMAC ID generation; must be outside the repository "
            f"(created if absent, default: {DEFAULT_SALT_PATH})."
        ),
    )
    parser.add_argument(
        "--no-loop",
        action="store_true",
        help="Omit the later closing cycle and exit edges from the mule-relay CSV.",
    )
    args = parser.parse_args(argv)

    outputs = generate_bundle(
        out_dir=args.out_dir,
        expected_out=args.expected_out,
        seed=args.seed,
        include_later_loop=not args.no_loop,
        salt_file=args.salt_file,
    )
    for key, path in outputs.items():
        print(f"{key}: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
