import type sample from "../../contracts/case.json";

export type Snapshot = typeof sample;
export type Transfer = Snapshot["transfers"][number];
export const api = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
export const amount = (t: Transfer) => new Intl.NumberFormat("en-IN", {
  style: "currency", currency: t.currency, minimumFractionDigits: 0,
}).format(t.amount_paise / 100);
export const time = (iso: string) => new Date(iso).toISOString().slice(11,16) + " UTC";
