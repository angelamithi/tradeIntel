import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { plain } from "@/features/opportunities/labels";
import { DECIMAL, today } from "@/features/purchasing/labels";
import { money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { usePriceLists } from "./labels";

type Row = Schemas["PriceOut"];

export default function PricesPage() {
  const can = useCan();
  const manage = can("price:manage");
  const lists = usePriceLists();
  const [chosen, setChosen] = useState("");
  const [open, setOpen] = useState<"list" | "price">();
  const list = lists.data?.find((l) => l.id === chosen) ?? lists.data?.[0];
  const close = () => setOpen(undefined);
  const update = useAction(
    (body: Schemas["PriceListPatch"]) =>
      call(api.PATCH("/api/v1/price-lists/{list_id}", { params: { path: { list_id: list?.id ?? "" } }, body })),
    "Price list changed",
  );
  return (
    <>
      <Link to="/sales" className="mb-3 inline-block text-teal underline underline-offset-3">
        Sales
      </Link>
      <PageHeader
        title="Price lists"
        description="A new price replaces the old one from its date. Quotations and orders keep the price they were written with."
        action={
          manage && (
            <Button variant="secondary" onClick={() => setOpen("list")}>
              New price list
            </Button>
          )
        }
      />
      <QueryState query={lists} isEmpty={lists.data?.length === 0} empty="No price list yet. Until there is one, every price is typed in and needs approval.">
        {list && (
          <>
            <div className="mb-6 flex flex-wrap items-end gap-4">
              <div className="w-72">
                <Field label="Price list">
                  <Select value={list.id} onChange={(e) => setChosen(e.target.value)}>
                    {lists.data?.map((l) => (
                      <option key={l.id} value={l.id}>
                        {l.name}
                        {l.is_default ? ", standard" : ""}
                        {l.is_active ? "" : ", not used"}
                      </option>
                    ))}
                  </Select>
                </Field>
              </div>
              <p className="pb-2">{list.includes_tax ? "Prices include tax" : "Prices are before tax"}</p>
              {manage && (
                <>
                  <Button onClick={() => setOpen("price")}>Set a price</Button>
                  {!list.is_default && list.is_active && (
                    <Button variant="secondary" onClick={() => update.mutate({ is_default: true })}>
                      Make it the standard
                    </Button>
                  )}
                  {!list.is_default && (
                    <Button variant="ghost" onClick={() => update.mutate({ is_active: !list.is_active })}>
                      {list.is_active ? "Stop using it" : "Use it again"}
                    </Button>
                  )}
                </>
              )}
            </div>
            <FormError error={update.error} />
            <Prices key={list.id} list={list} />
            <Dialog open={open === "price"} onOpenChange={close} title={`Set a price in ${list.name}`}>
              <PriceForm list={list} onDone={close} />
            </Dialog>
          </>
        )}
      </QueryState>
      <Dialog open={open === "list"} onOpenChange={close} title="New price list">
        <ListForm
          first={lists.data?.length === 0}
          onDone={(l) => {
            setChosen(l.id);
            close();
          }}
        />
      </Dialog>
    </>
  );
}

function Prices({ list }: { list: Schemas["PriceListOut"] }) {
  const scope = useScope();
  const can = useCan();
  const { base_currency: base } = useTenant();
  const [q, setQ] = useState("");
  const query = useQuery({
    queryKey: scope("prices", list.id, q),
    queryFn: () =>
      call(
        api.GET("/api/v1/price-lists/{list_id}/prices", {
          params: { path: { list_id: list.id }, query: { q: q || undefined } },
        }),
      ),
    placeholderData: (before) => before,
  });
  const codes = useQuery({
    queryKey: scope("sales-tax-rates"),
    queryFn: () => call(api.GET("/api/v1/sales-tax-rates")),
    enabled: can("tax:manage"),
  }).data;
  const setTax = useAction(
    ([variant_id, tax_code]: [string, string | null]) =>
      call(api.PUT("/api/v1/product-taxes", { body: { variant_id, tax_code } })),
    "Tax code saved",
  );
  const costs = query.data?.some((r) => r.unit_cost !== null);
  const known = [...new Set(codes?.filter((c) => !c.withdrawn_at).map((c) => c.code))];
  return (
    <>
      <div className="mb-5 max-w-sm">
        <Field label="Product or SKU">
          <Input type="search" maxLength={60} value={q} onChange={(e) => setQ(e.target.value)} />
        </Field>
      </div>
      <FormError error={setTax.error} />
      <QueryState query={query} isEmpty={query.data?.length === 0} empty="No prices here.">
        <DataTable<Row>
          caption={`Prices of ${list.name}`}
          rows={query.data ?? []}
          rowKey={(r) => r.variant_id + r.unit_code}
          columns={[
            {
              header: "Product",
              cell: (r) => (
                <>
                  <strong className="font-medium">{r.product}</strong>
                  <span className="block text-sm text-muted">{r.sku}</span>
                </>
              ),
            },
            {
              header: "Per",
              cell: (r) => (
                <>
                  {r.unit_code}
                  {Number(r.units_per_pack) !== 1 && ` of ${plain(r.units_per_pack)} ${r.base_unit_code}`}
                </>
              ),
            },
            {
              header: "Price",
              className: "tabular-nums",
              cell: (r) => (
                <>
                  {r.price === null ? "Not yet" : <strong>{money(r.price, base)}</strong>}
                  {r.next_from && (
                    <span className="block text-sm text-muted">
                      From {formatDate(r.next_from)}: {r.next_price === null ? "off the list" : money(r.next_price, base)}
                    </span>
                  )}
                </>
              ),
            },
            {
              header: "Tax code",
              cell: (r) =>
                can("tax:manage") && known.length > 0 ? (
                  <Select
                    aria-label={`Tax code of ${r.product}`}
                    value={r.tax_code ?? ""}
                    onChange={(e) => setTax.mutate([r.variant_id, e.target.value || null])}
                  >
                    <option value="">Standard</option>
                    {known.map((c) => (
                      <option key={c}>{c}</option>
                    ))}
                  </Select>
                ) : (
                  (r.tax_code ?? "Standard")
                ),
            },
            ...(costs
              ? [
                  {
                    header: "Cost now",
                    className: "tabular-nums",
                    cell: (r: Row) => (r.unit_cost === null ? "Not in stock" : money(r.unit_cost, base)),
                  },
                  {
                    header: "Margin",
                    className: "tabular-nums",
                    cell: (r: Row) =>
                      r.margin_percent === null ? (
                        ""
                      ) : Number(r.margin_percent) < 0 ? (
                        <Badge tone="bad">{plain(r.margin_percent)}%, below cost</Badge>
                      ) : (
                        `${plain(r.margin_percent)}%`
                      ),
                  },
                ]
              : []),
          ]}
        />
      </QueryState>
    </>
  );
}

function ListForm({ first, onDone }: { first: boolean; onDone: (l: Schemas["PriceListOut"]) => void }) {
  const [f, setF] = useState({ name: "", includes_tax: false, is_default: first });
  const save = useAction(() => call(api.POST("/api/v1/price-lists", { body: f })), "Price list created", onDone);
  const check = "mt-0.5 size-5 shrink-0 accent-teal";
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      <Field label="Name">
        <Input required minLength={2} maxLength={120} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
      </Field>
      <label className="flex items-start gap-3">
        <input
          type="checkbox"
          className={check}
          checked={f.includes_tax}
          onChange={(e) => setF({ ...f, includes_tax: e.target.checked })}
        />
        The prices include tax. This cannot be changed later
      </label>
      <label className="flex items-start gap-3">
        <input
          type="checkbox"
          className={check}
          checked={f.is_default}
          onChange={(e) => setF({ ...f, is_default: e.target.checked })}
        />
        Standard list, for customers without their own
      </label>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Create price list
      </Button>
    </form>
  );
}

function PriceForm({ list, onDone }: { list: Schemas["PriceListOut"]; onDone: () => void }) {
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const [f, setF] = useState({ variant: "", unit: "", size: "", price: "", from: today(), remove: false });
  const variants = useQuery({ queryKey: scope("variants", "all"), queryFn: () => call(api.GET("/api/v1/variants")) });
  const units = useQuery({
    queryKey: scope("units"),
    queryFn: () => call(api.GET("/api/v1/units")),
    staleTime: Infinity,
  });
  const variant = variants.data?.find((v) => v.id === f.variant);
  const known = !variant || f.unit === variant.base_unit_code || variant.packs.some((p) => p.unit_code === f.unit);
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/price-lists/{list_id}/prices", {
          params: { path: { list_id: list.id } },
          body: {
            variant_id: f.variant,
            unit_code: f.unit,
            units_per_pack: f.size || null,
            price: f.remove ? null : f.price,
            effective_from: f.from,
          },
        }),
      ),
    "Price saved",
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
      <Field label="Product">
        <Select
          required
          value={f.variant}
          onChange={(e) =>
            setF({
              ...f,
              variant: e.target.value,
              unit: variants.data?.find((v) => v.id === e.target.value)?.base_unit_code ?? "",
              size: "",
            })
          }
        >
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
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Per">
          <Select required value={f.unit} onChange={(e) => setF({ ...f, unit: e.target.value, size: "" })}>
            <option value="" disabled>
              Unit
            </option>
            {units.data?.map((u) => (
              <option key={u.code} value={u.code}>
                {u.name}
              </option>
            ))}
          </Select>
        </Field>
        {!known && (
          <Field label={`${variant?.base_unit_code} in one`}>
            <Input
              required
              inputMode="decimal"
              pattern={DECIMAL}
              value={f.size}
              onChange={(e) => setF({ ...f, size: e.target.value })}
            />
          </Field>
        )}
        <Field label={`Price, ${base}, ${list.includes_tax ? "with" : "before"} tax`}>
          <Input
            required={!f.remove}
            disabled={f.remove}
            inputMode="decimal"
            pattern={DECIMAL}
            value={f.price}
            onChange={(e) => setF({ ...f, price: e.target.value })}
          />
        </Field>
        <Field label="From">
          <Input type="date" required value={f.from} onChange={(e) => setF({ ...f, from: e.target.value })} />
        </Field>
      </div>
      <label className="flex items-start gap-3">
        <input
          type="checkbox"
          className="mt-0.5 size-5 shrink-0 accent-teal"
          checked={f.remove}
          onChange={(e) => setF({ ...f, remove: e.target.checked })}
        />
        Take it off the list from that day
      </label>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Save price
      </Button>
    </form>
  );
}
