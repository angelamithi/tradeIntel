import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { Paper } from "@/components/Paper";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { DataTable, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { plain } from "@/features/opportunities/labels";
import { today } from "@/features/purchasing/labels";
import { money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { PaymentForm } from "./PaymentForm";
import { SaleForm } from "./SaleForm";
import { LINES, isMore, link, useAccount, usePriceLists } from "./labels";
import { papers } from "./papers";

/** What a customer owes and how they buy, on the customer's page. */
export function CustomerAccount({ id }: { id: string }) {
  const can = useCan();
  const go = useNavigate();
  const { base_currency: base } = useTenant();
  const query = useAccount(id);
  const [step, setStep] = useState<"order" | "quotation" | "pay" | "terms" | "statement">();
  const close = () => setStep(undefined);
  const a = query.data;
  return (
    <section>
      <h2 className="mb-2 text-lg">Account</h2>
      <QueryState query={query}>
        {a && (
          <>
            {a.terms.on_hold && <p className="mb-3 font-medium text-red">Deliveries to this customer are stopped.</p>}
            <dl className="grid max-w-xl grid-cols-[1fr_auto] gap-x-8 gap-y-1.5 tabular-nums">
              <dt>Open invoices</dt>
              <dd className="text-right">{money(a.open_invoices, base)}</dd>
              {isMore(a.overdue) && (
                <>
                  <dt className="text-red">Of that overdue</dt>
                  <dd className="text-right text-red">{money(a.overdue, base)}</dd>
                </>
              )}
              {isMore(a.unallocated) && (
                <>
                  <dt>Paid, not used yet</dt>
                  <dd className="text-right">{money(a.unallocated, base)}</dd>
                </>
              )}
              <dt>Sent, not invoiced</dt>
              <dd className="text-right">{money(a.uninvoiced, base)}</dd>
              <dt>Ordered, not sent</dt>
              <dd className="text-right">{money(a.undelivered, base)}</dd>
            </dl>
            <p className="mt-3 text-muted">
              {a.terms.payment_days === 0 ? "Pays before delivery" : `Pays within ${a.terms.payment_days} days`}, credit limit{" "}
              {money(a.terms.credit_limit, base)}
              {isMore(a.terms.credit_limit) && `, ${money(a.credit_left, base)} left`}.{" "}
              {a.price_list_name ? `Price list ${a.price_list_name}.` : "No price list."}
            </p>
            <div className="mt-4 flex flex-wrap gap-3">
              {can("sale:create") && (
                <>
                  <Button onClick={() => setStep("order")}>New order</Button>
                  <Button variant="secondary" onClick={() => setStep("quotation")}>
                    New quotation
                  </Button>
                </>
              )}
              {can("receivable:record") && (
                <Button variant="secondary" onClick={() => setStep("pay")}>
                  Record payment
                </Button>
              )}
              <Button variant="secondary" onClick={() => setStep("statement")}>
                Statement
              </Button>
              {can("credit:manage") && (
                <Button variant="secondary" onClick={() => setStep("terms")}>
                  Payment terms
                </Button>
              )}
            </div>
            <Dialog open={step === "order"} onOpenChange={close} title={`Order for ${a.customer_name}`}>
              <SaleForm kind="order" customerId={id} onDone={(x) => go(`/sales/orders/${x}`)} />
            </Dialog>
            <Dialog open={step === "quotation"} onOpenChange={close} title={`Quotation for ${a.customer_name}`}>
              <SaleForm kind="quotation" customerId={id} onDone={(x) => go(`/sales/quotations/${x}`)} />
            </Dialog>
            <Dialog
              open={step === "pay"}
              onOpenChange={close}
              title="Record payment"
              description="Records money that already arrived. The oldest open invoices are settled first."
            >
              <PaymentForm customerId={id} onDone={close} />
            </Dialog>
            <Dialog open={step === "terms"} onOpenChange={close} title="Payment terms">
              <TermsForm id={id} terms={a.terms} onDone={close} />
            </Dialog>
            <Dialog open={step === "statement"} onOpenChange={close} title={`Statement for ${a.customer_name}`}>
              <Statement id={id} />
            </Dialog>
          </>
        )}
      </QueryState>
    </section>
  );
}

function TermsForm({ id, terms, onDone }: { id: string; terms: Schemas["AccountOut"]["terms"]; onDone: () => void }) {
  const lists = usePriceLists();
  const { base_currency: base } = useTenant();
  const [f, setF] = useState({
    billing_name: terms.billing_name ?? "",
    tax_pin: terms.tax_pin ?? "",
    billing_address: terms.billing_address ?? "",
    price_list_id: terms.price_list_id ?? "",
    payment_days: String(terms.payment_days ?? 0),
    credit_limit: plain(terms.credit_limit ?? "0"),
    on_hold: terms.on_hold ?? false,
  });
  const save = useAction(
    () =>
      call(
        api.PUT("/api/v1/customers/{customer_id}/terms", {
          params: { path: { customer_id: id } },
          body: {
            ...f,
            price_list_id: f.price_list_id || null,
            payment_days: Number(f.payment_days),
            version: terms.version,
          },
        }),
      ),
    "Terms saved",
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
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Days to pay" hint="0: pays before delivery">
          <Input
            required
            type="number"
            min={0}
            max={365}
            value={f.payment_days}
            onChange={(e) => setF({ ...f, payment_days: e.target.value })}
          />
        </Field>
        <Field label={`Credit limit, ${base}`}>
          <Input
            required
            inputMode="decimal"
            pattern={"\\d{1,14}(\\.\\d{1,2})?"}
            value={f.credit_limit}
            onChange={(e) => setF({ ...f, credit_limit: e.target.value })}
          />
        </Field>
      </div>
      <Field label="Price list">
        <Select value={f.price_list_id} onChange={(e) => setF({ ...f, price_list_id: e.target.value })}>
          <option value="">Standard</option>
          {lists.data
            ?.filter((l) => l.is_active || l.id === f.price_list_id)
            .map((l) => (
              <option key={l.id} value={l.id}>
                {l.name}
              </option>
            ))}
        </Select>
      </Field>
      <Field label="Name on invoices (optional)" hint="Empty: the name of the customer">
        <Input maxLength={200} value={f.billing_name} onChange={(e) => setF({ ...f, billing_name: e.target.value })} />
      </Field>
      <Field label="Tax PIN (optional)">
        <Input maxLength={30} value={f.tax_pin} onChange={(e) => setF({ ...f, tax_pin: e.target.value })} />
      </Field>
      <Field label="Address on invoices (optional)">
        <Textarea
          maxLength={500}
          value={f.billing_address}
          onChange={(e) => setF({ ...f, billing_address: e.target.value })}
        />
      </Field>
      <label className="flex items-start gap-3">
        <input
          type="checkbox"
          className="mt-0.5 size-5 shrink-0 accent-teal"
          checked={f.on_hold}
          onChange={(e) => setF({ ...f, on_hold: e.target.checked })}
        />
        Stop deliveries to this customer
      </label>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Save terms
      </Button>
    </form>
  );
}

function Statement({ id }: { id: string }) {
  const scope = useScope();
  const [from, setFrom] = useState(() => new Date(Date.now() - 90 * 86_400_000).toLocaleDateString("en-CA"));
  const [to, setTo] = useState(today);
  const query = useQuery({
    queryKey: scope("statement", id, from, to),
    queryFn: () =>
      call(
        api.GET("/api/v1/customers/{customer_id}/statement", {
          params: { path: { customer_id: id }, query: { from_day: from, to_day: to } },
        }),
      ),
    enabled: !!from && !!to,
  });
  const s = query.data;
  return (
    <>
      <div className="mb-5 flex flex-wrap items-end gap-4">
        <Field label="From">
          <Input type="date" required value={from} onChange={(e) => setFrom(e.target.value)} />
        </Field>
        <Field label="To">
          <Input type="date" required value={to} onChange={(e) => setTo(e.target.value)} />
        </Field>
        <Paper name={`Statement-${to}`} label="PDF" load={papers.statement(id, from, to)} />
      </div>
      <QueryState query={query}>
        {s && (
          <>
            <p className="mb-3">Balance before: {money(s.opening, s.currency)}</p>
            <DataTable
              caption="Statement"
              rows={s.lines}
              rowKey={(l) => l.kind + l.id}
              columns={[
                { header: "Date", cell: (l) => formatDate(l.day) },
                {
                  header: "Document",
                  cell: (l) =>
                    l.kind === "invoice" ? (
                      <Link to={`/sales/invoices/${l.id}`} className={link}>
                        {LINES[l.kind]} {l.number}
                      </Link>
                    ) : (
                      `${LINES[l.kind]} ${l.number}`
                    ),
                },
                { header: "Amount", className: "tabular-nums", cell: (l) => money(l.amount, "").trim() },
                { header: "Balance", className: "tabular-nums", cell: (l) => money(l.balance, "").trim() },
              ]}
            />
            <p className="mt-4 text-right">
              Balance <strong>{money(s.closing, s.currency)}</strong>
            </p>
          </>
        )}
      </QueryState>
    </>
  );
}
