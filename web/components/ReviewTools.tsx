import { useEffect, useRef, useState } from "react";
import { hostedDemo } from "../lib/extended-api";
import { createPortal } from "react-dom";
import { Check, ClipboardPenLine, Download, Printer, X } from "lucide-react";
import {
  casePath,
  explain,
  message,
  money,
  post,
  query,
  request,
  type Report,
  type Review,
  type Snapshot,
} from "../lib/case";

const saved = new Map<string, Review>();
const decisions = ["Needs context", "Escalate for review", "Dismiss"];

function Printable({ report }: { report: Report }) {
  const { case: c, review } = report;
  return (
    <article className="ff-report">
      <b>FreezeFrame / Investigation report</b>
      <h1>{c.anchor_accounts.join(" → ")}</h1>
      <p>
        {c.run_id} · {c.case_id} · {c.source_name}
      </p>
      <p>
        Cutoff {c.as_of} · First alert {c.first_alert_at}
      </p>
      <p>
        Requested {c.requested_method} · Applied {c.method} · {c.model_version}
      </p>
      <h2>{review?.decision || "Awaiting review"}</h2>
      {review && (
        <>
          <p>{review.reason}</p>
          <p>
            {review.review_id} · {review.recorded_at}
          </p>
        </>
      )}
      <h2>First alert</h2>
      {c.first_reasons.map((r, i) => (
        <p key={i}>{explain(r)}</p>
      ))}
      {c.later_reasons.length > 0 && (
        <>
          <h2>Later evidence</h2>
          {c.later_reasons.map((r, i) => (
            <p key={i}>{explain(r)}</p>
          ))}
        </>
      )}
      <table>
        <thead>
          <tr>
            <th>ID</th>
            <th>Route</th>
            <th>Amount</th>
            <th>Sent · UTC</th>
            <th>Visible · UTC</th>
          </tr>
        </thead>
        <tbody>
          {c.transfers.map((t) => (
            <tr key={t.transfer_id}>
              <td>{t.transfer_id}</td>
              <td>
                {t.sender_id} → {t.receiver_id}
              </td>
              <td>{money(t.amount_paise)}</td>
              <td>{t.occurred_at}</td>
              <td>{c.later_evidence_visible_from[t.transfer_id] || t.available_at}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h2>Limitations and provenance</h2>
      {[...c.warnings, ...report.assumptions].map((s, i) => (
        <p key={i}>{s}</p>
      ))}
      <p>Source SHA-256 · {c.file_sha256}</p>
    </article>
  );
}

export function ReviewTools({ data }: { data: Snapshot }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const scope = JSON.stringify([
    data.run_id,
    data.case_id,
    data.as_of,
    data.requested_method,
    data.model_version,
  ]);
  const [review, setReview] = useState(() => saved.get(scope));
  const [decision, setDecision] = useState(review?.decision || decisions[0]);
  const [reason, setReason] = useState(review?.reason || "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [print, setPrint] = useState<Report>();
  const controller = useRef<AbortController | null>(null);
  const url = casePath(data.run_id, data.case_id);
  useEffect(() => () => controller.current?.abort(), []);
  useEffect(() => {
    if (!print) return;
    const id = requestAnimationFrame(() => {
      window.print();
      setPrint(undefined);
    });
    return () => cancelAnimationFrame(id);
  }, [print]);

  async function act(action: "save" | "json" | "print") {
    const task = new AbortController();
    controller.current = task;
    setBusy(true);
    setError("");
    try {
      if (action === "save") {
        const entry = await post<Review>(
          url + "/reviews",
          { decision, reason: reason.trim(), as_of: data.as_of, method: data.requested_method },
          task.signal,
        );
        if (task.signal.aborted) return;
        saved.set(scope, entry);
        setReview(entry);
        dialog.current?.close();
      } else {
        const params = query(data.as_of, data.requested_method);
        if (review) params.set("review_id", review.review_id);
        const report = await request<Report>(url + "/report?" + params, { signal: task.signal });
        if (task.signal.aborted) return;
        if (action === "print") setPrint(report);
        else {
          const link = document.createElement("a");
          link.href = URL.createObjectURL(
            new Blob([JSON.stringify(report, null, 2)], { type: "application/json" }),
          );
          link.download = "FreezeFrame-" + data.run_id + "-" + data.as_of.replaceAll(":", "-") + ".json";
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href), 1000);
        }
      }
    } catch (e) {
      if (!task.signal.aborted) setError(message(e));
    } finally {
      if (!task.signal.aborted) setBusy(false);
    }
  }
  return (
    <div className="review-tools">
      {review && (
        <div className="saved" role="status">
          <Check /> Saved · {review.decision}
        </div>
      )}
      {error && !dialog.current?.open && <p role="alert">{error}</p>}
      <button
        className="primary"
        disabled={busy}
        onClick={() => {
          setError("");
          dialog.current?.showModal();
        }}
      >
        <ClipboardPenLine />
        {review ? "Update review" : "Review case"}
      </button>
      <div className="line">
        <button className="secondary" disabled={busy} onClick={() => act("json")}>
          <Download />
          Export JSON
        </button>
        <button className="secondary" disabled={busy} onClick={() => act("print")}>
          <Printer />
          Print / PDF
        </button>
      </div>
      <dialog ref={dialog} aria-label="Case review" onClose={() => setError("")}>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (reason.trim()) void act("save");
          }}
        >
          <div className="line">
            <h2>Review case</h2>
            <button
              type="button"
              className="icon"
              aria-label="Close"
              onClick={() => dialog.current?.close()}
            >
              <X />
            </button>
          </div>
          <p>
            {data.anchor_accounts.join(" → ")} · {data.as_of} · {data.method}
          </p>
          <label>
            Decision
            <select value={decision} onChange={(e) => setDecision(e.target.value)}>
              {decisions.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </label>
          <label>
            Reason
            <textarea
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              maxLength={2000}
              required
              rows={4}
              placeholder="What evidence supports this decision?"
            />
          </label>
          <p>{hostedDemo
            ? "Public demo. Saved notes are stored on the server. Use fictional details only."
            : "Saved for this case, cutoff and ranking method only."}</p>
          {error && <p role="alert">{error}</p>}
          <button type="submit" className="primary" disabled={busy || !reason.trim()}>
            <Check />
            Save review
          </button>
        </form>
      </dialog>
      {print && createPortal(<Printable report={print} />, document.body)}
    </div>
  );
}
