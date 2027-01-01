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
 * Reference patterns using demo labels and amounts — not live case evidence.
 */
export const NETWORK_PATTERNS: NetworkPattern[] = [
  {
    id: "fan-in",
    name: "Fan-in",
    category: "Aggregation & Distribution",
    detectionSupport: "contextual",
    detectionLabel: "Context only",
    detectionNote:
      "Shown as context when 3+ senders pay one account. Many senders alone never proves fraud.",
    shortDescription: "Many accounts send money into one account.",
    description: "Several separate people pay the same account in a short burst.",
    howItWorks:
      "Four senders (P1–P4) each pay H1. By itself this just looks busy — what matters is whether H1 keeps the money like a shop, or immediately sends it onward.",
    flowSummary: "Four people pay H1 within 4 minutes.",
    indicators: [
      "3+ different senders pay the same account within 15 minutes.",
      "Repeated identical amounts (like ₹2,500 each) from strangers.",
      "The account immediately forwards the collected total.",
    ],
    legitimateExplanations: [
      "A shop, ticket seller, or online checkout collecting customer payments.",
      "Group pools, rent splits, fundraisers, or club fees.",
      "A payment app batching sales before paying a merchant.",
    ],
    investigationConsiderations: [
      "Check if payments happen during normal shop hours.",
      "See whether the money stays put or gets forwarded right away.",
      "Ask for invoices before flagging — compare with the Merchant check tab.",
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
        description: "First payment into H1.",
      },
      {
        id: "FI-02",
        source: "P2",
        target: "H1",
        label: "FI-02",
        amountLabel: "₹2,500",
        timeLabel: "09:01 UTC",
        style: "standard",
        description: "Second equal payment into H1.",
      },
      {
        id: "FI-03",
        source: "P3",
        target: "H1",
        label: "FI-03",
        amountLabel: "₹2,500",
        timeLabel: "09:02 UTC",
        style: "standard",
        description: "Third payment into H1.",
      },
      {
        id: "FI-04",
        source: "P4",
        target: "H1",
        label: "FI-04",
        amountLabel: "₹2,500",
        timeLabel: "09:04 UTC",
        style: "highlighted",
        description: "Fourth payment brings H1 to ₹10,000.",
      },
    ],
  },
  {
    id: "fan-out",
    name: "Fan-out",
    category: "Aggregation & Distribution",
    detectionSupport: "contextual",
    detectionLabel: "Context only",
    detectionNote:
      "Shown as context when one account splits money to 3+ recipients. Standalone splits aren't flagged by default.",
    shortDescription: "One account splits money out to many accounts.",
    description: "A single account sends money to several different accounts quickly.",
    howItWorks:
      "H1 breaks ₹12,000 into four ₹3,000 payments in six minutes. Fraudsters do this to spread money across multiple cash-out accounts.",
    flowSummary: "H1 splits ₹12,000 across four accounts in 6 minutes.",
    indicators: [
      "3+ different recipients paid from one account in a short burst.",
      "Total sent matches a recent large deposit.",
      "Recipients quickly withdraw or forward the money.",
    ],
    legitimateExplanations: [
      "Payroll, freelancer payouts, or commission runs.",
      "Refunds sent to multiple customers at once.",
      "Splitting a group trip or shared bill.",
    ],
    investigationConsiderations: [
      "Check if H1 normally makes scheduled batch payouts.",
      "Look at where H1 got the money right before splitting it.",
      "Check if the recipients send the money onward again.",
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
        description: "First split transfer to R1.",
      },
      {
        id: "FO-02",
        source: "H1",
        target: "R2",
        label: "FO-02",
        amountLabel: "₹3,000",
        timeLabel: "10:02 UTC",
        style: "standard",
        description: "Second split transfer to R2.",
      },
      {
        id: "FO-03",
        source: "H1",
        target: "R3",
        label: "FO-03",
        amountLabel: "₹3,000",
        timeLabel: "10:04 UTC",
        style: "standard",
        description: "Third split transfer to R3.",
      },
      {
        id: "FO-04",
        source: "H1",
        target: "R4",
        label: "FO-04",
        amountLabel: "₹3,000",
        timeLabel: "10:06 UTC",
        style: "highlighted",
        description: "Fourth transfer completes ₹12,000 split.",
      },
    ],
  },
  {
    id: "pass-through",
    name: "Pass-through",
    category: "Rapid Forwarding",
    detectionSupport: "live-rule",
    detectionLabel: "Detected",
    detectionNote:
      "Core rule: flags accounts forwarding 50%–125% of recent incoming money within 15 minutes (when 2+ accounts in a row do it).",
    shortDescription: "Money comes in and leaves again within minutes.",
    description: "An account acts like a quick pipe instead of holding a normal balance.",
    howItWorks:
      "S sends ₹10,000 to A. Three minutes later, A forwards ₹9,000 (90%) to B, keeping only a tiny slice.",
    flowSummary: "A gets ₹10,000 at 09:00 and sends ₹9,000 onward at 09:03.",
    indicators: [
      "50%–125% of recent incoming money leaves within 15 minutes.",
      "Very little balance left behind.",
      "Two or more accounts in a row do the same quick hop.",
    ],
    legitimateExplanations: [
      "A shop forwarding daily sales to its main payout account.",
      "Someone paying rent or bills right after getting paid.",
      "An accidental overpayment sent straight back.",
    ],
    investigationConsiderations: [
      "Make sure the incoming payment actually happened first.",
      "Check if a second account also forwarded it immediately.",
      "Look at whether the small kept amount looks like a normal fee.",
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
        description: "₹10,000 arrives at A.",
      },
      {
        id: "PT-02",
        source: "A",
        target: "B",
        label: "PT-02 · 90%",
        amountLabel: "₹9,000",
        timeLabel: "09:03 UTC",
        style: "highlighted",
        description: "90% leaves A just 3 minutes later.",
      },
    ],
  },
  {
    id: "layering",
    name: "Layering",
    category: "Multi-hop Obscuration",
    detectionSupport: "graph-engine",
    detectionLabel: "Detected",
    detectionNote:
      "FreezeFrame traces chains up to 6 jumps and 200 checked transfers per starting account.",
    shortDescription: "Money zig-zags through several accounts to hide its origin.",
    description: "Splitting and rejoining across extra accounts makes money hard to follow.",
    howItWorks:
      "O sends ₹10,000 to A. A splits it between B1 and B2, which both pay C, which exits to X. Each extra jump hides where the money started.",
    flowSummary: "O → A splits across B1 and B2, rejoins at C, exits to X.",
    indicators: [
      "3+ jumps inside a short time window.",
      "Money splits into branches and later meets at the same account.",
      "Small amounts shaved off at each step.",
    ],
    legitimateExplanations: [
      "Marketplace payouts (buyer → platform → seller → supplier).",
      "Company treasury transfers between subsidiaries.",
      "Escrow accounts splitting taxes, fees, and payouts.",
    ],
    investigationConsiderations: [
      "Traces stop at 6 jumps / 200 transfers — check if anything was cut off.",
      "Never mix different currencies when totaling a path.",
      "Keep note of later jumps so earlier snapshots stay accurate.",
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
        description: "Start of chain at A.",
      },
      {
        id: "LY-02",
        source: "A",
        target: "B1",
        label: "LY-02",
        amountLabel: "₹5,400",
        timeLabel: "09:02 UTC",
        style: "standard",
        description: "Top split goes to B1.",
      },
      {
        id: "LY-03",
        source: "A",
        target: "B2",
        label: "LY-03",
        amountLabel: "₹3,800",
        timeLabel: "09:03 UTC",
        style: "standard",
        description: "Bottom split goes to B2.",
      },
      {
        id: "LY-04",
        source: "B1",
        target: "C",
        label: "LY-04",
        amountLabel: "₹5,000",
        timeLabel: "09:06 UTC",
        style: "highlighted",
        description: "Top split rejoins at C.",
      },
      {
        id: "LY-05",
        source: "B2",
        target: "C",
        label: "LY-05",
        amountLabel: "₹3,500",
        timeLabel: "09:07 UTC",
        style: "highlighted",
        description: "Bottom split rejoins at C (₹8,500 total).",
      },
      {
        id: "LY-06",
        source: "C",
        target: "X",
        label: "LY-06",
        amountLabel: "₹8,000",
        timeLabel: "09:11 UTC",
        style: "later",
        description: "Combined money leaves to X.",
      },
    ],
  },
  {
    id: "circular-transactions",
    name: "Circular transactions",
    category: "Cyclic Flow",
    detectionSupport: "graph-engine",
    detectionLabel: "Context only",
    detectionNote:
      "Loops (round-tripping) appear as later evidence when tied to a flagged chain, up to 6 jumps.",
    shortDescription: "Money loops through other accounts and returns to the start.",
    description: "Also called round-tripping — funds bounce around and come back to an earlier account.",
    howItWorks:
      "A sends ₹9,000 to B (09:03), B sends ₹6,000 to C (09:08), and C sends ₹1,000 back to A (09:10). The loop only exists once 09:10 arrives.",
    flowSummary: "A → B (09:03) → C (09:08) → back to A (09:10).",
    indicators: [
      "Every transfer happens strictly after the one before it.",
      "Money returns to an earlier account shortly afterward.",
      "No clear purchase, refund, or invoice explains the loop.",
    ],
    legitimateExplanations: [
      "Refunds, order cancellations, or chargebacks.",
      "Returning an accidental overpayment.",
      "Friends or family settling shared expenses.",
    ],
    investigationConsiderations: [
      "Rewind the timeline to see what was visible before the return arrived.",
      "Check if the returned amount matches a documented refund.",
      "Compare with any money that exited the loop completely.",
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
        description: "A sends ₹9,000 to B.",
      },
      {
        id: "CY-02",
        source: "B",
        target: "C",
        label: "CY-02",
        amountLabel: "₹6,000",
        timeLabel: "09:08 UTC",
        style: "highlighted",
        description: "B sends ₹6,000 to C.",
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
        description: "C returns ₹1,000 to A, closing the loop.",
      },
    ],
  },
  {
    id: "mule-chain",
    name: "Mule chain",
    category: "Multi-hop Obscuration",
    detectionSupport: "live-rule",
    detectionLabel: "Detected",
    detectionNote:
      "FreezeFrame flags chains of 2+ quick pass-through accounts and follows them up to 6 jumps.",
    shortDescription: "Money hops down a line of middleman accounts.",
    description: "A straight chain where each account quickly passes money to the next.",
    howItWorks:
      "A sends to B, B sends to C, C sends to D, and D exits to X — each keeping a small cut along the way.",
    flowSummary: "A → B → C → D → X over 11 minutes, dropping slightly each jump.",
    indicators: [
      "2+ accounts in a row forward 50%–125% within 15 minutes each.",
      "Amounts step down slightly at every hop.",
      "Quiet accounts suddenly jump into action just to pass money along.",
    ],
    legitimateExplanations: [
      "Client → agency → vendor → subcontractor payouts.",
      "Family transfers routed through a relative's bank app.",
      "Resellers forwarding customer payments up the chain.",
    ],
    investigationConsiderations: [
      "Being in the chain doesn't prove guilt — a person may be unwitting.",
      "Check who kept the fee and who passed everything straight on.",
      "Use the Hold simulator to see timing trade-offs separately.",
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
        description: "First hop: A → B.",
      },
      {
        id: "MC-02",
        source: "B",
        target: "C",
        label: "MC-02",
        amountLabel: "₹8,100",
        timeLabel: "09:05 UTC",
        style: "highlighted",
        description: "Second hop: B → C (90%).",
      },
      {
        id: "MC-03",
        source: "C",
        target: "D",
        label: "MC-03",
        amountLabel: "₹7,300",
        timeLabel: "09:08 UTC",
        style: "highlighted",
        description: "Third hop: C → D (90%).",
      },
      {
        id: "MC-04",
        source: "D",
        target: "X",
        label: "MC-04",
        amountLabel: "₹6,500",
        timeLabel: "09:13 UTC",
        style: "later",
        description: "Final hop leaves to X.",
      },
    ],
  },
];

/**
 * Cases outside the six known shapes — checked manually by a human.
 */
export const UNCLASSIFIED_PATTERN_CUES: UnclassifiedCue[] = [
  {
    id: "mixed-currency-bridges",
    title: "Currency switches",
    description: "Transfers changing currency mid-way are kept separate — never converted or summed.",
    analystAction: "Compare the original sent and received currencies directly.",
  },
  {
    id: "hybrid-motifs",
    title: "Mixed shapes",
    description: "Real activity can mix fan-in, splits, and slow returns outside the 15-minute window.",
    analystAction: "Slide the timeline forward in the Explorer to view the full story.",
  },
  {
    id: "dormant-reactivation",
    title: "Sudden bursts",
    description: "A quiet account suddenly moving fast bursts won't always hit the 50%–125% rule.",
    analystAction: "Compare against the account's normal monthly activity.",
  },
  {
    id: "truncated-traces",
    title: "Very busy networks",
    description: "Automatic tracing stops at 6 jumps and 200 transfers per account.",
    analystAction: "Treat cut-off warnings as unchecked, not safe.",
  },
];
