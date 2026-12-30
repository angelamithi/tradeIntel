import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { Link, useNavigate } from "react-router";
import { Paper } from "@/components/Paper";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { Tabs, useTab } from "@/components/ui/tabs";
import { formatDate } from "@/components/utils";
import { RefundForm } from "@/features/finance/forms";
import { useBooks } from "@/features/finance/labels";
import { money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { usePaged } from "@/services/paged";
import { PaymentForm } from "./PaymentForm";
import { SaleForm } from "./SaleForm";
import { CREDIT, METHODS, QUOTE, SALE, isMore, link } from "./labels";
import { papers } from "./papers";

const TABS = {
  orders: "Orders",
  quotations: "Quotations",
  invoices: "Invoices",
  credits: "Credit notes",
  payments: "Payments",
  owed: "Owed to us",
};

export default function SalesPage() {
  const can = useCan();
  const go = useNavigate();
  const [tab, setTab] = useTab(TABS, "orders");
  const [adding, setAdding] = useState<"quotation" | "order" | "payment">();
  return (
    <>
      <PageHeader
        title="Sales"
        description="From the quotation to the last payment."
        action={
          (can("price:manage") || can("sale:read")) && (
            <Link to="/prices" className={link}>
              Price lists
            </Link>
          )
        }
      />
      <div className="mb-6 flex flex-wrap gap-3">
        {can("sale:create") && (
          <>
            <Button onClick={() => setAdding("order")}>New order</Button>
            <Button variant="secondary" onClick={() => setAdding("quotation")}>
              New quotation
            </Button>
          </>
        )}
        {can("receivable:record") && (
          <Button variant="secondary" onClick={() => setAdding("payment")}>
            Record payment
          </Button>
        )}
      </div>
      <Tabs label="Sales" tabs={TABS} current={tab} onChange={setTab} />
      {tab === "orders" && <Orders />}
      {tab === "quotations" && <Quotations />}
      {tab === "invoices" && <Invoices />}
      {tab === "credits" && <Credits />}
      {tab === "payments" && <Payments />}
      {tab === "owed" && <Owed />}
      <Dialog open={adding === "order"} onOpenChange={() => setAdding(undefined)} title="New order">
        <SaleForm kind="order" onDone={(id) => go(`/sales/orders/${id}`)} />
      </Dialog>
      <Dialog open={adding === "quotation"} onOpenChange={() => setAdding(undefined)} title="New quotation">
        <SaleForm kind="quotation" onDone={(id) => go(`/sales/quotations/${id}`)} />
      </Dialog>
      <Dialog
        open={adding === "payment"}
        onOpenChange={() => setAdding(undefined)}
        title="Record payment"
        description="Records money that already arrived. The oldest open invoices are settled first."
      >
        <PaymentForm onDone={() => (setAdding(undefined), setTab("payments"))} />
      </Dialog>
    </>
  );
}

function Search({ value, onChange, children }: { value: string; onChange: (q: string) => void; children?: ReactNode }) {
  return (
    <div className="mb-5 grid max-w-2xl gap-4 sm:grid-cols-2">
      <Field label="Number or customer">
        <Input type="search" maxLength={60} value={value} onChange={(e) => onChange(e.target.value)} />
      </Field>
      {children}
    </div>
  );
}

function StatusFilter<T extends string>({
  labels,
  value,
  onChange,
}: {
  labels: Record<T, [string, unknown]>;
  value: string;
  onChange: (s: T | "") => void;
}) {
  return (
    <Field label="Status">
      <Select value={value} onChange={(e) => onChange(e.target.value as T | "")}>
        <option value="">All</option>
        {(Object.entries(labels) as [T, [string, unknown]][]).map(([v, [l]]) => (
          <option key={v} value={v}>
            {l}
          </option>
        ))}
      </Select>
    </Field>
  );
}

function Orders() {
  const scope = useScope();
  const { timezone } = useTenant();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<keyof typeof SALE | "">("");
  const query = usePaged(scope("sales-orders", q, status), (cursor) =>
    call(api.GET("/api/v1/sales-orders", { params: { query: { cursor, q: q || undefined, status: status || undefined } } })),
  );
  return (
    <>
      <Search value={q} onChange={setQ}>
        <StatusFilter labels={SALE} value={status} onChange={setStatus} />
      </Search>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No orders here.">
        <DataTable
          caption="Orders"
          rows={query.rows}
          rowKey={(o) => o.id}
          columns={[
            {
              header: "Order",
              cell: (o) => (
                <>
                  <Link to={`/sales/orders/${o.id}`} className={link}>
                    {o.number}
                  </Link>
                  <span className="block text-sm text-muted">{formatDate(o.created_at, timezone)}</span>
                </>
              ),
            },
            { header: "Customer", cell: (o) => o.customer_name },
            { header: "From", cell: (o) => o.warehouse_name },
            { header: "By", cell: (o) => o.created_by_name },
            { header: "Status", cell: (o) => <Badge tone={SALE[o.status][1]}>{SALE[o.status][0]}</Badge> },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
    </>
  );
}

function Quotations() {
  const scope = useScope();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState<keyof typeof QUOTE | "">("");
  const query = usePaged(scope("quotations", q, status), (cursor) =>
    call(api.GET("/api/v1/quotations", { params: { query: { cursor, q: q || undefined, status: status || undefined } } })),
  );
  return (
    <>
      <Search value={q} onChange={setQ}>
        <StatusFilter labels={QUOTE} value={status} onChange={setStatus} />
      </Search>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No quotations here.">
        <DataTable
          caption="Quotations"
          rows={query.rows}
          rowKey={(o) => o.id}
          columns={[
            {
              header: "Quotation",
              cell: (o) => (
                <Link to={`/sales/quotations/${o.id}`} className={link}>
                  {o.number}
                </Link>
              ),
            },
            { header: "Customer", cell: (o) => o.customer_name },
            {
              header: "Valid until",
              cell: (o) => (
                <span className={o.is_expired ? "text-red" : undefined}>
                  {formatDate(o.valid_until)}
                  {o.is_expired && ", expired"}
                </span>
              ),
            },
            { header: "By", cell: (o) => o.created_by_name },
            { header: "Status", cell: (o) => <Badge tone={QUOTE[o.status][1]}>{QUOTE[o.status][0]}</Badge> },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
    </>
  );
}

function Invoices() {
  const scope = useScope();
  const [q, setQ] = useState("");
  const [show, setShow] = useState("all");
  const query = usePaged(scope("invoices", q, show), (cursor) =>
    call(
      api.GET("/api/v1/invoices", {
        params: { query: { cursor, q: q || undefined, open_only: show === "open", overdue: show === "overdue" } },
      }),
    ),
  );
  return (
    <>
      <Search value={q} onChange={setQ}>
        <Field label="Show">
          <Select value={show} onChange={(e) => setShow(e.target.value)}>
            <option value="all">All invoices</option>
            <option value="open">Not fully paid</option>
            <option value="overdue">Overdue</option>
          </Select>
        </Field>
      </Search>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No invoices here.">
        <DataTable
          caption="Invoices"
          rows={query.rows}
          rowKey={(o) => o.id}
          columns={[
            {
              header: "Invoice",
              cell: (o) => (
                <>
                  <Link to={`/sales/invoices/${o.id}`} className={link}>
                    {o.number}
                  </Link>
                  <span className="block text-sm text-muted">{formatDate(o.issued_on)}</span>
                </>
              ),
            },
            { header: "Customer", cell: (o) => o.customer_name },
            {
              header: "Due",
              cell: (o) => (
                <span className={o.is_overdue ? "text-red" : undefined}>
                  {formatDate(o.due_on)}
                  {o.is_overdue && ", overdue"}
                </span>
              ),
            },
            { header: "Total", className: "tabular-nums", cell: (o) => money(o.total, o.currency) },
            {
              header: "Open",
              className: "tabular-nums",
              cell: (o) => (isMore(o.open) ? money(o.open, o.currency) : <Badge tone="good">Settled</Badge>),
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
    </>
  );
}

export function CreditActions({ note }: { note: Schemas["CreditNoteRow"] }) {
  const [refusing, setRefusing] = useState(false);
  const path = { params: { path: { note_id: note.id } } };
  const approve = useAction(
    () => call(api.POST("/api/v1/credit-notes/{note_id}/approve", { ...path, body: { note: "" } })),
    "Credit note issued",
  );
  const reject = useAction(
    (reason: string) => call(api.POST("/api/v1/credit-notes/{note_id}/reject", { ...path, body: { note: reason } })),
    "Credit note rejected",
    () => setRefusing(false),
  );
  if (note.number) return <Paper name={note.number} label="PDF" load={papers.creditNote(note.id)} />;
  if (!note.can_decide) return null;
  return (
    <>
      <span className="inline-flex gap-2">
        <Button size="sm" pending={approve.isPending} onClick={() => approve.mutate(undefined)}>
          Approve
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setRefusing(true)}>
          Reject
        </Button>
      </span>
      <FormError error={approve.error} />
      <ReasonDialog
        open={refusing}
        onClose={() => setRefusing(false)}
        title="Reject credit note"
        confirm="Reject"
        danger
        action={reject}
      />
    </>
  );
}

function Credits() {
  const scope = useScope();
  const query = usePaged(scope("credit-notes"), (cursor) =>
    call(api.GET("/api/v1/credit-notes", { params: { query: { cursor } } })),
  );
  return (
    <QueryState
      query={query}
      isEmpty={query.rows.length === 0}
      empty="No credit notes. They are requested on the invoice they correct."
    >
      <DataTable
        caption="Credit notes"
        rows={query.rows}
        rowKey={(n) => n.id}
        columns={[
          {
            header: "Credit note",
            cell: (n) => (
              <>
                <strong className="font-medium">{n.number ?? "Not issued yet"}</strong>
                <span className="block text-sm text-muted">
                  for{" "}
                  <Link to={`/sales/invoices/${n.invoice_id}`} className="text-teal underline underline-offset-3">
                    {n.invoice_number}
                  </Link>
                  , asked by {n.created_by_name}
                </span>
              </>
            ),
          },
          { header: "Customer", cell: (n) => n.customer_name },
          {
            header: "Why",
            cell: (n) => (
              <>
                {n.reason}
                <span className="block text-sm text-muted">{n.lines.join("; ")}</span>
              </>
            ),
          },
          { header: "Total", className: "tabular-nums", cell: (n) => money(n.total, n.currency) },
          { header: "Status", cell: (n) => <Badge tone={CREDIT[n.status][1]}>{CREDIT[n.status][0]}</Badge> },
          { header: "", cell: (n) => <CreditActions note={n} /> },
        ]}
      />
      <LoadMore query={query} />
    </QueryState>
  );
}

export function PaymentTable({ rows }: { rows: Schemas["CustomerPaymentOut"][] }) {
  const can = useCan();
  const [wrong, setWrong] = useState<Schemas["CustomerPaymentOut"]>();
  const [giving, setGiving] = useState<Schemas["CustomerPaymentOut"]>();
  const books = useBooks();
  const allocate = useAction(
    (id: string) =>
      call(
        api.POST("/api/v1/customer-payments/{payment_id}/allocate", {
          params: { path: { payment_id: id } },
          body: { allocations: null },
        }),
      ),
    "Payment used for open invoices",
  );
  const reverse = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/customer-payments/{payment_id}/reverse", {
          params: { path: { payment_id: wrong?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Payment reversed",
    () => setWrong(undefined),
  );
  return (
    <>
      <FormError error={allocate.error} />
      <DataTable
        caption="Payments"
        rows={rows}
        rowKey={(p) => p.id}
        columns={[
          {
            header: "Receipt",
            cell: (p) => (
              <>
                <strong className="font-medium">{p.number}</strong>
                <span className="block text-sm text-muted">{formatDate(p.received_on)}</span>
              </>
            ),
          },
          { header: "Customer", cell: (p) => p.customer_name },
          { header: "Paid by", cell: (p) => [METHODS[p.method], p.reference].filter(Boolean).join(", ") },
          { header: "Amount", className: "tabular-nums", cell: (p) => money(p.amount, p.currency) },
          {
            header: "Used for",
            cell: (p) =>
              p.reversed_at ? (
                <span className="text-red">Reversed: {p.reversal_reason}</span>
              ) : (
                <>
                  {p.invoices.join(", ")}
                  {isMore(p.refunded) && (
                    <span className="block text-sm text-muted">{money(p.refunded, p.currency)} paid back</span>
                  )}
                  {isMore(p.unallocated) && (
                    <span className="block text-sm text-amber">{money(p.unallocated, p.currency)} not used yet</span>
                  )}
                </>
              ),
          },
          {
            header: "",
            cell: (p) => (
              <span className="flex flex-wrap gap-2">
                <Paper name={p.number} label="Receipt" load={papers.receipt(p.id)} />
                {can("receivable:record") && !p.reversed_at && (
                  <>
                    {isMore(p.unallocated) && (
                      <Button variant="ghost" size="sm" onClick={() => allocate.mutate(p.id)}>
                        Use for open invoices
                      </Button>
                    )}
                    {isMore(p.unallocated) && books.data?.started && (
                      <Button variant="ghost" size="sm" aria-label={`Pay back ${p.number}`} onClick={() => setGiving(p)}>
                        Pay back
                      </Button>
                    )}
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`Reverse ${p.number}`}
                      onClick={() => setWrong(p)}
                    >
                      Reverse
                    </Button>
                  </>
                )}
              </span>
            ),
          },
        ]}
      />
      <Dialog open={!!giving} onOpenChange={() => setGiving(undefined)} title={`Pay back ${giving?.number ?? ""}`}>
        {giving && <RefundForm payment={giving} onDone={() => setGiving(undefined)} />}
      </Dialog>
      <ReasonDialog
        open={!!wrong}
        onClose={() => setWrong(undefined)}
        title={`Reverse ${wrong?.number ?? ""}`}
        description="For a payment that was entered wrongly or did not arrive. Its invoices are open again. No money is moved."
        confirm="Reverse payment"
        danger
        action={reverse}
      />
    </>
  );
}

function Payments() {
  const scope = useScope();
  const [q, setQ] = useState("");
  const query = usePaged(scope("customer-payments", q), (cursor) =>
    call(api.GET("/api/v1/customer-payments", { params: { query: { cursor, q: q || undefined } } })),
  );
  return (
    <>
      <div className="mb-5 max-w-sm">
        <Field label="Receipt, reference or customer">
          <Input type="search" maxLength={60} value={q} onChange={(e) => setQ(e.target.value)} />
        </Field>
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No payments here.">
        <PaymentTable rows={query.rows} />
        <LoadMore query={query} />
      </QueryState>
    </>
  );
}

function Owed() {
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const query = useQuery({ queryKey: scope("receivables"), queryFn: () => call(api.GET("/api/v1/receivables")) });
  const cell = (value: string, late = false) =>
    isMore(value) ? <span className={late ? "text-red" : undefined}>{money(value, "").trim()}</span> : "-";
  const n = "tabular-nums";
  return (
    <QueryState query={query} isEmpty={query.data?.length === 0} empty="Nobody owes anything.">
      <p className="mb-4 text-muted">In {base}, by days after the due date.</p>
      <DataTable
        caption="What customers owe"
        rows={query.data ?? []}
        rowKey={(r) => r.customer_id}
        columns={[
          {
            header: "Customer",
            cell: (r) => (
              <Link to={`/customers/${r.customer_id}`} className={link}>
                {r.customer_name}
              </Link>
            ),
          },
          { header: "Not due", className: n, cell: (r) => cell(r.not_due) },
          { header: "1 to 30 days", className: n, cell: (r) => cell(r.days_1_30, true) },
          { header: "31 to 60", className: n, cell: (r) => cell(r.days_31_60, true) },
          { header: "61 to 90", className: n, cell: (r) => cell(r.days_61_90, true) },
          { header: "Over 90", className: n, cell: (r) => cell(r.days_over_90, true) },
          { header: "Total", className: n, cell: (r) => <strong>{cell(r.total)}</strong> },
          { header: "Paid, not used", className: n, cell: (r) => cell(r.unallocated) },
        ]}
      />
    </QueryState>
  );
}
