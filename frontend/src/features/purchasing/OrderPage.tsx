import { MoneyField } from "@/features/finance/forms";
import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { Link, useParams } from "react-router";
import { Documents } from "@/components/Documents";
import { Paper } from "@/components/Paper";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { formatDate, formatDateTime } from "@/components/utils";
import { plain } from "@/features/opportunities/labels";
import { InspectionForm } from "@/features/quality/InspectionForm";
import { amount, money } from "@/features/research/labels";
import { papers } from "@/features/sales/papers";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { OrderForm } from "./OrderForm";
import { ReceiveForm } from "./ReceiveForm";
import { DECIMAL, EVENTS, ORDER, PAYMENTS, today } from "./labels";

type Order = Schemas["OrderOut"];
type Step = "edit" | "return" | "amend" | "confirm" | "receive" | "pay" | "close" | "cancel";

export default function OrderPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("order", id),
    queryFn: () =>
      call(
        api.GET("/api/v1/purchase-orders/{order_id}", {
          params: { path: { order_id: id } },
        }),
      ),
  });
  return (
    <>
      <Link to="/purchasing" className="mb-3 inline-block text-teal underline underline-offset-3">
        All orders
      </Link>
      <QueryState query={query}>{query.data && <Detail o={query.data} />}</QueryState>
    </>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-10">
      <h2 className="mb-3 text-lg">{title}</h2>
      {children}
    </section>
  );
}

function Detail({ o }: { o: Order }) {
  const can = useCan();
  const { timezone } = useTenant();
  const [step, setStep] = useState<Step>();
  const close = () => setStep(undefined);
  const params = { params: { path: { order_id: o.id } } };
  const version = o.version;
  const submit = useAction(
    () =>
      call(
        api.POST("/api/v1/purchase-orders/{order_id}/submit", {
          ...params,
          body: { version },
        }),
      ),
    "Sent for approval",
  );
  const approve = useAction(
    () =>
      call(
        api.POST("/api/v1/purchase-orders/{order_id}/approve", {
          ...params,
          body: { version },
        }),
      ),
    "Order approved",
  );
  const giveBack = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/purchase-orders/{order_id}/return", {
          ...params,
          body: { version, reason },
        }),
      ),
    "Order sent back",
    close,
  );
  const amend = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/purchase-orders/{order_id}/amend", {
          ...params,
          body: { version, reason },
        }),
      ),
    "Order opened for changes",
    close,
  );
  const finish = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/purchase-orders/{order_id}/close", {
          ...params,
          body: { reason },
        }),
      ),
    "Order closed",
    close,
  );
  const cancel = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/purchase-orders/{order_id}/cancel", {
          ...params,
          body: { reason },
        }),
      ),
    "Order cancelled",
    close,
  );
  const manage = can("purchase:manage");
  const live = ["approved", "confirmed", "partially_received"].includes(o.status);
  const arrived = o.items.some((i) => Number(i.accepted_units) > 0);
  const [label, tone] = ORDER[o.status];
  const prices = o.total !== null;
  const waitsForOther = o.status === "pending" && can("purchase:approve") && !o.can_approve;
  return (
    <>
      <PageHeader
        title={o.number}
        description={
          <>
            {o.supplier_name}
            {o.revision > 1 && `, revision ${o.revision}`}
            {o.requisition_number && `, for request ${o.requisition_number}`}
          </>
        }
        action={<Badge tone={tone}>{label}</Badge>}
      />
      <div className="flex flex-wrap gap-3">
        {can("purchase:read_cost") && !["draft", "pending", "cancelled"].includes(o.status) && (
          <Paper name={o.number} label="PDF" load={papers.purchaseOrder(o.id)} />
        )}
        {o.can_approve && (
          <Button pending={approve.isPending} onClick={() => approve.mutate(undefined)}>
            Approve order
          </Button>
        )}
        {o.status === "pending" && (o.can_approve || manage) && (
          <Button variant="secondary" onClick={() => setStep("return")}>
            Send back
          </Button>
        )}
        {manage && o.status === "draft" && (
          <>
            <Button pending={submit.isPending} onClick={() => submit.mutate(undefined)}>
              Send for approval
            </Button>
            <Button variant="secondary" onClick={() => setStep("edit")}>
              Edit
            </Button>
          </>
        )}
        {can("purchase:receive") && live && <Button onClick={() => setStep("receive")}>Receive goods</Button>}
        {can("payment:record") && (live || ["received", "closed"].includes(o.status)) && (
          <Button variant="secondary" onClick={() => setStep("pay")}>
            Record payment
          </Button>
        )}
        {manage && live && (
          <Button variant="secondary" onClick={() => setStep("confirm")}>
            {o.confirmed_on ? "Update confirmation" : "Supplier confirmed"}
          </Button>
        )}
        {manage && (live || o.status === "received") && (
          <Button variant="secondary" onClick={() => setStep("amend")}>
            Change order
          </Button>
        )}
        {manage && ["partially_received", "received"].includes(o.status) && (
          <Button variant="secondary" onClick={() => setStep("close")}>
            Close order
          </Button>
        )}
        {manage && ["draft", "pending", "approved", "confirmed"].includes(o.status) && !arrived && (
          <Button variant="ghost" onClick={() => setStep("cancel")}>
            Cancel order
          </Button>
        )}
      </div>
      <div className="mt-3 max-w-2xl">
        <FormError error={submit.error ?? approve.error} />
        {waitsForOther && <p className="text-amber">You prepared this order, so someone else has to approve it.</p>}
      </div>

      <Section title="Goods">
        <DataTable
          caption="Goods"
          rows={o.items}
          rowKey={(i) => i.id}
          columns={[
            {
              header: "Product",
              cell: (i) => (
                <>
                  <strong className="font-medium">{i.product}</strong>
                  <span className="block text-sm text-muted">{i.sku}</span>
                </>
              ),
            },
            {
              header: "Ordered",
              className: "tabular-nums",
              cell: (i) => (
                <>
                  {amount(i.quantity, i.unit_code)}
                  {i.unit_code !== i.base_unit_code && (
                    <span className="block text-sm text-muted">{amount(i.ordered_units, i.base_unit_code)}</span>
                  )}
                </>
              ),
            },
            ...(prices
              ? [
                  {
                    header: "Price",
                    className: "tabular-nums",
                    cell: (i: Order["items"][number]) => (
                      <>
                        {money(i.unit_price, o.currency)}
                        <span className="block text-sm text-muted">{money(i.line_total, o.currency)} together</span>
                      </>
                    ),
                  },
                ]
              : []),
            {
              header: "Accepted",
              className: "tabular-nums",
              cell: (i) => (
                <>
                  {amount(i.accepted_units, i.base_unit_code)}
                  {Number(i.rejected_units) > 0 && (
                    <span className="block text-sm text-amber">
                      {amount(i.rejected_units, i.base_unit_code)} refused
                    </span>
                  )}
                </>
              ),
            },
            {
              header: "Still open",
              className: "tabular-nums",
              cell: (i) =>
                Number(i.outstanding_units) === 0 ? "Nothing" : amount(i.outstanding_units, i.base_unit_code),
            },
          ]}
        />
      </Section>

      <Section title="Terms">
        <dl className="max-w-3xl border-t">
          {(
            [
              ["Delivery", o.incoterm === "LOCAL" ? "Bought locally" : `${o.incoterm} ${o.named_place}`],
              [
                "Goods expected",
                o.expected_on ? `${formatDate(o.expected_on)}${o.is_late ? ", late" : ""}` : "No date",
              ],
              [
                "Supplier confirmation",
                o.confirmed_on ? `${o.supplier_reference}, ${formatDate(o.confirmed_on)}` : "Not yet",
              ],
              [
                "Approved",
                o.approved_at ? `${o.approved_by_name}, ${formatDateTime(o.approved_at, timezone)}` : "Not yet",
              ],
              ...(prices
                ? [
                    [
                      "Total",
                      `${money(o.total, o.currency)}${Number(o.discount) > 0 ? ` after ${money(o.discount, o.currency)} discount` : ""}`,
                    ],
                    ["Payment terms", o.payment_terms || "Not agreed"],
                    ["Notes", o.notes],
                  ]
                : []),
            ] as [string, string][]
          )
            .filter(([, v]) => v)
            .map(([name, value]) => (
              <div key={name} className="grid gap-x-4 border-b py-2.5 sm:grid-cols-[11rem_1fr]">
                <dt className="text-muted">{name}</dt>
                <dd>{value}</dd>
              </div>
            ))}
        </dl>
      </Section>

      {o.payments && <Payments o={o} payments={o.payments} />}
      <Receipts orderId={o.id} />
      {can("purchase:read_cost") && (
        <Section title="Files">
          <Documents owner="order" id={o.id} editable={manage} />
        </Section>
      )}
      {o.events.length > 0 && (
        <Section title="History">
          <ol className="max-w-3xl border-t">
            {o.events.map((e, i) => (
              <li key={i} className="grid gap-x-4 border-b py-2.5 sm:grid-cols-[14rem_1fr]">
                <span className="text-muted">{formatDateTime(e.created_at, timezone)}</span>
                <span>
                  {EVENTS[e.kind] ?? e.kind} by {e.actor_name}
                  {e.note && <span className="block text-sm text-muted">{e.note}</span>}
                </span>
              </li>
            ))}
          </ol>
        </Section>
      )}

      <Dialog open={step === "edit"} onOpenChange={close} title={`Edit ${o.number}`}>
        <OrderForm order={o} onDone={close} />
      </Dialog>
      <Dialog
        open={step === "receive"}
        onOpenChange={close}
        title="Receive goods"
        description="Enter what you counted, not what the papers say."
      >
        <ReceiveForm order={o} onDone={close} />
      </Dialog>
      <Dialog
        open={step === "pay"}
        onOpenChange={close}
        title="Record payment"
        description="Records money that was already sent. This does not pay anyone."
      >
        <PaymentForm o={o} onDone={close} />
      </Dialog>
      <Dialog open={step === "confirm"} onOpenChange={close} title="Supplier confirmation">
        <ConfirmForm o={o} onDone={close} />
      </Dialog>
      <ReasonDialog
        open={step === "return"}
        onClose={close}
        title="Send back"
        description="The order becomes a draft again."
        confirm="Send back"
        action={giveBack}
      />
      <ReasonDialog
        open={step === "amend"}
        onClose={close}
        title="Change order"
        description="The order becomes a draft and needs a new approval. Until then nothing can be received or paid. The present version is kept."
        confirm="Open for changes"
        action={amend}
      />
      <ReasonDialog
        open={step === "close"}
        onClose={close}
        title="Close order"
        description={o.status === "received" ? "Everything has arrived." : "The rest will not come any more."}
        confirm="Close order"
        optional={o.status === "received"}
        action={finish}
      />
      <ReasonDialog
        open={step === "cancel"}
        onClose={close}
        title="Cancel order"
        confirm="Cancel order"
        danger
        action={cancel}
      />
    </>
  );
}

function Payments({ o, payments }: { o: Order; payments: Schemas["PaymentOut"][] }) {
  const can = useCan();
  const [reversing, setReversing] = useState<string>();
  const reverse = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/purchase-orders/{order_id}/payments/{payment_id}/reverse", {
          params: { path: { order_id: o.id, payment_id: reversing ?? "" } },
          body: { reason },
        }),
      ),
    "Payment corrected",
    () => setReversing(undefined),
  );
  return (
    <Section title="Payments">
      <dl className="mb-4 grid max-w-2xl grid-cols-2 gap-y-3 border-y py-3 sm:grid-cols-4">
        {(
          [
            ["Total", o.total],
            ["Deposit agreed", o.deposit_due],
            ["Paid", o.paid],
            ["Still to pay", o.balance],
          ] as const
        ).map(([name, value]) => (
          <div key={name}>
            <dt className="text-sm text-muted">{name}</dt>
            <dd className="font-semibold tabular-nums">{value === null ? "None" : money(value, o.currency)}</dd>
          </div>
        ))}
      </dl>
      {payments.length > 0 && (
        <DataTable
          caption="Payments"
          rows={payments}
          rowKey={(p) => p.id}
          columns={[
            {
              header: "Payment",
              cell: (p) => (
                <>
                  <strong className="font-medium">{PAYMENTS[p.kind]}</strong>{" "}
                  {p.is_reversed && <Badge>Corrected</Badge>}
                  <span className="block text-sm text-muted">{[p.reference, p.note].filter(Boolean).join(", ")}</span>
                </>
              ),
            },
            {
              header: "Amount",
              className: "tabular-nums",
              cell: (p) => (
                <>
                  {money(p.amount, o.currency)}
                  {o.currency !== p.base_currency && (
                    <span className="block text-sm text-muted">
                      {money(p.base_amount, p.base_currency)} at {plain(p.exchange_rate)}
                    </span>
                  )}
                </>
              ),
            },
            { header: "Date", cell: (p) => formatDate(p.paid_on) },
            {
              header: "Recorded by",
              cell: (p) => (
                <>
                  {p.recorded_by_name}
                  {can("payment:record") && !p.is_reversed && p.kind !== "reversal" && (
                    <Button
                      variant="link"
                      className="block text-sm"
                      onClick={() => setReversing(p.id)}
                      aria-label={`Correct ${p.reference}`}
                    >
                      Correct a mistake
                    </Button>
                  )}
                </>
              ),
            },
          ]}
        />
      )}
      <ReasonDialog
        open={!!reversing}
        onClose={() => setReversing(undefined)}
        title="Correct a mistake"
        description="Adds an entry with the opposite amount. Both stay in the history. Then record the right payment."
        confirm="Add correction"
        action={reverse}
      />
    </Section>
  );
}

function PaymentForm({ o, onDone }: { o: Order; onDone: () => void }) {
  const { base_currency: base } = useTenant();
  const [key] = useState(newIdempotencyKey);
  const [f, setF] = useState({
    kind: Number(o.paid) > 0 ? "balance" : "deposit",
    amount: "",
    paid_on: today(),
    reference: "",
    rate: "",
    note: "",
    account: "",
  });
  const set = (name: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setF((v) => ({ ...v, [name]: e.target.value }));
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/purchase-orders/{order_id}/payments", {
          params: {
            path: { order_id: o.id },
            header: { "Idempotency-Key": key },
          },
          body: {
            kind: f.kind as "deposit" | "balance" | "refund" | "credit",
            amount: f.amount,
            paid_on: f.paid_on,
            reference: f.reference,
            exchange_rate: f.rate || null,
            note: f.note,
            money_account_id: f.kind === "credit" ? null : f.account || null,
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
      <p className="text-muted">Still to pay: {money(o.balance, o.currency)}</p>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Kind">
          <Select value={f.kind} onChange={set("kind")}>
            <option value="deposit">Deposit</option>
            <option value="balance">Payment</option>
            <option value="refund">Refund from the supplier</option>
            <option value="credit">Credit note, no money</option>
          </Select>
        </Field>
        <Field label={`Amount, ${o.currency}`}>
          <Input required inputMode="decimal" pattern={DECIMAL} value={f.amount} onChange={set("amount")} />
        </Field>
        {f.kind !== "credit" && (
          <MoneyField optional value={f.account} onChange={(account) => setF({ ...f, account })} />
        )}
        <Field label="Date">
          <Input type="date" required max={today()} value={f.paid_on} onChange={set("paid_on")} />
        </Field>
        <Field label="Bank or transfer reference">
          <Input required maxLength={120} value={f.reference} onChange={set("reference")} />
        </Field>
      </div>
      {o.currency !== base && (
        <Field
          label={`${base} for one ${o.currency}`}
          hint="What the bank charged. Leave empty to use the rate in the catalogue"
        >
          <Input inputMode="decimal" pattern="\d{1,10}(\.\d{1,8})?" value={f.rate} onChange={set("rate")} />
        </Field>
      )}
      <Field label="Note (optional)">
        <Input maxLength={200} value={f.note} onChange={set("note")} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Record payment
      </Button>
    </form>
  );
}

function ConfirmForm({ o, onDone }: { o: Order; onDone: () => void }) {
  const [day, setDay] = useState(o.confirmed_on ?? today());
  const [reference, setReference] = useState(o.supplier_reference ?? "");
  const [expected, setExpected] = useState(o.expected_on ?? "");
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/purchase-orders/{order_id}/confirm", {
          params: { path: { order_id: o.id } },
          body: {
            confirmed_on: day,
            supplier_reference: reference,
            expected_on: expected || null,
          },
        }),
      ),
    "Confirmation saved",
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
      <Field label="Their reference" hint="Such as the number of the proforma invoice">
        <Input required maxLength={120} value={reference} onChange={(e) => setReference(e.target.value)} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Confirmed on">
          <Input type="date" required max={today()} value={day} onChange={(e) => setDay(e.target.value)} />
        </Field>
        <Field label="Goods expected on">
          <Input type="date" value={expected} onChange={(e) => setExpected(e.target.value)} />
        </Field>
      </div>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Save confirmation
      </Button>
    </form>
  );
}

function Receipts({ orderId }: { orderId: string }) {
  const scope = useScope();
  const can = useCan();
  const [voiding, setVoiding] = useState<Schemas["ReceiptOut"]>();
  const [checking, setChecking] = useState<Schemas["ReceiptItemOut"]>();
  const query = useQuery({
    queryKey: scope("receipts", orderId),
    queryFn: () =>
      call(
        api.GET("/api/v1/receipts", {
          params: { query: { order_id: orderId, limit: 100 } },
        }),
      ),
  });
  const undo = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/receipts/{receipt_id}/void", {
          params: { path: { receipt_id: voiding?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Receipt voided",
    () => setVoiding(undefined),
  );
  const rows = query.data?.items ?? [];
  return (
    <Section title="Received">
      <QueryState query={query} isEmpty={rows.length === 0} empty="Nothing received yet.">
        <ul className="border-t">
          {rows.map((r) => (
            <li key={r.id} className="border-b py-3">
              <div className="flex flex-wrap justify-between gap-3">
                <span>
                  <strong>{r.number}</strong> {r.voided_at && <Badge tone="bad">Voided</Badge>}
                  <span className="block text-sm text-muted">
                    {formatDate(r.received_on)}, counted by {r.received_by_name}
                    {r.shipment_number && `, from ${r.shipment_number}`}
                    {r.warehouse_name ? `, into ${r.warehouse_name}` : !r.voided_at && ", not in stock"}
                  </span>
                </span>
                {can("purchase:receive") && !r.voided_at && (
                  <Button variant="ghost" size="sm" onClick={() => setVoiding(r)} aria-label={`Void ${r.number}`}>
                    Void
                  </Button>
                )}
              </div>
              {r.items.map((i) => (
                <div key={i.id} className="mt-1 flex flex-wrap items-center gap-x-4">
                  <span>
                    {amount(i.received, i.base_unit_code)} {i.product}
                  </span>
                  {Number(i.rejected) > 0 && (
                    <span className="text-sm text-amber">
                      {amount(i.rejected, i.base_unit_code)} refused: {i.rejection_reason}
                    </span>
                  )}
                  {can("quality:record") && !r.voided_at && (
                    <Button variant="link" className="text-sm" onClick={() => setChecking(i)}>
                      Record quality check
                    </Button>
                  )}
                </div>
              ))}
              {(r.void_reason || r.over_receipt_reason) && (
                <p className="mt-1 text-sm text-muted">
                  {r.void_reason ?? `More than ordered: ${r.over_receipt_reason}`}
                </p>
              )}
              {(can("quality:record") || can("supplier:read_cost")) && <Checks receiptId={r.id} />}
            </li>
          ))}
        </ul>
      </QueryState>
      <ReasonDialog
        open={!!voiding}
        onClose={() => setVoiding(undefined)}
        title={`Void ${voiding?.number}`}
        description="For a wrong count. The receipt stays in the history but no longer counts. Then record it again."
        confirm="Void receipt"
        danger
        action={undo}
      />
      <Dialog
        open={!!checking}
        onOpenChange={() => setChecking(undefined)}
        title="Quality check"
        description={checking?.product}
      >
        {checking && (
          <InspectionForm
            receiptItemId={checking.id}
            variantId={checking.variant_id}
            onDone={() => setChecking(undefined)}
          />
        )}
      </Dialog>
    </Section>
  );
}

function Checks({ receiptId }: { receiptId: string }) {
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("inspections", receiptId),
    queryFn: () =>
      call(
        api.GET("/api/v1/receipts/{receipt_id}/inspections", {
          params: { path: { receipt_id: receiptId } },
        }),
      ),
  });
  return query.data?.map((c) => (
    <p key={c.id} className="mt-1 text-sm">
      <Badge tone={c.result === "passed" ? "good" : "bad"}>
        {c.result === "passed" ? "Check passed" : "Check failed"}
      </Badge>{" "}
      {c.defective_units} of {c.checked_units} defective. {c.note}
    </p>
  ));
}
