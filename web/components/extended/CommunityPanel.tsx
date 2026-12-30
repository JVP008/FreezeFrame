"use client";

import { Network, ShieldAlert, Store } from "lucide-react";
import type { ApiAvailabilityResult, CommunitySnapshot } from "../../lib/extended-api";
import { formatSafeNumber, formatUtcDateTime } from "../../lib/formatters";
import { AsyncStateView } from "./AsyncStateView";

export type CommunityPanelProps = {
  /** Availability wrapper so unimplemented community API renders honestly. */
  result: ApiAvailabilityResult<CommunitySnapshot> | { status: "loading" };
  /** Optional merchant context warning shown beside membership. */
  merchantContextNote?: string;
  onRetry?: () => void;
};

/**
 * Displays seeded Louvain community membership (GR-02) and shortest-hop risk
 * proximity (GR-06) with explicit disclaimers that proximity is not a fraud
 * probability and a shared merchant alone cannot establish wrongdoing.
 */
export function CommunityPanel({
  result,
  merchantContextNote = "A shared merchant or settlement account can connect unrelated buyers. Community membership alone never merges cases or proves wrongdoing.",
  onRetry,
}: CommunityPanelProps) {
  if (result.status === "loading") {
    return (
      <section className="ffx ffx-card" aria-label="Account communities">
        <AsyncStateView state="loading" title="Loading communities…" message="Fetching community membership for this cutoff." />
      </section>
    );
  }

  if (result.status === "unavailable") {
    return (
      <section className="ffx ffx-card" aria-label="Account communities">
        <AsyncStateView
          state="unavailable"
          title="Community membership unavailable"
          message={result.reason}
          endpoint={result.endpoint}
          note={merchantContextNote}
        />
      </section>
    );
  }

  if (result.status === "error") {
    return (
      <section className="ffx ffx-card" aria-label="Account communities">
        <AsyncStateView
          state="error"
          title="Unable to load communities"
          message={result.message}
          endpoint={result.endpoint}
          onRetry={onRetry}
        />
      </section>
    );
  }

  const snapshot = result.data;

  return (
    <section className="ffx ffx-card" aria-label="Account communities">
      <div className="ffx-header">
        <div>
          <h2 className="ffx-title">
            <Network size={18} aria-hidden="true" />
            Community membership
          </h2>
          <p className="ffx-subtitle">
            {snapshot.algorithm}
            {snapshot.seed !== null && snapshot.seed !== undefined ? ` · seed ${snapshot.seed}` : ""}
            {snapshot.modularity !== null && snapshot.modularity !== undefined
              ? ` · modularity ${formatSafeNumber(snapshot.modularity, { decimals: 3 })}`
              : ""}
            {" · "}
            {formatUtcDateTime(snapshot.cutoff_as_of)}
          </p>
        </div>
        <span className="ffx-badge ffx-badge-neutral">{snapshot.members.length} accounts</span>
      </div>

      <div className="ffx-callout" role="note">
        <ShieldAlert size={16} aria-hidden="true" style={{ flexShrink: 0, marginTop: 1 }} />
        <div>
          <strong>Proximity is not a fraud probability.</strong>{" "}
          {snapshot.disclaimer ||
            "Hop proximity assigns 0.5 raised to the shortest valid ordered hop count from a flagged anchor (never summed across alternative paths)."}
        </div>
      </div>

      <div className="ffx-callout" role="note">
        <Store size={16} aria-hidden="true" style={{ flexShrink: 0, marginTop: 1 }} />
        <div>{merchantContextNote}</div>
      </div>

      {snapshot.members.length === 0 ? (
        <AsyncStateView
          state="empty"
          title="No community members at this cutoff"
          message="Advance the evidence timeline or select another case to inspect account groupings."
        />
      ) : (
        <div className="ffx-table-wrap">
          <table className="ffx-table">
            <thead>
              <tr>
                <th scope="col">Account</th>
                <th scope="col">Community</th>
                <th scope="col">Role / context</th>
                <th scope="col" className="ffx-num">
                  Min hops
                </th>
                <th scope="col" className="ffx-num">
                  Proximity (not prob.)
                </th>
              </tr>
            </thead>
            <tbody>
              {snapshot.members.map((member) => (
                <tr key={`${member.community_id}:${member.account_id}`}>
                  <td>
                    <strong>{member.account_id}</strong>
                  </td>
                  <td>
                    <code>{member.community_id}</code>
                  </td>
                  <td>
                    <span>{member.role ?? "member"}</span>
                    {member.merchant_context_note && (
                      <div className="ffx-muted">{member.merchant_context_note}</div>
                    )}
                  </td>
                  <td className="ffx-num">
                    {member.hop_distance === null || member.hop_distance === undefined
                      ? "N/A"
                      : formatSafeNumber(member.hop_distance)}
                  </td>
                  <td className="ffx-num">
                    {member.proximity_score === null || member.proximity_score === undefined
                      ? "N/A"
                      : formatSafeNumber(member.proximity_score, { decimals: 3 })}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
