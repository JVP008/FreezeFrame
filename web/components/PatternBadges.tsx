"use client";

import { BookOpen, ExternalLink, HelpCircle } from "lucide-react";
import {
  extractMerchantContextNotes,
  matchPatternsFromEvidence,
  patternDetailHref,
  type CommunityMemberLike,
  type PatternTiming,
} from "../lib/pattern-match";

export type PatternBadgesProps = {
  caseId: string;
  firstReasons: readonly string[];
  laterReasons?: readonly string[];
  communityMembers?: readonly CommunityMemberLike[] | null;
  communitiesUnavailable?: boolean;
};

const TIMING_LABEL: Record<PatternTiming, string> = {
  initial: "Now",
  later: "Later",
  context: "Context",
};

function badgeClass(timing: PatternTiming): string {
  if (timing === "later") return "ffx-badge ffx-badge-warning";
  if (timing === "context") return "ffx-badge ffx-badge-neutral";
  return "ffx-badge";
}

export function PatternBadges({
  caseId,
  firstReasons,
  laterReasons = [],
  communityMembers,
  communitiesUnavailable = false,
}: PatternBadgesProps) {
  const merchantContextNotes = extractMerchantContextNotes(communityMembers);
  const result = matchPatternsFromEvidence({
    case_id: caseId,
    first_reasons: firstReasons,
    later_reasons: laterReasons,
    merchantContextNotes,
    communitiesUnavailable,
  });

  return (
    <section className="ffx ff-pattern-compact" aria-label="Matched patterns">
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 8,
          flexWrap: "wrap",
        }}
      >
        <strong
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 6,
            fontSize: 12.5,
            color: "var(--ffx-ink)",
          }}
        >
          <BookOpen size={14} aria-hidden="true" style={{ color: "var(--ffx-green)" }} />
          {result.status === "matched" ? "Looks like" : "No known pattern"}
        </strong>
        <a
          href="/patterns"
          target="_blank"
          rel="noopener noreferrer"
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: 4,
            fontSize: 11.5,
            color: "var(--ffx-green)",
            fontWeight: 600,
          }}
        >
          All patterns
          <ExternalLink size={11} aria-hidden="true" />
        </a>
      </div>

      {result.status === "matched" ? (
        <ul
          style={{
            margin: 0,
            padding: 0,
            listStyle: "none",
            display: "flex",
            flexWrap: "wrap",
            gap: 7,
          }}
        >
          {result.matches.map((match) => (
            <li
              key={match.patternId}
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 5,
              }}
            >
              <a
                href={patternDetailHref(match.patternId)}
                target="_blank"
                rel="noopener noreferrer"
                className={badgeClass(match.timing)}
                title={`${match.label} — ${TIMING_LABEL[match.timing]}`}
                style={{ textDecoration: "none" }}
              >
                {match.label}
                <ExternalLink size={11} aria-hidden="true" />
              </a>
              <span className="ffx-muted" style={{ fontSize: 11 }}>
                {TIMING_LABEL[match.timing]}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: 7,
            fontSize: 12.5,
            color: "var(--ffx-warning)",
          }}
        >
          <HelpCircle size={14} aria-hidden="true" style={{ flexShrink: 0 }} />
          <a
            href="/patterns#unclassified-patterns-heading"
            target="_blank"
            rel="noopener noreferrer"
            style={{
              fontWeight: 600,
              textDecoration: "underline",
              textUnderlineOffset: 2,
            }}
          >
            See other shapes
          </a>
        </div>
      )}
    </section>
  );
}
