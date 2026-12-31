/**
 * Pure snapshot-scoped pattern matcher mapping existing backend detector evidence
 * (`case_id`, `first_reasons`, `later_reasons`, and optional `/communities` merchant
 * context notes) to FreezeFrame Network Pattern Library IDs.
 *
 * Safety & honesty invariants:
 * - Zero duplicated detection logic: strictly interprets existing backend signals.
 * - Uses only evidence visible at the current UTC `as_of` snapshot.
 * - Keeps initial evidence separate from later and contextual signals.
 * - Never guesses a known pattern when evidence is insufficient (returns `unclassified`).
 * - Pattern indicators are for human review only and do not prove criminal activity.
 */

export type SupportedPatternId =
  | "pass-through"
  | "mule-chain"
  | "layering"
  | "circular-transactions"
  | "fan-in"
  | "fan-out";

export type PatternTiming = "initial" | "later" | "context";

export type MatchedPattern = {
  patternId: SupportedPatternId;
  label: string;
  timing: PatternTiming;
  evidenceSource: "case_id" | "first_reasons" | "later_reasons" | "merchant_context";
  note: string;
};

export type PatternMatchResult = {
  status: "matched" | "unclassified";
  matches: MatchedPattern[];
  communityContextChecked: boolean;
};

export type PatternEvidenceInput = {
  case_id: string;
  first_reasons: readonly string[];
  later_reasons?: readonly string[];
  /** Optional merchant-context notes from `/communities` members with role === "merchant_context". */
  merchantContextNotes?: readonly string[];
  /** Set true when `/communities` is loading, 404, or errored (handled gracefully). */
  communitiesUnavailable?: boolean;
};

export type CommunityMemberLike = {
  role?: string;
  merchant_context_note?: string | null;
};

const PASS_THROUGH_RE = /forwarded .+ of recent credits/i;
const MULTI_STAGE_RELAY_RE = /^Multi-stage relay \((\d+) hops\):/i;
const ORDERED_LOOP_RE = /^Ordered loop (?:closed by|\((\d+) hops\):)/i;

/**
 * Safely extract merchant-context notes from a `/communities` response payload.
 * Returns an empty list if communities are missing, loading, or unavailable.
 */
export function extractMerchantContextNotes(
  members?: readonly CommunityMemberLike[] | null,
): string[] {
  if (!members || members.length === 0) return [];
  const notes: string[] = [];
  for (const member of members) {
    if (member.role === "merchant_context") {
      notes.push(
        member.merchant_context_note?.trim() ||
          "Merchant-like inbound concentration flagged for context.",
      );
    }
  }
  return notes;
}

/**
 * Build the deep-link URL to a specific pattern detail in the Pattern Library.
 */
export function patternDetailHref(patternId: SupportedPatternId): string {
  return `/patterns?pattern=${encodeURIComponent(patternId)}`;
}

/**
 * Derive indicated network patterns strictly from the supplied snapshot evidence.
 * Does NOT inspect future transfers or invent signals absent from the API response.
 */
export function matchPatternsFromEvidence(input: PatternEvidenceInput): PatternMatchResult {
  const caseId = input.case_id ?? "";
  const firstReasons = input.first_reasons ?? [];
  const laterReasons = input.later_reasons ?? [];
  const merchantNotes = (input.merchantContextNotes ?? []).filter((n) => n.trim().length > 0);
  const communityContextChecked = !input.communitiesUnavailable;

  const isRelayCase = caseId.startsWith("relay-");
  const isCycleCase = caseId.startsWith("cycle-");
  const isSplitCase = caseId.startsWith("split-");

  const hasInitialPassThrough = firstReasons.some((r) => PASS_THROUGH_RE.test(r));
  const hasLaterPassThrough = laterReasons.some((r) => PASS_THROUGH_RE.test(r));

  const hasInitialMultiStage = firstReasons.some((r) => {
    const match = MULTI_STAGE_RELAY_RE.exec(r);
    return match !== null && Number(match[1]) >= 3;
  });
  const hasLaterMultiStage = laterReasons.some((r) => {
    const match = MULTI_STAGE_RELAY_RE.exec(r);
    return match !== null && Number(match[1]) >= 3;
  });

  const hasInitialLoop = firstReasons.some((r) => ORDERED_LOOP_RE.test(r));
  const hasLaterLoop = laterReasons.some((r) => ORDERED_LOOP_RE.test(r));

  const matches: MatchedPattern[] = [];

  // 1. Pass-through: rapid forwarding signaled by relay case or forwarding-ratio reason.
  if (isRelayCase || hasInitialPassThrough) {
    matches.push({
      patternId: "pass-through",
      label: "Pass-through",
      timing: "initial",
      evidenceSource: hasInitialPassThrough ? "first_reasons" : "case_id",
      note: "Rapid forwarding ratio indicated by detector evidence.",
    });
  } else if (hasLaterPassThrough) {
    matches.push({
      patternId: "pass-through",
      label: "Pass-through",
      timing: "later",
      evidenceSource: "later_reasons",
      note: "Rapid forwarding appeared in later evidence after first alert.",
    });
  }

  // 2. Mule chain: sequential forwarding chain (two-stage relay or multi-stage extension).
  if (isRelayCase || hasInitialMultiStage) {
    matches.push({
      patternId: "mule-chain",
      label: "Mule chain",
      timing: "initial",
      evidenceSource: isRelayCase ? "case_id" : "first_reasons",
      note: "Sequential forwarding across multiple intermediary accounts.",
    });
  } else if (hasLaterMultiStage) {
    matches.push({
      patternId: "mule-chain",
      label: "Mule chain",
      timing: "later",
      evidenceSource: "later_reasons",
      note: "Extended sequential forwarding appeared after first alert.",
    });
  }

  // 3. Layering: emitted only when multi-stage relay evidence (3+ hops) is present.
  if (hasInitialMultiStage) {
    matches.push({
      patternId: "layering",
      label: "Layering",
      timing: "initial",
      evidenceSource: "first_reasons",
      note: "Multi-stage relay evidence (3+ ordered hops) present at first alert.",
    });
  } else if (hasLaterMultiStage) {
    matches.push({
      patternId: "layering",
      label: "Layering",
      timing: "later",
      evidenceSource: "later_reasons",
      note: "Multi-stage relay evidence (3+ ordered hops) arrived after first alert.",
    });
  }

  // 4. Circular transactions: strictly time-ordered loop evidence or standalone cycle case.
  if (isCycleCase || hasInitialLoop) {
    matches.push({
      patternId: "circular-transactions",
      label: "Circular transactions",
      timing: "initial",
      evidenceSource: isCycleCase ? "case_id" : "first_reasons",
      note: "Time-ordered return loop present at first alert.",
    });
  } else if (hasLaterLoop) {
    matches.push({
      patternId: "circular-transactions",
      label: "Circular transactions",
      timing: "later",
      evidenceSource: "later_reasons",
      note: "Time-ordered return loop arrived in later evidence after first alert.",
    });
  }

  // 5. Fan-out: exposed only when standalone split case IDs are emitted by the backend.
  if (isSplitCase) {
    matches.push({
      patternId: "fan-out",
      label: "Fan-out",
      timing: "initial",
      evidenceSource: "case_id",
      note: "Standalone split/fan-out case emitted by the detector.",
    });
  }

  // 6. Fan-in: strictly contextual when `/communities` surfaces merchant-context concentration.
  if (merchantNotes.length > 0) {
    matches.push({
      patternId: "fan-in",
      label: "Fan-in",
      timing: "context",
      evidenceSource: "merchant_context",
      note: merchantNotes[0],
    });
  }

  return {
    status: matches.length > 0 ? "matched" : "unclassified",
    matches,
    communityContextChecked,
  };
}
