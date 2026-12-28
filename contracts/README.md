# Shared interfaces

Implemented in the starter app: GET /health and GET /api/v1/runs/demo/cases/case-01 for the fixed sample snapshot. See /docs on the running API. The remaining routes below are planned.

Start with transfers.csv and case.json. The CSV is the full fictional history. The JSON is a proposed sample response for the case detail endpoint at 09:08 UTC. The complaint at 09:04 concerns T01 through T04 and is separate from the payments. Opening balances and complaint belong to the replay example only. Never include the complaint or answer key in model features. Use docs/TECHNICAL.md for worked amounts.

## Inputs and database schema

**Custom CSV.** Require transfer_id, sender_id, receiver_id, occurred_at, amount_paise and currency. Use INR, positive integer paise and timestamps with an explicit offset. Optional observed_at defaults to occurred_at with that assumption displayed. Preserve account IDs as strings. Normalize times to UTC. Make the timezone visible.

**IBM import.** Read the selected release’s actual header. Identify accounts by bank plus account and keep leading zeros. Use a stable source row key if transaction IDs are absent. Map both paid and received values with their original currencies. Record the assumed time basis if the file lacks a timezone. Never use a row number to infer the order of simultaneous transfers.

**Validation.** Reject missing fields, invalid amounts, conflicting IDs or ambiguous times with row-level messages. Count identical duplicate rows once and report their count. Separate genuinely repeated transfers by ID. Read only supplied synthetic files or known local IBM runs. Put explicit limits on upload size and candidate expansion. Never load a model supplied through the upload form.

| Table and key | Important fields | Purpose |
| --- | --- | --- |
| runs · run_id | source, version, status, window_start, window_end, row_counts, assumptions | One import and its provenance |
| transfers · run_id + transfer_id | sender, receiver, occurred_at, observed_at, paid_minor, paid_currency, received_minor, received_currency | Directed ledger. Store IDs as text, times in UTC, integer amounts and currency scale. Preserve exact source decimals when scaling is unclear. |
| cases · run_id + case_id | first_seen, anchor_account, original_reasons, model_version | Immutable first alert |
| case_edges · run_id + case_id + transfer_id | visible_from, role, hop | Link original and later evidence to source transactions |
| rankings · run_id + case_id + method + as_of | score, rank, feature_version, reason_codes | Reproduce a particular queue without changing the initial alert |
| reviews · review_id | run_id, case_id, as_of, decision, reason, recorded_at | Bind an analyst’s decision to its exact evidence snapshot |
| metrics · evaluation_id + source + method | split, model_version, window, counts, exclusions | Retain denominators and the exact test scope |

Keep the replay opening balances and complaint in a separate versioned example. Keep the answer key in a separate evaluation file keyed by run and transfer ID. The detector must work with that file removed.

## API agreements

Use the prefix `/api/v1`. All run and case lookups check that the case belongs to the run. Return times in UTC and amounts in minor units with currency metadata. The browser formats them for display.

| Request | Input | Success response |
| --- | --- | --- |
| POST /runs | Multipart CSV or prepared IBM sample ID | 202 with run_id and processing status |
| GET /runs/{run} | Run ID | Status, source, available times, accepted, duplicate and rejected counts, and errors |
| GET /runs/{run}/cases | as_of, method and limit | Ranked case IDs, first alert times, reasons and coverage warnings |
| GET /runs/{run}/cases/{case} | as_of and method | Nodes, directed transfers, original evidence IDs, later evidence, scores and cautions |
| POST /runs/{run}/cases/{case}/reviews | as_of, decision and reason | Review ID tied to that snapshot |
| GET /runs/{run}/cases/{case}/report | as_of, method and optional matching review ID | JSON download with source, visible evidence, model version, assumptions and decision |
| POST /replay | Example ID, onward amount in paise and two hold times | Independent balances, disputed estimates and ranges, legitimate estimates, blocked events and warnings |
| GET /evaluations | Evaluation ID or latest completed comparison | Source-specific metrics with numerator, denominator and exclusions |

**Failures.** Use 422 for malformed inputs, 413 for oversized uploads, 404 for an unknown or not-yet-visible case and 409 for a run still processing or a mismatched review. Return a short message and a field or row reference when available. A missing ledger produces an explicit unavailable estimate with a reason. Zero is a valid amount and must remain distinct from missing evidence.

**Local operation.** Bind both services to the demo machine. Use one configured API address and restrict local browser access to the dashboard origin. Bundle graph assets and use a local model. Record dependency versions and a tested start procedure. On the second laptop, disconnect the network and repeat the full demonstration.

---

<a id="guide-2"></a>
