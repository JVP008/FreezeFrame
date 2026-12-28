# FreezeFrame · Product requirements document

**FT-04 · AI-Based Detection of Money-Mule & Layered Transaction Networks**

CrossParadoxo · PICT TechFiesta · Prototype v1 · Five contributors · Seven days

**FreezeFrame helps a bank investigator decide which money trail to review, see exactly what raised the alert, and explore how waiting could affect disputed and legitimate funds.**

[Software requirements](SRS.md) · [Run the current sample](../README.md#run-freezeframe-locally) · [Team responsibilities](https://github.com/JVP008/FreezeFrame/blob/team-workspace/TEAM_ROLES.md) · [Weekly assignments](https://github.com/JVP008/FreezeFrame/blob/team-workspace/WEEK.md)

## 1. The decision we want to improve

Imagine you have time to review five cases this hour. A shop receives six payments. Account A receives only four. Which would you investigate first?

Open the transfers. The shop keeps its receipts. A forwards ₹9,000 within three minutes. B then sends ₹6,000 to C. That timing gives you a reason to examine A and B. A payment processor settling with its sellers could also produce that pattern. You need to see the payments and decide what evidence to ask for next.

A **money mule** is a person whose account moves money for others involved in a crime. Their knowledge or intent may be unclear. **Layering** means moving funds through multiple transactions to obscure their origin. A **hop** is one transfer. FreezeFrame flags activity for human review. It cannot determine intent.

| Person | What they need | What they leave with |
|---|---|---|
| Fraud investigator, primary user | Choose a case and challenge the reason it surfaced | A trace from a reason to individual payments and a recorded decision |
| Review lead | Check what the investigator could know at the time | A reproducible case file with the cutoff, evidence, method and limitations |
| Team member or judge | Test the system on unfamiliar inputs | A fresh file, a legitimate comparison case and repeatable checks |

## 2. What makes this worth demonstrating

Our distinguishing feature is **a decision someone can challenge live**. Give a judge control of the clock, show a plausible innocent explanation, then let them change a payment in a separate simulation. These are ways to demonstrate value without claiming to know what other contestants built.

| Question to ask on stage | Interaction that answers it | What would undermine our claim |
|---|---|---|
| “Did you need the later loop to spot this?” | Rewind from 09:10 to 09:08. The relay stays. The return edge disappears from the graph, reasons and export. | The earlier alert uses a future transfer. |
| “Could this just be a shop?” | Compare a busy shop, a fast-settling merchant and the relay. Show supporting payments and a question such as “Can we match this payout to a settlement record?” | Treating every busy account as a mule or hiding a false alert. |
| “Does the AI help when I can open only five cases?” | Compare sender count, graph rules and a trained ranker with the same five slots per hour. Show misses and false alerts. | Changing the test cases or counting a duplicate as another success. |
| “What changes if I edit ₹6,000 to ₹7,200?” | Recalculate the late estimate while the early estimate stays fixed. Show the possible range and legitimate funds affected beside each estimate. | A prerecorded number, negative balance or unexplained gain in money. |

If the team has time for one extra interaction, choose **Compare with a merchant**. Place two real examples from the custom dataset side by side with the same fields. Ask the investigator to explain the difference before revealing any evaluation labels outside the investigation screen. A manual switch between the cases is enough for v1.

## 3. What the user sees

Keep the main path short. Use one investigation screen, a separate replay and a small results view. Put technical names and model details behind an explanation control.

1. **Load transactions.** Choose a synthetic CSV or a prepared IBM sample. See the source, time range, valid rows and rows that need attention. Offer a clearly labeled sample for a first visit.
2. **Choose a case.** Show why each case is queued in a sentence. For example, “A forwarded 90% of incoming money. B passed on about two thirds five minutes later.” Show when it first qualified and the method used.
3. **Inspect the trail.** Keep the case list, directed graph and payment list together. Selecting a reason highlights the supporting IDs. Selecting a payment shows who sent how much, to whom and when. Use text as well as color.
4. **Check the clock.** Separate “At first alert” from “Learned later”. Rewind every visible panel together. Show a plain explanation if there was no alert yet.
5. **Decide and export.** Offer *Needs context*, *Escalate for review* or *Dismiss*. Ask for a reason. Download the exact view behind that decision.
6. **Explore delay separately.** Open a fictional dispute with known balances. Change the onward payment, compare two hold times and reset. The original investigation stays intact.

A complaint can arrive before a network alert. Keep those events visibly separate. An ordinary uploaded file can support investigation even if it lacks the history needed to estimate disputed money.

## 4. One story everyone can explain

All times below are UTC on 1 January 2026. The [eight transfers](../contracts/transfers.csv) are fictional. The complaint and opening balances are separate facts for the replay.

```text
Four payers ── ₹2,500 each ──► A ── ₹9,000 ──► B ── ₹6,000 ──► C
                              ▲                                │
                              └──────── ₹1,000 at 09:10 ────────┘
                                          C sends ₹5,000 to X at 09:12
```

| Clock | New information | What the investigator may say |
|---|---|---|
| 09:00 | Four deposits reach A, which already had ₹2,000. | “Several people paid A.” |
| 09:03 | A sends ₹9,000 to B. | “A forwarded most of the receipts.” |
| 09:04 | A complaint disputes all four deposits. | “A complaint exists. We have no automatic relay alert yet.” |
| 09:08 | B sends ₹6,000 to C in T06. | “We can now see two accounts forwarding money in sequence.” |
| 09:10 | C returns ₹1,000 to A in T07. | “We now have a loop. This strengthens the case.” |
| 09:12 | C sends ₹5,000 to X. | “The payment left the tracked group. Its ultimate use is unknown.” |

### The four-minute comparison

Suppose the complaint prompted a simulated restriction on B’s outgoing payments. At A, ₹10,000 of ₹12,000 is disputed. If those funds mix proportionally, five sixths of B’s incoming ₹9,000 is attributed to the dispute. Other allocations are possible.

| Hypothetical hold on B | Balance at B | Possible disputed amount | Proportional estimate | Estimated legitimate balance affected |
|---|---:|---:|---:|---:|
| 09:05 | ₹9,000 | ₹7,000–₹9,000 | ₹7,500 | ₹1,500 |
| 09:09 | ₹3,000 | ₹1,000–₹3,000 | ₹2,500 | ₹500 |

**The earlier simulated hold puts an estimated ₹5,000 more disputed money and ₹1,000 more legitimate money under restriction at B.** Money forwarded to C may still be traceable. The change at B does not measure a total loss or a recovery. The 09:05 scenario relies on the complaint. The detector first alerts at 09:08.

The earlier pitch deck also explores B and C together with a different cash-out. Keep its ₹1,500 change out of this example. The implementation and presentation must use one ledger at a time.

## 5. Scope and success

**What exists on the merged foundation at commit 702d8ff.** The local app loads eight sample transfers into DuckDB and serves a fixed six-transfer snapshot at 09:08 through FastAPI. Next.js and Cytoscape.js show a selectable graph and payment list. The sample annotations are supplied. The fixed response alone cannot demonstrate detection or AI performance.

**What the week must deliver.** Treat the list below as targets. Mark each complete only with the evidence in the [SRS](SRS.md).

| Goal | Evidence for acceptance | Owner |
|---|---|---|
| G1 · Process unfamiliar transfers | A new custom file and a prepared IBM AMLworld HI-Small window load with verifiable counts and source IDs. | Charu + Pranay |
| G2 · Find and explain groups | A case demonstrates directed payments, communities, suspicious accounts, time-ordered cycles, multiple hops and propagated proximity. An investigator can inspect the supporting payments. | Jayesh + Vedant |
| G3 · Reconstruct the decision | A teammate can rewind the dashboard and export a matching review without coaching. | Vedant + Pranay |
| G4 · Explain delay and uncertainty | The judge changes T06. Both simulations reconcile and show legitimate impact. Missing evidence disables estimates. | Pranay + Anuja |
| G5 · Test the AI claim | Anuja reproduces three rankings on held-out custom data and a separate IBM window. Publish counts, failures and limits even when rules win. | Jayesh + Charu + Anuja |

**Defer until the above works.** General multi-account flow optimization, real-time bank feeds, user management, chat assistants, map views and visual polish beyond readability. The prototype never initiates a bank action. No real customer data, accusations, promised recovery or claims of production readiness.

## 6. How to build it in a week

Plan for 70–105 total person-hours across five people. Preserve the handoffs even when cutting optional work.

| Checkpoint | Team demonstration |
|---|---|
| Days 1–2 | Reproduce the existing sample. Charu supplies a merchant and a relay. Pranay validates a new upload. Vedant connects the screen. Jayesh and Anuja agree on expected event times independently of the UI. |
| Day 3 | A fresh file produces a ranked, clickable trail. Rewind and explain which payments disappear. |
| Days 4–5 | Connect the trained ranker, review export and editable simulation. Freeze features, dataset splits and ranking settings. |
| Days 6–7 | Run independent comparisons, fix blocking errors and rehearse offline on a second laptop. Record a failure the team can explain. |

**Two-minute demo target.** Spend 20 seconds on the merchant question, 40 on the trail and rewind, 35 on the independent replay, and 25 on the exported decision and measured comparison. If a result is missing, label the gap and show the test needed to close it.

## 7. Source and decision notes

The team’s *FT-04 Master Intelligence Report* (PDF p. 7) summarizes the seven challenge capabilities. *Final v2* (slides 2–5) describes the original detection, tracing and replay pitch. *How we find and investigate money-mule networks* and *54 ideas explained in plain English* supply the investigator example and false-alarm concerns. The [technical guide](https://github.com/JVP008/FreezeFrame/blob/team-workspace/TECHNICAL.md) and [contracts](SRS.md#shared-interfaces) define this week’s narrower implementation.

The five-person schedule, five reviews per hour, sample figures and proposed test limits are team choices. The original organizer rubric was not independently verified here. Earlier offline experiments and slide figures are background material. Only results reproduced on the current build belong in its performance claims.
