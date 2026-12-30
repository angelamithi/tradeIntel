import { useQuery } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { Link } from "react-router";
import { DataTable, QueryState } from "@/components/ui/page";
import { formatDate, formatDateTime } from "@/components/utils";
import { ScoreBar } from "@/features/opportunities/ScoreBar";
import { useFilters } from "@/features/opportunities/filters";
import { plain } from "@/features/opportunities/labels";
import { LEVELS, TAX, money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";

type Data = Schemas["Dashboard"];
type Research = NonNullable<Data["research"]>;

export function Dashboard() {
  const [filters, controls] = useFilters(90);
  const scope = useScope();
  const { timezone } = useTenant();
  const query = useQuery({
    queryKey: scope("dashboard", filters),
    queryFn: () => call(api.GET("/api/v1/dashboard", { params: { query: filters } })),
  });
  const d = query.data;
  if (d && !d.research && !d.opportunities && !d.supply && !d.stock && !d.sales && !d.finance) return null;
  const filtered = !d || !!d.research || !!d.opportunities || !!d.sales || !!d.finance;
  return (
    <section aria-label="Market" className="grid gap-10">
      <div>
        {filtered &&controls}
        <QueryState query={query}>
          {d && (
            <div className="grid gap-10">
              {d.research && <Figures r={d.research} />}
              {d.sales && <Sales part={d.sales} currency={d.base_currency} days={d.days} />}
              {d.finance && <Finance part={d.finance} currency={d.base_currency} days={d.days} />}
              {d.supply && <Supply part={d.supply} />}
              {d.stock && <Stock part={d.stock} currency={d.base_currency} />}
              {d.opportunities && <Top part={d.opportunities} />}
              {d.research && <Weeks weeks={d.research.weeks} days={d.days} until={d.calculated_at} />}
              {d.research && d.research.prices.length > 0 && <Prices r={d.research} currency={d.base_currency} />}
              <p className="text-sm text-muted">
                Worked out {formatDateTime(d.calculated_at, timezone)}
                {d.research?.latest_visit && ` from approved surveys, the latest of a visit on ${formatDate(d.research.latest_visit, timezone)}`}.
              </p>
            </div>
          )}
        </QueryState>
      </div>
    </section>
  );
}

function Figures({ r }: { r: Research }) {
  const can = useCan();
  const review = can("survey:approve");
  const promised = (r.commitments.written ?? 0) + (r.commitments.deposit ?? 0);
  const figures: [number, string, ReactNode][] = [
    [r.businesses, r.own_only ? "businesses in your approved surveys" : "businesses surveyed", null],
    [r.interested_businesses, "likely or ready to buy", "by their own estimate"],
    [promised, "wrote it down or paid a deposit", r.commitments.verbal ? `${r.commitments.verbal} said they would buy` : null,],
    [
      r.waiting,
      r.waiting === 1 ? "survey waits for review" : "surveys wait for review",
      review && r.waiting > 0 ? (
        <Link to="/research" className="text-teal underline underline-offset-3">
          Review them
        </Link>
      ) : null,
    ],
  ];
  return (
    <ul className="grid grid-cols-2 border-t border-l sm:grid-cols-4">
      {figures.map(([value, label, more]) => (
        <li key={label} className="border-r border-b p-4">
          <strong className="block text-[1.75rem] leading-tight font-semibold">{value.toLocaleString("en-GB")}</strong>
          <span className="block">{label}</span>
          {more && <span className="block text-sm text-muted">{more}</span>}
        </li>
      ))}
    </ul>
  );
}

/** Money in and still to come. Gross profit appears only for those who may see costs. */
function Sales({ part: p, currency, days }: { part: NonNullable<Data["sales"]>; currency: string; days: number }) {
  const link = "text-teal underline underline-offset-3";
  const figures: [string, string, ReactNode][] = [
    [money(p.net_sales, currency), `net sales in ${days} days`, `${p.invoices} ${p.invoices === 1 ? "invoice" : "invoices"}`],
    ...(p.gross_profit !== null
      ? ([[money(p.gross_profit, currency), "gross profit", p.margin_percent !== null && `${Number(p.margin_percent)}% of net sales`]] as [string, string, ReactNode][])
      : []),
    [money(p.receivable, currency), "owed by customers", Number(p.overdue) > 0 && (
      <Link to="/sales?tab=owed" className="text-red underline underline-offset-3">{money(p.overdue, currency)} overdue</Link>
    )],
    [String(p.orders_open), p.orders_open === 1 ? "order to finish" : "orders to finish", p.orders_waiting > 0 && (
      <Link to="/sales" className={link}>{p.orders_waiting} {p.orders_waiting === 1 ? "waits" : "wait"} for approval</Link>
    )],
  ];
  return (
    <div>
      <h2 className="mb-3 text-lg">{p.own_only ? "Sales to your customers" : "Sales"}</h2>
      <ul className="grid grid-cols-1 border-t border-l sm:grid-cols-2 lg:grid-cols-4">
        {figures.map(([value, label, more]) => (
          <li key={label} className="border-r border-b p-4">
            <strong className="block text-xl leading-tight font-semibold tabular-nums">{value}</strong>
            <span className="block">{label}</span>
            {more && <span className="block text-sm text-muted">{more}</span>}
          </li>
        ))}
      </ul>
      {p.credit_notes_waiting > 0 && (
        <p className="mt-3">
          <Link to="/sales?tab=credits" className={link}>
            {p.credit_notes_waiting} {p.credit_notes_waiting === 1 ? "credit note waits" : "credit notes wait"} for approval
          </Link>
        </p>
      )}
    </div>
  );
}

/** From the books, which the worker keeps up to date. */
function Finance({ part: p, currency, days }: { part: NonNullable<Data["finance"]>; currency: string; days: number }) {
  const link = "text-teal underline underline-offset-3";
  const figures: [string, string, ReactNode][] = [
    [money(p.operating_profit, currency), `operating profit in ${days} days`, `${money(p.gross_profit, currency)} gross profit`],
    [money(p.operating_expenses, currency), "running costs", null],
    [money(p.money_total, currency), "in cash, bank and M-Pesa", p.money.map((m) => `${m.account} ${money(m.balance, "").trim()}`).join(", ")],
    [money(p.payable, currency), "owed to others", Number(p.payable_late) > 0 ? (
      <Link to="/money?tab=owed" className="text-red underline underline-offset-3">{money(p.payable_late, currency)} late</Link>
    ) : <Link to="/money?tab=owed" className={link}>See to whom</Link>],
  ];
  return (
    <div>
      <h2 className="mb-3 text-lg">Profit and money</h2>
      <ul className="grid grid-cols-1 border-t border-l sm:grid-cols-2 lg:grid-cols-4">
        {figures.map(([value, label, more]) => (
          <li key={label} className="border-r border-b p-4">
            <strong className="block text-xl leading-tight font-semibold tabular-nums">{value}</strong>
            <span className="block">{label}</span>
            {more && <span className="block text-sm text-muted">{more}</span>}
          </li>
        ))}
      </ul>
      {p.waiting > 0 && (
        <p className="mt-3">
          <Link to="/money" className={link}>
            {p.waiting} {p.waiting === 1 ? "expense, refund or entry waits" : "expenses, refunds or entries wait"} for approval
          </Link>
        </p>
      )}
      {p.not_posted > 0 && (
        <p className="mt-3 text-amber">
          {p.not_posted} {p.not_posted === 1 ? "record is" : "records are"} not in the books yet. <Link to="/books" className={link}>See why</Link>
        </p>
      )}
    </div>
  );
}

function Stock({ part: p, currency }: { part: NonNullable<Data["stock"]>; currency: string }) {
  const n = (count: number, one: string, many: string) => (
    <>
      <strong>{count}</strong> {count === 1 ? one : many}
    </>
  );
  const lines: [boolean, string, ReactNode][] = [
    [p.value !== null, "/stock", `${money(p.value, currency)} of goods at cost, also those in transit`],
    [!!p.batches_without_cost, "/stock", <span className="text-red">{n(p.batches_without_cost ?? 0, "batch counts", "batches count")} as zero, the exchange rate is missing</span>],
    [!!p.batches_provisional, "/shipments", <>{n(p.batches_provisional ?? 0, "batch has", "batches have")} a provisional cost until the landed cost is approved</>],
    [p.products_low > 0, "/stock?tab=low", <span className="text-amber">{n(p.products_low, "product is", "products are")} below the reorder level</span>],
    [p.adjustments_waiting > 0, "/stock?tab=corrections", n(p.adjustments_waiting, "correction waits for approval", "corrections wait for approval")],
    [p.counts_open > 0, "/stock?tab=counts", n(p.counts_open, "count is open", "counts are open")],
    [p.transfers_open > 0, "/stock?tab=transfers", n(p.transfers_open, "transfer is not finished", "transfers are not finished")],
    [p.reservations_active > 0, "/stock?tab=reservations", n(p.reservations_active, "reservation", "reservations")],
  ];
  const shown = lines.filter(([show]) => show);
  return (
    <div>
      <h2 className="mb-3 text-lg">Stock</h2>
      {shown.length === 0 && <p className="text-muted">Nothing needs attention.</p>}
      <ul className="max-w-3xl border-t empty:hidden">
        {shown.map(([, to, text], i) => (
          <li key={i} className="border-b">
            <Link to={to} className="block py-2.5 hover:underline">
              {text}
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Not touched by the filters above: what is ordered and on its way now. */
function Supply({ part: p }: { part: NonNullable<Data["supply"]> }) {
  const can = useCan();
  const link = "text-teal underline underline-offset-3";
  const lines: [boolean, ReactNode][] = [
    [
      !!p.orders_waiting,
      <>
        <strong>{p.orders_waiting}</strong> {p.orders_waiting === 1 ? "order waits" : "orders wait"} for approval
      </>,
    ],
    [
      !!p.costings_waiting,
      <>
        <strong>{p.costings_waiting}</strong> {p.costings_waiting === 1 ? "landed cost waits" : "landed costs wait"} for
        approval
      </>,
    ],
    [
      p.orders_open !== null,
      <>
        <strong>{p.orders_open}</strong> open {p.orders_open === 1 ? "order" : "orders"}
        {!!p.orders_late && <span className="text-red">, {p.orders_late} late</span>}
      </>,
    ],
    [
      true,
      <>
        <strong>{p.shipments_moving}</strong> {p.shipments_moving === 1 ? "shipment" : "shipments"} on the way
        {p.shipments_late > 0 && <span className="text-red">, {p.shipments_late} late</span>}
      </>,
    ],
    ...p.totals.map((t): [boolean, ReactNode] => [
      true,
      <>
        {money(t.open_value, t.currency)} of goods to come, {money(t.to_pay, t.currency)} still to pay
      </>,
    ]),
  ];
  return (
    <div>
      <h2 className="mb-3 text-lg">Orders and shipments</h2>
      <ul className="max-w-3xl border-t">
        {lines
          .filter(([show]) => show)
          .map(([, text], i) => (
            <li key={i} className="border-b py-2.5">
              {text}
            </li>
          ))}
      </ul>
      <p className="mt-3 flex gap-6">
        {p.orders_open !== null && (
          <Link to="/purchasing" className={link}>
            Open purchasing
          </Link>
        )}
        {can("shipment:read_all") && (
          <Link to="/shipments" className={link}>
            Open shipments
          </Link>
        )}
      </p>
    </div>
  );
}

function Top({ part }: { part: NonNullable<Data["opportunities"]> }) {
  return (
    <div>
      <h2 className="mb-3 text-lg">Best opportunities</h2>
      {part.top.length === 0 ? (
        <p className="rounded-md bg-mist px-5 py-6 text-muted">Appear once surveys of catalogue products are approved.</p>
      ) : (
        <>
          <ol className="border-t">
            {part.top.map((o, i) => (
              <li key={o.variant_id} className="grid items-center gap-x-6 gap-y-2 border-b py-3 sm:grid-cols-[1fr_16rem_7rem]">
                <span className="flex gap-3">
                  <span className="w-5 text-right font-semibold text-muted tabular-nums">{i + 1}</span>
                  <Link to={`/opportunities/${o.variant_id}`} className="font-semibold text-teal underline underline-offset-3">
                    {o.product}
                  </Link>
                </span>
                <ScoreBar score={o.score} best={String(Number(o.score) + 100 - o.coverage_percent)} />
                <span className="text-sm text-muted">
                  {o.margin_percent === null ? "Margin not known" : `Margin ${plain(o.margin_percent, "%")}`}
                </span>
              </li>
            ))}
          </ol>
          <Link to="/opportunities" className="mt-3 inline-block text-teal underline underline-offset-3">
            {part.ranked > part.top.length ? `All ${part.ranked} products` : "Open the ranking"}
          </Link>
        </>
      )}
    </div>
  );
}

const DAY = 86_400_000;

/** One series: businesses visited each week. The whole period is shown, so that weeks without visits are visible. */
function Weeks({ weeks, days, until }: { weeks: Research["weeks"]; days: number; until: string }) {
  const [active, setActive] = useState<number>();
  if (weeks.length === 0) return null;
  const counts = new Map(weeks.map((w) => [w.week, w.businesses]));
  const all: { week: string; n: number }[] = [];
  const end = Date.parse(weeks.at(-1)?.week ?? until);
  const start = Date.parse(until) - days * DAY;
  for (let t = end - Math.ceil((end - start) / (7 * DAY)) * 7 * DAY; t <= Date.parse(until); t += 7 * DAY) {
    const week = new Date(t).toISOString().slice(0, 10);
    all.push({ week, n: counts.get(week) ?? 0 });
  }
  const top = Math.max(...all.map((w) => w.n));
  const label = (week: string) => new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", timeZone: "UTC", }).format(new Date(week));
  const shown = active === undefined ? undefined : all[active];
  return (
    <figure>
      <figcaption className="mb-3">
        <h2 className="text-lg">Businesses visited each week</h2>
        <span className="text-muted" aria-live="polite">
          {shown ? `Week of ${label(shown.week)}: ${shown.n}` : `Approved surveys of the last ${days} days`}
        </span>
      </figcaption>
      <div className="flex max-w-3xl gap-2">
        <div className="flex h-36 w-8 flex-col justify-between text-right text-sm leading-none text-muted tabular-nums" aria-hidden>
          <span>{top}</span>
          <span>0</span>
        </div>
        <div className="grow">
          <div className="flex h-36 items-end gap-0.5 border-t border-b" onPointerLeave={() => setActive(undefined)}>
            {all.map((w, i) => (
              <div key={w.week} className="flex h-full flex-1 items-end justify-center" onPointerEnter={() => setActive(i)} onPointerDown={() => setActive(i)}>
                <span
                  className={`block w-full max-w-6 rounded-t ${active === i ? "bg-teal-dark" : "bg-teal"}`}
                  style={{ height: `${(100 * w.n) / top}%` }}
                />
              </div>
            ))}
          </div>
          <div className="mt-1 flex justify-between text-sm text-muted" aria-hidden>
            <span>{label(all[0]?.week ?? until)}</span>
            <span>{label(all.at(-1)?.week ?? until)}</span>
          </div>
        </div>
      </div>
      <details className="mt-2">
        <summary className="cursor-pointer text-sm text-teal">Show as a table</summary>
        <table className="mt-2 text-left">
          <thead>
            <tr className="border-b text-sm text-muted">
              <th scope="col" className="py-1.5 pr-8 font-medium">
                Week of
              </th>
              <th scope="col" className="py-1.5 font-medium">
                Businesses
              </th>
            </tr>
          </thead>
          <tbody>
            {all.map((w) => (
              <tr key={w.week} className="border-b">
                <td className="py-1.5 pr-8">{label(w.week)}</td>
                <td className="py-1.5 tabular-nums">{w.n}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}

function Prices({ r, currency }: { r: Research; currency: string }) {
  return (
    <div>
      <h2 className="mb-3 text-lg">What businesses pay</h2>
      <DataTable
        caption="Buying prices"
        rows={r.prices}
        rowKey={(p) => `${p.variant_id}${p.price_level}${p.tax_basis}`}
        columns={[
          {
            header: "Product",
            cell: (p) => (
              <>
                <strong className="font-medium">{p.product}</strong>
                <span className="block text-sm text-muted">
                  {LEVELS[p.price_level]}, {(TAX[p.tax_basis] ?? "").toLowerCase()}
                </span>
              </>
            ),
          },
          { header: "Median", className: "tabular-nums", cell: (p) => `${money(p.median, currency)} per ${p.base_unit_code}`, },
          {
            header: "Range",
            className: "tabular-nums",
            cell: (p) => (p.lowest === p.highest ? "One price" : `${money(p.lowest, currency)} to ${money(p.highest, currency)}`),
          },
          { header: "Businesses", className: "tabular-nums", cell: (p) => p.businesses, },
        ]}
      />
    </div>
  );
}
