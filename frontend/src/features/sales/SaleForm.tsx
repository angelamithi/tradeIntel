import { useQuery } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { plain } from "@/features/opportunities/labels";
import { DECIMAL } from "@/features/purchasing/labels";
import { money } from "@/features/research/labels";
import { WarehouseSelect } from "@/features/stock/forms";
import { useWarehouses } from "@/features/stock/labels";
import { useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { useAccount, usePriceLists } from "./labels";

type Quote = Schemas["QuotationOut"];
type Order = Schemas["SalesOrderOut"];
interface Line {
  key: string;
  variant_id: string;
  unit_code: string;
  units_per_pack: string;
  quantity: string;
  unit_price: string;
  discount: string;
}
const empty = (): Line => ({
  key: crypto.randomUUID(),
  variant_id: "",
  unit_code: "",
  units_per_pack: "",
  quantity: "",
  unit_price: "",
  discount: "",
});

export function CustomerPicker({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  const scope = useScope();
  const [q, setQ] = useState("");
  const found = useQuery({
    queryKey: scope("customers", "pick", q),
    queryFn: () => call(api.GET("/api/v1/customers", { params: { query: { q: q || undefined, limit: 50 } } })),
    placeholderData: (before) => before,
  });
  return (
    <div className="grid gap-4 sm:grid-cols-[1fr_2fr]">
      <Field label="Search by name">
        <Input type="search" maxLength={100} value={q} onChange={(e) => setQ(e.target.value)} />
      </Field>
      <Field label="Customer">
        <Select required value={value} onChange={(e) => onChange(e.target.value)}>
          <option value="" disabled>
            {found.data?.items.length === 0 ? "Nobody found" : "Choose a customer"}
          </option>
          {found.data?.items.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}, {c.town}
            </option>
          ))}
        </Select>
      </Field>
    </div>
  );
}

/** Writes a quotation or an order, or changes a draft of either. */
export function SaleForm({
  kind,
  quote,
  order,
  customerId,
  onDone,
}: {
  kind: "quotation" | "order";
  quote?: Quote;
  order?: Order;
  customerId?: string;
  onDone: (id: string) => void;
}) {
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const draft = quote ?? order;
  const [key] = useState(newIdempotencyKey);
  const [customer, setCustomer] = useState(draft?.customer_id ?? customerId ?? "");
  const [f, setF] = useState({
    note: draft?.note ?? "",
    valid_until: quote?.valid_until ?? "",
    warehouse: order?.warehouse_id ?? "",
    deliver_to: order?.deliver_to ?? "",
    reference: order?.customer_reference ?? "",
  });
  const [lines, setLines] = useState<Line[]>(
    () =>
      draft?.items.map((i) => ({
        key: i.id,
        variant_id: i.variant_id,
        unit_code: i.unit_code,
        units_per_pack: plain(i.units_per_pack),
        quantity: plain(i.quantity),
        // Left empty, the price of the list is used, also if it changes before the draft is saved.
        unit_price: i.unit_price === i.list_price ? "" : plain(i.unit_price),
        discount: Number(i.discount_percent) ? plain(i.discount_percent) : "",
      })) ?? [empty()],
  );
  const warehouses = (useWarehouses().data ?? []).filter((w) => w.is_active);
  const warehouse = f.warehouse || (warehouses.length === 1 ? (warehouses[0]?.id ?? "") : "");
  const account = useAccount(customer).data;
  const lists = usePriceLists().data;
  const list = lists?.find((l) => l.id === account?.terms.price_list_id && l.is_active) ?? lists?.find((l) => l.is_default);
  const prices = useQuery({
    queryKey: scope("prices", list?.id),
    queryFn: () =>
      call(api.GET("/api/v1/price-lists/{list_id}/prices", { params: { path: { list_id: list?.id ?? "" } } })),
    enabled: !!list,
  }).data;
  const variants = useQuery({ queryKey: scope("variants", "all"), queryFn: () => call(api.GET("/api/v1/variants")) });
  const units = useQuery({
    queryKey: scope("units"),
    queryFn: () => call(api.GET("/api/v1/units")),
    staleTime: Infinity,
  });
  const listed = (l: Line) =>
    prices?.find((p) => p.variant_id === l.variant_id && p.unit_code === l.unit_code && p.price !== null);
  const change = (k: string, patch: Partial<Line>) =>
    setLines((all) => all.map((l) => (l.key === k ? { ...l, ...patch } : l)));
  const total = lines.reduce(
    (sum, l) =>
      sum +
      Number(l.quantity || 0) * Number(l.unit_price || listed(l)?.price || 0) * (1 - Number(l.discount || 0) / 100),
    0,
  );
  const save = useAction(
    async () => {
      const items = lines.map((l) => ({
        variant_id: l.variant_id,
        unit_code: l.unit_code,
        units_per_pack: l.units_per_pack || null,
        quantity: l.quantity,
        unit_price: l.unit_price || null,
        discount_percent: l.discount || "0",
      }));
      const goods = {
        warehouse_id: warehouse,
        deliver_to: f.deliver_to,
        customer_reference: f.reference,
        note: f.note,
        items,
      };
      const header = { "Idempotency-Key": key };
      if (quote)
        return call(
          api.PUT("/api/v1/quotations/{quotation_id}", {
            params: { path: { quotation_id: quote.id } },
            body: { version: quote.version, valid_until: f.valid_until, note: f.note, items },
          }),
        );
      if (order)
        return call(
          api.PUT("/api/v1/sales-orders/{order_id}", {
            params: { path: { order_id: order.id } },
            body: { ...goods, version: order.version },
          }),
        );
      if (kind === "quotation")
        return call(
          api.POST("/api/v1/quotations", {
            params: { header },
            body: { customer_id: customer, valid_until: f.valid_until || null, note: f.note, items },
          }),
        );
      return call(
        api.POST("/api/v1/sales-orders", { params: { header }, body: { ...goods, customer_id: customer } }),
      );
    },
    draft ? "Draft saved" : kind === "quotation" ? "Quotation created" : "Order created",
    (r: { id: string }) => onDone(r.id),
  );
  return (
    <form
      className="grid gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      {!draft && !customerId && <CustomerPicker value={customer} onChange={setCustomer} />}
      {account && (
        <p className="text-sm text-muted">
          {list ? `Prices from the list ${list.name}, ${list.includes_tax ? "with" : "before"} tax. ` : "No price list. "}
          {account.terms.on_hold && <strong className="text-red">Deliveries to this customer are stopped. </strong>}
          {Number(account.overdue) > 0 && (
            <strong className="text-red">{money(account.overdue, base)} are overdue. </strong>
          )}
          {account.terms.payment_days === 0
            ? "Pays before delivery."
            : `Pays within ${account.terms.payment_days} days, ${money(account.credit_left, base)} of credit left.`}
        </p>
      )}
      {lines.map((l, i) => {
        const variant = variants.data?.find((v) => v.id === l.variant_id);
        const price = listed(l);
        const known = !variant || l.unit_code === variant.base_unit_code || variant.packs.some((p) => p.unit_code === l.unit_code);
        return (
          <fieldset key={l.key} className="grid gap-3 border-b pb-5 sm:grid-cols-6">
            <legend className="sr-only">Line {i + 1}</legend>
            <div className="sm:col-span-4">
              <Field label="Product">
                <Select
                  required
                  value={l.variant_id}
                  onChange={(e) => {
                    const chosen = variants.data?.find((v) => v.id === e.target.value);
                    const first = prices?.find((p) => p.variant_id === e.target.value && p.price !== null);
                    change(l.key, {
                      variant_id: e.target.value,
                      unit_code: first?.unit_code ?? chosen?.base_unit_code ?? "",
                      units_per_pack: "",
                    });
                  }}
                >
                  <option value="" disabled>
                    Choose a product
                  </option>
                  {variants.data
                    ?.filter((v) => v.is_active || v.id === l.variant_id)
                    .map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.product_name}, {v.name}
                      </option>
                    ))}
                </Select>
              </Field>
            </div>
            <div className="sm:col-span-2">
              <Field label="Sold by">
                <Select
                  required
                  value={l.unit_code}
                  onChange={(e) => change(l.key, { unit_code: e.target.value, units_per_pack: "" })}
                >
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
            </div>
            {!known && !price && (
              <div className="sm:col-span-2">
                <Field label={`${variant?.base_unit_code} in one`}>
                  <Input
                    required
                    inputMode="decimal"
                    pattern={DECIMAL}
                    value={l.units_per_pack}
                    onChange={(e) => change(l.key, { units_per_pack: e.target.value })}
                  />
                </Field>
              </div>
            )}
            <div className="sm:col-span-2">
              <Field label="Quantity">
                <Input
                  required
                  inputMode="decimal"
                  pattern={DECIMAL}
                  value={l.quantity}
                  onChange={(e) => change(l.key, { quantity: e.target.value })}
                />
              </Field>
            </div>
            <div className="sm:col-span-2">
              <Field
                label={`Price, ${base}`}
                hint={price?.price ? `Empty: ${money(price.price, base)} from the list` : "Not on the list"}
              >
                <Input
                  required={!price}
                  inputMode="decimal"
                  pattern={DECIMAL}
                  value={l.unit_price}
                  onChange={(e) => change(l.key, { unit_price: e.target.value })}
                />
              </Field>
            </div>
            <div className="sm:col-span-2">
              <Field label="Discount, %">
                <Input
                  inputMode="decimal"
                  pattern={"\\d{1,3}(\\.\\d{1,3})?"}
                  value={l.discount}
                  onChange={(e) => change(l.key, { discount: e.target.value })}
                />
              </Field>
            </div>
            {lines.length > 1 && (
              <Button
                variant="ghost"
                size="sm"
                className="justify-self-start sm:col-span-6"
                onClick={() => setLines((all) => all.filter((x) => x.key !== l.key))}
              >
                <Trash2 className="size-4" aria-hidden /> Remove line {i + 1}
              </Button>
            )}
          </fieldset>
        );
      })}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Button variant="ghost" onClick={() => setLines((all) => [...all, empty()])}>
          <Plus className="size-4" aria-hidden /> Add product
        </Button>
        <p>
          About <strong>{money(total.toFixed(2), base)}</strong>
          {list?.includes_tax ? "" : " before tax"}
        </p>
      </div>
      {kind === "order" ? (
        <>
          <WarehouseSelect
            label="Deliver from"
            value={warehouse}
            rows={warehouses}
            onChange={(id) => setF({ ...f, warehouse: id })}
          />
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Deliver to (optional)">
              <Input maxLength={500} value={f.deliver_to} onChange={(e) => setF({ ...f, deliver_to: e.target.value })} />
            </Field>
            <Field label="Customer's order number (optional)">
              <Input maxLength={200} value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} />
            </Field>
          </div>
        </>
      ) : (
        <Field label={quote ? "Valid until" : "Valid until (optional)"}>
          <Input
            type="date"
            required={!!quote}
            value={f.valid_until}
            onChange={(e) => setF({ ...f, valid_until: e.target.value })}
          />
        </Field>
      )}
      <Field label="Note (optional)" hint={kind === "quotation" ? "Printed on the quotation" : "Only for your team"}>
        <Textarea maxLength={500} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        {draft ? "Save draft" : kind === "quotation" ? "Create quotation" : "Create order"}
      </Button>
    </form>
  );
}
