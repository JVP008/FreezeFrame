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
  /** Snapshot case identifier (e.g. `relay-...`, `cycle-...`, `split-...`). */
  caseId: string;
  /** Initial alert reason strings visible at `as_of`. */
  firstReasons: readonly string[];
  /** Later reason strings visible after `first_alert_at` up to `as_of`. */
  laterReasons?: readonly string[];
  /** Optional `/communities` members when community request succeeded. */
  communityMembers?: readonly CommunityMemberLike[] | null;
  /** True while `/communities` is loading, 404, or unavailable (handled gracefully). */
  communitiesUnavailable?: boolean;
};

const TIMING_LABEL: Record<PatternTiming, string> = {
  initial: "Initial",
  later: "Later evidence",
  context: "Context only",
};

function badgeClass(timing: PatternTiming): string {
  if (timing === "later") return "ffx-badge ffx-badge-warning";
  if (timing === "context") return "ffx-badge ffx-badge-neutral";
  return "ffx-badge";
}

/**
 * Displays potential network patterns derived strictly from current snapshot-scoped
 * backend evidence, linking each match to `/patterns?pattern=<id>` in a new tab so
 * active investigations and uploaded CSV sessions are preserved.
 *
 * Reuses FreezeFrame's existing `.ffx` styles from `web/components/extended/extended.css`.
 */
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
    <section
      className="ffx"
      aria-label="Potential network patterns"
      style={{
        marginTop: 14,
        padding: "12px 14px",
        borderRadius: 10,
        border: "1px solid var(--ffx-line)",
        background: "var(--ffx-wash)",
        display: "grid",
        gap: 9,
      }}
    >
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
          <BookOpen size={15} aria-hidden="true" style={{ color: "var(--ffx-green)" }} />
          {result.status === "matched"
            ? "Potential pattern indicated"
            : "Unclassified / Unknown pattern"}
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
          Pattern library
          <ExternalLink size={11} aria-hidden="true" />
        </a>
      </div>

      {result.status === "matched" ? (
        <ul
          style={{
            margin: 0,
            padding: 0,
            listStyle: "none",
            display: "grid",
            gap: 7,
          }}
        >
          {result.matches.map((match) => (
            <li
              key={match.patternId}
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: 8,
                flexWrap: "wrap",
              }}
            >
              <div style={{ display: "inline-flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                <a
                  href={patternDetailHref(match.patternId)}
                  target="_blank"
                  rel="noopener noreferrer"
                  className={badgeClass(match.timing)}
                  title={match.note}
                  style={{ textDecoration: "none" }}
                >
                  {match.label}
                  <ExternalLink size={11} aria-hidden="true" />
                </a>
                <span className="ffx-muted" style={{ fontSize: 11 }}>
                  {TIMING_LABEL[match.timing]}
                </span>
              </div>
              <a
                href={patternDetailHref(match.patternId)}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={`Learn about ${match.label} pattern (opens in new tab)`}
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 4,
                  fontSize: 11.5,
                  color: "var(--ffx-dim)",
                  textDecoration: "underline",
                  textUnderlineOffset: 2,
                }}
              >
                Learn about this pattern
              </a>
            </li>
          ))}
        </ul>
      ) : (
        <div
          style={{
            display: "flex",
            alignItems: "flex-start",
            gap: 8,
            fontSize: 12.5,
            color: "var(--ffx-warning)",
          }}
        >
          <HelpCircle size={15} aria-hidden="true" style={{ flexShrink: 0, marginTop: 2 }} />
          <div>
            No supported known pattern matched this snapshot’s detector evidence.{" "}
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
              Learn about unclassified patterns
            </a>
            .
          </div>
        </div>
      )}

      <p className="ffx-muted" style={{ margin: 0, fontSize: 11, lineHeight: 1.4 }}>
        Pattern indicated by detector evidence at this UTC cutoff — not proof of criminal
        activity. Links open in a new tab to preserve your active session.
        {!result.communityContextChecked && " Community merchant context unavailable for this view."}
      </p>
    </section>
  );
}
