import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useDeferredValue, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { cn, formatDate } from "@/components/utils";
import { useCan, useScope, useTenant } from "@/security/session";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { ApiError, errorMessage } from "@/services/errors";
import { usePaged } from "@/services/paged";
import { CategoryForm } from "./CategoryForm";

const TABS = { products: "Products", categories: "Categories", rates: "Exchange rates" } as const;
type Tab = keyof typeof TABS;

export function useCategories() {
  const scope = useScope();
  return useQuery({ queryKey: scope("categories"), queryFn: () => call(api.GET("/api/v1/categories")) });
}

export default function CataloguePage() {
  const [params, setParams] = useSearchParams();
  const requested = params.get("tab") as Tab | null;
  const tab: Tab = requested && requested in TABS ? requested : "products";
  return (
    <>
      <PageHeader title="Catalogue" description="What you research, and later buy and sell." />
      <nav aria-label="Catalogue" className="mb-5 flex gap-6 border-b">
        {(Object.keys(TABS) as Tab[]).map((id) => (
          <button
            key={id}
            type="button"
            aria-current={tab === id ? "page" : undefined}
            onClick={() => setParams({ tab: id }, { replace: true })}
            className={cn(
              "-mb-px min-h-11 cursor-pointer border-b-3 border-transparent font-medium text-muted hover:text-ink",
              tab === id && "border-teal text-ink",
            )}
          >
            {TABS[id]}
          </button>
        ))}
      </nav>
      {tab === "products" && <Products />}
      {tab === "categories" && <Categories />}
      {tab === "rates" && <Rates />}
    </>
  );
}

function Products() {
  const scope = useScope();
  const can = useCan();
  const categories = useCategories();
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("");
  const [adding, setAdding] = useState(false);
  const q = useDeferredValue(search.trim());
  const query = usePaged(scope("products", q, category), (cursor) =>
    call(
      api.GET("/api/v1/products", {
        params: { query: { cursor, q: q || undefined, category_id: category || undefined } },
      }),
    ),
  );
  return (
    <>
      <div className="mb-5 grid max-w-3xl items-end gap-4 sm:grid-cols-[2fr_1fr_auto]">
        <Field label="Search by name">
          <Input type="search" maxLength={100} value={search} onChange={(e) => setSearch(e.target.value)} />
        </Field>
        <Field label="Category">
          <Select value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="">All</option>
            {categories.data?.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </Select>
        </Field>
        {can("catalogue:manage") && <Button onClick={() => setAdding(true)}>Add product</Button>}
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No products here yet.">
        <DataTable
          caption="Products"
          rows={query.rows}
          rowKey={(p) => p.id}
          columns={[
            {
              header: "Product",
              cell: (p) => (
                <Link to={`/catalogue/${p.id}`} className="font-semibold text-teal underline underline-offset-3">
                  {p.name}
                </Link>
              ),
            },
            { header: "Category", cell: (p) => p.category_name },
            { header: "Variants", cell: (p) => p.variant_count, className: "tabular-nums" },
            { header: "Status", cell: (p) => (p.is_active ? <Badge tone="good">Active</Badge> : <Badge>Archived</Badge>) },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog open={adding} onOpenChange={setAdding} title="Add product">
        <AddProduct categories={categories.data ?? []} />
      </Dialog>
    </>
  );
}

function AddProduct({ categories }: { categories: Schemas["CategoryOut"][] }) {
  const client = useQueryClient();
  const scope = useScope();
  const navigate = useNavigate();
  const [form, setForm] = useState({ category_id: "", name: "", description: "" });
  const [key, setKey] = useState(newIdempotencyKey);
  const set = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));
  const add = useMutation({
    mutationFn: () =>
      call(api.POST("/api/v1/products", { params: { header: { "Idempotency-Key": key } }, body: form })),
    onSuccess: async (p) => {
      await client.invalidateQueries({ queryKey: scope("products") });
      toast.success("Product added. Now add its sizes or versions.");
      await navigate(`/catalogue/${p.id}`);
    },
    onError: (e) => e instanceof ApiError && setKey(newIdempotencyKey()),
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        add.mutate();
      }}
    >
      <Field label="Name">
        <Input required minLength={2} maxLength={120} value={form.name} onChange={(e) => set({ name: e.target.value })} />
      </Field>
      <Field label="Category" hint={categories.length === 0 ? "Add a category first, on the Categories tab" : undefined}>
        <Select required value={form.category_id} onChange={(e) => set({ category_id: e.target.value })}>
          <option value="" disabled>
            Choose
          </option>
          {categories
            .filter((c) => c.is_active)
            .map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
        </Select>
      </Field>
      <Field label="Description (optional)">
        <Textarea maxLength={1000} value={form.description} onChange={(e) => set({ description: e.target.value })} />
      </Field>
      <FormError error={add.error} />
      <Button type="submit" pending={add.isPending}>
        Add product
      </Button>
    </form>
  );
}

function Categories() {
  const can = useCan();
  const client = useQueryClient();
  const scope = useScope();
  const query = useCategories();
  const [editing, setEditing] = useState<Schemas["CategoryOut"] | "new">();
  const starter = useMutation({
    mutationFn: () => call(api.POST("/api/v1/categories/starter")),
    onSuccess: (all) => {
      client.setQueryData(scope("categories"), all);
      toast.success("Example categories added");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <>
      {can("catalogue:manage") && (
        <div className="mb-5 flex flex-wrap gap-3">
          <Button onClick={() => setEditing("new")}>Add category</Button>
          <Button variant="secondary" pending={starter.isPending} onClick={() => starter.mutate()}>
            Add example categories
          </Button>
        </div>
      )}
      <QueryState
        query={query}
        isEmpty={query.data?.length === 0}
        empty="No categories yet. The examples cover microfibre, cutting discs, tape and gloves, and you can change them."
      >
        <ul className="border-t">
          {query.data?.map((c) => (
            <li key={c.id} className="flex flex-wrap items-start justify-between gap-x-6 gap-y-1 border-b py-3.5">
              <div className="max-w-[60ch]">
                <h2 className="text-base">
                  {c.name} {!c.is_active && <Badge>Archived</Badge>}
                </h2>
                <p className="text-muted">
                  {c.attributes.length === 0
                    ? "No attributes"
                    : c.attributes
                        .map((a) => `${a.label}${a.unit_label ? ` (${a.unit_label})` : ""}${a.required ? ", required" : ""}`)
                        .join("; ")}
                </p>
              </div>
              {can("catalogue:manage") && (
                <Button variant="link" aria-label={`Edit ${c.name}`} onClick={() => setEditing(c)}>
                  Edit
                </Button>
              )}
            </li>
          ))}
        </ul>
      </QueryState>
      <Dialog
        open={!!editing}
        onOpenChange={() => setEditing(undefined)}
        title={editing === "new" ? "Add category" : "Edit category"}
      >
        {editing && (
          <CategoryForm category={editing === "new" ? undefined : editing} onDone={() => setEditing(undefined)} />
        )}
      </Dialog>
    </>
  );
}

function Rates() {
  const scope = useScope();
  const can = useCan();
  const tenant = useTenant();
  const client = useQueryClient();
  const [form, setForm] = useState({
    currency: "USD",
    rate: "",
    effective_on: new Date().toISOString().slice(0, 10),
    source: "",
  });
  const set = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));
  const query = useQuery({ queryKey: scope("rates"), queryFn: () => call(api.GET("/api/v1/exchange-rates")) });
  const add = useMutation({
    mutationFn: () => call(api.POST("/api/v1/exchange-rates", { body: form })),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: scope("rates") });
      set({ rate: "" });
      toast.success("Rate added");
    },
  });
  return (
    <>
      <p className="mb-5 max-w-[65ch] text-muted">
        Used to compare prices from other currencies. A survey uses the latest rate on or before the visit. Rates are
        never fetched or guessed, and cannot be changed afterwards.
      </p>
      {can("catalogue:manage") && (
        <form
          className="mb-8 grid max-w-3xl items-end gap-4 sm:grid-cols-[6rem_1fr_1fr_1.5fr_auto]"
          onSubmit={(e) => {
            e.preventDefault();
            add.mutate();
          }}
        >
          <Field label="Currency">
            <Input
              required
              pattern="[A-Z]{3}"
              maxLength={3}
              value={form.currency}
              onChange={(e) => set({ currency: e.target.value.toUpperCase() })}
            />
          </Field>
          <Field label={`One is how many ${tenant.base_currency}?`}>
            <Input
              required
              inputMode="decimal"
              pattern="\d+(\.\d{1,8})?"
              value={form.rate}
              onChange={(e) => set({ rate: e.target.value })}
            />
          </Field>
          <Field label="Valid from">
            <Input required type="date" value={form.effective_on} onChange={(e) => set({ effective_on: e.target.value })} />
          </Field>
          <Field label="Source">
            <Input required minLength={2} maxLength={120} value={form.source} onChange={(e) => set({ source: e.target.value })} />
          </Field>
          <Button type="submit" pending={add.isPending}>
            Add rate
          </Button>
          <div className="sm:col-span-5">
            <FormError error={add.error} />
          </div>
        </form>
      )}
      <QueryState query={query} isEmpty={query.data?.length === 0} empty="No rates yet.">
        <DataTable
          caption="Exchange rates"
          rows={query.data ?? []}
          rowKey={(r) => r.id}
          columns={[
            { header: "Valid from", cell: (r) => formatDate(r.effective_on) },
            {
              header: "Rate",
              cell: (r) => `1 ${r.currency} = ${r.rate.replace(/\.?0+$/, "")} ${r.base_currency}`,
              className: "tabular-nums",
            },
            { header: "Source", cell: (r) => r.source },
          ]}
        />
      </QueryState>
    </>
  );
}
