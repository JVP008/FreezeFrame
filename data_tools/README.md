# data_tools

Owner: **Charu** · Branch: `feature/data-engine`

Seeded synthetic transfer generator and contract validator for FreezeFrame (`contracts/transfers.csv`, `docs/SRS.md` `IN-01`, `IN-02`, `IN-05`).

## Status

- **IBM HI-Small access:** **Unverified** (no Kaggle download or local IBM HI-Small file confirmed in this environment).
- **Custom Day 1 generator & validator:** Implemented (stdlib only, no extra dependencies).

## Usage

Generate the label-free merchant and mule-relay CSVs plus a separate expected-behaviour file:

```powershell
python -m data_tools.generator --seed 42 --out-dir data_tools/out
```

This creates:
- `data_tools/out/inputs/legitimate_merchant.csv` (label-free input CSV)
- `data_tools/out/inputs/mule_relay.csv` (label-free input CSV)
- `data_tools/out/expected/expected_behavior.json` (separate expected behaviour metadata — never pass into detector/model features)

Validate any CSV against the contract:

```powershell
python -m data_tools.validator contracts/transfers.csv
python -m data_tools.validator data_tools/out/inputs/legitimate_merchant.csv
python -m data_tools.validator data_tools/out/inputs/mule_relay.csv
```

Run tests:

```powershell
python -m pytest data_tools/tests -v
```
