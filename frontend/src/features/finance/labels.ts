import { useQuery } from "@tanstack/react-query";
import { useScope } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";

type Tone = "good" | "warn" | "bad" | "plain";
export const link = "font-semibold text-teal underline underline-offset-3";
export const MONEY = "\\d{1,14}(\\.\\d{1,2})?";

export const DECISION: Record<Schemas["ExpenseOut"]["status"], [string, Tone]> = {
  submitted: ["Waits for approval", "warn"],
  approved: ["Approved", "good"],
  rejected: ["Rejected", "bad"],
  voided: ["Cancelled", "plain"],
};
export const TYPES: Record<Schemas["LedgerAccountOut"]["type"], string> = {
  asset: "What we own",
  liability: "What we owe",
  equity: "Owners",
  income: "Income",
  cost_of_sales: "Cost of goods",
  expense: "Running costs",
  other: "Other results",
};
/** Why a record is not in the books yet, or why a reported payment waits for a person. */
export const PROBLEMS: Record<string, string> = {
  exchange_rate_missing: "No exchange rate for that day",
  unknown_reference: "The payer named no invoice or order of ours",
  other_currency: "Another currency",
  duplicate_payment: "This code was already recorded by hand",
  not_a_member: "The person who made the connection has left",
  permission_denied: "The person who made the connection may no longer record payments",
  codes_missing: "Codes are missing",
  invoice_not_accepted: "The invoice has to be accepted first",
  sandbox_refusal: "Refused by the sandbox, as a test",
};
export const problem = (code: string | null) => (code ? (PROBLEMS[code] ?? code.replaceAll("_", " ")) : "");

export const month = (day: string) =>
  new Intl.DateTimeFormat("en-KE", { month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(day));

export function useBooks() {
  const scope = useScope();
  return useQuery({ queryKey: scope("books"), queryFn: () => call(api.GET("/api/v1/accounting")) });
}

export function useAccounts() {
  const scope = useScope();
  return useQuery({ queryKey: scope("accounts"), queryFn: () => call(api.GET("/api/v1/accounts")) });
}
