"""Seeded synthetic scenario generator for FreezeFrame Day 1.

Generates two separate, label-free input CSVs matching contracts/transfers.csv:
  1. inputs/legitimate_merchant.csv  - busy merchant receiving payments and holding funds
  2. inputs/mule_relay.csv           - rapid two-hop forwarding relay with optional later loop

Writes expected behaviour to a SEPARATE file (expected/expected_behavior.json) so that
input CSVs never contain labels, scenario names, or evaluation answers.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from data_tools.validator import ALLOWED_COLUMNS, validate_csv


def _fmt_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ALLOWED_COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def generate_legitimate_merchant(
    seed: int,
    base_time: datetime | None = None,
    customer_count: int = 6,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Generate a busy legitimate merchant that receives customer payments without rapid relay."""
    rng = random.Random(f"merchant:{seed}")
    start = (base_time or datetime(2026, 1, 2, 10, 0, 0, tzinfo=timezone.utc)).astimezone(
        timezone.utc
    )

    merchant_id = "MERCH_001"
    rows: list[dict[str, Any]] = []
    # Include two equal-amount retail payments with distinct transfer IDs.
    shared_ticket_paise = rng.choice([45000, 50000, 75000, 99900])
    total_in_paise = 0

    for idx in range(1, customer_count + 1):
        ts = start + timedelta(minutes=idx - 1 if idx > 2 else 0, seconds=rng.randint(0, 30) if idx > 2 else 0)
        amount_paise = (
            shared_ticket_paise
            if idx in (1, 2)
            else rng.randrange(30000, 200000, 500)
        )
        total_in_paise += amount_paise
        ts_str = _fmt_utc(ts)
        rows.append(
            {
                "transfer_id": f"M-{seed:03d}-T{idx:03d}",
                "sender_id": f"CUST_{idx:03d}",
                "receiver_id": merchant_id,
                "occurred_at": ts_str,
                "amount_paise": amount_paise,
                "currency": "INR",
                "observed_at": ts_str,
            }
        )

    expected = {
        "scenario": "legitimate_merchant",
        "seed": seed,
        "input_file": "inputs/legitimate_merchant.csv",
        "expected_relay_alert": False,
        "expected_loop": False,
        "merchant_account": merchant_id,
        "distinct_senders": customer_count,
        "total_inflow_paise": total_in_paise,
        "total_outflow_paise": 0,
        "retained_ratio": 1.0,
        "equal_amount_distinct_id_pair": [f"M-{seed:03d}-T001", f"M-{seed:03d}-T002"],
        "notes": (
            "Busy merchant receives more distinct senders than a 4-payer relay, "
            "includes two equal-value payments with unique transfer_ids, and retains all funds "
            "within the window (no rapid two-hop forwarding)."
        ),
    }
    return rows, expected


def generate_mule_relay(
    seed: int,
    base_time: datetime | None = None,
    payer_count: int = 4,
    include_later_loop: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Generate a rapid two-hop mule relay (disjoint accounts from demo and merchant).

    Timing & ratios follow SRS DET-01 (rolling 15-minute window, 50%-125% forwarding):
      - payers -> RELAY_A
      - RELAY_A -> RELAY_B (within 2-4 min, 75%-95% of inflows)
      - RELAY_B -> RELAY_C (within 3-6 min after hop 1, 60%-85% of hop 1)
      - optional later loop edge: RELAY_C -> RELAY_A (after first relay alert)
      - optional exit edge: RELAY_C -> EXIT_001 (after loop)
    """
    rng = random.Random(f"relay:{seed}")
    start = (base_time or datetime(2026, 1, 2, 11, 0, 0, tzinfo=timezone.utc)).astimezone(
        timezone.utc
    )

    anchor_a = "RELAY_A"
    anchor_b = "RELAY_B"
    node_c = "RELAY_C"
    exit_node = "EXIT_001"

    rows: list[dict[str, Any]] = []
    payer_transfer_ids: list[str] = []
    total_inflow_paise = 0

    for idx in range(1, payer_count + 1):
        amount_paise = rng.randrange(200000, 350000, 10000)
        total_inflow_paise += amount_paise
        tid = f"R-{seed:03d}-T{idx:03d}"
        payer_transfer_ids.append(tid)
        ts_str = _fmt_utc(start)
        rows.append(
            {
                "transfer_id": tid,
                "sender_id": f"PAYER_{idx:03d}",
                "receiver_id": anchor_a,
                "occurred_at": ts_str,
                "amount_paise": amount_paise,
                "currency": "INR",
                "observed_at": ts_str,
            }
        )

    hop1_delay_min = rng.randint(2, 4)
    hop1_time = start + timedelta(minutes=hop1_delay_min)
    hop1_ratio = rng.uniform(0.75, 0.95)
    hop1_paise = int((total_inflow_paise * hop1_ratio) // 1000) * 1000
    hop1_id = f"R-{seed:03d}-T{payer_count + 1:03d}"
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

    hop2_delay_min = rng.randint(3, 6)
    hop2_time = hop1_time + timedelta(minutes=hop2_delay_min)
    hop2_ratio = rng.uniform(0.60, 0.85)
    hop2_paise = int((hop1_paise * hop2_ratio) // 1000) * 1000
    hop2_id = f"R-{seed:03d}-T{payer_count + 2:03d}"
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
    next_idx = payer_count + 3

    if include_later_loop:
        loop_time = hop2_time + timedelta(minutes=2)
        loop_paise = int((hop2_paise * 0.20) // 1000) * 1000
        loop_id = f"R-{seed:03d}-T{next_idx:03d}"
        next_idx += 1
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

        exit_time = loop_time + timedelta(minutes=2)
        exit_paise = hop2_paise - loop_paise
        exit_id = f"R-{seed:03d}-T{next_idx:03d}"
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

    expected: dict[str, Any] = {
        "scenario": "mule_relay",
        "seed": seed,
        "input_file": "inputs/mule_relay.csv",
        "expected_relay_alert": True,
        "expected_loop": include_later_loop,
        "core_accounts": [anchor_a, anchor_b, node_c],
        "anchor_accounts": [anchor_a, anchor_b],
        "first_alert_at": _fmt_utc(hop2_time),
        "first_alert_evidence_ids": payer_transfer_ids + [hop1_id, hop2_id],
        "later_evidence_ids": later_evidence_ids,
        "loop": loop_info,
        "forwarding_ratios": {
            anchor_a: round(hop1_paise / total_inflow_paise, 4),
            anchor_b: round(hop2_paise / hop1_paise, 4),
        },
        "total_inflow_to_anchor_a_paise": total_inflow_paise,
        "hop1_paise": hop1_paise,
        "hop2_paise": hop2_paise,
        "elapsed_hop1_minutes": hop1_delay_min,
        "elapsed_hop2_minutes": hop2_delay_min,
        "notes": (
            "Two-hop rapid relay within a 15-minute rolling window with both forwarding ratios "
            "inside 50%-125%. If include_later_loop is true, the closing cycle edge occurs after "
            "first_alert_at and must not be used to trigger the earlier alert."
        ),
    }
    return rows, expected


def generate_bundle(
    out_dir: str | Path,
    seed: int = 42,
    include_later_loop: bool = True,
) -> dict[str, Path]:
    """Write separate label-free input CSVs and expected behaviour metadata."""
    root = Path(out_dir)
    inputs_dir = root / "inputs"
    expected_dir = root / "expected"
    inputs_dir.mkdir(parents=True, exist_ok=True)
    expected_dir.mkdir(parents=True, exist_ok=True)

    merchant_rows, merchant_expected = generate_legitimate_merchant(seed=seed)
    relay_rows, relay_expected = generate_mule_relay(
        seed=seed, include_later_loop=include_later_loop
    )

    merchant_csv = inputs_dir / "legitimate_merchant.csv"
    relay_csv = inputs_dir / "mule_relay.csv"
    expected_json = expected_dir / "expected_behavior.json"

    _write_csv(merchant_csv, merchant_rows)
    _write_csv(relay_csv, relay_rows)

    expected_payload = {
        "schema_version": "day1-v1",
        "seed": seed,
        "source": "synthetic_seeded_generator",
        "ibm_hi_small_access": "unverified",
        "scenarios": {
            "legitimate_merchant": merchant_expected,
            "mule_relay": relay_expected,
        },
        "note": (
            "Keep this file separate from inputs/ and exclude it from detector/model features. "
            "For formal held-out evaluation (EV-01), store final answer keys outside the repository."
        ),
    }
    expected_json.write_text(json.dumps(expected_payload, indent=2) + "\n", encoding="utf-8")

    # Validate generated input CSVs against contract immediately.
    for csv_path in (merchant_csv, relay_csv):
        check = validate_csv(csv_path)
        if not check.valid:
            raise ValueError(f"Generated CSV failed validation ({csv_path}): {check.errors}")

    return {
        "legitimate_merchant_csv": merchant_csv,
        "mule_relay_csv": relay_csv,
        "expected_behavior_json": expected_json,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate seeded legitimate merchant and mule-relay CSVs in contract format."
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Deterministic random seed (default: 42).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("data_tools/out"),
        help="Output directory; inputs/ and expected/ are created separately (default: data_tools/out).",
    )
    parser.add_argument(
        "--no-loop",
        action="store_true",
        help="Omit the later closing cycle and exit edges from the mule-relay CSV.",
    )
    args = parser.parse_args(argv)

    outputs = generate_bundle(
        out_dir=args.out_dir,
        seed=args.seed,
        include_later_loop=not args.no_loop,
    )
    for key, path in outputs.items():
        print(f"{key}: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
