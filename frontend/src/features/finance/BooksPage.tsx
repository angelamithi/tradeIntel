import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { Tabs, useTab } from "@/components/ui/tabs";
import { formatDate, formatDateTime } from "@/components/utils";
import { today } from "@/features/purchasing/labels";
import { money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { usePaged } from "@/services/paged";
import { Decide, NotStarted } from "./MoneyPage";
import { AccountForm, Form, JournalForm } from "./forms";
import { DECISION, TYPES, month, problem, useAccounts, useBooks } from "./labels";
import { LedgerView, Reports } from "./Reports";

const TABS = { reports: "Reports", journal: "Journal", hand: "Entries by hand", accounts: "Accounts", months: "Months" };

export default function BooksPage() {
  const can = useCan();
  const { timezone } = useTenant();
  const books = useBooks();
  const [tab, setTab] = useTab(TABS, "reports");
  const post = useAction(() => call(api.POST("/api/v1/accounting/post")), "The books are up to date");
  const b = books.data;
  if (!can("accounting:read")) return <PageHeader title="Books" description="Your role does not show the books." />;
  return (
    <>
      <PageHeader
        title="Books"
        description="Entries follow from purchases, stock, sales and payments by themselves."
        action={
          b?.started && (
            <span className="flex flex-wrap items-center gap-3 text-sm text-muted">
              {b.posted_until ? `Up to ${formatDateTime(b.posted_until, timezone)}` : "Nothing posted yet"}
              <Button size="sm" variant="secondary" pending={post.isPending} onClick={() => post.mutate(undefined)}>
                Post now
              </Button>
            </span>
          )
        }
      />
      <QueryState query={books}>
        {b?.started ? (
          <>
            <FormError error={post.error} />
            {b.waiting.length > 0 && (
              <div role="status" className="mb-5 rounded-md bg-amber-tint px-4 py-3 text-amber">
                <strong>Not in the books yet:</strong>{" "}
                {b.waiting.map((w) => `${w.number} (${problem(w.problem).toLowerCase()})`).join("; ")}
              </div>
            )}
            <Tabs label="Books" tabs={TABS} current={tab} onChange={setTab} />
            {tab === "reports" && <Reports />}
            {tab === "journal" && <Journal />}
            {tab === "hand" && <ByHand />}
            {tab === "accounts" && <Accounts />}
            {tab === "months" && <Months />}
          </>
        ) : can("accounting:manage") ? (
          <Start />
        ) : (
          <NotStarted />
        )}
      </QueryState>
    </>
  );
}

function Start() {
  const [first, setFirst] = useState("1");
  const start = useAction(
    () => call(api.POST("/api/v1/accounting/start", { body: { year_starts_in: Number(first) } })),
    "The books are started",
  );
  return (
    <div className="max-w-xl">
      <h2 className="mb-2 text-xl">Start the books</h2>
      <p className="mb-3 text-muted">
        TradeIntel creates a list of accounts and enters every purchase, sale, payment and change of stock recorded so far.
        Enter opening money, loans and capital by hand afterwards.
      </p>
      <p className="mb-5 text-muted">
        The accounts are a proposal. Go through them with your accountant before you rely on the reports.
      </p>
      <Form action={start} submit="Start the books">
        <Field label="Your financial year starts in">
          <Select value={first} onChange={(e) => setFirst(e.target.value)}>
            {Array.from({ length: 12 }, (_, i) => (
              <option key={i} value={i + 1}>
                {month(`2026-${String(i + 1).padStart(2, "0")}-01`).split(" ")[0]}
              </option>
            ))}
          </Select>
        </Field>
      </Form>
    </div>
  );
}

function EntryLines({ lines }: { lines: Schemas["EntryLineOut"][] }) {
  const { base_currency: base } = useTenant();
  return (
    <ul className="grid gap-1.5 tabular-nums md:gap-0.5">
      {lines.map((x, i) => {
        const debit = Number(x.debit) > 0;
        return (
          <li key={i} className="md:grid md:grid-cols-[1fr_8rem_8rem] md:gap-3">
            <span className={debit ? undefined : "md:pl-4"}>{x.account}</span>
            <span className={debit ? "block md:text-right" : "block md:col-start-3 md:text-right"}>
              <span className="text-sm text-muted md:sr-only">{debit ? "Debit " : "Credit "}</span>
              {money(debit ? x.debit : x.credit, base)}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

function Journal() {
  const can = useCan();
  const scope = useScope();
  const [q, setQ] = useState("");
  const [reversing, setReversing] = useState<Schemas["EntryOut"]>();
  const query = usePaged(scope("journal-entries", q), (cursor) =>
    call(api.GET("/api/v1/journal-entries", { params: { query: { cursor, q: q || undefined } } })),
  );
  const reverse = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/journal-entries/{entry_id}/reverse", {
          params: { path: { entry_id: reversing?.id ?? "" } },
          body: { entry_on: today(), reason },
        }),
      ),
    "Opposite entry sent for approval",
    () => setReversing(undefined),
  );
  return (
    <>
      <div className="mb-5 max-w-sm">
        <Field label="Number or description">
          <Input type="search" maxLength={60} value={q} onChange={(e) => setQ(e.target.value)} />
        </Field>
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No entries here.">
        <DataTable
          caption="Journal"
          rows={query.rows}
          rowKey={(e) => e.id}
          columns={[
            {
              header: "Entry",
              cell: (e) => (
                <>
                  <strong className="font-medium">
                    {e.number}. {e.description}
                  </strong>
                  <span className="block text-sm text-muted">
                    {e.source_number}, {formatDate(e.posted_on)}
                    {e.posted_on !== e.source_date && `, of ${formatDate(e.source_date)}`}
                  </span>
                  {e.approved_by_name && (
                    <span className="block text-sm text-muted">Approved by {e.approved_by_name}</span>
                  )}
                </>
              ),
            },
            { header: "Debit and credit", cell: (e) => <EntryLines lines={e.lines} /> },
            {
              header: "",
              cell: (e) =>
                e.source_kind === "manual" && can("journal:create") ? (
                  <Button size="sm" variant="ghost" aria-label={`Reverse entry ${e.number}`} onClick={() => setReversing(e)}>
                    Reverse
                  </Button>
                ) : null,
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <ReasonDialog
        open={!!reversing}
        onClose={() => setReversing(undefined)}
        title={`Reverse entry ${reversing?.number ?? ""}`}
        description="Proposes the opposite entry with today's date. Entries are never changed or deleted."
        confirm="Send for approval"
        action={reverse}
      />
    </>
  );
}

function ByHand() {
  const can = useCan();
  const scope = useScope();
  const [adding, setAdding] = useState(false);
  const query = usePaged(scope("journals"), (cursor) =>
    call(api.GET("/api/v1/journals", { params: { query: { cursor } } })),
  );
  return (
    <>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-4">
        <p className="max-w-[60ch] text-muted">
          For what no other page knows: opening money, capital, loans, wear of equipment. Somebody else approves each entry.
        </p>
        {can("journal:create") && <Button onClick={() => setAdding(true)}>New entry</Button>}
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No entries by hand yet.">
        <DataTable
          caption="Entries by hand"
          rows={query.rows}
          rowKey={(j) => j.id}
          columns={[
            {
              header: "Entry",
              cell: (j) => (
                <>
                  <strong className="font-medium">{j.description}</strong>
                  <span className="block text-sm text-muted">
                    {j.number}, {formatDate(j.entry_on)}, by {j.created_by_name}
                  </span>
                </>
              ),
            },
            { header: "Debit and credit", cell: (j) => <EntryLines lines={j.lines} /> },
            {
              header: "Status",
              cell: (j) => (
                <>
                  <Badge tone={DECISION[j.status][1]}>{DECISION[j.status][0]}</Badge>
                  {j.decision_note && <span className="block text-sm text-muted">{j.decision_note}</span>}
                </>
              ),
            },
            {
              header: "",
              cell: (j) => {
                const path = { params: { path: { journal_id: j.id } } };
                return j.can_decide ? (
                  <Decide
                    name={j.number}
                    done="Entry approved"
                    approve={() => call(api.POST("/api/v1/journals/{journal_id}/approve", { ...path, body: { note: "" } }))}
                    reject={(note) => call(api.POST("/api/v1/journals/{journal_id}/reject", { ...path, body: { note } }))}
                  />
                ) : null;
              },
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog open={adding} onOpenChange={setAdding} title="New entry">
        <JournalForm onDone={() => setAdding(false)} />
      </Dialog>
    </>
  );
}

function Accounts() {
  const can = useCan();
  const { base_currency: base } = useTenant();
  const query = useAccounts();
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<Schemas["LedgerAccountOut"]>();
  const update = useAction(
    (a: Schemas["LedgerAccountOut"]) =>
      call(
        api.PATCH("/api/v1/accounts/{account_id}", {
          params: { path: { account_id: a.id } },
          body: { is_active: !a.is_active },
        }),
      ),
    "Account changed",
  );
  return (
    <>
      {can("accounting:manage") && (
        <Button className="mb-5" onClick={() => setAdding(true)}>
          Add account
        </Button>
      )}
      <FormError error={update.error} />
      <QueryState query={query}>
        <DataTable
          caption="Accounts"
          rows={query.data ?? []}
          rowKey={(a) => a.id}
          columns={[
            {
              header: "Account",
              cell: (a) => (
                <Button variant="link" className="text-left" onClick={() => setOpen(a)}>
                  {a.code} {a.name}
                </Button>
              ),
            },
            { header: "Kind", cell: (a) => TYPES[a.type] },
            {
              header: "Balance",
              className: "tabular-nums",
              cell: (a) => money(String(Number(a.balance ?? 0) * (["asset", "expense", "cost_of_sales"].includes(a.type) ? 1 : -1)), base),
            },
            {
              header: "",
              cell: (a) => (
                <>
                  {a.is_control && <span className="text-sm text-muted">Filled by TradeIntel only</span>}
                  {!a.is_active && <Badge>Not used</Badge>}{" "}
                  {!a.role && can("accounting:manage") && (
                    <Button
                      size="sm"
                      variant="ghost"
                      aria-label={`${a.is_active ? "Stop using" : "Use again"} ${a.name}`}
                      onClick={() => update.mutate(a)}
                    >
                      {a.is_active ? "Stop using" : "Use again"}
                    </Button>
                  )}
                </>
              ),
            },
          ]}
        />
      </QueryState>
      <Dialog open={adding} onOpenChange={setAdding} title="Add account">
        <AccountForm onDone={() => setAdding(false)} />
      </Dialog>
      <Dialog open={!!open} onOpenChange={() => setOpen(undefined)} title={open ? `${open.code} ${open.name}` : ""}>
        {open && <LedgerView account={open.id} />}
      </Dialog>
    </>
  );
}

function Months() {
  const scope = useScope();
  const { timezone } = useTenant();
  const [reopening, setReopening] = useState<string>();
  const query = useQuery({ queryKey: scope("months"), queryFn: () => call(api.GET("/api/v1/fiscal-periods")) });
  const close = useAction(
    (day: string) => call(api.POST("/api/v1/fiscal-periods/{month}/close", { params: { path: { month: day } } })),
    "Month closed",
  );
  const reopen = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/fiscal-periods/{month}/reopen", {
          params: { path: { month: reopening ?? "" } },
          body: { reason },
        }),
      ),
    "Month open again",
    () => setReopening(undefined),
  );
  return (
    <>
      <p className="mb-5 max-w-[65ch] text-muted">
        Close a month once its reports are final. Nothing can change it afterwards: a late record of that month counts in the
        first open one.
      </p>
      <FormError error={close.error} />
      <QueryState query={query} isEmpty={query.data?.length === 0} empty="Nothing posted yet.">
        <DataTable
          caption="Months"
          rows={query.data ?? []}
          rowKey={(m) => m.month}
          columns={[
            { header: "Month", cell: (m) => <strong className="font-medium">{month(m.month)}</strong> },
            {
              header: "Status",
              cell: (m) => (
                <>
                  <Badge tone={m.status === "closed" ? "good" : "plain"}>{m.status === "closed" ? "Closed" : "Open"}</Badge>
                  {m.changed_by_name && m.changed_at && (
                    <span className="block text-sm text-muted">
                      {m.changed_by_name}, {formatDateTime(m.changed_at, timezone)}
                      {m.reason && `: ${m.reason}`}
                    </span>
                  )}
                </>
              ),
            },
            {
              header: "",
              cell: (m) =>
                m.can_close ? (
                  <Button size="sm" pending={close.isPending} onClick={() => close.mutate(m.month)}>
                    Close {month(m.month)}
                  </Button>
                ) : m.can_reopen ? (
                  <Button size="sm" variant="ghost" onClick={() => setReopening(m.month)}>
                    Open again
                  </Button>
                ) : null,
            },
          ]}
        />
      </QueryState>
      <ReasonDialog
        open={!!reopening}
        onClose={() => setReopening(undefined)}
        title={`Open ${reopening ? month(reopening) : ""} again`}
        description="Reports of this month can change afterwards. The reason stays on record."
        confirm="Open again"
        danger
        action={reopen}
      />
    </>
  );
}
