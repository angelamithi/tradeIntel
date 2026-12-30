import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { Paper } from "@/components/Paper";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { FormError } from "@/components/ui/form";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { formatDate, formatDateTime } from "@/components/utils";
import { plain } from "@/features/opportunities/labels";
import { amount, money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { SaleForm } from "./SaleForm";
import { DELIVERY, REASONS, SALE, isMore, link } from "./labels";
import { papers } from "./papers";
import { LineTable, Section, Totals } from "./parts";

type Order = Schemas["SalesOrderOut"];

export default function SalesOrderPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("sales-order", id),
    queryFn: () => call(api.GET("/api/v1/sales-orders/{order_id}", { params: { path: { order_id: id } } })),
  });
  return (
    <>
      <Link to="/sales" className="mb-3 inline-block text-teal underline underline-offset-3">
        All orders
      </Link>
      <QueryState query={query}>{query.data && <Detail o={query.data} />}</QueryState>
    </>
  );
}

/** What happened to one line, in units of the stock. Nothing is shown that is zero. */
function Progress({ i }: { i: Schemas["SalesOrderLineOut"] }) {
  const rows: [string, string, string?][] = [
    ["not in stock", i.missing, "text-red"],
    ["reserved", i.reserved],
    ["being picked", i.picking],
    ["sent", i.delivered],
    ["returned", i.returned],
    ["to invoice", i.to_invoice, "text-amber"],
    ["credit note missing", i.to_credit, "text-red"],
  ];
  return (
    <ul>
      {rows
        .filter(([, value]) => isMore(value))
        .map(([text, value, tone]) => (
          <li key={text} className={tone}>
            {amount(value, i.base_unit_code)} {text}
          </li>
        ))}
    </ul>
  );
}

function Detail({ o }: { o: Order }) {
  const can = useCan();
  const { timezone } = useTenant();
  const [step, setStep] = useState<"edit" | "return" | "release" | "cancel" | "close" | "invoice">();
  const close = () => setStep(undefined);
  const path = { params: { path: { order_id: o.id } } };
  const body = { version: o.version };
  const submit = useAction(
    () => call(api.POST("/api/v1/sales-orders/{order_id}/submit", { ...path, body })),
    "Order handed in",
  );
  const approve = useAction(
    () => call(api.POST("/api/v1/sales-orders/{order_id}/approve", { ...path, body })),
    "Order approved",
  );
  const reserve = useAction(() => call(api.POST("/api/v1/sales-orders/{order_id}/reserve", path)), "Stock checked again");
  const giveBack = useAction(
    (reason: string) => call(api.POST("/api/v1/sales-orders/{order_id}/return", { ...path, body: { reason } })),
    "Order is a draft again",
    close,
  );
  const release = useAction(
    (reason: string) => call(api.POST("/api/v1/sales-orders/{order_id}/release", { ...path, body: { reason } })),
    "Delivery allowed",
    close,
  );
  const cancel = useAction(
    (reason: string) => call(api.POST("/api/v1/sales-orders/{order_id}/cancel", { ...path, body: { reason } })),
    "Order cancelled",
    close,
  );
  const finish = useAction(
    (reason: string) => call(api.POST("/api/v1/sales-orders/{order_id}/close", { ...path, body: { reason } })),
    "Rest closed",
    close,
  );
  const sell = can("sale:create");
  const handle = sell || can("sale:approve");
  const live = o.status === "confirmed";
  const sent = o.items.some((i) => isMore(i.delivered));
  const missing = o.items.some((i) => isMore(i.missing));
  const picking = o.deliveries.some((d) => d.status === "picking" || d.status === "packed");
  const toInvoice = o.items.some((i) => isMore(i.to_invoice));
  const rest = live && !o.closed_short && o.items.some((i) => Number(i.ordered) > Number(i.delivered));
  return (
    <>
      <PageHeader
        title={o.number}
        description={
          <>
            For{" "}
            <Link to={`/customers/${o.customer_id}`} className="text-teal underline underline-offset-3">
              {o.customer_name}
            </Link>
            , by {o.created_by_name} on {formatDateTime(o.created_at, timezone)}
          </>
        }
        action={<Badge tone={SALE[o.status][1]}>{SALE[o.status][0]}</Badge>}
      />
      {o.status === "submitted" && (
        <div className="mb-5 max-w-3xl rounded-md bg-amber-tint px-4 py-3 text-amber">
          <p className="font-medium">
            {o.reasons.length > 0 ? "Somebody else has to approve this order:" : "Nothing speaks against this order any more."}
          </p>
          <ul className="list-inside list-disc">
            {o.reasons.map((r) => (
              <li key={r}>{REASONS[r]}</li>
            ))}
          </ul>
        </div>
      )}
      {live && !o.credit_released && (
        <p className="mb-5 max-w-3xl rounded-md bg-amber-tint px-4 py-3 text-amber">
          The goods stay here until they are paid, or somebody allows the delivery.
        </p>
      )}
      <div className="flex flex-wrap gap-3">
        {sell && o.status === "draft" && (
          <>
            <Button pending={submit.isPending} onClick={() => submit.mutate(undefined)}>
              Confirm order
            </Button>
            <Button variant="secondary" onClick={() => setStep("edit")}>
              Edit
            </Button>
          </>
        )}
        {o.can_approve && (
          <Button pending={approve.isPending} onClick={() => approve.mutate(undefined)}>
            Approve
          </Button>
        )}
        {handle && o.status === "submitted" && (
          <Button variant="secondary" onClick={() => setStep("return")}>
            Back to draft
          </Button>
        )}
        {can("invoice:issue") && live && toInvoice && <Button onClick={() => setStep("invoice")}>Invoice</Button>}
        {o.can_release && (
          <Button variant="secondary" onClick={() => setStep("release")}>
            Allow delivery now
          </Button>
        )}
        {sell && live && missing && (
          <Button variant="secondary" pending={reserve.isPending} onClick={() => reserve.mutate(undefined)}>
            Check stock again
          </Button>
        )}
        {(live || o.status === "completed") && <Paper name={`${o.number}-proforma`} label="Pro forma" load={papers.proForma(o.id)} />}
        {handle && rest && sent && !picking && (
          <Button variant="ghost" onClick={() => setStep("close")}>
            Do not deliver the rest
          </Button>
        )}
        {handle && ["draft", "submitted", "confirmed"].includes(o.status) && !sent && !picking && (
          <Button variant="ghost" onClick={() => setStep("cancel")}>
            Cancel order
          </Button>
        )}
      </div>
      <div className="mt-3 max-w-2xl">
        <FormError error={submit.error ?? approve.error ?? reserve.error} />
      </div>
      <dl className="mt-6 grid max-w-3xl gap-x-8 gap-y-2 sm:grid-cols-[10rem_1fr]">
        <dt className="text-muted">Deliver from</dt>
        <dd>{o.warehouse_name}</dd>
        {o.deliver_to && (
          <>
            <dt className="text-muted">Deliver to</dt>
            <dd>{o.deliver_to}</dd>
          </>
        )}
        <dt className="text-muted">Payment</dt>
        <dd>{o.payment_days === 0 ? "Before delivery" : `Within ${o.payment_days} days of the invoice`}</dd>
        {o.customer_reference && (
          <>
            <dt className="text-muted">Their order number</dt>
            <dd>{o.customer_reference}</dd>
          </>
        )}
        {o.quotation_id && (
          <>
            <dt className="text-muted">From quotation</dt>
            <dd>
              <Link to={`/sales/quotations/${o.quotation_id}`} className={link}>
                {o.quotation_number}
              </Link>
            </dd>
          </>
        )}
        {o.expected_margin !== null && (
          <>
            <dt className="text-muted">Expected margin</dt>
            <dd>{money(o.expected_margin, o.currency)} at the present cost of the stock</dd>
          </>
        )}
        {o.decision_note && (
          <>
            <dt className="text-muted">Last decision</dt>
            <dd>
              {o.decision_note}
              {o.decided_by_name && ` (${o.decided_by_name})`}
            </dd>
          </>
        )}
        {o.note && (
          <>
            <dt className="text-muted">Note</dt>
            <dd>{o.note}</dd>
          </>
        )}
      </dl>
      <div className="mt-8">
        <LineTable
          rows={o.items}
          currency={o.currency}
          more={["confirmed", "completed"].includes(o.status) ? { header: "Goods", cell: (i) => <Progress i={i} /> } : undefined}
        />
        <Totals of={o} />
      </div>
      {o.deliveries.length > 0 && (
        <Section title="Deliveries">
          <ul className="border-t">
            {o.deliveries.map((d) => (
              <li key={d.id} className="flex justify-between gap-4 border-b py-2.5">
                <Link to={`/deliveries/${d.id}`} className={link}>
                  {d.number}
                </Link>
                <Badge tone={DELIVERY[d.status as keyof typeof DELIVERY][1]}>
                  {DELIVERY[d.status as keyof typeof DELIVERY][0]}
                </Badge>
              </li>
            ))}
          </ul>
        </Section>
      )}
      {o.invoices.length > 0 && (
        <Section title="Invoices">
          <ul className="border-t">
            {o.invoices.map((i) => (
              <li key={i.id} className="flex justify-between gap-4 border-b py-2.5">
                <Link to={`/sales/invoices/${i.id}`} className={link}>
                  {i.number}
                </Link>
                <Badge tone={i.status === "settled" ? "good" : "warn"}>{i.status === "settled" ? "Settled" : "Open"}</Badge>
              </li>
            ))}
          </ul>
        </Section>
      )}
      <Dialog open={step === "edit"} onOpenChange={close} title={`Edit ${o.number}`}>
        <SaleForm kind="order" order={o} onDone={close} />
      </Dialog>
      <Dialog
        open={step === "invoice"}
        onOpenChange={close}
        title="Issue invoice"
        description="Covers everything that left and was not invoiced. An invoice cannot be changed afterwards, only corrected by a credit note."
      >
        <InvoiceForm o={o} />
      </Dialog>
      <ReasonDialog open={step === "return"} onClose={close} title="Back to draft" confirm="Back to draft" action={giveBack} />
      <ReasonDialog
        open={step === "release"}
        onClose={close}
        title="Allow delivery now"
        description="The goods may leave although they are not paid, or although deliveries to this customer are stopped."
        confirm="Allow delivery"
        action={release}
      />
      <ReasonDialog
        open={step === "cancel"}
        onClose={close}
        title="Cancel order"
        description="Reserved goods are free again."
        confirm="Cancel order"
        danger
        action={cancel}
      />
      <ReasonDialog
        open={step === "close"}
        onClose={close}
        title="Do not deliver the rest"
        confirm="Close the rest"
        danger
        action={finish}
      />
    </>
  );
}

function InvoiceForm({ o }: { o: Order }) {
  const scope = useScope();
  const go = useNavigate();
  const [key] = useState(newIdempotencyKey);
  const preview = useQuery({
    queryKey: scope("sales-order", o.id, "preview"),
    queryFn: () =>
      call(api.GET("/api/v1/sales-orders/{order_id}/invoice-preview", { params: { path: { order_id: o.id } } })),
    gcTime: 0,
  });
  const p = preview.data;
  const issue = useAction(
    () =>
      call(
        api.POST("/api/v1/invoices", {
          params: { header: { "Idempotency-Key": key } },
          body: { order_id: o.id, total: p?.total ?? "" },
        }),
      ),
    "Invoice issued",
    (i) => go(`/sales/invoices/${i.id}`),
  );
  return (
    <QueryState query={preview}>
      {p && (
        <div className="grid gap-5">
          <DataTable
            caption="On this invoice"
            rows={p.items}
            rowKey={(i) => i.variant_id + i.unit_code + i.unit_price}
            columns={[
              { header: "Product", cell: (i) => <strong className="font-medium">{i.description}</strong> },
              { header: "Quantity", className: "tabular-nums", cell: (i) => amount(i.quantity, i.unit_code) },
              { header: "Tax", cell: (i) => (i.tax_code ? `${i.tax_code} ${plain(i.tax_percent)}%` : "None") },
              { header: "With tax", className: "tabular-nums", cell: (i) => money(i.total, p.currency) },
            ]}
          />
          <Totals of={p} />
          <p>Due on {formatDate(p.due_on)}. Payments that are not used yet are used for it.</p>
          <p className="text-sm text-muted">This is not sent to a tax authority. Issue the tax invoice there as well.</p>
          <FormError error={issue.error} />
          <Button className="justify-self-start" pending={issue.isPending} onClick={() => issue.mutate(undefined)}>
            Issue invoice
          </Button>
        </div>
      )}
    </QueryState>
  );
}
