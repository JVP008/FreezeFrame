# FreezeFrame · Software requirements specification

**Prototype v1 · FT-04 · CrossParadoxo** · [Product goals and example](PRD.md) · [Setup](../README.md#run-freezeframe-locally) · [Interfaces](#shared-interfaces) · [Design notes](https://github.com/JVP008/FreezeFrame/blob/team-workspace/TECHNICAL.md)

This document describes the behavior required for the seven-day prototype. A requirement is a target until its test passes. The merged starting point, commit 702d8ff, supports health, a fixed demo case, graph selection and sample checks. All other behavior needs implementation or verification.

## 1. System boundary

A single investigator uses a local browser on a prepared laptop. Use only fictional data and the approved local IBM sample. The application runs without an external AI service, payment access or bank credentials.

```mermaid
flowchart LR
  CSV[Custom CSV] --> API[FastAPI]
  IBM[Local IBM adapter] --> API
  API --> DB[(DuckDB)]
  DB --> D[Ordered paths and communities]
  D --> R[Rules and trained ranking]
  R --> API
  API --> UI[Next.js and Cytoscape.js]
  UI -->|review and export| API
  UI -->|separate example| S[Replay via FastAPI]
  R --> E[Independent evaluation]
  K[Held-out answers] --> E
```

| Owner | Produces | Consumer and handoff |
|---|---|---|
| Charu · data_tools | Normalized inputs, reproducible generator, release and window manifest | Pranay and Jayesh receive label-free inputs. Anuja receives separate held-out answers. |
| Pranay · api/app, api/storage, api/replay, contracts | Validated runs, snapshot API, replay and evidence downloads | Vedant receives a sample request and response for every interface. |
| Jayesh · api/detection, api/model | Stable candidates, explanations, grouped accounts, source IDs, frozen rankers | Pranay serves these objects. Anuja scores frozen output independently. |
| Vedant · web | Typed client, graph, timeline, review, replay and results screens | Anuja receives a repeatable click path and visible error states. |
| Anuja · evaluation, tests, docs/demo | Independent expected results, regression tests, measured comparisons | Each owner receives failing input, expected result, observed result and retest status. |

## 2. Data and API rules

Use the [contract tables](#shared-interfaces) for field definitions and endpoint shapes. The [CSV](../contracts/transfers.csv) contains all eight payments. The [JSON](../contracts/case.json) fixes the six visible transfers for one snapshot. Keep the original demo route stable for smoke tests. A new upload must never fall back silently to the example.

| ID | Required behavior | Observable pass condition |
|---|---|---|
| IN-01 | Accept UTF-8 custom CSV with transfer_id, sender_id, receiver_id, occurred_at, amount_paise and currency. Keep IDs as strings. Use positive integer paise and INR. Accept an optional observed_at. Require explicit time offsets. | Preserve leading zeros. Normalize times to UTC. If observed_at is absent, copy occurred_at and display the assumption. |
| IN-02 | Validate before analysis. Count identical duplicate rows once. Reject conflicting IDs, malformed amounts, missing required fields or ambiguous times with row details. Keep distinct IDs even for equal payments. | One repeated ID adds one duplicate and no money. A conflict stops analysis of that file. A later valid run remains independent. |
| IN-03 | Load a prepared IBM AMLworld HI-Small window through a separate adapter. Preserve bank plus account, stable source row ID, paid and received amounts, scales and currencies. Record release, time assumptions and exclusions. | Trace one edge back to its original row. Equal account numbers at different banks remain distinct. No cross-currency sums or fabricated INR amounts. |
| IN-04 | Keep each run isolated. Persist run metadata, transfers, case evidence, ranking version and reviews under scoped IDs. | Two files using T06 do not share state. A case or review from another run cannot be exported. |
| IN-05 | Require both occurred_at and observed_at at or before as_of. Use the later time as availability. Order the economic path by occurred_at. | Late receipts are invisible until observed. Row order and tied times alone never establish a causal sequence. |

**Route checklist.** Only the first row is implemented in the starting build. Versioned paths use the prefix /api/v1.

| Interface | Required result |
|---|---|
| GET /health and GET /api/v1/runs/demo/cases/case-01 | Sample row count and the fixed 09:08 response. Earlier cutoff returns 404. Unsupported later snapshots on this fixture return 422. |
| POST /runs and GET /runs/{run} | 202 with run ID, then status, source, counts, usable times and errors. Show Ready, Processing or Failed. |
| GET /runs/{run}/cases and GET /runs/{run}/cases/{case} | Accept cutoff and method. List supports a limit. Return rank, first alert, evidence and coverage warnings. Detail separates initial and later evidence. |
| POST /runs/{run}/cases/{case}/reviews and GET /runs/{run}/cases/{case}/report | Store a reason and return review ID. Download JSON for the matching case, cutoff and method. |
| POST /replay | Accept example ID, onward payment in paise and two hold times. Return two independent histories, estimates, bounds, skipped transfers and caveats. |
| GET /evaluations | Return source, window, methods, versions, counts, denominators, exclusions and limitations for a completed run. |

Use 404 for unknown or unavailable cases, 409 for pending or mismatched review state, 413 for oversized input and 422 for invalid fields. Include a usable reason. Proposed browser upload limit is 10 MiB per custom CSV. Keep the larger IBM import local and batched. Document any change to this limit before testing.

## 3. Investigation requirements

The first seven rows map the capabilities summarized in the team’s FT-04 brief. The settings below are prototype choices. Version them before final evaluation.

| ID | Capability | Required behavior and acceptance |
|---|---|---|
| GR-01 | Transaction graph | Build a directed graph with one edge per visible transfer. Repeated payments remain distinct. Every edge resolves to the original ID, endpoints, time, amount and currency. |
| GR-02 | Communities | Run seeded Louvain on an undirected projection weighted by visible payment counts. Keep directed evidence intact. Show membership for the current cutoff. A shared shop alone cannot merge cases. |
| GR-03 | Suspicious accounts | Highlight forwarding accounts and rank candidate cases. Show amounts, ratios, timing and IDs for each reason. In the example A forwards 90% and B about 67%. A merchant explanation must remain visible. |
| GR-04 | Circular flows | Require a strictly increasing path returning to its start. Stop that branch at closure. T05, T06 and T07 form A → B → C → A only at 09:10. Reverse or tie the return time and reject that ordered loop. |
| GR-05 | Multi-hop analysis | Follow directed payments up to six hops. Inspect at most 200 transfers per starting account using stable traversal order. Show when a bound prevents further exploration. Keep every hop clickable. |
| GR-06 | Risk propagation | For a flagged anchor at 1, use 0.5 raised to the shortest valid ordered hop count. B receives 0.5 and C receives 0.25 from A. Never sum alternative paths. Label this proximity, separate from predicted risk. |
| UI-01 | Investigation dashboard | Synchronize source, timeline, queue, graph, reasons, transfer list and report. Show empty, loading, failed, partial and ready states. Ignore late responses from a previous selection. Provide keyboard access to transfers through the list. |

### Candidate and alert semantics

- **DET-01 · Candidate generation.** Start with a rolling 15-minute window. Compare same-currency outgoing totals with recent positive inflows at each forwarding account. Use 50–125% inclusive for a rapid relay at two successive forwarding accounts. Sum split payments once and identify paths that rejoin. Display unavailable ratios when scales or currencies cannot be reconciled. Sender count alone is a comparison signal. In this example the first automatic relay requires both A and B to forward.
- **DET-02 · Stable evidence.** Evaluate as records become available. Save the earliest qualifying time, supporting transfer IDs and reasons even when processing a file in one batch. Within an hour group trails sharing a core transfer, keep a stable ID and append new evidence with its availability time. A late arrival cannot backdate an alert. Rewinding must remove later reasons, nodes, scores, decisions and payments from the view and export.
- **DET-03 · Ranking.** Compare distinct sender count, transparent graph rules and a small trained LightGBM model using the same candidate pool. Derive features from visible activity only. Exclude raw IDs, labels, scenario names, complaint outcome and future events. Save model version, feature order, thresholds and training split. Label any fallback as rules only. A failed model load leaves AI acceptance incomplete.
- **UI-02 · Review.** Require one of Needs context, Escalate for review or Dismiss, plus a nonblank explanation. Associate the review with run, case, cutoff, method and version. Preserve first alert separately. Include provenance, visible payments, reason IDs, warnings, assumptions and any matching review in the downloaded JSON. Disallow mismatched review IDs. No button initiates a real hold.

## 4. Dispute replay

**SIM-01 · Eligibility.** Keep the worked INR dispute separate from live case detection. A starts with ₹2,000 legitimate funds. B and C start at zero. Four external payers contribute ₹10,000 total. The 09:04 complaint identifies T01–T04. This closed example assumes no fees, retries or other balances. Without the necessary opening balances, dispute references or complete history, return an unavailable estimate with a reason. Zero is a valid measured amount.

**SIM-02 · Replay.** Start each scenario from the same original ledger. At or after the selected hold time B can receive but cannot send. Skip payments that then lack funding. Preserve a reason per skipped event. For v1 compare 09:05 and 09:09. Allow T06 between 600000 and 900000 paise inclusive. Reject invalid edits. Reset restores 600000. Preserve the uploaded investigation unchanged.

**SIM-03 · Calculation.** Use exact minor-unit arithmetic and rational proportions until display. For this example alone, let x be B’s actual onward payment in rupees before the hold, zero if blocked. Remaining B balance is 9,000 − x. The disputed proportion is 10,000 / 12,000. Multiply the remaining balance by that fraction. Subtract the estimate from the balance to estimate legitimate exposure. The lower disputed bound is max(0, 7,000 − x) and the upper is min(9,000, 9,000 − x). Never sum account maxima. Display ranges and assumptions next to estimates.

| Test at B | Balance | Disputed range | Disputed estimate | Legitimate estimate |
|---|---:|---:|---:|---:|
| Early, either payment | ₹9,000 | ₹7,000–9,000 | ₹7,500 | ₹1,500 |
| Late, ₹6,000 sent | ₹3,000 | ₹1,000–3,000 | ₹2,500 | ₹500 |
| Late, ₹7,200 sent | ₹1,800 | ₹0–1,800 | ₹1,500 | ₹300 |
| Late, ₹9,000 sent | ₹0 | ₹0–0 | ₹0 | ₹0 |

**SIM-04 · Conservation.** At 09:13 sum A, B, C and the external exit once. Default late balances are ₹4,000 + ₹3,000 + ₹0 + ₹5,000. Edited late balances are ₹4,000 + ₹1,800 + ₹1,200 + ₹5,000. Early balances are ₹3,000 + ₹9,000 + ₹0 + ₹0. All equal ₹12,000. With an early hold T06 is blocked and T07 and T08 lack funding. No calculated balance may go negative.

## 5. Evaluation and release

**EV-01 · Independent data.** Charu generates development, validation and final sets with separate accounts, histories, seeds and scenario instances. Include loops, relays, splits, quick merchant settlements, refunds, payroll and households. Reserve 30 planted networks and 30 legitimate hours for final custom testing. Keep the worked demo outside the comparison. Anuja controls held-out answers. Verify that removing labels leaves candidate output unchanged.

**EV-02 · Fixed review budget.** At the end of each UTC hour rank cases first opened in that hour. Use at most five reviews per method, identical cutoffs and the same candidates. Break ties by earliest alert and stable case ID. The benchmark clock is separate from the time an alert first appeared. Freeze methods before scoring. Retuning requires a fresh holdout for a new claim.

**EV-03 · Custom scoring.** Define core accounts before training, excluding external payers. Match a review only if it contains a marked transfer and the overlap of core accounts with the planted ring is at least half the size of their union. Select the highest overlap, breaking ties by stable ring ID. Credit one ring at most once and at most one ring per review. Count duplicate reviews against the budget.

**EV-04 · IBM portability.** Select the first full 24 hours after a day of context. Extend by successive full days only if there are no positive labels. Document the window and any extension. Use the frozen custom model. Count only in-window labeled transfers. Keep context outside both numerator and denominator. Do not infer ring or account labels from payment labels.

| Report | Numerator / denominator |
|---|---|
| Ring recall | Distinct credited rings / planted rings, including missed candidates |
| Review precision | Reviews with new credit / all selected custom reviews |
| Legitimate hours flagged | Legitimate hours with at least one queued alert / all legitimate hours |
| IBM transfer coverage | Distinct labeled transfers in reviewed evidence / all labeled transfers in the scored window |
| IBM reviews with labeled evidence | Reviews with an in-window labeled payment / all selected IBM reviews |

Show counts and denominators per method, one miss or false alert when available, and unavailable for a zero denominator. No accuracy or superiority claim is required. A blocked dataset or missing model is an explicit incomplete result.

### Nonfunctional checks

| ID | Requirement | Verification |
|---|---|---|
| NFR-01 | Operate offline after installation on one laptop. Bind locally, limit browser origins, use local model files and keep secrets, raw data and answer keys out of Git. | Disconnect a second prepared laptop. Open both sources, reset the example and export. Confirm no external requests are required. |
| NFR-02 | Keep computation bounded and visible. | Record machine, dataset size, runtime, maximum search size, rejections and truncations. A truncated search must show a warning in the view and report. |
| NFR-03 | Make results reproducible and readable. | Repeat identical versioned runs. Check stable evidence and ranking, explicit UTC and currency labels, a text alternative to graph interaction and visible source labels. |
| NFR-04 | Maintain a runnable build. | Run Python tests, clean npm install, type generation, strict TypeScript check, production build and Playwright. Follow [local setup](../README.md#run-freezeframe-locally). A passing sample workflow covers only the existing sample. |

### Acceptance matrix for people and AI assistants

| Test | Product goal and requirements | Independent check | Reviewer |
|---|---|---|---|
| AT-01 | G1 · IN-01–04 | Import a fresh custom file, duplicate, conflict and IBM sample. Reconcile IDs, amounts, rejected rows and separate runs. | Charu + Anuja |
| AT-02 | G2 · IN-05, DET-01–02, GR-01–06 | No relay alert at 09:04. Relay at 09:08. Loop at 09:10. Delay observation of T06 to 09:11 and verify it cannot support an earlier alert. Test ties, shared merchants and a capped path. | Jayesh + Anuja |
| AT-03 | G3 · UI-01–02, DET-02 | Select T06, rewind from 09:10, export and compare every visible ID. Switch cases rapidly. Reject an old review on the new snapshot. | Vedant + Pranay |
| AT-04 | G4 · SIM-01–04 | Independently compute the table, test invalid amounts and missing history, compare skipped IDs and reconcile all balances. Verify the original CSV is unchanged. | Anuja |
| AT-05 | G5 · DET-03, EV-01–04 | Reproduce three rankings, check one duplicate credit and one empty denominator, then remove the model and verify a visible fallback. | Anuja + Charu |
| AT-06 | G1–G5 · NFR-01–04 | Run CI and repeat the full offline demo on a second laptop. Record the commit, commands, elapsed time and gaps. | Pranay + Anuja |

Keep expected results independent of the production calculation. Record proof against test IDs in your [individual handoff](https://github.com/JVP008/FreezeFrame/blob/team-workspace/STATUS.md). A missing required source, leaked answer, wrong amount, future evidence, broken import or unrepeatable demonstration blocks a complete claim. Record changed assumptions in [decisions](https://github.com/JVP008/FreezeFrame/blob/team-workspace/DECISIONS.md) and update affected tests and contracts together.

## Shared interfaces

Implemented in the starter app: GET /health and GET /api/v1/runs/demo/cases/case-01 for the fixed sample snapshot. See /docs on the running API. The remaining routes below are planned.

Start with [transfers.csv](../contracts/transfers.csv) and [case.json](../contracts/case.json). The CSV is the full fictional history. The JSON is a proposed sample response for the case detail endpoint at 09:08 UTC. The complaint at 09:04 concerns T01 through T04 and is separate from the payments. Opening balances and complaint belong to the replay example only. Never include the complaint or answer key in model features. See section 4 for worked amounts.

### Inputs and database schema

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

### API agreements

Use the prefix `/api/v1`. All run and case lookups check that the case belongs to the run. Return times in UTC and amounts in minor units with currency metadata. The browser formats them for display.

| Request | Input | Success response |
| --- | --- | --- |
| POST /runs | Multipart CSV or prepared IBM sample ID | 202 with run_id and processing status |
| GET /runs/{run} | Run ID | Status, source, available times, accepted, duplicate and rejected counts, and errors |
| GET /runs/{run}/cases | as_of, method and limit | Ranked case IDs, first alert times, reasons and coverage warnings |
| GET /runs/{run}/cases/{case} | as_of and method | Nodes, directed transfers, original evidence IDs, later evidence IDs with `later_evidence_visible_from` UTC timestamps, scores and cautions |
| POST /runs/{run}/cases/{case}/reviews | as_of, decision and reason | Review ID tied to that snapshot |
| GET /runs/{run}/cases/{case}/report | as_of, method and optional matching review ID | JSON download with source, visible evidence, model version, assumptions and decision |
| POST /replay | Example ID, onward amount in paise and two hold times | Independent balances, disputed estimates and ranges, legitimate estimates, blocked events and warnings |
| GET /evaluations | Evaluation ID or latest completed comparison | Source-specific metrics with numerator, denominator and exclusions |

**Failures.** Use 422 for malformed inputs, 413 for oversized uploads, 404 for an unknown or not-yet-visible case and 409 for a run still processing or a mismatched review. Return a short message and a field or row reference when available. `/api/v1/runs` returns the structured `ErrorResponse` envelope (`code`, `message`, `errors`, ...); investigation and replay routes return either `{"detail": "..."}` (business-rule errors) or `{"detail": [...]}` (request-validation errors). A missing ledger produces an explicit unavailable estimate with a reason. Zero is a valid amount and must remain distinct from missing evidence.

**Local operation.** Bind both services to the demo machine. Use one configured API address and restrict local browser access to the dashboard origin. Bundle graph assets and use a local model. Record dependency versions and a tested start procedure. On the second laptop, disconnect the network and repeat the full demonstration.
