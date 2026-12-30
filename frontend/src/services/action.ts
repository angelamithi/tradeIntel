import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { useScope } from "@/security/session";

/** Everything that can change when goods, orders, shipments, sales or their costs change. */
const SUPPLY = [
  "orders",
  "order",
  "requisitions",
  "receipts",
  "shipments",
  "shipment",
  "costs",
  "costing",
  "landed",
  "dashboard",
  "stock",
  "movements",
  "reservations",
  "adjustments",
  "transfers",
  "counts",
  "warehouses",
  "unbooked",
  "sales-orders",
  "sales-order",
  "quotations",
  "quotation",
  "deliveries",
  "delivery",
  "to-pick",
  "invoices",
  "invoice",
  "credit-notes",
  "customer-payments",
  "receivables",
  "account",
  "statement",
  "price-lists",
  "prices",
  "sales-settings",
  "sales-tax-rates",
  "customer",
  "books",
  "accounts",
  "expenses",
  "payables",
  "disbursements",
  "customer-refunds",
  "payment-notices",
  "payment-connections",
  "fiscal-connection",
  "fiscal-submissions",
  "bank-lines",
  "bank-position",
  "journal-entries",
  "journals",
  "months",
  "ledger",
  "controls",
  "report-profit",
  "report-balance",
  "report-cash",
  "report-tax",
  "report-trial",
  "replenishment",
];

/** A command that says what happened and refreshes what it may have changed. */
export function useAction<V, R>(
  run: (input: V) => Promise<R>,
  done: string,
  after?: (result: R) => void,
  keys = SUPPLY,
) {
  const client = useQueryClient();
  const scope = useScope();
  return useMutation({
    mutationFn: run,
    onSuccess: async (result) => {
      await Promise.all(keys.map((k) => client.invalidateQueries({ queryKey: scope(k) })));
      if (done) toast.success(done);
      after?.(result);
    },
  });
}
