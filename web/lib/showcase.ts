export type DelayPoint = {
  label: string;
  sublabel: string;
  minutes: number;
  amount: number;
  xRatio: number;
};

export type QueueCase = {
  id: string;
  path: string;
  pattern: string;
  amountLabel: string;
  gap: string;
  score: string;
  status: "Escalate" | "Review" | "Context" | "Low · Shop";
  tone: "accent" | "amber" | "neutral" | "muted";
  rationale: string;
};

export const SNAPSHOT_META = {
  runId: "demo",
  caseId: "case-01",
  date: "01 Jan 2026",
  asOf: "09:08 UTC",
  source: "Demo data",
  visibleTransfers: "6 of 8",
  holdWindow: "09:05 UTC",
  proportionalDisputed: "₹7,500",
  disputedRange: "₹7k–₹9k",
} as const;

export const LEDGER_SUMMARY = [
  {
    id: "T01–T04",
    route: "P1–P4 → A",
    amount: "₹10,000",
    time: "09:00",
    active: false,
  },
  {
    id: "T05",
    route: "A → B",
    amount: "₹9,000",
    time: "09:03",
    active: false,
  },
  {
    id: "T06",
    route: "B → C",
    amount: "₹6,000",
    time: "09:08",
    active: true,
  },
] as const;

export const DELAY_CURVE_POINTS: DelayPoint[] = [
  { label: "1m", sublabel: "Before T06", minutes: 1, amount: 7500, xRatio: 0.04 },
  { label: "5m", sublabel: "After T06", minutes: 5, amount: 2500, xRatio: 0.34 },
  { label: "15m", sublabel: "Estimate", minutes: 15, amount: 1100, xRatio: 0.68 },
  { label: "30m", sublabel: "Gone", minutes: 30, amount: 0, xRatio: 0.96 },
];

export const HOLD_COMPARISON = {
  targeted: {
    label: "Hold only flagged money",
    scope: "Account B only · 1 account paused",
    amount: "₹1,500",
    value: 1500,
    percent: 16,
  },
  blanket: {
    label: "Freeze whole account",
    scope: "All linked accounts · 7 paused",
    amount: "₹9,500",
    value: 9500,
    percent: 100,
  },
  reductionNote: "84% less innocent money paused",
} as const;

export const PRIORITY_QUEUE: QueueCase[] = [
  {
    id: "case-01",
    path: "A → B → C",
    pattern: "Fast pass-through",
    amountLabel: "₹6,000",
    gap: "5m",
    score: "0.91",
    status: "Escalate",
    tone: "accent",
    rationale: "90% then 67% passed on within 5 minutes.",
  },
  {
    id: "case-02",
    path: "M → K → R",
    pattern: "Split & rejoin",
    amountLabel: "₹14,200",
    gap: "8m",
    score: "0.78",
    status: "Review",
    tone: "amber",
    rationale: "Split across two accounts, then met again at R.",
  },
  {
    id: "case-03",
    path: "D → E → F",
    pattern: "Slow forward",
    amountLabel: "₹4,800",
    gap: "14m",
    score: "0.52",
    status: "Context",
    tone: "neutral",
    rationale: "Moved across two accounts in 14 minutes — check history.",
  },
  {
    id: "case-04",
    path: "S1–S9 → Shop",
    pattern: "Many buyers",
    amountLabel: "₹22,600",
    gap: "60m",
    score: "0.21",
    status: "Low · Shop",
    tone: "muted",
    rationale: "Normal shop hours with no quick pass-through.",
  },
];
