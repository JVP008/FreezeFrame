export type PatternCategory =
  | "Aggregation & Distribution"
  | "Rapid Forwarding"
  | "Multi-hop Obscuration"
  | "Cyclic Flow";

export type PatternNodeRole = "source" | "relay" | "hub" | "recipient" | "exit";

export type PatternEdgeStyle = "standard" | "highlighted" | "return" | "later";

export type DetectionSupportLevel = "live-rule" | "graph-engine" | "contextual";

export type PatternNode = {
  id: string;
  label: string;
  role: PatternNodeRole;
  /** Explicit preset coordinates for clean, non-overlapping Cytoscape rendering. */
  x: number;
  y: number;
};

export type PatternEdge = {
  id: string;
  source: string;
  target: string;
  label: string;
  amountLabel: string;
  timeLabel: string;
  style: PatternEdgeStyle;
  /** Optional curve offset for unbundled-bezier edges (e.g., return loops or parallel edges). */
  curveDistance?: number;
  description: string;
};

export type NetworkPattern = {
  id: string;
  name: string;
  category: PatternCategory;
  detectionSupport: DetectionSupportLevel;
  detectionLabel: string;
  detectionNote: string;
  shortDescription: string;
  description: string;
  howItWorks: string;
  flowSummary: string;
  indicators: string[];
  legitimateExplanations: string[];
  investigationConsiderations: string[];
  nodes: PatternNode[];
  edges: PatternEdge[];
};

export type UnclassifiedCue = {
  id: string;
  title: string;
  description: string;
  analystAction: string;
};

export const PATTERN_CATEGORIES: PatternCategory[] = [
  "Aggregation & Distribution",
  "Rapid Forwarding",
  "Multi-hop Obscuration",
  "Cyclic Flow",
];

/**
 * Illustrative reference patterns for investigator comprehension only.
 * These graphs use synthetic account labels and amounts — they are NOT live case findings.
 */
export const NETWORK_PATTERNS: NetworkPattern[] = [
  {
    id: "fan-in",
    name: "Fan-in",
    category: "Aggregation & Distribution",
    detectionSupport: "contextual",
    detectionLabel: "Context / opt-in",
    detectionNote:
      "Modeled in api/detection (detect_fan_in, 3+ distinct senders). Contextual only — never proof of wrongdoing on its own.",
    shortDescription: "Multiple distinct accounts send funds into a single collection account.",
    description:
      "A fan-in structure occurs when several independent senders transfer funds into one receiving hub within a short time window. Investigators inspect fan-in hubs to see whether incoming funds accumulate legitimately or immediately move onward.",
    howItWorks:
      "Distinct origin accounts (P1–P4) each initiate separate payments toward a single destination account (H1). By itself, high inbound degree only describes concentration. Risk context depends on whether H1 retains receipts like a retail merchant or rapidly consolidates and forwards funds to another account.",
    flowSummary: "Four separate payers converge into H1 across a four-minute window (illustrative INR amounts).",
    indicators: [
      "Three or more distinct sender accounts paying the same receiver inside a rolling 15-minute window.",
      "Uniform or near-uniform deposit amounts (e.g., repeated ₹2,500 transfers) across unrelated senders.",
      "Low prior transaction history between the senders and the receiving account.",
      "Immediate onward transfer from the hub after aggregation (stronger signal when paired with pass-through).",
    ],
    legitimateExplanations: [
      "Retail merchants, e-commerce checkouts, or ticket vendors collecting payments from many customers.",
      "Shared household, event, or group-expense pools collecting individual contributions.",
      "Charitable fundraisers, tuition/club fee collection accounts, or utility billing aggregators.",
      "Payment processors batching customer receipts prior to scheduled merchant settlement.",
    ],
    investigationConsiderations: [
      "Check whether incoming payments align with normal business hours and known merchant settlement schedules.",
      "Verify whether H1 keeps receipts, issues refunds, or forwards 50%–125% rapidly to a second account.",
      "Compare against FreezeFrame's Merchant check fixture — high sender count alone cannot establish a mule ring.",
      "Request invoice IDs, storefront metadata, or customer-to-merchant context before escalating.",
    ],
    nodes: [
      { id: "P1", label: "P1", role: "source", x: 0, y: -120 },
      { id: "P2", label: "P2", role: "source", x: 0, y: -40 },
      { id: "P3", label: "P3", role: "source", x: 0, y: 40 },
      { id: "P4", label: "P4", role: "source", x: 0, y: 120 },
      { id: "H1", label: "H1 (Hub)", role: "hub", x: 250, y: 0 },
    ],
    edges: [
      {
        id: "FI-01",
        source: "P1",
        target: "H1",
        label: "FI-01",
        amountLabel: "₹2,500",
        timeLabel: "09:00 UTC",
        style: "standard",
        description: "First illustrative payer deposit into hub H1.",
      },
      {
        id: "FI-02",
        source: "P2",
        target: "H1",
        label: "FI-02",
        amountLabel: "₹2,500",
        timeLabel: "09:01 UTC",
        style: "standard",
        description: "Second distinct payer sends an equal amount into H1.",
      },
      {
        id: "FI-03",
        source: "P3",
        target: "H1",
        label: "FI-03",
        amountLabel: "₹2,500",
        timeLabel: "09:02 UTC",
        style: "standard",
        description: "Third distinct payer converges on the same hub.",
      },
      {
        id: "FI-04",
        source: "P4",
        target: "H1",
        label: "FI-04",
        amountLabel: "₹2,500",
        timeLabel: "09:04 UTC",
        style: "highlighted",
        description: "Fourth deposit completes the illustrative aggregation burst at H1 (₹10,000 total).",
      },
    ],
  },
  {
    id: "fan-out",
    name: "Fan-out",
    category: "Aggregation & Distribution",
    detectionSupport: "contextual",
    detectionLabel: "Context / opt-in",
    detectionNote:
      "Modeled in api/detection (detect_fan_out for 3+ receivers and detect_splits for 2+ smaller outgoing transfers). Contextual only; standalone splits are not exposed as cases by default because include_standalone_splits defaults to false.",
    shortDescription: "One account distributes funds out to multiple receiving accounts.",
    description:
      "A fan-out structure occurs when a single source account disperses funds across several distinct destinations within a short period. In suspicious contexts, splitting a large balance into smaller transfers can reduce visibility or spread funds across multiple cash-out accounts.",
    howItWorks:
      "Hub account H1 starts with an available balance and rapidly sends smaller outgoing payments to several separate recipients (R1–R4). The total dispersed may approximate a prior single inflow, or represent structured splits below common review thresholds.",
    flowSummary: "H1 splits ₹12,000 across four distinct recipients within six minutes (illustrative example).",
    indicators: [
      "Three or more distinct recipients funded by the same sender within a short window.",
      "Outgoing transfers closely matching a recent large incoming deposit (split-and-disperse).",
      "Repeated small or structured amounts sent in rapid succession to unrelated accounts.",
      "Recipients immediately forwarding or withdrawing funds instead of holding normal balances.",
    ],
    legitimateExplanations: [
      "Payroll runs, contractor payouts, gig-platform disbursements, or affiliate commissions.",
      "Merchant refunds issued to multiple customers after a cancelled event or batch issue.",
      "Treasury sweeps or automated vendor bill-pay executions run on a fixed schedule.",
      "Household or travel-group reimbursements split after a shared expense.",
    ],
    investigationConsiderations: [
      "Check whether H1 exhibits a recurring payout cadence (e.g., weekly/monthly payroll cycles).",
      "Inspect the upstream source of funds feeding H1 — fan-out preceded by sudden fan-in warrants closer review.",
      "Follow downstream recipients to see whether funds remain parked or rejoin another shared account.",
      "Distinguish scheduled corporate disbursements from ad-hoc transfers to newly created accounts.",
    ],
    nodes: [
      { id: "H1", label: "H1 (Source)", role: "hub", x: 0, y: 0 },
      { id: "R1", label: "R1", role: "recipient", x: 250, y: -120 },
      { id: "R2", label: "R2", role: "recipient", x: 250, y: -40 },
      { id: "R3", label: "R3", role: "recipient", x: 250, y: 40 },
      { id: "R4", label: "R4", role: "recipient", x: 250, y: 120 },
    ],
    edges: [
      {
        id: "FO-01",
        source: "H1",
        target: "R1",
        label: "FO-01",
        amountLabel: "₹3,000",
        timeLabel: "10:00 UTC",
        style: "standard",
        description: "First outgoing split transfer from H1 to R1.",
      },
      {
        id: "FO-02",
        source: "H1",
        target: "R2",
        label: "FO-02",
        amountLabel: "₹3,000",
        timeLabel: "10:02 UTC",
        style: "standard",
        description: "Second outgoing split transfer from H1 to R2.",
      },
      {
        id: "FO-03",
        source: "H1",
        target: "R3",
        label: "FO-03",
        amountLabel: "₹3,000",
        timeLabel: "10:04 UTC",
        style: "standard",
        description: "Third outgoing split transfer from H1 to R3.",
      },
      {
        id: "FO-04",
        source: "H1",
        target: "R4",
        label: "FO-04",
        amountLabel: "₹3,000",
        timeLabel: "10:06 UTC",
        style: "highlighted",
        description: "Fourth split transfer completes ₹12,000 distribution from H1.",
      },
    ],
  },
  {
    id: "pass-through",
    name: "Pass-through",
    category: "Rapid Forwarding",
    detectionSupport: "live-rule",
    detectionLabel: "Active in detector",
    detectionNote:
      "Core building block of FreezeFrame's active graph-intelligence-v1 detector (50%–125% forwarding ratio within a 15-minute rolling window; alerts require two or more successive forwarding accounts).",
    shortDescription: "Funds enter an account and are transferred out shortly afterwards.",
    description:
      "A pass-through account acts as a brief conduit rather than a normal store of value. Funds arrive and a substantial fraction departs soon after, often leaving only a small retained fee or residual balance.",
    howItWorks:
      "Account S sends ₹10,000 to intermediary A. Within minutes, A forwards ₹9,000 (90% of recent incoming credits) onward to B without accumulating offsetting economic activity. FreezeFrame evaluates pass-through timing using strictly visible timestamps (both occurred_at and observed_at ≤ cutoff).",
    flowSummary: "A receives ₹10,000 from S at 09:00 UTC and forwards 90% (₹9,000) to B at 09:03 UTC.",
    indicators: [
      "Outgoing transfer equals 50%–125% of recent same-currency incoming credits (FreezeFrame DET-01 bound).",
      "Very short dwell time between credit receipt and onward debit (under 15 minutes).",
      "Minimal residual balance retained relative to total throughput.",
      "Unusual ratio or timing relative to the account's typical baseline activity.",
    ],
    legitimateExplanations: [
      "Fast-settling merchants or payment aggregators sweeping customer receipts to a seller account.",
      "Individual users instantly forwarding rent, tuition, or bill payments after receiving salary or family support.",
      "Escrow or clearing accounts designed explicitly to hold money only briefly between counterparties.",
      "Accidental overpayment immediately returned or forwarded to the intended payee.",
    ],
    investigationConsiderations: [
      "Always verify credit arrival order — a transfer cannot explain an onward payment that occurred earlier.",
      "Distinguish single-stage merchant settlement from two-stage relays (where the recipient also forwards rapidly).",
      "Account for observation delay: if an incoming credit is observed late, do not backdate the alert.",
      "Check whether the retained difference (e.g., 10%) resembles a known fee schedule or commission.",
    ],
    nodes: [
      { id: "S", label: "S (Origin)", role: "source", x: 0, y: 0 },
      { id: "A", label: "A (Conduit)", role: "relay", x: 210, y: 0 },
      { id: "B", label: "B (Dest.)", role: "recipient", x: 420, y: 0 },
    ],
    edges: [
      {
        id: "PT-01",
        source: "S",
        target: "A",
        label: "PT-01",
        amountLabel: "₹10,000",
        timeLabel: "09:00 UTC",
        style: "standard",
        description: "Incoming credit arrives at conduit account A.",
      },
      {
        id: "PT-02",
        source: "A",
        target: "B",
        label: "PT-02 · 90%",
        amountLabel: "₹9,000",
        timeLabel: "09:03 UTC",
        style: "highlighted",
        description: "90% of recent credit departs A just three minutes later.",
      },
    ],
  },
  {
    id: "layering",
    name: "Layering",
    category: "Multi-hop Obscuration",
    detectionSupport: "graph-engine",
    detectionLabel: "Active in detector",
    detectionNote:
      "Active graph-intelligence-v1 detector (api/detection/engine.py) extends qualifying relays into multi-stage chains up to 6 hops, and trace_multi_hop enforces the SRS GR-05 cap of 6 hops / 200 inspected transfers per start. Only the unused legacy relay_rules fallback is limited to two-stage INR relays.",
    shortDescription: "Funds move through multiple intermediary accounts to obscure their origin.",
    description:
      "Layering introduces distance and structural complexity between the source of funds and their final destination. Money may pass through several sequential accounts, occasionally splitting into parallel branches that later reconverge, making manual tracing harder.",
    howItWorks:
      "Starting from origin O, funds enter A, then split across intermediate accounts B1 and B2 before reconverging at C and exiting to X. Each hop is time-ordered, reducing direct visibility between O and X unless the investigator traces multiple hops together.",
    flowSummary: "Origin O sends ₹10,000 to A, which splits across B1 and B2 before reconverging at C and moving to X.",
    indicators: [
      "Multiple ordered hops (3+ accounts) executed inside a compressed time window.",
      "Split-and-reconverge paths where parallel branches meet again at a downstream account.",
      "Partial amount trimming at each intermediary (e.g., retaining small fees or changing round numbers).",
      "Repeated transitions across distinct institutions or currencies (never summed across currencies).",
    ],
    legitimateExplanations: [
      "Multi-party marketplace payouts (buyer → platform → sub-merchant → supplier).",
      "Correspondent banking, treasury routing, or multi-step invoice settlement across subsidiaries.",
      "Complex escrow workflows involving brokerage, tax withholding, and vendor disbursements.",
      "Automated personal budgeting rules moving incoming pay across savings and bill-pay sub-accounts.",
    ],
    investigationConsiderations: [
      "Note FreezeFrame's explicit graph trace bounds (max 6 hops, 200 transfers per start); treat truncated traces as partial coverage.",
      "Keep hop-by-hop proximity (0.5^hops) distinct from calibrated fraud probability — never sum alternative paths.",
      "Verify each transfer's original currency and scale separately; never convert or sum mixed currencies silently.",
      "Record whether later hops arrived after the initial alert cutoff so historical snapshots stay reproducible.",
    ],
    nodes: [
      { id: "O", label: "O", role: "source", x: 0, y: 0 },
      { id: "A", label: "A", role: "relay", x: 145, y: 0 },
      { id: "B1", label: "B1", role: "relay", x: 290, y: -78 },
      { id: "B2", label: "B2", role: "relay", x: 290, y: 78 },
      { id: "C", label: "C", role: "hub", x: 435, y: 0 },
      { id: "X", label: "X (Exit)", role: "exit", x: 580, y: 0 },
    ],
    edges: [
      {
        id: "LY-01",
        source: "O",
        target: "A",
        label: "LY-01",
        amountLabel: "₹10,000",
        timeLabel: "09:00 UTC",
        style: "standard",
        description: "Initial deposit enters first intermediary account A.",
      },
      {
        id: "LY-02",
        source: "A",
        target: "B1",
        label: "LY-02",
        amountLabel: "₹5,400",
        timeLabel: "09:02 UTC",
        style: "standard",
        description: "Upper branch routes part of the balance through B1.",
      },
      {
        id: "LY-03",
        source: "A",
        target: "B2",
        label: "LY-03",
        amountLabel: "₹3,800",
        timeLabel: "09:03 UTC",
        style: "standard",
        description: "Lower branch routes another portion through B2.",
      },
      {
        id: "LY-04",
        source: "B1",
        target: "C",
        label: "LY-04",
        amountLabel: "₹5,000",
        timeLabel: "09:06 UTC",
        style: "highlighted",
        description: "Upper branch converges into downstream account C.",
      },
      {
        id: "LY-05",
        source: "B2",
        target: "C",
        label: "LY-05",
        amountLabel: "₹3,500",
        timeLabel: "09:07 UTC",
        style: "highlighted",
        description: "Lower branch reconverges at C (₹8,500 combined).",
      },
      {
        id: "LY-06",
        source: "C",
        target: "X",
        label: "LY-06",
        amountLabel: "₹8,000",
        timeLabel: "09:11 UTC",
        style: "later",
        description: "Consolidated balance exits the tracked group to X.",
      },
    ],
  },
  {
    id: "circular-transactions",
    name: "Circular transactions",
    category: "Cyclic Flow",
    detectionSupport: "graph-engine",
    detectionLabel: "Context / opt-in",
    detectionNote:
      "Modeled in graph-intelligence-v1 (api/detection/engine.py, detect_ordered_cycles: strictly increasing timestamps up to 6 hops, stopping at closure). Loops attach as later evidence when linked to a qualifying relay; include_standalone_cycles defaults to false, so standalone cycles are not surfaced as cases by default.",
    shortDescription: "Funds move through other accounts and eventually return to an earlier account.",
    description:
      "A circular transaction (round-tripping or ordered loop) routes funds through one or more intermediaries before returning all or part of the value to an earlier account in the path. In time-bounded investigation, a loop exists only when each edge occurs strictly after the prior hop.",
    howItWorks:
      "Account A sends ₹9,000 to B (09:03 UTC), B forwards ₹6,000 to C (09:08 UTC), and C returns ₹1,000 to A (09:10 UTC). Because timestamps strictly increase, the path closes as A → B → C → A only at 09:10 UTC — earlier snapshots must not reveal the return edge.",
    flowSummary: "A → B (09:03 UTC) → C (09:08 UTC) → back to A (09:10 UTC), illustrating a strictly time-ordered loop.",
    indicators: [
      "Strictly increasing timestamps along every hop returning to an earlier account (SRS GR-04).",
      "Partial or near-full return amount closing the loop within a short interval.",
      "Loop involves accounts with little apparent commercial relationship or offsetting goods/services.",
      "Return transfer appears as later evidence rather than retroactively altering the first alert timestamp.",
    ],
    legitimateExplanations: [
      "Order cancellations, refunds, or chargebacks returning funds along the same payment path.",
      "Reimbursing an overpayment or correcting an erroneous routing instruction.",
      "Short-term inter-company loans and repayments within a corporate treasury group.",
      "Mutual bill splitting or informal peer-to-peer repayments among friends or family.",
    ],
    investigationConsiderations: [
      "Verify strict chronological order: reversed or tied timestamps do not form a valid causal loop.",
      "Rewind the timeline to confirm whether the initial relay qualified before the return edge became visible.",
      "Check whether the returned amount matches a documented refund, deposit return, or fee rebate.",
      "Compare return loops alongside outgoing exits (like a separate C → X transfer) to understand total exposure.",
    ],
    nodes: [
      { id: "A", label: "A", role: "relay", x: 0, y: 0 },
      { id: "B", label: "B", role: "relay", x: 220, y: 0 },
      { id: "C", label: "C", role: "recipient", x: 440, y: 0 },
    ],
    edges: [
      {
        id: "CY-01",
        source: "A",
        target: "B",
        label: "CY-01",
        amountLabel: "₹9,000",
        timeLabel: "09:03 UTC",
        style: "standard",
        description: "First leg forwards funds from A to B.",
      },
      {
        id: "CY-02",
        source: "B",
        target: "C",
        label: "CY-02",
        amountLabel: "₹6,000",
        timeLabel: "09:08 UTC",
        style: "highlighted",
        description: "Second leg forwards funds from B to C.",
      },
      {
        id: "CY-03",
        source: "C",
        target: "A",
        label: "CY-03 (Return)",
        amountLabel: "₹1,000",
        timeLabel: "09:10 UTC",
        style: "return",
        curveDistance: 135,
        description: "Return leg closes the strictly time-ordered loop back to A at 09:10 UTC.",
      },
    ],
  },
  {
    id: "mule-chain",
    name: "Mule chain",
    category: "Multi-hop Obscuration",
    detectionSupport: "live-rule",
    detectionLabel: "Active in detector",
    detectionNote:
      "Active graph-intelligence-v1 detector (api/detection/engine.py) flags qualifying two-stage relays and extends them to multi-stage chains up to 6 hops. Only the unused legacy relay_rules fallback is limited to two-stage INR relays.",
    shortDescription: "Funds move sequentially through a chain of multiple intermediary accounts.",
    description:
      "A mule chain is a linear sequence of accounts where funds pass step by step from one intermediary to the next before reaching a terminal or cash-out account. Each intermediary may retain a small fee or pass through the majority of the received balance within minutes.",
    howItWorks:
      "Deposits enter account A, which relays funds to B, which forwards to C, which moves the remainder to D and finally toward exit account X. Unlike branching layering, the defining structure is consecutive rapid forwarding down a chain of accounts. Account intent cannot be determined from graph shape alone.",
    flowSummary: "Sequential chain A → B → C → D → X with declining amounts across 11 minutes (illustrative).",
    indicators: [
      "Two or more consecutive forwarding accounts passing 50%–125% of recent credits within 15 minutes each.",
      "Gradual step-down in value at each hop (consistent with retained commissions or partial peeling).",
      "Strictly increasing transfer timestamps along every step of the sequence.",
      "Dormant or unrelated accounts suddenly activated only to pass funds onward.",
    ],
    legitimateExplanations: [
      "Multi-tier supply chain or agency settlements (client → agency → vendor → subcontractor).",
      "Family remittances relayed across accounts for currency, app, or banking convenience.",
      "Legitimate reseller or franchise networks passing customer funds up a settlement hierarchy.",
      "Mistaken or re-directed transfers forwarded onward by an unwitting intermediary.",
    ],
    investigationConsiderations: [
      "Do not label every account in the chain as complicit — FreezeFrame flags activity for human review and cannot determine intent.",
      "Inspect each hop's exact timing, retained share, and prior history to distinguish active coordinators from possible unwitting accounts.",
      "Keep complaint time, detector alert time, and hypothetical hold/replay time visibly separate.",
      "Use the Hold simulator separately to reason about delay trade-offs — never present a simulation as actual recovery.",
    ],
    nodes: [
      { id: "A", label: "A", role: "relay", x: 0, y: 0 },
      { id: "B", label: "B", role: "relay", x: 155, y: 0 },
      { id: "C", label: "C", role: "relay", x: 310, y: 0 },
      { id: "D", label: "D", role: "recipient", x: 465, y: 0 },
      { id: "X", label: "X (Exit)", role: "exit", x: 620, y: 0 },
    ],
    edges: [
      {
        id: "MC-01",
        source: "A",
        target: "B",
        label: "MC-01",
        amountLabel: "₹9,000",
        timeLabel: "09:02 UTC",
        style: "standard",
        description: "First forwarding hop from A to B.",
      },
      {
        id: "MC-02",
        source: "B",
        target: "C",
        label: "MC-02",
        amountLabel: "₹8,100",
        timeLabel: "09:05 UTC",
        style: "highlighted",
        description: "Second forwarding hop from B to C (90% forwarded).",
      },
      {
        id: "MC-03",
        source: "C",
        target: "D",
        label: "MC-03",
        amountLabel: "₹7,300",
        timeLabel: "09:08 UTC",
        style: "highlighted",
        description: "Third forwarding hop from C to D (90% forwarded).",
      },
      {
        id: "MC-04",
        source: "D",
        target: "X",
        label: "MC-04",
        amountLabel: "₹6,500",
        timeLabel: "09:13 UTC",
        style: "later",
        description: "Terminal hop exits the tracked group to X.",
      },
    ],
  },
];

/**
 * Manual review guidance for structures outside the six known reference patterns.
 * FreezeFrame does NOT perform automated unknown-pattern or anomaly discovery.
 */
export const UNCLASSIFIED_PATTERN_CUES: UnclassifiedCue[] = [
  {
    id: "mixed-currency-bridges",
    title: "Cross-currency or scale-mismatched bridges",
    description:
      "Transfers changing currency between paid and received legs (e.g., in IBM HI-Small windows), rows missing a currency scale, or transfers with mismatched paid_minor and received_minor amounts are preserved without FX conversion and excluded from same-currency relay checks with partial-coverage warnings.",
    analystAction: "Inspect original paid/received amounts and currencies directly before forming a hypothesis.",
  },
  {
    id: "hybrid-motifs",
    title: "Hybrid or partial motifs",
    description:
      "Real-world activity can blend several structures — for example, a delayed fan-in followed by a small split and a partial return outside the 15-minute rolling window.",
    analystAction: "Widen the visible cutoff carefully in /explorer and review full transfer histories without backdating earlier alerts.",
  },
  {
    id: "dormant-reactivation",
    title: "Unusual timing or cadence shifts",
    description:
      "An account switching suddenly from low historical volume to rapid back-and-forth bursts may stand out even when ratios fall outside the 50%–125% relay bounds.",
    analystAction: "Request account profile, counterparty context, and prior monthly baseline records before escalating.",
  },
  {
    id: "truncated-traces",
    title: "Truncated or high-density neighborhoods",
    description:
      "Under SRS GR-05, multi-hop exploration caps at 6 hops and 200 inspected transfers per start account. Activity beyond those bounds is not scanned automatically.",
    analystAction: "Treat partial-coverage warnings as unknown territory rather than proof of clean activity.",
  },
];
