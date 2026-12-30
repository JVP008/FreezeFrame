"use client";

import { Database, FileSpreadsheet, FlaskConical, Store, Upload } from "lucide-react";
import {
  DEFAULT_DATASET_SOURCES,
  type DatasetSourceId,
  type DatasetSourceOption,
} from "../../lib/extended-api";

export type DatasetSourceSelectorProps = {
  /** Currently selected source identifier. */
  selectedId: DatasetSourceId;
  /** Called when the investigator chooses an available source. */
  onSelect: (id: DatasetSourceId) => void;
  /** Override source catalog (defaults to verified backend availability list). */
  sources?: DatasetSourceOption[];
  /** Disable interactions while an import is running. */
  disabled?: boolean;
  /** Optional custom heading. */
  title?: string;
};

function sourceIcon(id: DatasetSourceId) {
  switch (id) {
    case "custom_csv":
      return Upload;
    case "sample_relay":
      return FlaskConical;
    case "merchant_check":
      return Store;
    case "ibm_hi_small":
    default:
      return Database;
  }
}

/**
 * Accessible dataset source switcher.
 * Sources without a wired backend endpoint (such as IBM HI-Small) stay visible
 * and disabled with an explicit "Unavailable" badge and honest reason.
 */
export function DatasetSourceSelector({
  selectedId,
  onSelect,
  sources = DEFAULT_DATASET_SOURCES,
  disabled = false,
  title = "Dataset source",
}: DatasetSourceSelectorProps) {
  const selected = sources.find((s) => s.id === selectedId);
  const unavailableSources = sources.filter((s) => !s.available);

  return (
    <section className="ffx ffx-card" aria-label={title}>
      <div className="ffx-header">
        <div>
          <h2 className="ffx-title">
            <FileSpreadsheet size={18} aria-hidden="true" />
            {title}
          </h2>
          <p className="ffx-subtitle">
            Each run stays isolated. Switching sources never merges transactions or mixes currencies.
          </p>
        </div>
        {selected && (
          <div className="ffx-badges">
            <span className={selected.isSynthetic ? "ffx-badge ffx-badge-warning" : "ffx-badge"}>
              {selected.isSynthetic ? "Synthetic data" : "User / local source"}
            </span>
          </div>
        )}
      </div>

      <div className="ffx-source-grid" role="radiogroup" aria-label="Available dataset sources">
        {sources.map((source) => {
          const Icon = sourceIcon(source.id);
          const isSelected = source.id === selectedId;
          const isDisabled = disabled || !source.available;
          const reasonId = `ffx-source-reason-${source.id}`;

          return (
            <button
              key={source.id}
              type="button"
              role="radio"
              aria-checked={isSelected}
              aria-disabled={isDisabled || undefined}
              aria-describedby={!source.available ? reasonId : undefined}
              disabled={isDisabled}
              className="ffx-source-option"
              data-source-id={source.id}
              onClick={() => {
                if (source.available && !disabled) onSelect(source.id);
              }}
            >
              <div className="ffx-source-head">
                <span className="ffx-source-label">
                  <Icon
                    size={14}
                    aria-hidden="true"
                    style={{ marginRight: 6, verticalAlign: "-2px" }}
                  />
                  {source.label}
                </span>
                {!source.available ? (
                  <span className="ffx-badge ffx-badge-warning">Unavailable</span>
                ) : source.isSynthetic ? (
                  <span className="ffx-badge ffx-badge-neutral">Synthetic</span>
                ) : (
                  <span className="ffx-badge">Ready</span>
                )}
              </div>
              <p className="ffx-source-desc">{source.description}</p>
              {!source.available && source.unavailableReason && (
                <p id={reasonId} className="ffx-source-desc" style={{ color: "var(--ffx-warning)" }}>
                  {source.unavailableReason}
                </p>
              )}
            </button>
          );
        })}
      </div>

      {unavailableSources.length > 0 && (
        <p className="ffx-muted" style={{ margin: "12px 0 0" }}>
          {unavailableSources.map((s) => s.label).join(", ")} preview is read-only until the
          corresponding backend ingestion endpoint is deployed.
        </p>
      )}
    </section>
  );
}
