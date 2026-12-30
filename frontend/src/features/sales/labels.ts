import { useQuery } from "@tanstack/react-query";
import { useCan, useScope } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";

type Tone = "good" | "warn" | "bad" | "plain";
export const link = "font-semibold text-teal underline underline-offset-3";

export const SALE: Record<Schemas["SalesOrderRow"]["status"], [string, Tone]> = {
  draft: ["Draft", "plain"],
  submitted: ["Waits for approval", "warn"],
  confirmed: ["Confirmed", "good"],
  completed: ["Finished", "plain"],
  cancelled: ["Cancelled", "bad"],
};
export const QUOTE: Record<Schemas["QuotationRow"]["status"], [string, Tone]> = {
  draft: ["Draft", "plain"],
  sent: ["With the customer", "warn"],
  ordered: ["Ordered", "good"],
  declined: ["Declined", "bad"],
  cancelled: ["Cancelled", "plain"],
};
export const DELIVERY: Record<Schemas["DeliveryRow"]["status"], [string, Tone]> = {
  picking: ["Being picked", "warn"],
  packed: ["Packed", "warn"],
  dispatched: ["On the way", "warn"],
  delivered: ["Delivered", "good"],
  cancelled: ["Cancelled", "plain"],
};
export const CREDIT: Record<Schemas["CreditNoteRow"]["status"], [string, Tone]> = {
  submitted: ["Waits for approval", "warn"],
  issued: ["Issued", "good"],
  rejected: ["Rejected", "bad"],
};
/** Why an order needs somebody else. */
export const REASONS: Record<string, string> = {
  on_hold: "Deliveries to this customer are stopped",
  overdue: "The customer has overdue invoices",
  credit_limit: "The order goes beyond the customer's credit limit",
  discount: "The price is lower than a salesperson may give",
  price: "A product is not on the customer's price list",
};
export const METHODS: Record<Schemas["CustomerPaymentIn"]["method"], string> = {
  mpesa: "M-Pesa",
  cash: "Cash",
  bank: "Bank transfer",
  cheque: "Cheque",
  other: "Other",
};
export const LINES: Record<Schemas["StatementLine"]["kind"], string> = {
  invoice: "Invoice",
  credit_note: "Credit note",
  payment: "Payment",
  reversal: "Payment reversed",
  refund: "Paid back",
};

export const isMore = (value: string) => Number(value) > 0;

export function usePriceLists() {
  const scope = useScope();
  return useQuery({ queryKey: scope("price-lists"), queryFn: () => call(api.GET("/api/v1/price-lists")) });
}

export function useAccount(customerId: string) {
  const scope = useScope();
  const can = useCan();
  return useQuery({
    queryKey: scope("account", customerId),
    queryFn: () =>
      call(api.GET("/api/v1/customers/{customer_id}/account", { params: { path: { customer_id: customerId } } })),
    enabled: !!customerId && can("sale:read"),
  });
}
