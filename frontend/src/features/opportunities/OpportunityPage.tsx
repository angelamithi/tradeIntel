import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Field, FormError, Select, Textarea } from "@/components/ui/form";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { LEVELS, amount, estimate, money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";
import { useSetup } from "./Assumptions";
import { CONFIDENCE } from "./OpportunitiesPage";
import { ScoreBar } from "./ScoreBar";
import { COMPONENTS, MISSING, NOTES, REASONS, SCENARIOS, plain } from "./labels";

type Opportunity = Schemas["OpportunityOut"];

export default function OpportunityPage() {
  const id = useParams().id ?? "";
  const { search } = useLocation();
  const [params] = useSearchParams();
  const scope = useScope();
  const filters = {
    days: Number(params.get("days")) || 180,
    category_id: params.get("category") ?? undefined,
    branch_id: params.get("branch") ?? undefined,
  };
  // The score compares with the other products, so the same list as in the ranking is needed.
  const query = useQuery({
    queryKey: scope("opportunities", filters),
    queryFn: () => call(api.GET("/api/v1/opportunities", { params: { query: filters } })),
  });
  const o = query.data?.items.find((i) => i.variant_id === id);
  return (
    <>
      <Link to={{ pathname: "/opportunities", search }} className="mb-3 inline-block text-teal underline underline-offset-3">
        All opportunities
      </Link>
      <QueryState query={query} isEmpty={!o} empty="This product has no approved surveys in this period.">
        {o && query.data && <Detail o={o} currency={query.data.base_currency} days={query.data.days} />}
      </QueryState>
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

function Detail({ o, currency, days }: { o: Opportunity; currency: string; days: number }) {
  const can = useCan();
  const { timezone } = useTenant();
  const [tone, label] = CONFIDENCE[o.confidence];
  const per = `per ${o.base_unit_code}`;
  const promised = Object.entries({ verbal: "said they would buy", written: "wrote or signed something", deposit: "paid a deposit" })
    .filter(([k]) => (o.commitments[k] ?? 0) > 0)
    .map(([k, text]) => `${o.commitments[k]} ${text}`);
  const facts: [string, ReactNode][] = [
    [
      "Asked",
      `${o.businesses} ${o.businesses === 1 ? "business" : "businesses"}, last visit ${o.latest_visit ? formatDate(o.latest_visit, timezone) : "unknown"}`,
    ],
    [
      "Estimated demand",
      o.monthly_demand
        ? `${amount(o.monthly_demand, o.base_unit_code)} a month, from ${o.demand_businesses} ${o.demand_businesses === 1 ? "answer" : "answers"}`
        : "Not known",
    ],
    [
      "Price without tax",
      o.net_price
        ? `${estimate(o.net_price, currency)} ${per}, the median of ${o.priced_businesses} ${LEVELS[o.price_level ?? ""]?.toLowerCase()} ${o.priced_businesses === 1 ? "price" : "prices"}${
            o.price_low !== o.price_high && o.priced_businesses > 3
              ? `. The middle half lies between ${estimate(o.price_low, currency)} and ${estimate(o.price_high, currency)}`
              : ""
          }`
        : "Not known",
    ],
    ["Commitments", promised.join(", ") || "None recorded"],
    [
      "Landed cost",
      o.unit_cost
        ? `${estimate(o.unit_cost, currency)} ${per}, estimate for ${o.supplier_name}, ${o.lead_time_days} days, at least ${amount(o.minimum_order_units ?? "0", o.base_unit_code)}`
        : "Not known",
    ],
    [
      "Margin",
      o.margin_percent ? `${plain(o.margin_percent, "%")} of the price, which is a markup of ${plain(o.markup_percent, "%")} on the cost` : "Not known",
    ],
  ];
  return (
    <>
      <PageHeader title={o.product} description={`Rank ${o.rank}. ${o.category}. Visits of the last ${days} days.`} />
      <div className="grid max-w-md gap-3">
        <ScoreBar score={o.score} best={o.score_if_unknowns_are_perfect} />
        <p>
          <Badge tone={tone}>{label}</Badge>
          {o.confidence_reasons.length > 0 && (
            <span className="ml-2 text-muted">{o.confidence_reasons.map((r) => REASONS[r] ?? r).join(", ")}</span>
          )}
        </p>
        {o.flags.map((f) => (
          <p key={f} className="text-amber">
            {NOTES[f] ?? f}
          </p>
        ))}
      </div>

      <Section title="What the figures rest on">
        <dl className="max-w-3xl border-t">
          {facts.map(([name, value]) => (
            <div key={name} className="grid gap-x-4 border-b py-2.5 sm:grid-cols-[11rem_1fr]">
              <dt className="text-muted">{name}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        {can("supplier:read_cost") && (
          <Link
            to={`/suppliers?tab=compare&product=${o.variant_id}`}
            className="mt-3 inline-block text-teal underline underline-offset-3"
          >
            Compare supplier offers
          </Link>
        )}
      </Section>

      <Section title="How the score is made up">
        <DataTable
          caption="Parts of the score"
          rows={o.components}
          rowKey={(c) => c.name}
          columns={[
            { header: "Part", cell: (c) => <strong className="font-medium">{COMPONENTS[c.name] ?? c.name}</strong> },
            { header: "Weight", cell: (c) => `${c.weight}%`, className: "tabular-nums" },
            {
              header: "Points of 100",
              className: "md:w-1/2",
              cell: (c) =>
                c.points === null ? (
                  <span className="text-muted">Unknown, counted as 0. {MISSING[c.name]}</span>
                ) : (
                  <div className="flex items-center gap-3">
                    <span className="w-10 text-right tabular-nums">{plain(c.points)}</span>
                    <span className="h-2 grow rounded-r bg-mist" aria-hidden>
                      <span className="block h-2 rounded-r bg-teal" style={{ width: `${c.points}%` }} />
                    </span>
                  </div>
                ),
            },
          ]}
        />
      </Section>

      <Section title="What a month could look like">
        {o.scenarios ? <ScenarioTable o={o} currency={currency} /> : (
          <p className="rounded-md bg-mist px-5 py-6 text-muted">
            Needs surveyed demand, a price without tax and a supplier offer with all its costs.
          </p>
        )}
      </Section>

      {can("opportunity:manage") && (
        <Section title="Your judgement">
          <Rating key={o.variant_id} o={o} />
        </Section>
      )}
    </>
  );
}

function ScenarioTable({ o, currency }: { o: Opportunity; currency: string }) {
  const setup = useSetup().data;
  const names = Object.keys(SCENARIOS) as (keyof typeof SCENARIOS)[];
  type S = Schemas["ScenarioOut"];
  /** No number means either that nothing was entered to reach, or that each sale loses money. */
  const whole = (n: number | null, entered: string | null | undefined) =>
    n !== null ? amount(n, o.base_unit_code) : entered ? "Never, each sale loses money" : "Enter it under assumptions";
  const rows: [string, (s: S) => string][] = [
    ["Sold", (s) => amount(s.units, o.base_unit_code)],
    ["Sales without tax", (s) => money(s.revenue, currency)],
    ["Gross profit", (s) => money(s.gross_profit, currency)],
    ["Capital tied up", (s) => money(s.capital_required, currency)],
    ["Return on that capital", (s) => plain(s.monthly_return_percent, "% a month")],
    ["Break-even", (s) => whole(s.break_even_units, setup?.monthly_fixed_costs)],
    ["To reach the profit target", (s) => whole(s.target_units, setup?.monthly_profit_target)],
  ];
  return (
    <>
      <p className="mb-3 max-w-[65ch] text-muted">
        Estimates from survey answers and your assumptions. Operating costs other than the fixed costs you entered are not included.
      </p>
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Scenarios">
        <table className="w-full min-w-[36rem] border-t text-left">
          <thead>
            <tr className="border-b align-bottom">
              <td />
              {names.map((n) => (
                <th key={n} scope="col" className="py-2.5 pr-4 font-semibold">
                  {SCENARIOS[n]}
                  {setup && (
                    <span className="block text-sm font-normal text-muted">{plain(setup.scenarios[n].share_percent, "%")} of demand</span>
                  )}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, value]) => (
              <tr key={label} className="border-b">
                <th scope="row" className="py-2.5 pr-4 font-normal text-muted">
                  {label}
                </th>
                {names.map((n) => (
                  <td key={n} className="py-2.5 pr-4 tabular-nums">
                    {o.scenarios?.[n] && value(o.scenarios[n])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

const COMPETITION = ["Very weak", "Weak", "Moderate", "Strong", "Very strong"];
const HANDLING = ["Very difficult", "Difficult", "Moderate", "Easy", "Very easy"];

function Rating({ o }: { o: Opportunity }) {
  const client = useQueryClient();
  const scope = useScope();
  const [form, setForm] = useState(o.rating ?? { competition: null, handling: null, note: "" });
  const save = useMutation({
    mutationFn: () =>
      call(
        api.PUT("/api/v1/opportunities/ratings/{variant_id}", {
          params: { path: { variant_id: o.variant_id } },
          body: form,
        }),
      ),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: scope("opportunities") });
      toast.success("Judgement saved");
    },
  });
  const choice = (name: "competition" | "handling", options: string[]) => (
    <Select
      value={form[name] ?? ""}
      onChange={(e) => setForm((f) => ({ ...f, [name]: e.target.value ? Number(e.target.value) : null }))}
    >
      <option value="">Not rated</option>
      {options.map((text, i) => (
        <option key={text} value={i + 1}>
          {text}
        </option>
      ))}
    </Select>
  );
  return (
    <form
      className="grid max-w-2xl gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Competition">{choice("competition", COMPETITION)}</Field>
        <Field label="Shipping and storage">{choice("handling", HANDLING)}</Field>
      </div>
      <Field label="Why (optional)">
        <Textarea maxLength={500} value={form.note} onChange={(e) => setForm((f) => ({ ...f, note: e.target.value }))} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Save judgement
      </Button>
    </form>
  );
}
