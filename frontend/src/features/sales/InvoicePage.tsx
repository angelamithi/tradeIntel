import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { Paper } from "@/components/Paper";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Textarea } from "@/components/ui/form";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { plain } from "@/features/opportunities/labels";
import { DECIMAL } from "@/features/purchasing/labels";
import { amount, money } from "@/features/research/labels";
import { useCan, useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { PaymentForm } from "./PaymentForm";
import { CreditActions } from "./SalesPage";
import { CREDIT, isMore } from "./labels";
import { papers } from "./papers";
import { Section, Totals } from "./parts";

type Invoice = Schemas["InvoiceOut"];

export default function InvoicePage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("invoice", id),
    queryFn: () => call(api.GET("/api/v1/invoices/{invoice_id}", { params: { path: { invoice_id: id } } })),
  });
  return (
    <>
      <Link to="/sales?tab=invoices" className="mb-3 inline-block text-teal underline underline-offset-3">
        All invoices
      </Link>
      <QueryState query={query}>{query.data && <Detail i={query.data} />}</QueryState>
    </>
  );
}

function Detail({ i }: { i: Invoice }) {
  const can = useCan();
  const [step, setStep] = useState<"pay" | "credit" | "reference">();
  const close = () => setStep(undefined);
  const open = isMore(i.open);
  return (
    <>
      <PageHeader
        title={i.number}
        description={
          <>
            For{" "}
            <Link to={`/customers/${i.customer_id}`} className="text-teal underline underline-offset-3">
              {i.customer_name}
            </Link>
            , issued {formatDate(i.issued_on)}, order{" "}
            <Link to={`/sales/orders/${i.order_id}`} className="text-teal underline underline-offset-3">
              {i.order_number}
            </Link>
          </>
        }
        action={
          <Badge tone={!open ? "good" : i.is_overdue ? "bad" : "warn"}>
            {!open ? "Settled" : i.is_overdue ? "Overdue" : "Open"}
          </Badge>
        }
      />
      <div className="flex flex-wrap gap-3">
        {can("receivable:record") && open && <Button onClick={() => setStep("pay")}>Record payment</Button>}
        <Paper name={i.number} label="PDF" load={papers.invoice(i.id)} />
        {can("invoice:issue") && (
          <>
            <Button variant="secondary" onClick={() => setStep("credit")}>
              Correct with a credit note
            </Button>
            <Button variant="secondary" onClick={() => setStep("reference")}>
              {i.fiscal_reference ? "Change tax reference" : "Enter tax reference"}
            </Button>
          </>
        )}
      </div>
      <dl className="mt-6 grid max-w-3xl gap-x-8 gap-y-2 sm:grid-cols-[12rem_1fr]">
        <dt className="text-muted">Open</dt>
        <dd>
          <strong>{money(i.open, i.currency)}</strong>
          {open && `, due ${formatDate(i.due_on)}`}
        </dd>
        <dt className="text-muted">Tax authority</dt>
        <dd>{i.fiscal_reference ?? "Not sent from here. No reference entered."}</dd>
        {i.cost !== null && (
          <>
            <dt className="text-muted">Gross profit</dt>
            <dd>
              {money((Number(i.net) - Number(i.cost)).toFixed(2), i.currency)} before credit notes, cost{" "}
              {money(i.cost, i.currency)}
            </dd>
          </>
        )}
      </dl>
      <div className="mt-8">
        <DataTable
          caption="Products"
          rows={i.items}
          rowKey={(x) => x.id ?? ""}
          columns={[
            { header: "Product", cell: (x) => <strong className="font-medium">{x.description}</strong> },
            {
              header: "Quantity",
              className: "tabular-nums",
              cell: (x) => (
                <>
                  {amount(x.quantity, x.unit_code)}
                  {isMore(x.base_quantity_credited) && (
                    <span className="block text-sm text-amber">{plain(x.base_quantity_credited)} units credited</span>
                  )}
                </>
              ),
            },
            {
              header: "Price",
              className: "tabular-nums",
              cell: (x) => (
                <>
                  {money(x.unit_price, i.currency)}
                  {Number(x.discount_percent) > 0 && (
                    <span className="block text-sm text-muted">less {plain(x.discount_percent)}%</span>
                  )}
                </>
              ),
            },
            { header: "Tax", cell: (x) => (x.tax_code ? `${x.tax_code} ${plain(x.tax_percent)}%` : "None") },
            { header: "With tax", className: "tabular-nums", cell: (x) => money(x.total, i.currency) },
          ]}
        />
        <Totals of={i} />
      </div>
      {i.payments.length > 0 && (
        <Section title="Payments">
          <ul className="border-t">
            {i.payments.map((p) => (
              <li key={p.payment_id} className="flex justify-between gap-4 border-b py-2.5">
                <span>
                  {p.number}, {formatDate(p.received_on)}
                </span>
                <span className="tabular-nums">{money(p.amount, i.currency)}</span>
              </li>
            ))}
          </ul>
        </Section>
      )}
      {i.credit_notes.length > 0 && (
        <Section title="Credit notes">
          <ul className="border-t">
            {i.credit_notes.map((n) => (
              <li key={n.id} className="flex flex-wrap items-center justify-between gap-4 border-b py-2.5">
                <span>
                  <strong className="font-medium">{n.number ?? "Not issued yet"}</strong>, {money(n.total, n.currency)}:{" "}
                  {n.reason}
                  <span className="block text-sm text-muted">{n.lines.join("; ")}</span>
                </span>
                <span className="flex items-center gap-3">
                  <Badge tone={CREDIT[n.status][1]}>{CREDIT[n.status][0]}</Badge>
                  <CreditActions note={n} />
                </span>
              </li>
            ))}
          </ul>
        </Section>
      )}
      <Dialog
        open={step === "pay"}
        onOpenChange={close}
        title="Record payment"
        description="Records money that already arrived. More than the open amount stays on the customer's account."
      >
        <PaymentForm invoice={i} onDone={close} />
      </Dialog>
      <Dialog
        open={step === "credit"}
        onOpenChange={close}
        title="Credit note"
        description="Somebody else has to approve it. Goods that came back are recorded on the delivery."
      >
        <CreditForm i={i} onDone={close} />
      </Dialog>
      <Dialog
        open={step === "reference"}
        onOpenChange={close}
        title="Reference of the tax authority"
        description="Copy the number of the invoice you issued there, for example in KRA eTIMS. TradeIntel sends and checks nothing."
      >
        <ReferenceForm i={i} onDone={close} />
      </Dialog>
    </>
  );
}

function ReferenceForm({ i, onDone }: { i: Invoice; onDone: () => void }) {
  const [reference, setReference] = useState(i.fiscal_reference ?? "");
  const save = useAction(
    () =>
      call(
        api.PUT("/api/v1/invoices/{invoice_id}/fiscal-reference", {
          params: { path: { invoice_id: i.id } },
          body: { reference },
        }),
      ),
    "Reference saved",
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
      <Field label="Reference">
        <Input required minLength={3} maxLength={80} value={reference} onChange={(e) => setReference(e.target.value)} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Save reference
      </Button>
    </form>
  );
}

function CreditForm({ i, onDone }: { i: Invoice; onDone: () => void }) {
  const [key] = useState(newIdempotencyKey);
  const [reason, setReason] = useState("");
  const [f, setF] = useState<Record<string, { quantity: string; amount: string }>>({});
  const items = i.items.flatMap((x): Schemas["CreditPart"][] => {
    const v = f[x.id ?? ""];
    if (Number(v?.quantity) > 0) return [{ invoice_item_id: x.id ?? "", quantity: v?.quantity ?? null, amount: null }];
    if (Number(v?.amount) > 0) return [{ invoice_item_id: x.id ?? "", quantity: null, amount: v?.amount ?? null }];
    return [];
  });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/credit-notes", {
          params: { header: { "Idempotency-Key": key } },
          body: { invoice_id: i.id, reason, items },
        }),
      ),
    "Credit note waits for approval",
    onDone,
  );
  return (
    <form
      className="grid gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      {i.items.map((x) => {
        const id = x.id ?? "";
        const v = f[id] ?? { quantity: "", amount: "" };
        const left = Number(x.base_quantity) - Number(x.base_quantity_credited);
        return (
          <fieldset key={id} className="grid gap-3 border-b pb-4 sm:grid-cols-2">
            <legend className="mb-1 font-medium">{x.description}</legend>
            <Field label="Units to credit" hint={`At most ${left}`}>
              <Input
                inputMode="decimal"
                pattern={DECIMAL}
                disabled={!!v.amount}
                value={v.quantity}
                onChange={(e) => setF({ ...f, [id]: { quantity: e.target.value, amount: "" } })}
              />
            </Field>
            <Field
              label="Or lower the price by, with tax"
              hint={`At most ${money((Number(x.total) - Number(x.credited)).toFixed(2), i.currency)}`}
            >
              <Input
                inputMode="decimal"
                pattern={"\\d{1,14}(\\.\\d{1,2})?"}
                disabled={!!v.quantity}
                value={v.amount}
                onChange={(e) => setF({ ...f, [id]: { quantity: "", amount: e.target.value } })}
              />
            </Field>
          </fieldset>
        );
      })}
      <Field label="Reason" hint="Printed on the credit note">
        <Textarea required minLength={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending} disabled={items.length === 0}>
        Ask for approval
      </Button>
    </form>
  );
}
