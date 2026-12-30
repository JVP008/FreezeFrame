import { useEffect, useState } from "react";
import { ArrowRight, Clock3, RotateCcw, ShieldCheck } from "lucide-react";
import { clock, message, money, post, type Scenario, type Replay } from "../lib/case";

const minutes = Array.from({ length: 10 }, (_, i) => "09:" + String(i + 4).padStart(2, "0"));
const stamp = (t: string) => "2026-01-01T" + t + ":00Z";

function ScenarioCard({ item, label }: { item: Scenario; label: string }) {
  const balance = item.balances_paise.B;
  return (
    <article className="panel scenario">
      <div className="line">
        <h2>{label} hold</h2>
        <b>
          <Clock3 />
          {clock(item.hold_at)} UTC
        </b>
      </div>
      <small>Remaining in B</small>
      <strong className="big">{money(balance)}</strong>
      <div className="bars" aria-hidden="true">
        <i style={{ width: item.disputed_paise / 9000 + "%" }} />
        <i style={{ width: item.legitimate_paise / 9000 + "%" }} />
      </div>
      <div className="line">
        <span className="dot">Disputed estimate</span>
        <b>{money(item.disputed_paise)}</b>
      </div>
      <div className="line">
        <span className="dot legit">Legitimate estimate</span>
        <b>{money(item.legitimate_paise)}</b>
      </div>
      <div className="line">
        <span>Disputed range</span>
        <b>{item.bounds_paise.map(money).join(" – ")}</b>
      </div>
      <h3>Payments after the complaint</h3>
      {item.history.slice(5).map((t) => (
        <div key={t.transfer_id} className="line movement">
          <b>{t.transfer_id}</b>
          <span>{clock(t.occurred_at)}</span>
          <span>{money(t.amount_paise)}</span>
          <span className={t.skipped_reason ? "skip" : "ok"}>
            {t.skipped_reason === "outgoing_hold"
              ? "Blocked by hold"
              : t.skipped_reason
                ? "Insufficient funds"
                : "Sent"}
          </span>
        </div>
      ))}
      <details>
        <summary>Final balances · {money(item.total_paise)} total</summary>
        {Object.entries(item.balances_paise).map(([name, value]) => (
          <div className="line" key={name}>
            <span>{name === "X" ? "X · External exit" : name}</span>
            <b>{money(value)}</b>
          </div>
        ))}
      </details>
    </article>
  );
}

export function Simulator() {
  const [early, setEarly] = useState("09:05");
  const [late, setLate] = useState("09:09");
  const [amount, setAmount] = useState("6000");
  const [retry, setRetry] = useState(0);
  const [state, setState] = useState<{ key: string; data?: Replay; error?: string }>();
  const paise = Math.round(Number(amount) * 100);
  const valid = /^\d+(\.\d{1,2})?$/.test(amount) && paise >= 600000 && paise <= 900000;
  const key = JSON.stringify([early, late, paise, retry]);
  const result = state?.key === key ? state : undefined;
  useEffect(() => {
    if (!valid) return;
    const task = new AbortController();
    const tick = setTimeout(() => {
      post<Replay>(
        "/replay",
        { onward_amount_paise: paise, hold_times: [stamp(early), stamp(late)] },
        task.signal,
      )
        .then((data) => {
          if (!task.signal.aborted) setState({ key, data });
        })
        .catch((e) => {
          if (!task.signal.aborted) setState({ key, error: message(e) });
        });
    }, 100);
    return () => {
      task.abort();
      clearTimeout(tick);
    };
  }, [key, early, late, paise, valid]);

  const data = result?.data;
  return (
    <>
      <div className="ff-heading">
        <div>
          <h1>Hold simulator</h1>
          <p>Separate fictional ledger · 01 Jan 2026 · No real hold or recovery</p>
        </div>
        <button
          className="secondary"
          onClick={() => {
            setAmount("6000");
            setEarly("09:05");
            setLate("09:09");
            setRetry((r) => r + 1);
          }}
        >
          <RotateCcw /> Reset example
        </button>
      </div>
      <section className="panel sim-controls">
        <div>
          <div className="line">
            <label htmlFor="t06">T06 · B → C at 09:08</label>
            <label className="rupees">
              ₹{" "}
              <input
                id="t06"
                inputMode="decimal"
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
              />
            </label>
          </div>
          <input
            type="range"
            aria-label="Onward amount in rupees"
            min={6000}
            max={9000}
            step={1}
            value={valid ? +amount : 6000}
            onChange={(e) => setAmount(e.target.value)}
            style={{ backgroundSize: (valid ? (+amount - 6000) / 30 : 0) + "% 100%" }}
          />
          <div className="line">
            <span>₹6,000</span>
            <span>₹9,000</span>
          </div>
        </div>
        <label>
          Earlier hold · UTC
          <select value={early} onChange={(e) => setEarly(e.target.value)}>
            {minutes
              .filter((m) => m < late)
              .map((m) => (
                <option key={m}>{m}</option>
              ))}
          </select>
        </label>
        <label>
          Later hold · UTC
          <select value={late} onChange={(e) => setLate(e.target.value)}>
            {minutes
              .filter((m) => m > early)
              .map((m) => (
                <option key={m}>{m}</option>
              ))}
          </select>
        </label>
      </section>
      {!valid ? (
        <p role="alert">Enter ₹6,000 to ₹9,000 with up to two decimal places.</p>
      ) : result?.error ? (
        <div className="notice error" role="alert">
          {result.error}
          <button onClick={() => setRetry((r) => r + 1)}>Retry</button>
        </div>
      ) : !data ? (
        <div className="blank">Calculating both scenarios…</div>
      ) : !data.available ? (
        <div className="notice" role="status">
          Estimate unavailable. {data.reason}
        </div>
      ) : (
        <>
          <div className="impact" role="status">
            <ShieldCheck />
            <div>
              <b>
                {money(data.disputed_difference_paise)} more disputed funds estimated in B with the
                earlier hold
              </b>
              <span>
                {money(data.legitimate_difference_paise)} more legitimate funds would also be affected.
              </span>
            </div>
          </div>
          <div className="compare">
            <ScenarioCard item={data.scenarios[0]} label="Earlier" />
            <ScenarioCard item={data.scenarios[1]} label="Later" />
          </div>
          <div className="panel assumptions">
            <h2>How to read the comparison</h2>
            <p>
              Four disputed deposits total ₹10,000. A started with ₹2,000 of legitimate money, so
              proportional mixing assigns 5/6 of B’s balance to the dispute. The range shows what other
              allocations could imply.
            </p>
            <p>
              Complaint at 09:04 <ArrowRight /> automatic relay alert at 09:08. An earlier hold would
              require acting on the complaint. B can receive money but cannot send at or after the hold
              time.
            </p>
            <p>{data.assumptions.join(" ")}</p>
          </div>
        </>
      )}
    </>
  );
}
