"""Streaming, reproducible profiler for a local IBM AMLworld HI-Small CSV.

Usage (once the real dataset is placed locally outside Git, e.g. local_data/ibm/HI-Small_Trans.csv):
  python -m data_tools.profile_ibm local_data/ibm/HI-Small_Trans.csv \
      --out local_data/ibm/profile_report.json \
      --release "kaggle:ealtman2019/ibm-transactions-for-anti-money-lauering-aml"

Design guarantees:
  - Streams row-by-row using stdlib csv.reader (safe for multi-million-row files).
  - Never guesses or fabricates missing columns, timezones, currencies, or labels.
  - Emits aggregate statistics only (no raw row dumps saved to the report).
"""
from __future__ import annotations

import argparse
import codecs
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Common timestamp formats observed across CSV financial exports (checked, never assumed).
KNOWN_TIMESTAMP_FORMATS: tuple[tuple[str, str], ...] = (
    ("%Y/%m/%d %H:%M", "YYYY/MM/DD HH:MM (no timezone)"),
    ("%Y/%m/%d %H:%M:%S", "YYYY/MM/DD HH:MM:SS (no timezone)"),
    ("%Y-%m-%d %H:%M", "YYYY-MM-DD HH:MM (no timezone)"),
    ("%Y-%m-%d %H:%M:%S", "YYYY-MM-DD HH:MM:SS (no timezone)"),
    ("%Y-%m-%dT%H:%M:%SZ", "ISO-8601 UTC (Z)"),
)
TZ_OFFSET_RE = re.compile(r"(Z|[+-]\d{2}:?\d{2})$", re.IGNORECASE)


def _sha256_streaming(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _detect_timestamp_format(raw: str) -> tuple[str, datetime | None]:
    """Return (format_label, parsed_naive_or_aware_datetime) without inventing a timezone."""
    val = raw.strip()
    if not val:
        return "empty", None
    for fmt, label in KNOWN_TIMESTAMP_FORMATS:
        try:
            dt = datetime.strptime(val, fmt)
            if fmt.endswith("Z"):
                dt = dt.replace(tzinfo=timezone.utc)
            return label, dt
        except ValueError:
            continue
    try:
        normalized = val[:-1] + "+00:00" if val.endswith(("Z", "z")) else val
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is not None and dt.utcoffset() is not None:
            return "ISO-8601 with explicit offset", dt
        return "ISO-8601 without timezone", dt
    except ValueError:
        pass
    has_tz = bool(TZ_OFFSET_RE.search(val))
    return ("unrecognized (has tz suffix)" if has_tz else "unrecognized (no tz)"), None


def _shape_signature(raw: str) -> str:
    """Anonymized character-shape signature for timestamp format inspection."""
    return re.sub(r"\d", "D", raw.strip())


def profile_csv(
    csv_path: str | Path,
    *,
    release: str | None = None,
    compute_sha256: bool = True,
) -> dict[str, Any]:
    """Stream-profile a local CSV file and return aggregate metadata."""
    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f"Dataset file not found: {path}")

    file_size = path.stat().st_size
    sha256_hex = _sha256_streaming(path) if compute_sha256 else None

    with path.open("rb") as probe:
        had_bom = probe.read(len(codecs.BOM_UTF8)) == codecs.BOM_UTF8

    encoding = "utf-8-sig" if had_bom else "utf-8"

    row_count = 0
    blank_lines = 0
    ragged_rows = 0
    missing_by_col: Counter[str] = Counter()
    currency_counts: dict[str, Counter[str]] = {}
    label_counts: dict[str, Counter[str]] = {}
    ts_format_counts: dict[str, Counter[str]] = {}
    ts_shape_counts: dict[str, Counter[str]] = {}
    ts_bounds: dict[str, dict[str, Any]] = {}
    duplicate_headers: list[str] = []

    with path.open("r", encoding=encoding, newline="") as handle:
        reader = csv.reader(handle, strict=False)
        header = next(reader, None)
        if header is None:
            raise ValueError(f"CSV file is empty or missing header: {path}")

        seen_hdr: set[str] = set()
        for col in header:
            if col in seen_hdr and col not in duplicate_headers:
                duplicate_headers.append(col)
            seen_hdr.add(col)

        expected_width = len(header)
        col_names = [
            f"{name}__dup{idx}" if header.count(name) > 1 else name
            for idx, name in enumerate(header)
        ]

        currency_indices = [
            (idx, col_names[idx])
            for idx, name in enumerate(header)
            if "currency" in name.lower()
        ]
        label_indices = [
            (idx, col_names[idx])
            for idx, name in enumerate(header)
            if "laundering" in name.lower() or "label" in name.lower()
        ]
        ts_indices = [
            (idx, col_names[idx])
            for idx, name in enumerate(header)
            if "time" in name.lower() or "date" in name.lower()
        ]

        for _, cname in currency_indices:
            currency_counts[cname] = Counter()
        for _, cname in label_indices:
            label_counts[cname] = Counter()
        for _, cname in ts_indices:
            ts_format_counts[cname] = Counter()
            ts_shape_counts[cname] = Counter()
            ts_bounds[cname] = {
                "min_raw": None,
                "max_raw": None,
                "min_dt": None,
                "max_dt": None,
                "parse_failures": 0,
            }

        for row in reader:
            if row == []:
                blank_lines += 1
                continue
            row_count += 1
            if len(row) != expected_width:
                ragged_rows += 1
                continue

            for idx, cname in enumerate(col_names):
                val = row[idx]
                if val == "" or val.strip() == "":
                    missing_by_col[cname] += 1

            for idx, cname in currency_indices:
                val = row[idx].strip()
                currency_counts[cname][val if val else "<MISSING>"] += 1

            for idx, cname in label_indices:
                val = row[idx].strip()
                label_counts[cname][val if val else "<MISSING>"] += 1

            for idx, cname in ts_indices:
                val = row[idx].strip()
                if not val:
                    ts_format_counts[cname]["empty"] += 1
                    continue
                fmt_label, dt = _detect_timestamp_format(val)
                ts_format_counts[cname][fmt_label] += 1
                ts_shape_counts[cname][_shape_signature(val)] += 1
                bounds = ts_bounds[cname]
                if dt is None:
                    bounds["parse_failures"] += 1
                    continue
                if bounds["min_dt"] is None:
                    bounds["min_dt"] = dt
                    bounds["min_raw"] = val
                    bounds["max_dt"] = dt
                    bounds["max_raw"] = val
                    continue
                dt_aware = dt.tzinfo is not None and dt.utcoffset() is not None
                min_aware = bounds["min_dt"].tzinfo is not None and bounds["min_dt"].utcoffset() is not None
                if dt_aware != min_aware:
                    bounds["mixed_tz"] = True
                    continue
                if dt < bounds["min_dt"]:
                    bounds["min_dt"] = dt
                    bounds["min_raw"] = val
                if dt > bounds["max_dt"]:
                    bounds["max_dt"] = dt
                    bounds["max_raw"] = val

    timestamp_summary: dict[str, Any] = {}
    for _, cname in ts_indices:
        b = ts_bounds[cname]
        min_dt = b["min_dt"]
        max_dt = b["max_dt"]
        tz_aware = (
            (min_dt is not None and min_dt.tzinfo is not None)
            or (max_dt is not None and max_dt.tzinfo is not None)
        )
        timestamp_summary[cname] = {
            "min_raw": b["min_raw"],
            "max_raw": b["max_raw"],
            "tz_aware_detected": tz_aware,
            "mixed_tz_detected": bool(b.get("mixed_tz", False)),
            "parse_failures": b["parse_failures"],
            "detected_formats": dict(ts_format_counts[cname]),
            "top_shapes": dict(ts_shape_counts[cname].most_common(5)),
        }

    return {
        "source_file": path.name,
        "release": release or "unspecified",
        "file_size_bytes": file_size,
        "sha256": sha256_hex,
        "had_utf8_bom": had_bom,
        "columns": header,
        "duplicate_headers": duplicate_headers,
        "row_count": row_count,
        "blank_lines": blank_lines,
        "ragged_rows": ragged_rows,
        "missing_values_by_column": {cname: missing_by_col.get(cname, 0) for cname in col_names},
        "currencies_by_column": {k: dict(v.most_common()) for k, v in currency_counts.items()},
        "labels_by_column": {k: dict(v.most_common()) for k, v in label_counts.items()},
        "timestamps_by_column": timestamp_summary,
        "notes": [
            "Aggregate profile only; no raw transaction rows are stored in this report.",
            "If timestamps lack a timezone offset, record the assumed time basis before mapping to UTC (IN-03).",
            "Do not convert or relabel non-INR currencies as INR (IN-03).",
            "Do not infer ring or account labels from transaction-level laundering tags (EV-04).",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reproducibly profile a local IBM AMLworld HI-Small CSV (streaming, stdlib only)."
    )
    parser.add_argument(
        "csv_path",
        type=Path,
        help="Path to the local IBM HI-Small CSV (e.g. local_data/ibm/HI-Small_Trans.csv).",
    )
    parser.add_argument(
        "--release",
        type=str,
        default="unspecified",
        help="Dataset release/source identifier (e.g. kaggle:ealtman2019/ibm-transactions-for-anti-money-laundering-aml).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output path for the JSON profile report (prints to stdout if omitted).",
    )
    parser.add_argument(
        "--skip-sha256",
        action="store_true",
        help="Skip full-file SHA-256 hashing for faster exploratory runs.",
    )
    args = parser.parse_args(argv)

    try:
        report = profile_csv(
            args.csv_path,
            release=args.release,
            compute_sha256=not args.skip_sha256,
        )
    except (FileNotFoundError, OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    payload = json.dumps(report, indent=2) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(payload, encoding="utf-8")
        print(f"Wrote profile report to {args.out}")
    else:
        print(payload, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
