# FreezeFrame | Who owns what

**Our goal for FT-04.** Help an investigator spot suspicious groups of accounts, inspect the transfers that raised the alert and explore how waiting could affect disputed and legitimate money. A busy shop can resemble a suspicious account. Every result needs visible evidence and a possible innocent explanation.

We have seven days, five people and about two hours each per day. Each owner delivers a working part, tests it, explains a limitation and reviews someone else’s work. AI can help with every step. The named person remains responsible for the result.

## Lead | Backend, financial replay and integration

**Question you own.** What could an investigator actually know and estimate at a given time?

- Agree with Vedant and Jayesh on what one case looks like. Maintain the shared example and record changes before anyone builds against them.
- Connect Charu’s normalized transfers, Jayesh’s results and Vedant’s screens through FastAPI. Reject malformed data, preserve original IDs and separate different uploads.
- Reconstruct balances for the worked dispute. Show possible disputed amounts, a proportional estimate and how much legitimate money a hold could affect. Recalculate downstream payments when an earlier transfer is blocked.
- Export the visible evidence, time, method and analyst decision. Lead the daily integration check. Return module bugs to their owner with a reproducible example.

**First handoff.** Give Vedant the example response immediately, then serve it through FastAPI. Mark it as sample data. Agree with Anuja on expected results before implementing the replay.

**Done when** a new file produces a real case, its report matches the selected time, and changing the replay payment recalculates the result without changing the uploaded investigation. Anuja independently verifies every total.

## Vedant | Frontend and investigation experience

**Question you own.** Can a person unfamiliar with FreezeFrame explain why a case needs review?

- Own the Next.js interface and Cytoscape.js graph. Start with the shared JSON while the API is in progress. Keep the same interface when switching to real results.
- Show upload status, ranked cases, a directed graph, a matching transaction list and reasons for review. Each edge must lead back to a payment ID. Keep repeated transfers distinct.
- Add a timeline, readable amount and currency labels, and a separate editable replay. Show missing data, empty queues and failures clearly. Display the selected neighborhood rather than every account in the dataset.
- Let the analyst enter a decision, download evidence and reset the example. Show the actual backend amounts and method, including any fallback.

**First handoff.** Send the lead a screenshot of T06 and a list of any missing response fields. Hand Anuja the steps to repeat it.

**Done when** Anuja can open a fresh case, find T06 in the shared example, reveal the later loop, rewind without seeing future evidence and export a matching report without coaching.

## Jayesh | Network detection and AI ranking

**Question you own.** Which networks should an analyst review first, and why?

- Build the directed transaction graph from Charu’s records. Respect both payment and observation time. Identify ordered paths, loops, splits, rapid forwarding and communities. Show how proximity changes along a path.
- Return stable case IDs, anchor accounts, first alert time, reasons and original payment IDs to the lead. Keep later evidence separate. A shared merchant alone cannot establish a ring.
- Establish simple sender-count and graph-rule baselines. Train one small model on development data. Compare it on the same cases with the same review limit. Exclude answer keys, account identifiers and future events from features.
- Freeze the model and thresholds before Anuja runs the independent comparison. Explain an error and document a limit. Try another algorithm only after the first comparison works.

**First handoff.** Send the lead a machine-readable result showing no two-hop alert at 09:04, the relay at 09:08 and the loop at 09:10. Explain why a merchant can trigger a similar pattern.

**Done when** new cases produce traceable reasons and the independent evaluator can reproduce the ranking comparison without relying on your own test answers.

## Charu | Banking simulator and data quality

**Question you own.** Do the transactions represent both suspicious activity and realistic everyday payments?

- Own the input files and their meaning. Start with the shared example. Create a separate legitimate merchant that receives several payments and a harder example that settles quickly.
- Verify access to [IBM HI-Small](https://www.kaggle.com/datasets/ealtman2019/ibm-transactions-for-anti-money-laundering-aml) immediately. Map bank and account pairs, timestamps, paid and received amounts and currencies. Record the source, sample window and exclusions. Never relabel other currencies as INR.
- Build a repeatable generator for relays, loops, splits, refunds, payroll and households. Vary amounts and timing across classes. Check IDs, balances and totals.
- Give Jayesh development inputs and training targets. Give Anuja a separate unseen set with its answer key stored outside the shared repository. Keep the final accounts and histories out of training. Supply counts and instructions for reproducing each dataset.

**First handoff.** Give Jayesh and the lead a merchant CSV in the agreed format. Give Anuja the expected behavior separately. Report IBM access or the specific blocker on day 1.

**Done when** both sources load, the same seed reproduces a dataset, and Anuja can check its labels and totals independently. Aim for 30 planted networks and 30 legitimate hours in the final custom test.

## Anuja | Independent evaluation and automated testing

**Question you own.** What can we prove, where does the product fail and can someone else reproduce the result?

- Write expected results from the ledger before viewing the app. Keep an independent checklist of what should appear at each time. Do not import the production replay calculation to generate its own expected values.
- Start with manual checks and automate important repeats with Python API tests and Playwright. Cover duplicates, late arrivals, missing evidence, source changes, timeline rewind, financial conservation and export accuracy.
- Own the final comparison. Use Charu’s hidden answers and Jayesh’s frozen methods. Count distinct rings found, useful reviews and clean hours flagged. Report IBM labeled-transfer coverage separately with numerator and denominator.
- Send each bug to the relevant owner with the input, steps, expected value and actual value. Retest fixes. Run the demo offline on another laptop and time two rehearsals.

**First handoff.** Give Vedant the expected T06 click result and the lead the two expected B balances. Record unfinished features as pending.

**Done when** someone else can rerun your checks, see failures clearly and reproduce each number used in the pitch. Report a weak model honestly.

## How we stay connected

| When | What the whole team should see |
|---|---|
| Day 1 | One sample from FastAPI appears in the graph. Confirm IBM access separately. |
| Day 2 | Custom and IBM fields map correctly. Invalid files produce useful errors. |
| Day 3 | A fresh file produces an actual alert with clickable source transfers. |
| Day 4 | A model runs on practice data. Replay matches independent calculations. |
| Day 5 | Complete upload, review, export and separate replay. Freeze features. |
| Day 6 | Run both evaluations, fix critical problems and retest. |
| Day 7 | Repeat the demo offline and defend the results together. |

**Daily check.** Spend 10 minutes agreeing on inputs, 75 building, 20 checking with a teammate and 15 running one shared example. If blocked for 20 minutes, post what you tried and the exact input you need. Keep ownership of the fix.

**Everyone learns the whole product.** Each night a different person demonstrates a module they did not build. Vedant explains the alert, Jayesh explains the data, Charu explains the tests, Anuja explains the replay and the lead explains the interface. Everyone should be able to explain why a complaint at 09:04 is different from a detector alert at 09:08, and why ₹7,500 is an estimate.

**Update format.** “I finished __. Here is the evidence __. I need __ from __. Tomorrow I will __.” Only mark a task done when its receiver can use it.
