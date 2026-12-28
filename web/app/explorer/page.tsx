"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Network } from "../../components/Network";
import { api, amount, time, type Snapshot } from "../../lib/case";

export default function ExplorerPage() {
  const [data, setData] = useState<Snapshot>();
  const [selected, choose] = useState("T06");
  const [failed, fail] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    fetch(api + "/api/v1/runs/demo/cases/case-01", { signal: controller.signal })
      .then((r) => {
        if (!r.ok) throw Error();
        return r.json();
      })
      .then(setData)
      .catch(() => {
        if (!controller.signal.aborted) fail(true);
      });
    return () => controller.abort();
  }, []);

  if (failed) {
    return (
      <main className="explorer-shell" role="alert">
        <div className="explorer-state">
          <Link href="/" className="explorer-back">
            ← Back to showcase
          </Link>
          <h1 className="explorer-title">Cannot load the sample</h1>
          <p className="explorer-meta">
            Check FastAPI at <code>{api}</code> and refresh this page.
          </p>
        </div>
      </main>
    );
  }

  if (!data) {
    return (
      <main className="explorer-shell">
        <div className="explorer-state">
          <p className="explorer-meta">Loading transfers…</p>
        </div>
      </main>
    );
  }

  const current = data.transfers.find((t) => t.transfer_id === selected);

  return (
    <main className="explorer-shell">
      <header className="explorer-header">
        <div className="explorer-brand-group">
          <Link href="/" className="explorer-back">
            ← Showcase
          </Link>
          <strong className="explorer-brand">FreezeFrame</strong>
        </div>
        <span className="explorer-source">{data.source}</span>
      </header>

      <div className="explorer-heading">
        <h1 className="explorer-title">Transfer explorer</h1>
        <p className="explorer-meta">
          01 Jan 2026 · {time(data.as_of)} · {data.nodes.length} accounts · {data.transfers.length}{" "}
          transfers
        </p>
      </div>

      <section className="explorer-grid">
        <article className="explorer-card">
          <h2 className="explorer-card-title">Money flow</h2>
          <Network data={data} selected={selected} choose={choose} />
          <p className="explorer-notes">
            {data.reasons.join(" ")} {data.cautions.join(" ")}
          </p>
        </article>

        <article className="explorer-card">
          <h2 className="explorer-card-title">Transfers</h2>
          <div className="explorer-list">
            {data.transfers.map((t) => (
              <button
                key={t.transfer_id}
                type="button"
                className="explorer-row"
                aria-pressed={selected === t.transfer_id}
                onClick={() => choose(t.transfer_id)}
              >
                <span className="explorer-row-id">{t.transfer_id}</span>
                <span className="explorer-row-route">
                  {t.sender_id} → {t.receiver_id}
                </span>
                <b className="explorer-row-amt">{amount(t)}</b>
              </button>
            ))}
          </div>
          {current && (
            <output className="explorer-output">
              {selected} · {current.sender_id} → {current.receiver_id} · {amount(current)} ·{" "}
              {time(current.occurred_at)}
            </output>
          )}
        </article>
      </section>
    </main>
  );
}
