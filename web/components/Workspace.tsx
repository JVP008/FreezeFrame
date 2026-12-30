"use client";

import { useEffect, useRef, useState } from "react";
import { FileUp, Moon, Sun, ScanLine, Store, Timer, FileSpreadsheet, X, RotateCcw } from "lucide-react";
import { message, upload, sampleRun, type Run } from "../lib/case";
import { Investigation } from "./Investigation";
import { Simulator } from "./Simulator";
import { MerchantCheck } from "./MerchantCheck";

const sections = [
  { label: "Investigation", icon: ScanLine },
  { label: "Merchant check", icon: Store },
  { label: "Hold simulator", icon: Timer },
];

export function Workspace({ relay, merchant }: { relay: string; merchant: string }) {
  const [tab, setTab] = useState(0);
  const [ready, setReady] = useState(false);
  const [dark, setDark] = useState(false);
  const [run, setRun] = useState<Run>();
  const [sample, setSample] = useState(true);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const seq = useRef(0);
  async function load(file?: File) {
    const task = ++seq.current;
    setBusy(true);
    setError("");
    try {
      const next = await (file ? upload(file) : sampleRun("transfers.csv", relay));
      if (task !== seq.current) return;
      setRun(next);
      setSample(!file);
      if (file) setTab(0);
    } catch (e) {
      if (task === seq.current) setError(message(e));
    } finally {
      if (task === seq.current) setBusy(false);
    }
  }
  useEffect(() => {
    setReady(true);
    setDark(document.documentElement.dataset.theme === "dark");
    void load();
  }, [relay]);
  function switchTheme() {
    const name = dark ? "light" : "dark";
    document.documentElement.dataset.theme = name;
    setDark(!dark);
    try {
      localStorage.setItem("ff-theme", name);
    } catch {
      /* optional preference */
    }
  }
  return (
    <div className="ff">
      <header className="ff-top">
        <div className="ff-wrap ff-header">
          <a className="ff-brand" href="/">
            <span aria-hidden="true" />
            FreezeFrame
          </a>
          <nav aria-label="Investigation tools">
            {sections.map(({ label, icon: Icon }, i) => (
              <button
                disabled={!ready}
                key={label}
                aria-current={tab === i ? "page" : undefined}
                onClick={() => setTab(i)}
              >
                <Icon size={17} />
                {label}
              </button>
            ))}
          </nav>
          <div className="ff-actions">
            <button className="icon" onClick={switchTheme} aria-label="Toggle theme">
              {dark ? <Sun /> : <Moon />}
            </button>
            <input
              hidden
              type="file"
              accept=".csv,text/csv"
              aria-label="Transaction CSV"
              ref={input}
              onChange={(e) => {
                const file = e.currentTarget.files?.[0];
                if (file) void load(file);
                e.currentTarget.value = "";
              }}
            />
            <button
              disabled={busy}
              className="primary"
              onClick={() => input.current?.click()}
              title="Synthetic INR transactions · CSV up to 10 MiB"
            >
              <FileUp /> {busy ? "Loading…" : "Upload CSV"}
            </button>
          </div>
        </div>
      </header>
      <main className="ff-wrap">
        {error && (
          <div className="notice error" role="alert">
            <span>
              {error} {run && "Your current investigation is unchanged."}
            </span>
            {run ? (
              <button className="icon" aria-label="Dismiss error" onClick={() => setError("")}>
                <X />
              </button>
            ) : (
              <button onClick={() => load()}>Retry sample</button>
            )}
          </div>
        )}
        <div hidden={tab !== 0}>
          {run ? (
            <Investigation
              key={run.run_id}
              run={run}
              sample={sample}
              dark={dark}
              active={tab === 0}
              reset={() => load()}
            />
          ) : (
            <div className="blank">
              <FileSpreadsheet />
              {busy
                ? "Opening the synthetic example…"
                : "Start FastAPI and retry, or upload a synthetic CSV."}
            </div>
          )}
        </div>
        {tab === 1 && <MerchantCheck merchant={merchant} relay={relay} />}
        {tab === 2 && <Simulator />}
        <footer className="ff-foot">
          <span>FreezeFrame &nbsp; / &nbsp; Local prototype · Synthetic data only</span>
          {!sample && tab === 0 && (
            <button onClick={() => load()}>
              <RotateCcw /> Return to sample
            </button>
          )}
          <span>All times UTC</span>
        </footer>
      </main>
    </div>
  );
}
