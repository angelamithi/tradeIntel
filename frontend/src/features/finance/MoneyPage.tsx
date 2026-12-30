import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { Documents } from "@/components/Documents";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Select } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { Tabs, useTab } from "@/components/ui/tabs";
import { formatDate, formatDateTime } from "@/components/utils";
import { today } from "@/features/purchasing/labels";
import { money } from "@/features/research/labels";
import { CustomerPicker } from "@/features/sales/SaleForm";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { usePaged } from "@/services/paged";
import { Bank } from "./Bank";
import { ExpenseForm, Form, PayForm } from "./forms";
import { DECISION, link, problem, useBooks } from "./labels";

const n = "tabular-nums";
const TABS = {
  expenses: "Expenses",
  owed: "What we owe",
  paid: "Payments made",
  refunds: "Paid back",
  reported: "Reported payments",
  bank: "Bank statements",
};
type Tab = keyof typeof TABS;

export default function MoneyPage() {
  const can = useCan();
  const read = can("accounting:read");
  const show: Record<Tab, boolean> = {
    expenses: can("expense:create") || can("expense:approve") || read,
    owed: read || can("payment:record"),
    paid: read || can("payment:record"),
    refunds: read || can("receivable:record") || can("expense:approve"),
    reported: can("receivable:record"),
    bank: can("bank:reconcile"),
  };
  const tabs = Object.fromEntries(Object.entries(TABS).filter(([k]) => show[k as Tab])) as Record<Tab, string>;
  const [tab, setTab] = useTab(tabs, (Object.keys(tabs)[0] ?? "expenses") as Tab);
  const books = useBooks();
  return (
    <>
      <PageHeader title="Money" description="Costs, debts and payments. TradeIntel records money, it never moves any." />
      <QueryState query={books}>
        {books.data?.started ? (
          <>
            <Tabs label="Money" tabs={tabs} current={tab} onChange={setTab} />
            {tab === "expenses" && <Expenses />}
            {tab === "owed" && <Owed />}
            {tab === "paid" && <Paid />}
            {tab === "refunds" && <Refunds />}
            {tab === "reported" && <Reported />}
            {tab === "bank" && <Bank />}
          </>
        ) : (
          <NotStarted />
        )}
      </QueryState>
    </>
  );
}

export function NotStarted() {
  const can = useCan();
  return (
    <p className="rounded-md bg-mist px-5 py-8 text-muted">
      The books are not started yet.{" "}
      {can("accounting:manage") ? (
        <Link to="/books" className={link}>
          Start them
        </Link>
      ) : (
        "Ask the owner or the accountant to start them."
      )}
    </p>
  );
}

function Decide({
  name,
  approve,
  reject,
  done,
}: {
  name: string;
  approve: () => Promise<unknown>;
  reject: (note: string) => Promise<unknown>;
  done: string;
}) {
  const [refusing, setRefusing] = useState(false);
  const yes = useAction(approve, done);
  const no = useAction(reject, "Rejected", () => setRefusing(false));
  return (
    <>
      <span className="inline-flex gap-2">
        <Button size="sm" aria-label={`Approve ${name}`} pending={yes.isPending} onClick={() => yes.mutate(undefined as never)}>
          Approve
        </Button>
        <Button size="sm" variant="ghost" aria-label={`Reject ${name}`} onClick={() => setRefusing(true)}>
          Reject
        </Button>
      </span>
      <FormError error={yes.error} />
      <ReasonDialog
        open={refusing}
        onClose={() => setRefusing(false)}
        title={`Reject ${name}`}
        confirm="Reject"
        danger
        action={no}
      />
    </>
  );
}
export { Decide };

function Expenses() {
  const can = useCan();
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const [status, setStatus] = useState("");
  const [adding, setAdding] = useState(false);
  const [voiding, setVoiding] = useState<Schemas["ExpenseOut"]>();
  const [bill, setBill] = useState<Schemas["ExpenseOut"]>();
  const query = usePaged(scope("expenses", status), (cursor) =>
    call(api.GET("/api/v1/expenses", { params: { query: { cursor, status: status || undefined } } })),
  );
  const cancel = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/expenses/{expense_id}/void", {
          params: { path: { expense_id: voiding?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Expense cancelled",
    () => setVoiding(undefined),
  );
  return (
    <>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <Field label="Status">
          <Select value={status} onChange={(e) => setStatus(e.target.value)}>
            <option value="">All</option>
            {Object.entries(DECISION).map(([v, [l]]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        {can("expense:create") && <Button onClick={() => setAdding(true)}>New expense</Button>}
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No expenses here.">
        <DataTable
          caption="Expenses"
          rows={query.rows}
          rowKey={(e) => e.id}
          columns={[
            {
              header: "Expense",
              cell: (e) => (
                <>
                  <strong className="font-medium">{e.payee}</strong>
                  <span className="block text-sm text-muted">
                    {e.number}, {e.description}
                  </span>
                </>
              ),
            },
            {
              header: "Kind",
              cell: (e) => (
                <>
                  {e.account}
                  {e.branch_name && <span className="block text-sm text-muted">{e.branch_name}</span>}
                </>
              ),
            },
            {
              header: "Date",
              cell: (e) => (
                <>
                  {formatDate(e.expense_on)}
                  <span className="block text-sm text-muted">by {e.created_by_name}</span>
                </>
              ),
            },
            {
              header: "Amount",
              className: n,
              cell: (e) => (
                <>
                  {money(e.total, base)}
                  {Number(e.open) > 0 && <span className="block text-sm text-amber">{money(e.open, base)} not paid</span>}
                </>
              ),
            },
            {
              header: "Status",
              cell: (e) => (
                <>
                  <Badge tone={DECISION[e.status][1]}>{DECISION[e.status][0]}</Badge>
                  {e.decision_note && <span className="block text-sm text-muted">{e.decision_note}</span>}
                </>
              ),
            },
            {
              header: "",
              cell: (e) => {
                const path = { params: { path: { expense_id: e.id } } };
                const bill = (
                  <Button size="sm" variant="ghost" aria-label={`Bill of ${e.number}`} onClick={() => setBill(e)}>
                    Bill
                  </Button>
                );
                if (e.can_decide)
                  return (
                    <>
                      {bill}
                    <Decide
                      name={e.number}
                      done="Expense approved"
                      approve={() => call(api.POST("/api/v1/expenses/{expense_id}/approve", { ...path, body: { note: "" } }))}
                      reject={(note) => call(api.POST("/api/v1/expenses/{expense_id}/reject", { ...path, body: { note } }))}
                      />
                    </>
                  );
                if (e.status !== "approved" || !can("expense:approve") || e.open !== e.total) return bill;
                return (
                  <>
                    {bill}
                    <Button size="sm" variant="ghost" aria-label={`Cancel ${e.number}`} onClick={() => setVoiding(e)}>
                      Cancel
                    </Button>
                  </>
                );
              },
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog open={adding} onOpenChange={setAdding} title="New expense" description="Counts once somebody else approved it.">
        <ExpenseForm onDone={() => setAdding(false)} />
      </Dialog>
      <Dialog open={!!bill} onOpenChange={() => setBill(undefined)} title={`Bill of ${bill?.number}`}>
        {bill && <Documents owner="expense" id={bill.id} editable={bill.status === "submitted" && can("expense:create")} />}
      </Dialog>
      <ReasonDialog
        open={!!voiding}
        onClose={() => setVoiding(undefined)}
        title={`Cancel ${voiding?.number ?? ""}`}
        description="For an expense that was approved by mistake. The books keep both entries."
        confirm="Cancel expense"
        danger
        action={cancel}
      />
    </>
  );
}

function Owed() {
  const can = useCan();
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const [paying, setPaying] = useState<Schemas["PayableOut"]>();
  const query = useQuery({ queryKey: scope("payables"), queryFn: () => call(api.GET("/api/v1/payables")) });
  const rows = query.data ?? [];
  const total = rows.reduce((s, r) => s + Math.max(Number(r.base_open ?? 0), 0), 0);
  return (
    <QueryState query={query} isEmpty={rows.length === 0} empty="Nothing is owed.">
      <p className="mb-4">
        In total <strong>{money(total.toFixed(2), base)}</strong>, at today's exchange rates.
      </p>
      <DataTable
        caption="What we owe"
        rows={rows}
        rowKey={(r) => r.id}
        columns={[
          {
            header: "To",
            cell: (r) => (
              <>
                <strong className="font-medium">{r.payee}</strong>
                <span className="block text-sm text-muted">
                  {r.number}, {r.description}
                </span>
              </>
            ),
          },
          {
            header: "Date",
            cell: (r) => (
              <span className={r.has_due_date && r.day < today() ? "text-red" : undefined}>
                {r.has_due_date ? "Due " : "Since "}
                {formatDate(r.day)}
              </span>
            ),
          },
          { header: "Amount", className: n, cell: (r) => money(r.amount, r.currency) },
          {
            header: "Open",
            className: n,
            cell: (r) => (
              <>
                {Number(r.open) < 0 ? `${money(String(-Number(r.open)), r.currency)} in advance` : money(r.open, r.currency)}
                {r.currency !== base && (
                  <span className="block text-sm text-muted">
                    {r.base_open === null ? "No exchange rate" : money(r.base_open, base)}
                  </span>
                )}
              </>
            ),
          },
          {
            header: "",
            cell: (r) => {
              if (r.kind === "order")
                return can("purchase:read_cost") ? (
                  <Link to={`/purchasing/${r.id}`} className={link}>
                    Open order
                  </Link>
                ) : null;
              return can("payment:record") ? (
                <Button size="sm" variant="secondary" aria-label={`Record payment for ${r.number}`} onClick={() => setPaying(r)}>
                  Record payment
                </Button>
              ) : null;
            },
          },
        ]}
      />
      <Dialog open={!!paying} onOpenChange={() => setPaying(undefined)} title={`Payment to ${paying?.payee ?? ""}`}>
        {paying && <PayForm p={paying} onDone={() => setPaying(undefined)} />}
      </Dialog>
    </QueryState>
  );
}

function Paid() {
  const can = useCan();
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const [wrong, setWrong] = useState<Schemas["DisbursementOut"]>();
  const query = usePaged(scope("disbursements"), (cursor) =>
    call(api.GET("/api/v1/disbursements", { params: { query: { cursor } } })),
  );
  const reverse = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/disbursements/{disbursement_id}/reverse", {
          params: { path: { disbursement_id: wrong?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Payment reversed",
    () => setWrong(undefined),
  );
  return (
    <QueryState
      query={query}
      isEmpty={query.rows.length === 0}
      empty="No payments for expenses or shipments yet. Payments to suppliers are on their orders."
    >
      <DataTable
        caption="Payments made"
        rows={query.rows}
        rowKey={(d) => d.id}
        columns={[
          {
            header: "Payment",
            cell: (d) => (
              <>
                <strong className="font-medium">{d.paid_for}</strong>
                <span className="block text-sm text-muted">{[d.number, d.reference].filter(Boolean).join(", ")}</span>
              </>
            ),
          },
          { header: "Date", cell: (d) => formatDate(d.paid_on) },
          { header: "From", cell: (d) => d.money_account },
          {
            header: "Amount",
            className: n,
            cell: (d) => (
              <>
                {money(d.amount, d.currency)}
                {d.currency !== base && <span className="block text-sm text-muted">{money(d.base_amount, base)}</span>}
              </>
            ),
          },
          {
            header: "",
            cell: (d) =>
              d.reversed_at ? (
                <span className="text-red">Reversed: {d.reversal_reason}</span>
              ) : can("payment:record") ? (
                <Button size="sm" variant="ghost" aria-label={`Reverse ${d.number}`} onClick={() => setWrong(d)}>
                  Reverse
                </Button>
              ) : null,
          },
        ]}
      />
      <LoadMore query={query} />
      <ReasonDialog
        open={!!wrong}
        onClose={() => setWrong(undefined)}
        title={`Reverse ${wrong?.number ?? ""}`}
        description="For a payment that was entered wrongly. No money is moved."
        confirm="Reverse payment"
        danger
        action={reverse}
      />
    </QueryState>
  );
}

function Refunds() {
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const query = usePaged(scope("customer-refunds"), (cursor) =>
    call(api.GET("/api/v1/customer-refunds", { params: { query: { cursor } } })),
  );
  return (
    <QueryState
      query={query}
      isEmpty={query.rows.length === 0}
      empty="Nothing was paid back. Start from a payment that is not fully used, under Sales."
    >
      <DataTable
        caption="Paid back to customers"
        rows={query.rows}
        rowKey={(r) => r.id}
        columns={[
          {
            header: "Customer",
            cell: (r) => (
              <>
                <strong className="font-medium">{r.customer_name}</strong>
                <span className="block text-sm text-muted">
                  {r.number}, from {r.payment_number}
                </span>
              </>
            ),
          },
          { header: "Why", cell: (r) => r.reason },
          { header: "Date", cell: (r) => `${formatDate(r.paid_on)}, ${r.money_account}` },
          { header: "Amount", className: n, cell: (r) => money(r.amount, base) },
          { header: "Status", cell: (r) => <Badge tone={DECISION[r.status][1]}>{DECISION[r.status][0]}</Badge> },
          {
            header: "",
            cell: (r) => {
              const path = { params: { path: { refund_id: r.id } } };
              return r.can_decide ? (
                <Decide
                  name={r.number}
                  done="Approved"
                  approve={() => call(api.POST("/api/v1/customer-refunds/{refund_id}/approve", { ...path, body: { note: "" } }))}
                  reject={(note) => call(api.POST("/api/v1/customer-refunds/{refund_id}/reject", { ...path, body: { note } }))}
                />
              ) : null;
            },
          },
        ]}
      />
      <LoadMore query={query} />
    </QueryState>
  );
}

type Notice = Schemas["NoticeOut"];

/** What payment providers told us. Most become payments by themselves, the rest is decided here. */
function Reported() {
  const scope = useScope();
  const { timezone } = useTenant();
  const [open, setOpen] = useState(true);
  const [giving, setGiving] = useState<Notice>();
  const [ignoring, setIgnoring] = useState<Notice>();
  const query = usePaged(scope("payment-notices", open), (cursor) =>
    call(api.GET("/api/v1/payment-notices", { params: { query: { cursor, open_only: open } } })),
  );
  const ignore = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/payment-notices/{notice_id}/ignore", {
          params: { path: { notice_id: ignoring?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Message set aside",
    () => setIgnoring(undefined),
  );
  return (
    <>
      <div className="mb-5 max-w-xs">
        <Field label="Show">
          <Select value={open ? "open" : "all"} onChange={(e) => setOpen(e.target.value === "open")}>
            <option value="open">Needs a decision</option>
            <option value="all">All messages</option>
          </Select>
        </Field>
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No messages here.">
        <DataTable
          caption="Reported payments"
          rows={query.rows}
          rowKey={(r) => r.id}
          columns={[
            {
              header: "Payment",
              cell: (r) => (
                <>
                  <strong className="font-medium">{r.transaction_id}</strong> {r.is_sandbox && <Badge tone="warn">Sandbox, no real money</Badge>}
                  <span className="block text-sm text-muted">
                    {r.connection_name}, {formatDateTime(r.paid_at, timezone)}
                  </span>
                </>
              ),
            },
            { header: "Payer wrote", cell: (r) => r.account_reference || "Nothing" },
            { header: "Amount", className: n, cell: (r) => money(r.amount, r.currency) },
            {
              header: "Result",
              cell: (r) =>
                r.status === "recorded" ? (
                  <Badge tone="good">Recorded as {r.payment_number}</Badge>
                ) : r.status === "ignored" ? (
                  <Badge>Set aside</Badge>
                ) : (
                  problem(r.problem) || "Being worked on"
                ),
            },
            {
              header: "",
              cell: (r) =>
                r.status === "received" ? (
                  <span className="inline-flex gap-2">
                    <Button size="sm" onClick={() => setGiving(r)} aria-label={`Choose customer for ${r.transaction_id}`}>
                      Choose customer
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => setIgnoring(r)} aria-label={`Set ${r.transaction_id} aside`}>
                      Set aside
                    </Button>
                  </span>
                ) : null,
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog
        open={!!giving}
        onOpenChange={() => setGiving(undefined)}
        title="Whose payment is this?"
        description="It is recorded and used for the oldest open invoices of the customer."
      >
        {giving && <Assign notice={giving} onDone={() => setGiving(undefined)} />}
      </Dialog>
      <ReasonDialog
        open={!!ignoring}
        onClose={() => setIgnoring(undefined)}
        title={`Set ${ignoring?.transaction_id ?? ""} aside`}
        description="For a message that is no payment of a customer, or one that was already recorded."
        confirm="Set aside"
        action={ignore}
      />
    </>
  );
}

function Assign({ notice, onDone }: { notice: Notice; onDone: () => void }) {
  const [customer, setCustomer] = useState("");
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/payment-notices/{notice_id}/assign", {
          params: { path: { notice_id: notice.id } },
          body: { customer_id: customer },
        }),
      ),
    "Payment recorded",
    onDone,
  );
  return (
    <Form action={save} submit={`Record ${money(notice.amount, notice.currency)}`}>
      <CustomerPicker value={customer} onChange={setCustomer} />
    </Form>
  );
}
