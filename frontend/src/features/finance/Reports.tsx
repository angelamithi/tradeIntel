import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Field, Input, Select } from "@/components/ui/form";
import { DataTable, QueryState } from "@/components/ui/page";
import { cn, formatDate } from "@/components/utils";
import { plain } from "@/features/opportunities/labels";
import { today } from "@/features/purchasing/labels";
import { money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";
import { errorMessage } from "@/services/errors";

const KINDS = {
  profit: "Profit and loss",
  balance: "Balance sheet",
  cash: "Cash flow",
  tax: "Sales tax",
  trial: "Trial balance",
  check: "Check of the books",
};
type Kind = keyof typeof KINDS;
const n = "text-right tabular-nums";

export function periods(day: string): Record<string, [string, string]> {
  const [y, m] = day.split("-").map(Number) as [number, number];
  const iso = (year: number, month: number, d: number) => new Date(Date.UTC(year, month, d)).toISOString().slice(0, 10);
  const quarter = Math.floor((m - 1) / 3) * 3;
  return {
    "This month": [iso(y, m - 1, 1), day],
    "Last month": [iso(y, m - 2, 1), iso(y, m - 1, 0)],
    "This quarter": [iso(y, quarter, 1), day],
    "Last quarter": [iso(y, quarter - 3, 1), iso(y, quarter, 0)],
    "This calendar year": [iso(y, 0, 1), day],
    "Last calendar year": [iso(y - 1, 0, 1), iso(y - 1, 11, 31)],
  };
}

export function Reports() {
  const can = useCan();
  const [kind, setKind] = useState<Kind>("profit");
  const choices = periods(today());
  const [name, setName] = useState("This month");
  const [own, setOwn] = useState<[string, string]>([choices["This month"]![0], today()]);
  const [from_day, to_day] = choices[name] ?? own;
  const span = { from_day, to_day };
  const [busy, setBusy] = useState(false);
  async function download() {
    setBusy(true);
    try {
      const text = await call(api.GET("/api/v1/reports/journal/export", { params: { query: span }, parseAs: "blob" }));
      const url = URL.createObjectURL(text as unknown as Blob);
      Object.assign(document.createElement("a"), { href: url, download: `journal-${from_day}-${to_day}.csv` }).click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
    } catch (e) {
      toast.error(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <div className="mb-6 flex flex-wrap items-end gap-4">
        <Field label="Report">
          <Select value={kind} onChange={(e) => setKind(e.target.value as Kind)}>
            {Object.entries(KINDS).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        {kind !== "check" && (
          <Field label={kind === "balance" ? "At the end of" : "Period"}>
            <Select value={name} onChange={(e) => setName(e.target.value)}>
              {[...Object.keys(choices), "Other days"].map((p) => (
                <option key={p}>{p}</option>
              ))}
            </Select>
          </Field>
        )}
        {name === "Other days" && kind !== "check" && (
          <>
            {kind !== "balance" && (
              <Field label="From">
                <Input type="date" max={own[1]} value={own[0]} onChange={(e) => setOwn([e.target.value, own[1]])} />
              </Field>
            )}
            <Field label="To">
              <Input type="date" value={own[1]} onChange={(e) => setOwn([own[0], e.target.value])} />
            </Field>
          </>
        )}
        {can("report:export") && (
          <Button variant="secondary" pending={busy} onClick={download}>
            Journal as CSV
          </Button>
        )}
      </div>
      {kind === "profit" && <Profit span={span} />}
      {kind === "balance" && <Balance day={to_day} />}
      {kind === "cash" && <Cash span={span} />}
      {kind === "tax" && <Tax span={span} />}
      {kind === "trial" && <Trial span={span} />}
      {kind === "check" && <Check />}
    </>
  );
}

interface Span {
  from_day: string;
  to_day: string;
}

/** Lines and totals of a statement. A real table, so that amounts are read together with their names. */
function Statement({
  caption,
  heads,
  children,
}: {
  caption: string;
  heads: string[];
  children: ReactNode;
}) {
  return (
    <table className="w-full max-w-3xl">
      <caption className="mb-2 text-left text-muted">{caption}</caption>
      <thead>
        <tr className="border-b text-sm text-muted">
          <th scope="col" className="py-2 text-left font-medium">
            Account
          </th>
          {heads.map((h) => (
            <th key={h} scope="col" className="py-2 pl-3 text-right font-medium">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>{children}</tbody>
    </table>
  );
}

function Rows({ title, lines, compare }: { title: string; lines: Schemas["ReportLine"][]; compare?: boolean }) {
  if (lines.length === 0) return null;
  return (
    <>
      <tr>
        <th scope="colgroup" colSpan={compare ? 3 : 2} className="pt-4 pb-1 text-left">
          {title}
        </th>
      </tr>
      {lines.map((x) => (
        <tr key={x.account_id}>
          <th scope="row" className="py-1 pl-3 text-left font-normal">
            {x.account}
          </th>
          <td className={n}>{money(x.amount, "").trim()}</td>
          {compare && <td className={cn(n, "text-muted")}>{money(x.before ?? "0", "").trim()}</td>}
        </tr>
      ))}
    </>
  );
}

function Total({ name, value, before, strong }: { name: string; value: string; before?: string; strong?: boolean }) {
  return (
    <tr className={cn("border-t", strong && "border-t-2 border-ink")}>
      <th scope="row" className="py-2 text-left font-semibold">
        {name}
      </th>
      <td className={cn(n, "font-semibold", Number(value) < 0 && "text-red")}>{money(value, "").trim()}</td>
      {before !== undefined && <td className={cn(n, "text-muted")}>{money(before, "").trim()}</td>}
    </tr>
  );
}

function Profit({ span }: { span: Span }) {
  const scope = useScope();
  const can = useCan();
  const [branch, setBranch] = useState("");
  const branches = useQuery({
    queryKey: scope("branch-list"),
    queryFn: () => call(api.GET("/api/v1/branches", { params: { query: { limit: 100 } } })),
    enabled: can("branch:read_all"),
  });
  const query = useQuery({
    queryKey: scope("report-profit", span, branch),
    queryFn: () =>
      call(api.GET("/api/v1/reports/profit-and-loss", { params: { query: { ...span, branch_id: branch || undefined } } })),
  });
  const p = query.data;
  const b = p?.before ?? undefined;
  return (
    <>
      {(branches.data?.items.length ?? 0) > 1 && (
        <div className="mb-5 max-w-xs">
          <Field label="Branch">
            <Select value={branch} onChange={(e) => setBranch(e.target.value)}>
              <option value="">Whole organisation</option>
              {branches.data?.items.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.name}
                </option>
              ))}
            </Select>
          </Field>
        </div>
      )}
      <QueryState query={query}>
        {p && (
          <>
            <Statement
              caption={`${formatDate(p.from_day)} to ${formatDate(p.to_day)}, in ${p.currency}`}
              heads={["This period", "Period before"]}
            >
              <Rows title="Income" lines={p.income} compare />
              <Total name="Net sales" value={p.net_sales} before={b?.net_sales} />
              <Rows title="Cost of goods" lines={p.cost_of_sales} compare />
              <Total
                name={`Gross profit${p.gross_margin_percent ? `, ${plain(p.gross_margin_percent)}%` : ""}`}
                value={p.gross_profit}
                before={b?.gross_profit}
              />
              <Rows title="Running costs" lines={p.expenses} compare />
              <Total name="Operating profit" value={p.operating_profit} before={b?.operating_profit} />
              <Rows title="Other results" lines={p.other} compare />
              <Total name="Result" value={p.result} before={b?.result} strong />
            </Statement>
            {branch && (
              <p className="mt-4 max-w-[65ch] text-sm text-muted">
                Only what belongs to this branch. Differences of exchange rates and costs without a branch are left out.
              </p>
            )}
          </>
        )}
      </QueryState>
    </>
  );
}

function Balance({ day }: { day: string }) {
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("report-balance", day),
    queryFn: () => call(api.GET("/api/v1/reports/balance-sheet", { params: { query: { day } } })),
  });
  const s = query.data;
  return (
    <QueryState query={query}>
      {s && (
        <Statement caption={`At the end of ${formatDate(s.day)}, in ${s.currency}`} heads={["Amount"]}>
          <Rows title="What we own" lines={s.assets} />
          <Total name="Total" value={s.total_assets} strong />
          <Rows title="What we owe" lines={s.liabilities} />
          <Total name="Total owed" value={s.total_liabilities} />
          <Rows
            title="Owners"
            lines={[
              ...s.equity,
              { account_id: "earlier", code: "", account: "Results of earlier years", amount: s.earlier_results, before: null },
              { account_id: "this", code: "", account: "Result of this year", amount: s.this_year, before: null },
            ]}
          />
          <Total name="Total of the owners" value={s.total_equity} />
          <Total name="Owed and owners" value={String(Number(s.total_liabilities) + Number(s.total_equity))} strong />
        </Statement>
      )}
    </QueryState>
  );
}

const CASH = { operating: "From trading", investing: "Equipment and other things bought", financing: "Owners and loans" };

function Cash({ span }: { span: Span }) {
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("report-cash", span),
    queryFn: () => call(api.GET("/api/v1/reports/cash-flow", { params: { query: span } })),
  });
  const c = query.data;
  return (
    <QueryState query={query}>
      {c && (
        <Statement caption={`${formatDate(c.from_day)} to ${formatDate(c.to_day)}, in ${c.currency}. Negative: money out.`} heads={["Amount"]}>
          <Total name="Money at the start" value={c.opening} />
          {c.groups.map((g) => (
            <Rows key={g.name} title={CASH[g.name]} lines={g.lines} />
          ))}
          <Total name="Change" value={c.change} />
          <Total name="Money at the end" value={c.closing} strong />
        </Statement>
      )}
    </QueryState>
  );
}

function Tax({ span }: { span: Span }) {
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const query = useQuery({
    queryKey: scope("report-tax", span),
    queryFn: () => call(api.GET("/api/v1/reports/tax", { params: { query: span } })),
  });
  const t = query.data;
  return (
    <QueryState query={query}>
      {t && (
        <div className="max-w-3xl">
          <p className="mb-4 max-w-[65ch] text-muted">
            Figures for the return that you or your accountant fill in. TradeIntel files nothing and gives no tax advice.
          </p>
          <DataTable
            caption="Sales by tax rate"
            rows={t.sales}
            rowKey={(r) => r.code + r.percent}
            columns={[
              { header: "Rate", cell: (r) => (r.code === "none" ? "Without tax" : `${r.code}, ${plain(r.percent)}%`) },
              { header: "Sales less credit notes", className: "tabular-nums", cell: (r) => money(r.net, base) },
              { header: "Tax", className: "tabular-nums", cell: (r) => money(r.tax, base) },
            ]}
          />
          <dl className="mt-5 grid max-w-md grid-cols-[1fr_auto] gap-x-6 gap-y-1 tabular-nums">
            <dt className="text-muted">Charged to customers</dt>
            <dd className="text-right">{money(t.collected, base)}</dd>
            <dt className="text-muted">To claim back, from bills and imports</dt>
            <dd className="text-right">{money(t.to_claim, base)}</dd>
            <dt className="font-semibold">Difference</dt>
            <dd className="text-right font-semibold">{money(t.difference, base)}</dd>
          </dl>
          {t.documents_without_reference > 0 && (
            <p className="mt-5 text-amber">
              {t.documents_without_reference} invoices or credit notes have no number of the tax authority.
            </p>
          )}
        </div>
      )}
    </QueryState>
  );
}

function Trial({ span }: { span: Span }) {
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("report-trial", span),
    queryFn: () => call(api.GET("/api/v1/reports/trial-balance", { params: { query: span } })),
  });
  const t = query.data;
  const cell = (v: string) => (Number(v) ? money(v, "").trim() : "-");
  return (
    <QueryState query={query} isEmpty={t?.rows.length === 0} empty="Nothing posted in this period.">
      {t && (
        <DataTable
          caption={`Trial balance in ${t.currency}`}
          rows={[
            ...t.rows,
            { account_id: "sum", code: "", account: "Total", type: "asset" as const, opening: "0", debit: t.debit, credit: t.credit, closing: "0" },
          ]}
          rowKey={(r) => r.account_id}
          columns={[
            {
              header: "Account",
              cell: (r) => (r.code ? `${r.code} ${r.account}` : <strong>{r.account}</strong>),
            },
            { header: "Before", className: "tabular-nums", cell: (r) => cell(r.opening) },
            { header: "Debit", className: "tabular-nums", cell: (r) => cell(r.debit) },
            { header: "Credit", className: "tabular-nums", cell: (r) => cell(r.credit) },
            { header: "After", className: "tabular-nums", cell: (r) => cell(r.closing) },
          ]}
        />
      )}
    </QueryState>
  );
}

function Check() {
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const query = useQuery({ queryKey: scope("controls"), queryFn: () => call(api.GET("/api/v1/reports/controls")) });
  const c = query.data;
  const wrong = c?.rows.filter((r) => Number(r.difference)).length ?? 0;
  return (
    <QueryState query={query}>
      {c && (
        <>
          <p role="status" className={cn("mb-4 max-w-[65ch]", (wrong > 0 || !c.balanced) && "text-red")}>
            {c.balanced && wrong === 0
              ? "The books agree with stock, invoices, payments and orders."
              : "The books and the records differ. Post again first: something may only be new."}
          </p>
          <DataTable
            caption="Books and records"
            rows={c.rows}
            rowKey={(r) => r.account_id}
            columns={[
              { header: "Account", cell: (r) => r.account },
              { header: "Books", className: "tabular-nums", cell: (r) => money(r.books, base) },
              { header: "Records", className: "tabular-nums", cell: (r) => money(r.records, base) },
              {
                header: "Difference",
                className: "tabular-nums",
                cell: (r) => <span className={Number(r.difference) ? "text-red" : undefined}>{money(r.difference, base)}</span>,
              },
            ]}
          />
        </>
      )}
    </QueryState>
  );
}

export function LedgerView({ account }: { account: string }) {
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const choices = periods(today());
  const [name, setName] = useState("This month");
  const [from_day, to_day] = choices[name]!;
  const query = useQuery({
    queryKey: scope("ledger", account, from_day, to_day),
    queryFn: () =>
      call(
        api.GET("/api/v1/accounts/{account_id}/ledger", {
          params: { path: { account_id: account }, query: { from_day, to_day } },
        }),
      ),
  });
  const l = query.data;
  return (
    <div className="grid gap-4">
      <Field label="Period">
        <Select value={name} onChange={(e) => setName(e.target.value)}>
          {Object.keys(choices).map((p) => (
            <option key={p}>{p}</option>
          ))}
        </Select>
      </Field>
      <QueryState query={query} isEmpty={l?.lines.length === 0} empty="Nothing in this period.">
        {l && (
          <>
            <p className="tabular-nums">
              Before {money(l.opening, base)}, after {money(l.closing, base)}. Debit less credit.
            </p>
            <DataTable
              caption="Lines"
              rows={l.lines}
              rowKey={(x) => x.entry_id}
              columns={[
                {
                  header: "Entry",
                  cell: (x) => (
                    <>
                      {x.source_number}
                      <span className="block text-sm text-muted">
                        {formatDate(x.posted_on)}, {x.description}
                      </span>
                    </>
                  ),
                },
                { header: "Amount", className: "tabular-nums", cell: (x) => money(x.amount, base) },
                { header: "Balance", className: "tabular-nums", cell: (x) => money(x.balance, base) },
              ]}
            />
          </>
        )}
      </QueryState>
    </div>
  );
}
