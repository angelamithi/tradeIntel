import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { MoneyField } from "@/features/finance/forms";
import { today } from "@/features/purchasing/labels";
import { useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { CustomerPicker } from "./SaleForm";
import { METHODS } from "./labels";

type Method = keyof typeof METHODS;

/** `invoice`: settle this one first. Otherwise the oldest open invoices are settled. */
export function PaymentForm({
  customerId,
  invoice,
  onDone,
}: {
  customerId?: string;
  invoice?: Schemas["InvoiceOut"];
  onDone: (p: Schemas["CustomerPaymentOut"]) => void;
}) {
  const { base_currency: base } = useTenant();
  const [key] = useState(newIdempotencyKey);
  const [customer, setCustomer] = useState(customerId ?? invoice?.customer_id ?? "");
  const [f, setF] = useState({
    amount: invoice?.open ?? "",
    method: "mpesa" as Method,
    reference: "",
    received_on: today(),
    note: "",
    money_account_id: "",
  });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/customer-payments", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            customer_id: customer,
            ...f,
            money_account_id: f.money_account_id || null,
            allocations: invoice
              ? [{ invoice_id: invoice.id, amount: Math.min(Number(f.amount), Number(invoice.open)).toFixed(2) }]
              : null,
          },
        }),
      ),
    "Payment recorded",
    onDone,
  );
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      {!customerId && !invoice && <CustomerPicker value={customer} onChange={setCustomer} />}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={`Amount, ${base}`}>
          <Input
            required
            inputMode="decimal"
            pattern={"\\d{1,14}(\\.\\d{1,2})?"}
            value={f.amount}
            onChange={(e) => setF({ ...f, amount: e.target.value })}
          />
        </Field>
        <Field label="Received on">
          <Input
            type="date"
            required
            max={today()}
            value={f.received_on}
            onChange={(e) => setF({ ...f, received_on: e.target.value })}
          />
        </Field>
        <Field label="Paid by">
          <Select value={f.method} onChange={(e) => setF({ ...f, method: e.target.value as Method })}>
            {Object.entries(METHODS).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        <Field
          label={f.method === "cash" ? "Reference (optional)" : f.method === "mpesa" ? "M-Pesa code" : "Reference"}
          hint="Each reference can be recorded once"
        >
          <Input
            required={f.method !== "cash"}
            maxLength={60}
            autoCapitalize="characters"
            value={f.reference}
            onChange={(e) => setF({ ...f, reference: e.target.value })}
          />
        </Field>
        <MoneyField optional value={f.money_account_id} onChange={(id) => setF({ ...f, money_account_id: id })} />
      </div>
      <Field label="Note (optional)">
        <Input maxLength={200} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Record payment
      </Button>
    </form>
  );
}
