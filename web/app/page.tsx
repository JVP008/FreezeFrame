"use client";
import {useEffect, useState} from "react";
import {Network} from "../components/Network";
import {api, amount, time, type Snapshot} from "../lib/case";

export default function Home() {
  const [data, setData] = useState<Snapshot>();
  const [selected, choose] = useState("T06");
  const [failed, fail] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    fetch(api + "/api/v1/runs/demo/cases/case-01", {signal: controller.signal})
      .then(r => { if (!r.ok) throw Error(); return r.json(); })
      .then(setData).catch(() => {if (!controller.signal.aborted) fail(true);});
    return () => controller.abort();
  }, []);
  if (failed) return <main role="alert">Cannot load the sample. Check FastAPI at {api} and refresh.</main>;
  if (!data) return <main>Loading transfers…</main>;
  const current = data.transfers.find(t => t.transfer_id === selected);
  return <main>
    <header><strong>FreezeFrame</strong><span>{data.source}</span></header>
    <h1>Transfer explorer</h1>
    <p>01 Jan 2026 · {time(data.as_of)} · {data.nodes.length} accounts · {data.transfers.length} transfers</p>
    <section>
      <article><h2>Money flow</h2><Network data={data} selected={selected} choose={choose}/>
        <p>{data.reasons.join(" ")} {data.cautions.join(" ")}</p></article>
      <article><h2>Transfers</h2>
        {data.transfers.map(t => <button key={t.transfer_id} aria-pressed={selected===t.transfer_id}
          onClick={() => choose(t.transfer_id)}>
          <span>{t.transfer_id}</span> {t.sender_id} → {t.receiver_id} <b>{amount(t)}</b>
        </button>)}
        {current && <output>{selected} · {current.sender_id} → {current.receiver_id} · {amount(current)} · {time(current.occurred_at)}</output>}
      </article>
    </section>
  </main>;
}
