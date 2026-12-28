# Seven days | Pick your name under today's heading

### Day 1 · Connect a single case

- **Lead** agree on the run, case and transfer fields with Vedant. Serve the sample case through FastAPI. Help Charu check the IBM source.
- **Vedant** show the sample in Next.js. Select a Cytoscape.js edge and display its payment ID, amount and time.
- **Jayesh** trace the sample by hand. Specify the time cutoff, anchor accounts and minimum evidence for a relay.
- **Charu** verify access to IBM HI-Small and record the release, header, time range and currencies. Make one custom relay and one legitimate merchant example using the agreed fields.
- **Anuja** write down the expected states at 09:04, 09:08 and 09:10 and the three B balance checks. Ask the lead to verify the first one.

**Pass when** everyone can identify T06 as B → C for ₹6,000 at 09:08 from the running app. Track IBM access separately. If blocked, the lead owns resolving it immediately.

### Day 2 · Read transfers and preserve identity

- **Lead** validate CSVs, persist runs and transfers, and return row-level errors and duplicate counts.
- **Vedant** connect the upload view to run status and show loading, empty, rejected and ready states.
- **Jayesh** index transfers by time and account. Return ordered paths, a simple sender-count baseline and the original IDs.
- **Charu** prepare the IBM window and a mapping to the common transfer format. Add small custom examples with repeat payments, payroll and refunds. Pair with the lead on the mapping.
- **Anuja** test identical duplicates, conflicting IDs, missing columns, invalid amounts and two legitimate equal payments with different IDs.

**Pass when** the same valid file has stable transfer identities across imports. A bad row has a visible explanation. IBM and custom records preserve their original amount and currency.

### Day 3 · Investigate both sources

- **Lead** wire the case list and time-filtered case endpoint to Jayesh’s detector. Check that selecting another run clears prior evidence.
- **Vedant** connect the queue, graph, timeline and ledger. Highlight the transfer matching the selected edge.
- **Jayesh** add loops, split candidates, community context and proximity weights. Test a legitimate shared merchant. Flag truncated searches.
- **Charu** expand the custom generator with variable amounts and delays. Isolate development, validation and hidden test histories.
- **Anuja** run the timeline forward and backward. Check that a late record cannot alter an earlier view. Compare one IBM payment to its original row.

**Pass when** a fresh custom file produces a traceable alert and the IBM import exposes verifiable rows. Never fabricate an IBM alert. If the review queue is empty, show the empty state and diagnose it.

### Day 4 · Train and replay

- **Lead** implement the independent B-only runs, amount bounds and downstream funding checks. Compare against Anuja’s arithmetic.
- **Vedant** build a separate replay view with before and after results, clear units, reset and unavailable-data states.
- **Jayesh** train the small ranking model on custom candidates. Check feature timing and compare with both baselines on validation cases.
- **Charu** verify account separation and label removal. Record class counts, generator seed and unused test cases. Help Jayesh check the training labels.
- **Anuja** change ₹6,000 to ₹7,200. Check that early results stay fixed, the late estimate changes and both histories conserve money.

**Pass when** the original early and late estimates are ₹7,500 and ₹2,500. Changing the transfer lowers the late estimate to ₹1,500. Keep the final test answers hidden.

### Day 5 · Connect and freeze the demo

- **Lead** integrate the replay, analyst decisions and JSON report. Verify that one selected time controls all visible and exported evidence.
- **Vedant** connect the ranking selector, evidence panel, decision controls, replay and download. Make the source and method visible.
- **Jayesh** save the selected model, feature order, rule thresholds and version. Confirm model failure is clearly displayed. Hand the frozen scoring process to Anuja and Charu.
- **Charu** validate the benchmark runner on development examples. Confirm identical review budgets and prepare the protected evaluation inputs.
- **Anuja** run the full scenario on the primary laptop, record failures by severity and check the second laptop’s prerequisites.

**Pass when** the team can complete both investigation and replay, then inspect a downloaded case. Freeze features. Put any optional visual polish behind outstanding correctness work.

### Day 6 · Evaluate and fix failures

- **Lead** fix the most serious import, timing or reconciliation issue. Check report accuracy after every fix.
- **Vedant** make the evaluation view show counts, denominators, method and dataset scope. Fix unreadable graph labels and broken empty states.
- **Jayesh** help Anuja run the frozen methods without viewing the answer key. Trace one missed ring and one false alert.
- **Charu** verify the result counts independently. Report custom ring detection and IBM transaction coverage separately. Record excluded rows and runtime.
- **Anuja** own the independent comparison and repeat the checks in TECHNICAL.md and run the demo without internet on a second machine. Retest resolved defects.

**Pass when** both evaluations are reproducible, even if a simple rule wins. A changed model or threshold needs a fresh unseen comparison. Keep the original evaluation record.

### Day 7 · Rehearse and hand over

- **Lead** verify the version, clean startup, source credits, known limits and demo order. Own the backup plan.
- **Vedant** demonstrate the timeline, source change, case selection and evidence export.
- **Jayesh** explain the difference between grouping, screening and ranking. Present a false alarm and a miss without overstating accuracy.
- **Charu** explain both datasets and reproduce one metric from its numerator and denominator.
- **Anuja** lead two timed rehearsals. Check sample restoration, second laptop, local evidence exports and a clearly labeled backup recording.

**Pass when** someone outside the module can operate it and explain why the complaint, first alert and later loop happen at different times. Record any remaining limitation before presenting.
