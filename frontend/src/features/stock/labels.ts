import { useQuery } from "@tanstack/react-query";
import { useCan, useScope } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";

type Tone = "good" | "warn" | "bad" | "plain";
export type Warehouse = Schemas["WarehouseOut"];

export const ADJUSTMENTS: Record<Schemas["AdjustmentIn"]["kind"], string> = {
  damage: "Damaged",
  loss: "Lost or stolen",
  supplier_return: "Sent back to the supplier",
  internal_use: "Used by ourselves",
  found: "Found, more than the books say",
  opening: "Opening stock",
};
export const DECISIONS: Record<Schemas["AdjustmentOut"]["status"], [string, Tone]> = {
  submitted: ["Waits for approval", "warn"],
  approved: ["Approved", "good"],
  rejected: ["Rejected", "bad"],
  cancelled: ["Withdrawn", "plain"],
};
export const TRANSFERS: Record<Schemas["TransferRow"]["status"], [string, Tone]> = {
  requested: ["To be sent", "warn"],
  in_transit: ["On the way", "warn"],
  received: ["Finished", "good"],
  cancelled: ["Cancelled", "plain"],
};
export const COUNTS: Record<Schemas["StocktakeRow"]["status"], [string, Tone]> = {
  counting: ["Being counted", "warn"],
  submitted: ["Waits for approval", "warn"],
  approved: ["Approved", "good"],
  cancelled: ["Cancelled", "plain"],
};
export const MOVEMENTS: Record<string, string> = {
  ...ADJUSTMENTS,
  receipt: "Received",
  receipt_void: "Receipt voided",
  revaluation: "Cost corrected",
  move: "Moved",
  transfer: "Transfer",
  transfer_loss: "Lost on the way",
  count: "Difference found in a count",
  sale: "Sold",
  customer_return: "Came back from a customer",
};
export const COST_STATUS: Record<string, [string, Tone]> = {
  missing: ["No exchange rate, counted as zero", "bad"],
  provisional: ["Until the landed cost is approved", "warn"],
  final: ["Final", "good"],
};
/** What the check of the books compares. */
export const PROBLEMS: Record<string, string> = {
  ledger_quantity: "Quantity differs from the movements",
  ledger_value: "Value differs from the movements",
  places: "Quantity differs from the sum of all bins",
  fifo_quantity: "Quantity differs from the batches",
  fifo_value: "Value differs from the batches",
  bin: "A bin differs from its movements",
  reserved: "Reserved quantity differs from the reservations and orders",
};

export function useWarehouses() {
  const scope = useScope();
  return useQuery({ queryKey: scope("warehouses"), queryFn: () => call(api.GET("/api/v1/warehouses")) });
}

/** Open warehouses in which the person may do this. */
export function useMyWarehouses(permission: string): Warehouse[] {
  const can = useCan();
  return (useWarehouses().data ?? []).filter((w) => w.is_active && can(permission, w.branch_id));
}
