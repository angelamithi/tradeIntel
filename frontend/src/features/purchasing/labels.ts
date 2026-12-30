import type { Schemas } from "@/services/api";

type Tone = "good" | "warn" | "bad" | "plain";
export const ORDER: Record<Schemas["OrderRow"]["status"], [string, Tone]> = {
  draft: ["Draft", "plain"],
  pending: ["Waits for approval", "warn"],
  approved: ["Approved", "good"],
  confirmed: ["Confirmed by supplier", "good"],
  partially_received: ["Partly received", "warn"],
  received: ["Received", "good"],
  closed: ["Closed", "plain"],
  cancelled: ["Cancelled", "bad"],
};
export const REQUEST: Record<Schemas["RequisitionOut"]["status"], [string, Tone]> = {
  submitted: ["Waits for a decision", "warn"],
  approved: ["Approved", "good"],
  rejected: ["Rejected", "bad"],
  ordered: ["Ordered", "plain"],
  cancelled: ["Cancelled", "plain"],
};
export const EVENTS: Record<string, string> = {
  created: "Created",
  changed: "Changed",
  submitted: "Sent for approval",
  returned: "Sent back",
  approved: "Approved",
  amended: "Opened for changes",
  confirmed: "Confirmed by the supplier",
  closed: "Closed",
  cancelled: "Cancelled",
};
export const PAYMENTS: Record<string, string> = {
  deposit: "Deposit",
  balance: "Payment",
  refund: "Refund",
  credit: "Credit note",
  reversal: "Correction",
};
export const today = () => new Date().toLocaleDateString("en-CA");
export const DECIMAL = "\\d{1,12}(\\.\\d{1,4})?";
