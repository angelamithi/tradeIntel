import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useDeferredValue, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { Tabs, useTab } from "@/components/ui/tabs";
import { formatDate } from "@/components/utils";
import { plain } from "@/features/opportunities/labels";
import { Samples } from "@/features/quality/Samples";
import { amount, estimate, money } from "@/features/research/labels";
import { useCan, useScope } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";
import { usePaged } from "@/services/paged";
import { QuoteForm } from "./QuoteForm";

type Supplier = Schemas["SupplierOut"];
type Quote = Schemas["QuoteOut"];

const TABS = { suppliers: "Suppliers", offers: "Offers", compare: "Compare",
  samples: "Samples", };

const countries = new Intl.DisplayNames("en", { type: "region" });
export const country = (code: string) => {
  try {
    return countries.of(code) ?? code;
  } catch {
    return code;
  }
};

export default function SuppliersPage() {
  const [tab, setTab] = useTab(TABS, "suppliers");
  return (
    <>
      <PageHeader
        title="Suppliers"
        description="Offers and what they would really cost you. Landed costs here are estimates; the real cost is known only after a shipment."
      />
      <Tabs label="Suppliers" tabs={TABS} current={tab} onChange={setTab} />
      {tab === "suppliers" && <SupplierList />}
      {tab === "offers" && <Offers />}
      {tab === "compare" && <Compare />}
      {tab === "samples" && <Samples />}
    </>
  );
}

function SupplierList() {
  const scope = useScope();
  const can = useCan();
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<Supplier | "new">();
  const q = useDeferredValue(search.trim());
  const query = usePaged(scope("suppliers", q), (cursor) =>
    call(api.GET("/api/v1/suppliers", { params: { query: { cursor, q: q || undefined } }, }),),
  );
  const manage = can("supplier:manage");
  return (
    <>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div className="w-full max-w-sm">
          <Field label="Search by name">
            <Input type="search" maxLength={100} value={search} onChange={(e) => setSearch(e.target.value)} />
          </Field>
        </div>
        {manage && <Button onClick={() => setEditing("new")}>Add supplier</Button>}
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty={q ? "No supplier matches." : "No suppliers yet."}>
        <DataTable
          caption="Suppliers"
          rows={query.rows}
          rowKey={(s) => s.id}
          columns={[
            {
              header: "Name",
              cell: (s) => (
                <>
                  <Link to={`/suppliers/${s.id}`} className="font-semibold text-teal underline underline-offset-3">{s.name}</Link>{" "} {!s.is_active && <Badge>Archived</Badge>}
                  {s.notes && <span className="block text-sm text-muted">{s.notes}</span>}
                </>
              ),
            },
            { header: "Country", cell: (s) => country(s.country_code) },
            { header: "Open offers", cell: (s) => s.open_quotes, className: "tabular-nums", },
            {
              header: "",
              cell: (s) =>
                manage && (
                  <Button variant="link" onClick={() => setEditing(s)} aria-label={`Edit ${s.name}`}>
                    Edit
                  </Button>
                ),
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog
        open={!!editing}
        onOpenChange={() => setEditing(undefined)}
        title={editing === "new" ? "Add supplier" : "Edit supplier"}
        description="The business only. People belong on the page of the supplier."
      >
        {editing && ( <SupplierForm supplier={editing === "new" ? undefined : editing} onDone={() => setEditing(undefined)} />
        )}
      </Dialog>
    </>
  );
}

function SupplierForm({ supplier, onDone }: { supplier?: Supplier; onDone: () => void }) {
  const client = useQueryClient();
  const scope = useScope();
  const [form, setForm] = useState({
    name: supplier?.name ?? "",
    country_code: supplier?.country_code ?? "",
    notes: supplier?.notes ?? "",
    is_active: supplier?.is_active ?? true,
  });
  const save = useMutation({
    mutationFn: () => {
      const { is_active, ...body } = form;
      return supplier
        ? call(
            api.PATCH("/api/v1/suppliers/{supplier_id}", {
              params: { path: { supplier_id: supplier.id } },
              body: { ...body, is_active, version: supplier.version },
            }),
          )
        : call(api.POST("/api/v1/suppliers", { body }));
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: scope("suppliers") });
      toast.success(supplier ? "Supplier saved" : "Supplier added");
      onDone();
    },
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <Field label="Name">
        <Input required minLength={2} maxLength={120} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
      </Field>
      <Field label="Country code" hint={/^[A-Z]{2}$/.test(form.country_code) ? country(form.country_code) : "Two letters, for example KE or CN"}>
        <Input
          required
          maxLength={2}
          pattern="[A-Z]{2}"
          value={form.country_code}
          onChange={(e) => setForm({ ...form, country_code: e.target.value.toUpperCase() })}
        />
      </Field>
      <Field label="Notes (optional)">
        <Textarea maxLength={1000} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
      </Field>
      {supplier && (
        <label className="flex min-h-10 items-center gap-3">
          <input
            type="checkbox"
            className="size-5 accent-teal"
            checked={form.is_active}
            onChange={(e) => setForm({ ...form, is_active: e.target.checked })}
          />
          We work with this supplier
        </label>
      )}
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        {supplier ? "Save supplier" : "Add supplier"}
      </Button>
    </form>
  );
}

const UNKNOWN: Record<string, string> = {
  exchange_rate: "no exchange rate entered",
  extra_costs: "freight, duty and other costs not entered",
};

function Cost({ quote: q }: { quote: Quote }) {
  if (q.landed_cost_per_unit === null)
    return <span className="text-amber">Not known: {q.missing.map((m) => UNKNOWN[m] ?? m).join(", ")}</span>;
  return (
    <>
      <strong className="tabular-nums">{estimate(q.landed_cost_per_unit, q.base_currency)}</strong> per {" "}
      {q.base_unit_code}
      <span className="block text-sm text-muted tabular-nums">
        {estimate(q.price_per_unit, q.base_currency)} price, {estimate(q.extra_cost_per_unit, q.base_currency)} other costs
      </span>
    </>
  );
}

const terms = (q: Quote) => (q.incoterm === "LOCAL" ? "Bought locally" : `${q.incoterm} ${q.named_place}`);
const specification = (q: Quote) =>
  q.meets_specification === null ? "Specification not checked" : q.meets_specification ? "Meets the specification" : "Does not meet the specification";

function Offers() {
  const scope = useScope();
  const can = useCan();
  const [adding, setAdding] = useState(false);
  const [withdrawing, setWithdrawing] = useState<Quote>();
  const query = usePaged(scope("quotes"), (cursor) => call(api.GET("/api/v1/supplier-quotes", { params: { query: { cursor } } })),);
  const manage = can("supplier:manage");
  return (
    <>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-4">
        <p className="text-muted">Costs use the latest exchange rate you entered. Offers are kept as history.</p>
        {manage && <Button onClick={() => setAdding(true)}>Add offer</Button>}
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No offers yet.">
        <DataTable
          caption="Offers"
          rows={query.rows}
          rowKey={(r) => r.id}
          columns={[
            {
              header: "Product",
              cell: (r) => (
                <>
                  <strong>{r.product}</strong>
                  <span className="block text-muted">{r.supplier_name}</span>
                </>
              ),
            },
            {
              header: "Offer",
              cell: (r) => (
                <>
                  {money(r.unit_price, r.currency)} per {r.unit_code}
                  <span className="block text-sm text-muted">
                    {terms(r)}, {r.lead_time_days} days
                  </span>
                </>
              ),
            },
            { header: "Landed cost", cell: (r) => <Cost quote={r} /> },
            {
              header: "Made on",
              cell: (r) => (
                <>
                  {formatDate(r.quoted_on)}
                  {r.valid_until && <span className="block text-sm text-muted">until {formatDate(r.valid_until)}</span>}
                </>
              ),
            },
            {
              header: "Status",
              cell: (r) => (
                <>
                  <Badge tone={r.status === "open" ? "good" : "plain"}>{r.status.charAt(0).toUpperCase() + r.status.slice(1)}</Badge>
                  {manage && r.status !== "withdrawn" && (
                    <Button variant="link" className="mt-1 block text-sm" onClick={() => setWithdrawing(r)}>
                      Withdraw
                    </Button>
                  )}
                </>
              ),
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog
        open={adding}
        onOpenChange={setAdding}
        title="Add offer"
        description="An offer cannot be edited afterwards. If something was wrong, withdraw it and add it again."
      >
        <QuoteForm onDone={() => setAdding(false)} />
      </Dialog>
      <Dialog
        open={!!withdrawing}
        onOpenChange={() => setWithdrawing(undefined)}
        title="Withdraw offer"
        description={withdrawing && `${withdrawing.supplier_name}, ${withdrawing.product}. It stays in the history but no longer counts.`}
      >
        {withdrawing && <WithdrawForm quote={withdrawing} onDone={() => setWithdrawing(undefined)} />}
      </Dialog>
    </>
  );
}

function WithdrawForm({ quote, onDone }: { quote: Quote; onDone: () => void }) {
  const client = useQueryClient();
  const scope = useScope();
  const [reason, setReason] = useState("");
  const save = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/supplier-quotes/{quote_id}/withdraw", {
          params: { path: { quote_id: quote.id } },
          body: { reason },
        }),
      ),
    onSuccess: async () => {
      for (const key of ["quotes", "comparison", "suppliers", "opportunities"])
        await client.invalidateQueries({ queryKey: scope(key) });
      toast.success("Offer withdrawn");
      onDone();
    },
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <Field label="Reason">
        <Input required minLength={5} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" variant="danger" className="justify-self-start" pending={save.isPending}>
        Withdraw offer
      </Button>
    </form>
  );
}

function Compare() {
  const scope = useScope();
  const [params, setParams] = useSearchParams();
  const product = params.get("product") ?? "";
  const variants = useQuery({ queryKey: scope("variants", "all"), queryFn: () => call(api.GET("/api/v1/variants")), });
  const query = useQuery({
    queryKey: scope("comparison", product),
    queryFn: () => call(api.GET("/api/v1/supplier-quotes/compare", { params: { query: { variant_id: product } }, }),),
    enabled: !!product,
  });
  const c = query.data;
  return (
    <>
      <div className="mb-5 max-w-xl">
        <Field label="Product">
          <Select value={product} onChange={(e) => setParams({ tab: "compare", product: e.target.value }, { replace: true })}>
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
      </div>
      {product && (
        <QueryState query={query} isEmpty={c?.quotes.length === 0} empty="No open offers for this product.">
          {c && (
            <>
              <DataTable
                caption="Offers by landed cost"
                rows={c.quotes}
                rowKey={(q) => q.id}
                columns={[
                  {
                    header: "Supplier",
                    cell: (q) => (
                      <>
                        <strong>{q.supplier_name}</strong>
                        <span className="block text-muted">{country(q.supplier_country)}</span>
                        {q.is_equivalent_product && ( <span className="block text-sm text-amber">Other product: {q.product}</span>
                        )}
                      </>
                    ),
                  },
                  { header: "Landed cost", cell: (q) => <Cost quote={q} /> },
                  {
                    header: "Compared",
                    className: "tabular-nums",
                    cell: (q) =>
                      q.difference_percent === null
                        ? "Cannot be compared"
                        : Number(q.difference_percent) === 0
                          ? "Cheapest"
                          : `${plain(q.difference_percent.replace("-", ""), "%")} ${q.difference_percent.startsWith("-") ? "less" : "more"}`,
                  },
                  {
                    header: "Smallest order",
                    cell: (q) => (
                      <>
                        {amount(q.minimum_order_units, q.base_unit_code)}
                        {q.minimum_order_cost && (
                          <span className="block text-sm text-muted">{money(q.minimum_order_cost, q.base_currency)}</span>
                        )}
                      </>
                    ),
                  },
                  {
                    header: "Terms",
                    cell: (q) => (
                      <>
                        {terms(q)}, {q.lead_time_days} days
                        <span className={q.meets_specification ? "block text-sm text-muted" : "block text-sm text-amber"}>{specification(q)}</span>
                        {q.payment_terms && <span className="block text-sm text-muted">{q.payment_terms}</span>}
                      </>
                    ),
                  },
                ]}
              />
              <p className="mt-4 max-w-[70ch] text-muted">
                {c.matched_on.length > 0
                  ? `Also shows other products with the same ${c.matched_on.join(", ").toLowerCase()}. Equal attributes do not prove equal quality; compare samples.`
                  : "Other products are not shown, because this category has no required attributes to match on."}
              </p>
            </>
          )}
        </QueryState>
      )}
    </>
  );
}
