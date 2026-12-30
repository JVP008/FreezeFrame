# IBM AMLworld HI-Small Adapter (`data_tools/ibm_adapter.py`)

Pure-stdlib, streaming local adapter implementing `IN-03` (and respecting `IN-04`, `IN-05`, `EV-04` from `docs/SRS.md`).

> **Fixture notice:** `data_tools/fixtures/synthetic_ibm_hi_small_sample.csv` is **100% SYNTHETIC** test data crafted to match the IBM HI-Small column layout. It contains zero real IBM records. No real IBM dataset is committed or uploaded.

## Quick Usage (Backend Integration)

```python
from data_tools.ibm_adapter import IBMAdapter

adapter = IBMAdapter(
    batch_size=1000,
    release="kaggle:ealtman2019/ibm-transactions-for-anti-money-laundering-aml",
    naive_timestamp_tz_assumption="UTC",  # or None for strict rejection
)

for batch in adapter.iter_batches("local_data/ibm/HI-Small/HI-Small_Trans.csv"):
    # Exact 16-field dicts accepted by api.shared.models.NormalizedTransfer (extra="forbid")
    normalized_dicts = batch.to_normalized_transfer_dicts()
    # Persist batch via DuckDB RunStore...

summary = adapter.last_summary
assert summary is not None
counts = summary.to_ingestion_counts_dict(persisted_rows=summary.valid_rows)
```

## Public Interface Signatures

- `IBMAdapter(batch_size=1000, release="unspecified", naive_timestamp_tz_assumption="UTC", window_start=None, window_end=None, enforce_bigint=True, max_reported_errors=100, compute_sha256=True)`
  - `.iter_batches(csv_path) -> Iterator[IBMBatchResult]`
  - `.iter_normalized_dicts(csv_path) -> Iterator[list[dict[str, Any]]]`
  - `.last_summary -> IBMAccountingSummary | None`
- `iter_ibm_batches(csv_path, ..., summary_out=None) -> Iterator[IBMBatchResult]`
- `load_ibm_batches(csv_path, ...) -> tuple[list[IBMBatchResult], IBMAccountingSummary]` (small files/tests only)
- `encode_ibm_account_id(bank: str, account: str) -> str` / `parse_ibm_account_id(key: str) -> tuple[str, str]`
- `iter_evaluation_labels(csv_path, *, acknowledge_evaluation_only=False, ...) -> Iterator[IBMLabelRecord]`
  - **Strictly gated:** raises `LabelIsolationError` unless `acknowledge_evaluation_only=True`. Never call from operational ingestion, detection, or feature code.

## Key Invariants

1. **Positional parsing:** reads by column index (`0..10`), avoiding `csv.DictReader` breakage on IBM's duplicate `Account` headers (indices 2 and 4). Accepts exact 11-column header or 10-column label-free header.
2. **Leading-zero & collision safety:** raw bank and account strings are never stripped or cast to `int`. Account keys use injective length-prefixed encoding `ibm:{len(bank)}:{bank}:{account}` so `("001", "000123")`, `("1", "123")`, `("01:0", "0123")`, and `("01", "0:0123")` remain distinct.
3. **Exact decimal arithmetic & multi-currency safety:** amounts are parsed via `decimal.Decimal` (never `float`). Each side stores exact `minor_units` (`int`), `currency_scale` (`int`, derived from source exponent), `raw` string, and `decimal` string. Currency totals are tracked strictly per currency without FX conversion or cross-currency summing.
4. **Explicit UTC assumptions:** IBM HI-Small timestamps (`YYYY/MM/DD HH:MM`) lack timezone offsets and `observed_at`. The adapter documents `naive_timestamp_tz_assumption="UTC"` (or rejects naive timestamps when `None`), sets `observed_at = available_at = occurred_at`, and flags `observed_at_assumed=True` and `timestamp_tz_assumed=True`.
5. **Deterministic repeatable IDs & idempotent dedup:** `transfer_id = "ibm-tx-" + sha256(canonical_label_free_json)[:24]` excludes `Is Laundering`. Exact label-free duplicates are collapsed once using compact 16-byte BLAKE2b digests (`duplicate_rows += 1`).
6. **Accounting identity:** `received_rows == valid_rows + duplicate_rows + rejected_rows`, `accepted_rows == valid_rows`, and `sum(exclusion_reasons.values()) == duplicate_rows + rejected_rows`.
7. **Strict label non-leakage:** `IBMTransferRecord` has no `is_laundering` / label attribute; `Is Laundering` is dropped before record construction and never enters `transfer_id` or dedup keys.

## Schema Compatibility Findings (`origin/main`)

Checked against `origin/main:api/shared/models.py` and `origin/main:api/storage/schema.py`:

| Aspect | Status | Detail |
|---|---|---|
| `RunSource` | Compatible | Already includes `"ibm_amlworld"`. |
| Multi-currency columns | Compatible | `NormalizedTransfer` and DuckDB `transfers` accept any non-empty `paid_currency` / `received_currency` string (`INR`-only rule applies only to custom CSV ingestion). |
| Per-side minor units & scale | Compatible | `paid_minor`, `paid_currency_scale`, `paid_raw`, `received_minor`, `received_currency_scale`, `received_raw` all exist. |
| Source row identity | Compatible | `source_row_id` exists (`ibm:{sha256[:12]}:row:{line_number}`). |
| `observed_at_assumed` | Compatible | Boolean column exists on both model and table. |
| `IngestionCounts` | Compatible | `summary.to_ingestion_counts_dict(persisted_rows=...)` satisfies all Pydantic/DuckDB checks. |
| **Gap: `payment_format`** | Not in `NormalizedTransfer` / `transfers` | `extra="forbid"` rejects extra fields; preserved on `IBMTransferRecord`. Proposed additive nullable column `payment_format VARCHAR` if backend wants it stored. |
| **Gap: separate bank/account columns** | Not in `NormalizedTransfer` / `transfers` | Encoded losslessly inside `sender_id` / `receiver_id` via `ibm:{len(bank)}:{bank}:{account}`. |
| **Gap: `timestamp_tz_basis` / `timestamp_tz_assumed`** | Not in `NormalizedTransfer` / `transfers` | Preserved on `IBMTransferRecord` and in `summary.assumptions` / `summary.warnings`. |
| **Constraint: `BIGINT` ceiling & `> 0`** | Enforced by adapter | `paid_minor` / `received_minor` must satisfy `1 <= x <= 9_223_372_036_854_775_807`. Rows exceeding `BIGINT` at their source decimal scale are rejected with `amount_exceeds_bigint` when `enforce_bigint=True`. |
| **Constraint: heterogeneous currency scale** | Documented | Because IBM amounts in the same currency may carry varying decimal places (e.g., `"10.5"` scale 1 vs `"10.50"` scale 2), consumers must **always** interpret `paid_minor` using its own row's `paid_currency_scale` (never assume a single global scale per currency). |

## Notes on Existing `data_tools/` Conventions

- **No `NormalizedTransfer` collision:** `data_tools/validator.py` defines its own custom-CSV dataclass named `NormalizedTransfer` (different fields from `origin/main:api/shared/models.py:NormalizedTransfer`). This adapter deliberately uses `IBMTransferRecord` and emits exact 16-field dicts matching the canonical API Pydantic model.
- **No leading-zero stripping:** Unlike `phase_e_runner.py._norm_bank` (`raw.lstrip("0") or "0"`), operational account identity preserves raw leading zeros verbatim per `docs/SRS.md` `IN-03`.
- **Dataset availability doc note:** `data_tools/README.md` reports local HI-Small verification while `data_tools/IBM_EXPLORATION.md` still records `BLOCKED`. This adapter makes no assumption or claim about dataset presence and runs strictly on whichever local CSV path the caller supplies (all tests use the synthetic fixture).
