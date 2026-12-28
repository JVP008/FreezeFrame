# Phase 1: IBM AMLworld HI-Small Exploration

**Owner:** Charu · **Branch:** `feature/data-engine` · **Date:** 2026-12-29  
**Status:** **BLOCKED — dataset access unavailable** (no substitute dataset used)

## Access Check Performed

| Check | Result |
|---|---|
| `local_data/` and `data_tools/` in repo | Only `local_data/synthetic/` CSVs present; no IBM files |
| Repo-wide search for `*HI-Small*` / `*Small*` | No matches |
| `C:\Users\Charu\Downloads` (depth 1) for `*HI-Small*`, `*aml*`, `*ibm*` | No matches |
| `kaggle` CLI on PATH | Not found |
| `kaggle` / `kagglehub` Python packages | Not installed (`False`, `False`) |
| `~/.kaggle/kaggle.json` / `~/.kaggle/access_token` | Not present (`False`, `False`) |
| `~/.cache/kagglehub` | Not present (`False`) |
| `KAGGLE_USERNAME` / `KAGGLE_KEY` / `KAGGLE_API_TOKEN` / `KAGGLE_CONFIG_DIR` | Not set |

## Blocker Summary

IBM HI-Small (`ealtman2019/ibm-transactions-for-anti-money-laundering-aml` on Kaggle) is **neither present locally nor downloadable from this environment without Kaggle authentication and CLI/API setup**. Per `WEEK.md` (Day 1): *"Track IBM access separately. If blocked, the lead owns resolving it immediately."*

Per instructions, **no substitute dataset was used**, and no unverified schema, row counts, dates, currencies, or label counts are asserted.

## Unverified Items (pending real file)

All items below remain **unverified** until the real `HI-Small_Trans.csv` is downloaded locally and profiled:

- Source / exact release version & file SHA-256
- Exact column headers (and whether any duplicate headers or UTF-8 BOM exist)
- Total row count, blank lines, and malformed/ragged rows
- Date / time range and exact timestamp format (including whether a timezone offset is present)
- Currency values and counts (paid vs. received)
- Label column name and class counts
- Per-column missing/blank value counts

## How to Complete Exploration Once Access Is Granted

1. Download the dataset manually from Kaggle (or configure Kaggle API credentials **outside** the repo) and place `HI-Small_Trans.csv` under `local_data/ibm/` (gitignored — **never commit raw data or Kaggle credentials**).
2. Run the reproducible streaming profiler ([profile_ibm.py](profile_ibm.py)):

   ```powershell
   C:\Users\Charu\AppData\Local\Python\bin\python.exe -m data_tools.profile_ibm local_data/ibm/HI-Small_Trans.csv `
     --release "kaggle:ealtman2019/ibm-transactions-for-anti-money-laundering-aml (download date YYYY-MM-DD)" `
     --out local_data/ibm/profile_report.json
   ```

3. Review the aggregate JSON report (no raw transaction rows are stored in it) and record verified findings here before writing the Phase 2 IBM adapter (`IN-03`, `EV-04`).

## Constraints to Keep in Mind for Phase 2 (`docs/SRS.md`)

- **IN-03:** Preserve bank + account identity (keep leading zeros), stable source row ID, paid and received amounts/scales/currencies. Never sum across currencies or relabel non-INR amounts as INR.
- **IN-03 / IN-05:** If raw timestamps lack a timezone offset, explicitly document the assumed time basis before normalizing to UTC.
- **EV-04:** Select the first full 24 hours after 1 day of context (extend only if zero positive labels). Keep payment labels out of detector/model features and do not infer ring or account labels from transaction tags.
