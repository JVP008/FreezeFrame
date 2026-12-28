# FreezeFrame implementation guide

Read the [product scope](https://github.com/JVP008/FreezeFrame/blob/main/docs/PRD.md) and [acceptance criteria](https://github.com/JVP008/FreezeFrame/blob/main/docs/SRS.md) first. This guide explains implementation options.

## What runs where

| Component | Responsibility | Boundary |
| --- | --- | --- |
| Next.js with TypeScript | Upload, time selection, queue, case inspection, replay controls and export button | Holds the active run, case and time. Discard responses for old selections. |
| Cytoscape.js | Render the selected case as directed transfers. Highlight the selected payment in the ledger. | Keep each payment as an edge with its own ID, including repeated payments. |
| FastAPI | Validate inputs, resolve snapshots, serve case evidence and recompute the example | Owns timestamps, calculations, model selection and final report contents. |
| DuckDB | Read local files in batches and keep normalized transfers, runs and results | One local writer. Preprocess IBM offline. Avoid sending the entire graph to the browser. |
| Python analysis | Build candidates, extract features, apply rules and rank with a small trained model | Same analysis functions for CSV, IBM evaluation and tests. Labels are available only to training and evaluation. |

**Day 1 contract.** The lead publishes a sample case containing transfer T05 from A to B at 09:03 for 900000 paise and T06 from B to C at 09:08 for 600000 paise. Vedant renders it using the same endpoint that will later return Jayesh’s results. Clearly mark the sample until the live path replaces it.

## Screens and user actions

| View | What the investigator sees | What must work |
| --- | --- | --- |
| Import | Select a custom CSV or a prepared IBM run. Show data source, currency, date span, rows and validation errors. | Launch investigation after validation. A rejected file leaves the prior run available. |
| Investigate | Ranked cases on the left, network in the center, evidence panel on the right and an event timeline below | Select a case, filter by visible time, inspect a payment and switch between rules and model ranking. |
| Evidence | Original reasons, subsequent evidence, possible legitimate explanation and matching ledger rows | Choose Needs context, Escalate or Dismiss, enter a reason and export the visible case. |
| Dispute replay | A clearly labeled INR example with independent early and late results | Change B’s onward payment, select a hold time, compare the disputed range and legitimate estimate, then reset. |
| Evaluation | Separate custom and IBM results, sample boundaries, counts and limitations | Show the missed cases and false alerts as well as the hits. A missing run reads “Not evaluated”. |

**Interaction checks.** Use text alongside color for risk and selection. Provide an equivalent clickable ledger row for every graph edge. Keep transfer details readable on a laptop. Show processing status during imports, an explicit empty queue when no alerts qualify and a retry option on service failure. Never reuse stale values after an error.

## How each FT-04 capability is demonstrated

| Capability | Proposed method | Evidence to inspect |
| --- | --- | --- |
| Transaction graph | Directed graph with one edge per transaction | Two equal payments with different IDs remain distinct. |
| Community detection | Seeded Louvain on a weighted undirected projection of visible local transfers, using payment counts | Display group membership beside the original directed graph. Sharing a merchant alone cannot prove coordination. |
| Suspicious accounts | Rank candidate trails and highlight the accounts that moved funds onward | Review reasons, amounts, elapsed time and supporting IDs. |
| Circular flows | Find a return to the starting account in strictly increasing transfer time | A → B → C is visible at 09:08. The return to A only appears at 09:10. |
| Multiple hops | Follow outgoing transfers forward in time with bounded search | Open every hop and show when the search stops early. |
| Risk propagation | Show half the previous weight per hop from a flagged anchor along an ordered path | For A at 1, B is 0.5 and C is 0.25. Label these as proximity weights. |
| Investigation dashboard | Link the queue, graph, evidence and review export | Export and compare the original IDs against the input ledger. |

## Proposed detector and ranking logic

1. **Reconstruct the visible ledger.** A payment must have occurred and been observed by the cutoff. Use the later timestamp as its availability time. A late event can add context now, but cannot rewrite an earlier snapshot. Tied timestamps cannot establish an ordered relay without trustworthy sequencing.
2. **Find possible trails.** Use a rolling 15-minute window as a starting point. Index outgoing transfers by account and time. Consider ordered two-hop relays, a concentration of incoming payments and one-to-many splits followed by reconvergence. Do not require a completed loop to open a case.
3. **Check the movement.** For each forwarding account with positive recent inflow, compare same-currency onward payments with recent incoming amounts. Start with a 50–125% interval for rapid relays. Sum multiple qualifying onward transfers for splits. Mark unavailable ratios when currencies conflict. Do not discard the transfer itself.
4. **Preserve evidence.** Expand up to six hops with a proposed limit of 200 inspected transfers per starting account. Stop a branch once it closes a loop. Mark incomplete searches. Never interpret a search limit as a clean result. Keep separate cases when their only connection is a shared merchant.
5. **Reduce repeat work.** Within an hour, group overlapping trails sharing a core transfer. Keep one stable case ID and its original evidence. Later transfers extend the case. Do not add proximity weights across paths. Use the shortest valid path from the anchor.
6. **Rank candidates.** Compare sender count, a graph rule and a small LightGBM classifier on the same pool. The graph rule can prioritize rapid forwarding at successive accounts, then a time-ordered loop or a split that rejoins. Freeze thresholds and tie-breaking before final tests. A high score means review priority.

**Worked example.** At 09:03 A has sent ₹9,000 against ₹10,000 of recent deposits. At 09:08 B sends ₹6,000 of its ₹9,000 receipts. The two forwarding ratios are 90% and about 67%. Those are observable signals. A later loop cannot help the first decision. The 09:04 complaint is a separate source of evidence.

**What the model learns.** Use sender and recipient counts, time between hops, fraction forwarded, branch count, ordered return, path length and repeated settlement behavior available at the cutoff. Use dimensionless ratios for portability. Exclude raw account IDs, generated labels, scenario names, split indicators from the answer file, later events and the complaint outcome. Derive observed branching directly from visible payments.

**Training target.** For custom training data, a candidate is positive if it contains a marked transfer and the overlap between its core accounts and the planted ring is at least half their combined unique accounts. Define core accounts before training and exclude outside payers. Test that a candidate with only a common shop cannot earn credit. Rank using the model output without calling it a calibrated probability. If model loading fails, label the rule-only fallback and leave AI acceptance incomplete.

## Build the two data sources

### Custom synthetic INR cases

**First pass.** Start with an inspectable small set. Generate valid opening balances and ordered, funded payments. Include rapid chains, time-ordered loops, split-and-rejoin trails, slow relays, merchants, payroll, refunds and households. Include a merchant that settles quickly, so legitimate traffic sometimes resembles suspicious activity.

**Scale target.** Aim for 5,000 accounts, 100,000 transactions and 100–200 planted networks over 30 simulated days. These are targets for a repeatable generator. Record actual volumes and runtime. A generator with adjustable counts is more useful than manually written CSVs.

**Avoid leakage.** Reserve 30 complete planted networks, including split cases, plus 30 legitimate hours for final testing. Create a separate development and validation pool. Separate source accounts, related histories, seeds and scenario instances between groups. Vary payment sizes and timing in every class. Reserve the worked example for demonstration only. Keep the key mapping transfer IDs to ring IDs and core accounts outside the detector.

**Quality checks.** Reconcile balances after every event. Reject negative or zero payments, verify nonnegative balances and check that every marked transfer exists once. Generate deliberate invalid rows only for import tests. Record the generator version, settings and seeds.

### IBM AMLworld

Use [IBM’s release listing](https://github.com/IBM-Labs/AML-Data) to locate [HI-Small](https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml). IBM identifies the data license as CDLA-Sharing-1.0. Record the exact release and terms observed at download. Keep the raw source local. Credit IBM in the demo and documentation.

1. Inspect the header, file size, timestamp granularity, currencies, account format and transaction label. Preserve the original file and stable row mapping. If access fails, flag the requirement immediately and investigate the publisher’s alternative distribution. Confirm any change of release and disclose it.
2. Choose the first complete 24-hour window after a full day of prior history, before model scoring. Pull the preceding context needed by the detector. If no positive labels exist in the scored interval, extend it by whole days in order. Document any extension. Exclude the context period from scoring.
3. Read in batches and index by time and account. Keep both bank and account as the entity key. Avoid converting foreign currency into rupees. Check that stripping the label column produces the same detector results.
4. Freeze the custom-trained model and run all ranking methods on the same window. Expose selected evidence to the dashboard. Record the size of the sample and how much data was skipped. A sample result applies to that window only.

## How to compare methods fairly

Use one candidate generator and three rankers. At the end of each scored hour, rank the cases first opened in that hour using information available by the cutoff. Each method receives at most five reviews. Resolve equal scores by first alert time and stable case ID. The hourly benchmark is separate from the live alert time in the dashboard.

| Measure | Calculation | What to report |
| --- | --- | --- |
| Custom ring recall | Distinct planted rings credited ÷ all planted test rings | Include missed candidates and separate split cases. |
| Custom review precision | Reviews earning a new ring credit ÷ all reviews | Credit a ring once and charge duplicates against the budget. |
| Clean hours flagged | Legitimate test hours with a queued alert ÷ all legitimate test hours | Identify which merchant or household cases triggered reviews. |
| IBM transfer coverage | Distinct labeled transfers in reviewed evidence ÷ all labeled transfers in the scored window | Count a transfer once. Exclude preceding context from numerator and denominator. |
| IBM reviews with evidence | Reviews containing at least one labeled in-window transfer ÷ all IBM reviews | Do not infer account guilt or ring membership from these tags. |
| Operational behavior | Rows processed, total time, longest search, truncations and rejected rows | Identify machine, sample and version. State when a run is incomplete. |

For custom credit, use the same transfer and account overlap rule as the training target. Break competing matches by highest overlap and credit at most one ring per review. A zero denominator means unavailable. If the model finds fewer rings or creates more false alerts, show that result. Any tuning after the final run requires new unseen cases for a fresh performance claim.

## Editable replay and arithmetic

Use one complete, fee-free INR ledger. A begins with ₹2,000 legitimate money. B and C start at zero. Four payers send ₹2,500 each to A. A transfers ₹9,000 to B at 09:03. The deposits are disputed at 09:04. B sends ₹6,000 to C at 09:08, C returns ₹1,000 to A at 09:10 and C sends ₹5,000 outside the network at 09:12.

**Proportional estimate.** The disputed fraction at A before the transfer is 10,000 ÷ 12,000. Multiplying ₹9,000 by that fraction gives ₹7,500. A could have contributed anywhere from zero to ₹2,000 legitimate money, so the disputed amount at B is between ₹7,000 and ₹9,000.

**Bounds for B in this example.** After B forwards an amount x, the lower bound for the disputed remainder is the larger of zero and ₹7,000 minus x. The upper bound is the smaller of ₹9,000 and the remaining balance. These bounds apply to this single inbound transfer at B with no other credits. Do not add separate account maxima. Use exact arithmetic internally and round only for display.

| Scenario at B | Balance | Possible disputed | Proportional disputed | Estimated legitimate |
| --- | ---: | ---: | ---: | ---: |
| Hold at 09:05 | ₹9,000 | ₹7,000–9,000 | ₹7,500 | ₹1,500 |
| Hold at 09:09 after sending ₹6,000 | ₹3,000 | ₹1,000–3,000 | ₹2,500 | ₹500 |
| Hold at 09:09 after sending ₹7,200 | ₹1,800 | ₹0–1,800 | ₹1,500 | ₹300 |

**Simulation rule.** Restart from the same original ledger for each run. Block outgoing payments at or after the hold time, allow incoming funds and skip later payments that lack funding. Record each skipped event and its cause. Assume no retries. Constrain the editable payment to ₹6,000–9,000 for this fixture so both later payments remain funded in the unheld history. Reset restores ₹6,000.

**Independent check at 09:13.** With the original unheld history, A has ₹4,000, B ₹3,000, C zero and ₹5,000 has exited. With the edited payment, A has ₹4,000, B ₹1,800, C ₹1,200 and ₹5,000 has exited. With the early hold, A has ₹3,000, B ₹9,000, C zero and nothing has exited. Each totals ₹12,000. Missing opening balances or complaint IDs must suppress disputed estimates.

**Pitch boundary.** The ₹5,000 difference concerns B alone and comes from the complaint replay. The first detector alert arrives at 09:08. The team deck’s ₹1,500 example uses different accounts and a different exit. Never combine the two ledgers. Neither figure demonstrates money recovered in practice.

---

<a id="guide-3"></a>

## Acceptance checklist

| Test | Pass condition | Reviewer |
| --- | --- | --- |
| Import integrity | An exact duplicate counts once. Conflicting IDs fail. Equal payments with unique IDs survive. | Anuja |
| Alert timing | No automatic alert at 09:04 in the worked case. First alert at 09:08. Loop at 09:10. Rewind removes the loop everywhere. | Jayesh and Anuja |
| Chronology | Tied times do not prove order. A late arrival never enters an earlier snapshot. | Jayesh |
| Graph evidence | Every visible edge matches a ledger row. A search limit is visible. | Vedant |
| Data separation | Model inputs exclude answers and future events. Custom test identities stay separate. | Charu |
| Replay | B-only estimates and bounds match the worked example. All three end balances reconcile to ₹12,000 including exits. | Lead and Anuja |
| Missing evidence | No amount is guessed. An explanation replaces the estimate. Investigation remains available. | Anuja |
| Export | Source, case, cutoff, IDs, method and review match the displayed snapshot. | Lead |
| Model and rules | All methods have the same budget. A failed model load is visible and cannot be counted as a completed AI run. | Jayesh |
| IBM | Actual input release, window, eligible rows, label count and separate coverage are recorded. | Charu |
| Offline recovery | The second laptop opens both prepared runs and resets the replay without a network connection. | Anuja |

**Release rule.** Wrong money, future evidence, missing mandatory data, exposed labels, broken imports and an unusable demo block readiness. Simplify styling, remove nonessential animation or limit the displayed neighborhood before cutting required features. A failed requirement stays visible as incomplete.
