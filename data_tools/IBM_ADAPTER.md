# IBM AMLworld HI-Small Adapter (`data_tools/ibm_adapter.py`)

Unified pure-stdlib, streaming local adapter reconciling `origin/main` (`ae1c1c6`) and `sprint/integration` (`26cf3f2`) through a single shared per-row normalization helper (`_normalize_trans_row`). Implements `docs/SRS.md` `IN-03` (with `IN-04`, `IN-05`, `EV-04`).

> **Fixture notice:** `data_tools/fixtures/synthetic_ibm_hi_small_sample.csv` is **100% SYNTHETIC** test data. No real IBM records are committed or uploaded.

## Unified Public Interface

- **Window / row loaders (strict defaults matching `ae1c1c6`):**
  - `iter_ibm_transfers(trans_csv, *, date_start=None, date_end=None, currency_scale_map=None, deduplicate=False, on_invalid_row="raise", allow_label_free_header=False)`
  - `load_ibm_window(trans_csv, *, date_start=None, date_end=None, currency_scale_map=None, deduplicate=False, on_invalid_row="raise", release="unspecified", allow_label_free_header=False) -> tuple[list[IBMTransferRecord], IBMIngestionSummary]` (single-pass streaming)
- **Batched streaming loaders (`batch_size` configurable, `deduplicate=True`, `on_invalid_row="collect"` defaults):**
  - `IBMAdapter(batch_size=1000, date_start=None, date_end=None, currency_scale_map=None, assumed_timezone=None, deduplicate=True, on_invalid_row="collect", release="unspecified", max_reported_errors=100, compute_sha256=True, allow_label_free_header=False)`
    - `.iter_batches(trans_csv) -> Iterator[IBMBatchResult]`
    - `.iter_normalized_dicts(trans_csv, *, assumed_timezone=None) -> Iterator[list[dict[str, Any]]]`
    - `.last_summary -> IBMIngestionSummary | None`
  - `iter_ibm_batches(trans_csv, ..., summary_out=None)`
  - `load_ibm_batches(trans_csv, ...) -> tuple[list[IBMBatchResult], IBMIngestionSummary]`
- **Explicit conversion & accounting:**
  - `to_normalized_transfer_dict(record, *, assumed_timezone=None) -> dict[str, Any]` — emits exact 16-field `api.shared.models.NormalizedTransfer` dict (including `available_at`). Refuses missing `assumed_timezone` or missing integer `paid_minor` / `received_minor` (`IBMAdapterError`).
  - `summary.to_ingestion_counts_dict(persisted_rows=...)` — matches `api.shared.models.IngestionCounts`.
- **Account identity helpers:**
  - `encode_ibm_account_id(bank_raw, account_raw) -> "ibm:{len(bank)}:{bank}:{account}"`
  - `parse_ibm_account_id(key) -> tuple[str, str]`
- **Evaluation-only label helpers (strictly isolated):**
  - `extract_ibm_labels_sidecar(trans_csv, *, date_start, date_end) -> dict[str, int]` (explicit date bounds required)
  - `iter_evaluation_labels(trans_csv, *, acknowledge_evaluation_only=False, date_start=None, date_end=None) -> Iterator[IBMLabelRecord]` (raises `LabelIsolationError` unless acknowledged)

## Identifier-Scheme Policy

| Scheme | Format | Role |
|---|---|---|
| `ibm_exact_length_prefixed_v1` (`ACCOUNT_ID_SCHEME`) | `ibm:{len(bank)}:{bank}:{account}` | **Operational graph identity** (`sender_id`, `receiver_id`, `is_self_transfer`, `transfer_id`). Preserves exact raw bank & account leading zeros and prevents delimiter collisions (`"001"/"000ABC"` != `"1"/"000ABC"`). |
| `phase_e_lstrip_zero_v1` (`HISTORICAL_BANK_NORM_SCHEME`) | `raw.lstrip("0") or "0"` | **Informational only** (`from_bank_norm`, `to_bank_norm`, `normalize_bank_id()`). Matches historical `data_tools/phase_e_runner.py` (left untouched). **Never combine evidence across identifier schemes.** |

## Explicit Safety Gates & Superseded Expectations

1. **No silent UTC assumption:** Naive `YYYY/MM/DD HH:MM` timestamps stay naive (`is_tz_aware=False`, `timezone_basis="naive_dataset_clock_unknown_tz"`) until the caller explicitly passes `assumed_timezone`.
2. **No guessed currency scales / no FX conversion:** `paid_minor` / `received_minor` stay `None` unless `currency_scale_map` is explicitly supplied. Rounding loss and signed 64-bit `BIGINT` overflow are rejected. Currency totals are tracked strictly per currency as exact Decimal strings.
3. **Deterministic label-free IDs:** `transfer_id = "ibm-tx-" + sha256(canonical_label_free_json)[:24]` excludes `Is Laundering`; `source_row_id` preserves `"hi-small-row:{line_no}"`.
4. **Superseded `ae1c1c6` test expectation:** Legacy tests treated `("1", "000ABC")` vs `("00001", "000ABC")` as a self-transfer (`1:000ABC`) and `("000", "Z1")` as `"0:Z1"`. Per `docs/SRS.md` `IN-03`, exact raw bank+account strings now stay distinct (`ibm:1:1:000ABC` != `ibm:5:00001:000ABC`, `is_self_transfer=False`; `ibm:3:000:Z1`).
5. **Known `api.shared.models.NormalizedTransfer` gaps:** `payment_format`, separate `from_bank_raw`/`from_account_raw`/`to_bank_raw`/`to_account_raw`, and `timezone_basis` live on `IBMTransferRecord` / `to_model_safe_dict()` because `NormalizedTransfer` uses `extra="forbid"`.
