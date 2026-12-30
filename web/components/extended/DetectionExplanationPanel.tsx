"use client";

import { ArrowUpRight, ShieldAlert, Sparkles } from "lucide-react";
import type { FeatureContribution } from "../../lib/extended-api";
import {
  formatRuleReasonText,
  formatSafeNumber,
  formatUtcDateTime,
} from "../../lib/formatters";

export type DetectionExplanationPanelProps = {
  /** Case identifier shown in metadata. */
  caseId: string;
  /** Applied ranking/detection method label (e.g. "rules", "model", "sender_count"). */
  methodLabel: string;
  /** Initial alert timestamp in ISO UTC. */
  firstAlertAt: string;
  /** Reasons present at the initial alert cutoff. */
  firstReasons: string[];
  /** Reasons that arrived AFTER the initial alert cutoff. */
  laterReasons: string[];
  /** Original evidence transfer IDs visible at first alert. */
  evidenceIds: string[];
  /** Transfer IDs added later with their UTC visibility timestamps. */
  laterEvidenceIds?: string[];
  laterEvidenceVisibleFrom?: Record<string, string>;
  /** Optional rule/model feature contributions. */
  contributions?: FeatureContribution[];
  /** Optional proximity score (0..1) — explicitly NOT labeled as fraud probability. */
  proximityScore?: number | null;
  /** Optional raw ranking score (rule pts / sender count / model margin). */
  rankingScore?: number | null;
  /** Currently selected transfer ID (for keyboard focus & visual highlight). */
  selectedTransferId?: string;
  /** Called when an investigator activates a transfer evidence link. */
  onSelectTransfer?: (transferId: string) => void;
};

/**
 * Displays explainable detection reasons split between initial alert evidence
 * and later evidence, optional rule/feature contributions, and keyboard-accessible
 * links to original transfer IDs. Explicitly separates proximity from fraud probability.
 */
export function DetectionExplanationPanel({
  caseId,
  methodLabel,
  firstAlertAt,
  firstReasons,
  laterReasons,
  evidenceIds,
  laterEvidenceIds = [],
  laterEvidenceVisibleFrom = {},
  contributions = [],
  proximityScore,
  rankingScore,
  selectedTransferId,
  onSelectTransfer,
}: DetectionExplanationPanelProps) {
  const laterSet = new Set(laterEvidenceIds);

  return (
    <section className="ffx ffx-card" aria-label={`Detection explanation for ${caseId}`}>
      <div className="ffx-header">
        <div>
          <h2 className="ffx-title">
            <Sparkles size={18} aria-hidden="true" />
            Detection explanation
          </h2>
          <p className="ffx-subtitle">
            {caseId} · {methodLabel} · First alert {formatUtcDateTime(firstAlertAt)}
          </p>
        </div>
        <div className="ffx-badges">
          {rankingScore !== undefined && (
            <span className="ffx-badge ffx-badge-neutral">
              Priority score: {formatSafeNumber(rankingScore)}
            </span>
          )}
          {proximityScore !== undefined && (
            <span className="ffx-badge" title="Shortest valid ordered hop proximity (0.5^hops).">
              Proximity: {formatSafeNumber(proximityScore, { decimals: 3 })}
            </span>
          )}
        </div>
      </div>

      <div className="ffx-callout" role="note">
        <ShieldAlert size={16} aria-hidden="true" style={{ flexShrink: 0, marginTop: 1 }} />
        <div>
          <strong>Scores are not fraud probabilities.</strong> Priority scores and hop proximity
          only order evidence for human review; merchant settlements can trigger similar patterns.
        </div>
      </div>

      <h3 className="ffx-section-label">Initial alert evidence</h3>
      {firstReasons.length > 0 ? (
        <ol className="ffx-reasons-list">
          {firstReasons.map((reason, idx) => (
            <li key={`${idx}-${reason}`}>
              <span className="ffx-step-num" aria-hidden="true">
                {idx + 1}
              </span>
              <span>{formatRuleReasonText(reason)}</span>
            </li>
          ))}
        </ol>
      ) : (
        <p className="ffx-muted" style={{ margin: 0 }}>
          No initial rule explanations recorded for this snapshot.
        </p>
      )}

      {laterReasons.length > 0 && (
        <>
          <h3 className="ffx-section-label">Later evidence (after first alert)</h3>
          <ol className="ffx-reasons-list">
            {laterReasons.map((reason, idx) => (
              <li key={`later-${idx}-${reason}`}>
                <span
                  className="ffx-step-num"
                  aria-hidden="true"
                  style={{ background: "var(--ffx-cream)", color: "var(--ffx-warning)" }}
                >
                  +{idx + 1}
                </span>
                <span>{formatRuleReasonText(reason)}</span>
              </li>
            ))}
          </ol>
        </>
      )}

      <h3 className="ffx-section-label">Original transfer IDs</h3>
      {evidenceIds.length === 0 && laterEvidenceIds.length === 0 ? (
        <p className="ffx-muted" style={{ margin: 0 }}>
          No transfer evidence IDs attached.
        </p>
      ) : (
        <div className="ffx-chip-list" role="group" aria-label="Evidence transfer links">
          {evidenceIds
            .filter((id) => !laterSet.has(id))
            .map((id) => (
              <button
                key={id}
                type="button"
                className="ffx-chip-btn"
                aria-pressed={selectedTransferId === id}
                onClick={() => onSelectTransfer?.(id)}
              >
                {id}
                <ArrowUpRight size={12} aria-hidden="true" />
              </button>
            ))}
          {laterEvidenceIds.map((id) => {
            const visibleFrom = laterEvidenceVisibleFrom[id];
            const label = visibleFrom ? `Later · ${formatUtcDateTime(visibleFrom)}` : "Later";
            return (
              <button
                key={id}
                type="button"
                className="ffx-chip-btn ffx-chip-later"
                aria-pressed={selectedTransferId === id}
                title={label}
                onClick={() => onSelectTransfer?.(id)}
              >
                {id} ({label})
                <ArrowUpRight size={12} aria-hidden="true" />
              </button>
            );
          })}
        </div>
      )}

      {contributions.length > 0 && (
        <>
          <h3 className="ffx-section-label">Rule &amp; feature contributions</h3>
          <div className="ffx-table-wrap">
            <table className="ffx-table">
              <thead>
                <tr>
                  <th scope="col">Signal</th>
                  <th scope="col">Kind</th>
                  <th scope="col" className="ffx-num">
                    Observed value
                  </th>
                  <th scope="col" className="ffx-num">
                    Contribution
                  </th>
                </tr>
              </thead>
              <tbody>
                {contributions.map((item) => (
                  <tr key={item.feature}>
                    <td>
                      <strong>{item.label}</strong>
                      {item.note && <div className="ffx-muted">{item.note}</div>}
                    </td>
                    <td>
                      <span className="ffx-badge ffx-badge-neutral">
                        {item.kind === "model_feature"
                          ? "Model feature"
                          : item.kind === "baseline"
                            ? "Baseline"
                            : "Rule"}
                      </span>
                    </td>
                    <td className="ffx-num">
                      {typeof item.value === "number"
                        ? formatSafeNumber(item.value)
                        : item.value ?? "N/A"}
                    </td>
                    <td className="ffx-num">
                      {item.contribution === null
                        ? "N/A"
                        : `${item.contribution > 0 ? "+" : ""}${formatSafeNumber(item.contribution, { decimals: 3 })}`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
