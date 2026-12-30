# data_tools

Owner: **Charu** · Branch: `feature/data-engine`

Seeded synthetic transfer generator and strict CSV contract validator for FreezeFrame (`contracts/transfers.csv`, `docs/SRS.md` `IN-01`, `IN-02`, `IN-05`).

## Status

- **IBM HI-Small access:** **Verified locally** (gitignored under `local_data/ibm/HI-Small/`; `HI-Small_Trans.csv`, `HI-Small_accounts.csv`, and `HI-Small_Patterns.txt` present and SHA-256 verified against the frozen Phase E manifest; raw data is never committed).
- **Synthetic scenarios (stdlib only):** `legitimate_merchant`, `fast_settling_merchant` (hard negative), and `mule_relay` (optional later closing loop).

## Usage

On Windows, use the full Python path if bare `python` hits the Microsoft Store alias (e.g., `C:\Users\Charu\AppData\Local\Python\bin\python.exe`).

Generate label-free input CSVs into `local_data/synthetic/` (gitignored) and ground truth **outside** the repository:

```powershell
python -m data_tools.generator --seed 42
```

Options:
- `--seed N` — deterministic non-negative integer seed (accounts and transfer IDs are disjoint across seeds and scenarios).
- `--out-dir PATH` — directory for label-free CSVs (default: `local_data/synthetic`).
- `--expected-out PATH` — path for `expected_behavior.json`; **refused if inside the repository** (default: `<temp>/freezeframe-expected/expected_behavior.json`).
- `--no-loop` — omit the later closing cycle and exit edges from `mule_relay.csv`.

Validate any custom CSV against the contract (`--json` outputs structured summary JSON):

```powershell
python -m data_tools.validator contracts/transfers.csv
python -m data_tools.validator local_data/synthetic/legitimate_merchant.csv
python -m data_tools.validator local_data/synthetic/fast_settling_merchant.csv
python -m data_tools.validator local_data/synthetic/mule_relay.csv --json
```

Run tests:

```powershell
python -m pytest data_tools/tests -v
```

## Validation Behaviour

- Rejects duplicate header names, empty/whitespace-padded headers, missing required columns, unexpected label columns, and ragged rows.
- Rejects leading/trailing whitespace and whitespace-only values across all fields.
- Strips a leading UTF-8 BOM and records that assumption explicitly.
- Preserves leading zeros on IDs and sub-second precision on ISO-8601 UTC timestamps.
- Enforces positive integer `amount_paise` up to signed 64-bit `BIGINT` max (`9223372036854775807`).
- Rejects observations earlier than the transaction, matching the upload API. Equal timestamps are valid. Blank lines are skipped with a warning.
- Tracks both occurred window and availability window (`max(occurred_at, observed_at)`).
- Counts exact duplicates once; rejects conflicting `transfer_id`s and subsequent rows for previously invalid `transfer_id`s; clears accepted rows/totals whenever `valid` is `False`.

## Phase E validation

For tied scores in the same minute, only transaction fields and the order of repeated copies determine review priority. Duplicate checks ignore the laundering label. Regenerate earlier top-K and duplicate-sensitivity results before quoting them.

With the original HI-Small inputs and frozen protocol in the default local directory, use a fresh output directory to preserve earlier results.

```powershell
python -m data_tools.phase_e_runner local_data/ibm/HI-Small --out-dir local_data/phase_e_runs/label_free_ranking
```

If a validation day or the combined set lacks either class, retention stops with a protocol error naming the comparison and split. Check the input coverage before rerunning.
