import { useEffect, useState } from "react";
import { ArrowRight, ReceiptText, ShieldQuestion } from "lucide-react";
import { casePath, explain, message, query, request, sampleRun, type Queue } from "../lib/case";

export function MerchantCheck({ relay, merchant }: { relay: string; merchant: string }) {
  const [queues, setQueues] = useState<Queue[]>([]);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [fast, setFast] = useState(false);
  useEffect(() => {
    const task = new AbortController();
    // One synthetic seller payout changes the control from one stage to two.
    const payout = "M08,SETTLEMENT-01,SELLER-01,2026-01-01T09:08:00Z,720000,INR,2026-01-01T09:08:00Z";
    const inputs = [
      ["transfers.csv", relay],
      ["merchant.csv", merchant],
      ["merchant-payout.csv", merchant.trimEnd() + "\n" + payout + "\n"],
    ];
    const params = query("2026-01-01T09:08:00Z", "rules");
    Promise.all(
      inputs.map(async ([name, csv]) => {
        const run = await sampleRun(name, csv);
        return request<Queue>(casePath(run.run_id) + "?" + params, { signal: task.signal });
      }),
    )
      .then((results) => {
        if (!task.signal.aborted) setQueues(results);
      })
      .catch((err) => {
        if (!task.signal.aborted) setError(message(err));
      });
    return () => task.abort();
  }, [merchant, relay, attempt]);

  function card(title: string, senders: number, route: string[], queue: Queue) {
    return (
      <article className="panel scenario">
        <div className="line">
          <h2>{title}</h2>
          <span className={"tag " + (queue.total ? "alert-tag" : "")}>
            {queue.total ? queue.total + " flagged" : "No alert"}
          </span>
        </div>
        <div className="trail">
          {route.map((s, i) => (
            <div key={s}>
              {i > 0 && <ArrowRight />}
              <b>{s}</b>
            </div>
          ))}
        </div>
        <div className="line">
          <span>Senders</span>
          <b>{senders}</b>
        </div>
        <div className="line">
          <span>Flagged</span>
          <b>{queue.total}</b>
        </div>
        <h3>Why</h3>
        {queue.cases.map((c) => (
          <div key={c.case_id}>
            {c.first_reasons.map((s) => (
              <p key={s}>{explain(s)}</p>
            ))}
          </div>
        ))}
        {!queue.total && (
          <p>Just one payout from the shop. Not flagged.</p>
        )}
        <small>{queue.warnings.join(" ")}</small>
      </article>
    );
  }
  return (
    <>
      <div className="ff-heading">
        <div>
          <h1>Merchant check</h1>
          <p>Does a normal shop look like fraud? Same rules at 09:08 UTC.</p>
        </div>
      </div>
      <section className="panel merchant-toggle">
        <ReceiptText />
        <div>
          <b>Add a shop payout</b>
          <p>
            Send ₹7,200 to a seller at 09:08 and see if the rule flags a normal shop.
          </p>
        </div>
        <button
          role="switch"
          aria-label="Add a shop payout"
          aria-checked={fast}
          onClick={() => setFast((f) => !f)}
        >
          <span />
        </button>
      </section>
      {error ? (
        <div role="alert" className="notice">
          {error}
          <button
            onClick={() => {
              setError("");
              setAttempt((a) => a + 1);
            }}
          >
            Retry
          </button>
        </div>
      ) : !queues.length ? (
        <div className="blank">Comparing both examples…</div>
      ) : (
        <>
          <div className="compare">
            {card("Suspicious chain", 4, ["4 payers", "A", "B", "C"], queues[0])}
            {card(
              "Normal shop",
              6,
              fast ? ["6 buyers", "Shop", "Payout", "Seller"] : ["6 buyers", "Shop", "Payout"],
              queues[fast ? 2 : 1],
            )}
          </div>
          <div className="impact" role="status">
            <ShieldQuestion />
            <div>
              <b>
                {fast && queues[2].total
                  ? "Even a normal shop got flagged."
                  : "Lots of buyers alone doesn’t mean fraud."}
              </b>
              <span>
                Check invoices and payout schedule before freezing an account.
              </span>
            </div>
          </div>
        </>
      )}
    </>
  );
}
