import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { Field, Select } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, PageHeader, QueryState, StatusBadge } from "@/components/ui/page";
import { cn, formatDate, formatDateTime } from "@/components/utils";
import { useScope, useTenant } from "@/security/session";
import { api, call } from "@/services/api";
import { usePaged } from "@/services/paged";
import { FLAGS, LEVELS, TAX, money } from "./labels";

const TABS = { review: "To review", all: "All surveys", prices: "Prices", people: "Marketers" } as const;
type Tab = keyof typeof TABS;

export default function ResearchPage() {
  const [params, setParams] = useSearchParams();
  const requested = params.get("tab") as Tab | null;
  const tab: Tab = requested && requested in TABS ? requested : "review";
  return (
    <>
      <PageHeader title="Research" description="What marketers found out. Only approved surveys count in the price figures." />
      <nav aria-label="Research" className="mb-5 flex gap-6 overflow-x-auto border-b">
        {(Object.keys(TABS) as Tab[]).map((id) => (
          <button
            key={id}
            type="button"
            aria-current={tab === id ? "page" : undefined}
            onClick={() => setParams({ tab: id }, { replace: true })}
            className={cn(
              "min-h-11 cursor-pointer border-b-3 border-transparent font-medium whitespace-nowrap text-muted hover:text-ink",
              tab === id && "border-teal text-ink",
            )}
          >
            {TABS[id]}
          </button>
        ))}
      </nav>
      {tab === "review" && <Surveys key="review" review />}
      {tab === "all" && <Surveys key="all" />}
      {tab === "prices" && <Prices />}
      {tab === "people" && <Marketers />}
    </>
  );
}

function Surveys({ review }: { review?: boolean }) {
  const scope = useScope();
  const { timezone } = useTenant();
  const query = usePaged(scope("surveys", review ? "review" : "all"), (cursor) =>
    call(api.GET("/api/v1/surveys", { params: { query: { cursor, status: review ? "submitted" : undefined } } })),
  );
  return (
    <QueryState
      query={query}
      isEmpty={query.rows.length === 0}
      empty={review ? "Nothing waits for review." : "No surveys yet."}
    >
      <DataTable
        caption="Surveys"
        rows={query.rows}
        rowKey={(s) => s.id}
        columns={[
          {
            header: "Business",
            cell: (s) => (
              <>
                <Link to={`/research/${s.id}`} className="font-semibold text-teal underline underline-offset-3">
                  {s.customer_name}
                </Link>
                <span className="block text-muted">{s.town}</span>
              </>
            ),
          },
          { header: "Marketer", cell: (s) => s.marketer_name },
          { header: "Visited", cell: (s) => formatDate(s.visited_at, timezone) },
          { header: "Products", cell: (s) => s.product_count, className: "tabular-nums" },
          {
            header: "To check",
            cell: (s) =>
              s.flags.length === 0 ? (
                <span className="text-muted">Nothing noticed</span>
              ) : (
                s.flags.map((f) => (
                  <span key={f} className="block text-amber">
                    {FLAGS[f] ?? f}
                  </span>
                ))
              ),
          },
          { header: "Status", cell: (s) => <StatusBadge status={s.status} /> },
        ]}
      />
      <LoadMore query={query} />
    </QueryState>
  );
}

function Prices() {
  const scope = useScope();
  const [variant, setVariant] = useState("");
  const [days, setDays] = useState(180);
  const variants = useQuery({ queryKey: scope("variants", "all"), queryFn: () => call(api.GET("/api/v1/variants")) });
  const summary = useQuery({
    queryKey: scope("prices", variant, days),
    queryFn: () => call(api.GET("/api/v1/prices/summary", { params: { query: { variant_id: variant, days } } })),
    enabled: !!variant,
  });
  return (
    <>
      <div className="mb-5 grid max-w-2xl gap-4 sm:grid-cols-[2fr_1fr]">
        <Field label="Product">
          <Select value={variant} onChange={(e) => setVariant(e.target.value)}>
            <option value="" disabled>
              Choose a product
            </option>
            {variants.data?.map((v) => (
              <option key={v.id} value={v.id}>
                {v.product_name}, {v.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Visits in the last">
          <Select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            <option value={30}>30 days</option>
            <option value={90}>90 days</option>
            <option value={180}>6 months</option>
            <option value={365}>12 months</option>
          </Select>
        </Field>
      </div>
      {variant && (
        <QueryState query={summary} isEmpty={summary.data?.length === 0} empty="No approved prices for this product in this period.">
          <div className="grid gap-7">
            {summary.data?.map((p) => (
              <section key={`${p.price_level}${p.tax_basis}${p.base_unit_code}${p.currency}`}>
                <h2 className="text-lg">
                  {LEVELS[p.price_level]} price per {p.base_unit_code}, {(TAX[p.tax_basis] ?? "").toLowerCase()}
                </h2>
                <dl className="mt-2 grid max-w-xl grid-cols-3 border-y py-3">
                  {([["Lowest", p.lowest], ["Median", p.median], ["Highest", p.highest]] as const).map(([label, value]) => (
                    <div key={label}>
                      <dt className="text-sm text-muted">{label}</dt>
                      <dd className="text-lg font-semibold tabular-nums">{money(value, p.currency)}</dd>
                    </div>
                  ))}
                </dl>
                <p className="mt-2 text-muted">
                  From {p.with_price} {p.with_price === 1 ? "price" : "prices"} at {p.businesses}{" "}
                  {p.businesses === 1 ? "business" : "businesses"}, last visit {formatDate(p.latest_visit)}.
                  {p.businesses < 5 && " Too few to draw conclusions."}
                </p>
              </section>
            ))}
          </div>
        </QueryState>
      )}
    </>
  );
}

function Marketers() {
  const scope = useScope();
  const { timezone } = useTenant();
  const query = useQuery({
    queryKey: scope("marketers"),
    queryFn: () => call(api.GET("/api/v1/research/marketers")),
  });
  const rows = query.data ?? [];
  return (
    <>
      <p className="mb-4 text-muted">The last 30 days. Counts of submitted work only; nobody's movements are recorded.</p>
      <QueryState query={query} isEmpty={rows.length === 0} empty="Nobody sent a survey in the last 30 days.">
        <DataTable
          caption="Marketers"
          rows={rows}
          rowKey={(m) => m.membership_id}
          columns={[
            { header: "Marketer", cell: (m) => <strong>{m.name}</strong> },
            { header: "Sent", cell: (m) => m.submitted, className: "tabular-nums" },
            { header: "Approved", cell: (m) => m.approved, className: "tabular-nums" },
            { header: "Rejected", cell: (m) => m.rejected, className: "tabular-nums" },
            {
              header: "Open follow-ups",
              cell: (m) => (
                <>
                  {m.open_follow_ups} {m.overdue_follow_ups > 0 && <Badge tone="bad">{m.overdue_follow_ups} late</Badge>}
                </>
              ),
            },
            {
              header: "Last sent",
              cell: (m) => (m.last_submission_at ? formatDateTime(m.last_submission_at, timezone) : ""),
            },
          ]}
        />
      </QueryState>
    </>
  );
}
