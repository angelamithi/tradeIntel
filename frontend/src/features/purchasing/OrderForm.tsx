import { useQuery } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { plain } from "@/features/opportunities/labels";
import { money } from "@/features/research/labels";
import { TERMS } from "@/features/sourcing/QuoteForm";
import { useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { DECIMAL } from "./labels";

type Order = Schemas["OrderOut"];
interface Line {
  key: string;
  id?: string;
  variant_id: string;
  unit_code: string;
  units_per_pack: string;
  quantity: string;
  unit_price: string;
}
const empty = (): Line => ({
  key: crypto.randomUUID(),
  variant_id: "",
  unit_code: "",
  units_per_pack: "",
  quantity: "",
  unit_price: "",
});

/** Creates an order, or changes a draft. `request` fills in what somebody asked for. */
export function OrderForm({
  order,
  request,
  onDone,
}: {
  order?: Order;
  request?: Schemas["RequisitionOut"];
  onDone: (o: Order) => void;
}) {
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const [key] = useState(newIdempotencyKey);
  const [f, setF] = useState({
    supplier_id: order?.supplier_id ?? "",
    currency: order?.currency ?? base,
    discount: order?.discount && Number(order.discount) ? plain(order.discount) : "",
    incoterm: (order?.incoterm ?? "LOCAL") as keyof typeof TERMS,
    named_place: order?.named_place ?? "",
    payment_terms: order?.payment_terms ?? "",
    deposit_percent: order?.deposit_percent ? plain(order.deposit_percent) : "",
    expected_on: order?.expected_on ?? "",
    notes: order?.notes ?? "",
  });
  const [lines, setLines] = useState<Line[]>(() => {
    if (order)
      return order.items.map((i) => ({
        key: i.id,
        id: i.id,
        variant_id: i.variant_id,
        unit_code: i.unit_code,
        units_per_pack: plain(i.units_per_pack),
        quantity: plain(i.quantity),
        unit_price: plain(i.unit_price),
      }));
    if (request)
      return request.items.map((i) => ({
        ...empty(),
        variant_id: i.variant_id,
        unit_code: i.base_unit_code,
        quantity: plain(i.quantity),
      }));
    return [empty()];
  });
  const set =
    (name: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
      setF((v) => ({ ...v, [name]: e.target.value }));
  const change = (k: string, patch: Partial<Line>) =>
    setLines((all) => all.map((l) => (l.key === k ? { ...l, ...patch } : l)));
  const suppliers = useQuery({
    queryKey: scope("suppliers", "active"),
    queryFn: () =>
      call(
        api.GET("/api/v1/suppliers", {
          params: { query: { active_only: true, limit: 100 } },
        }),
      ),
    enabled: !order,
  });
  const variants = useQuery({
    queryKey: scope("variants", "all"),
    queryFn: () => call(api.GET("/api/v1/variants")),
  });
  const units = useQuery({
    queryKey: scope("units"),
    queryFn: () => call(api.GET("/api/v1/units")),
    staleTime: Infinity,
  });
  const total =
    lines.reduce((sum, l) => sum + Number(l.quantity || 0) * Number(l.unit_price || 0), 0) - Number(f.discount || 0);
  const save = useAction(
    () => {
      const body = {
        currency: f.currency,
        discount: f.discount || "0",
        incoterm: f.incoterm,
        named_place: f.named_place,
        payment_terms: f.payment_terms,
        deposit_percent: f.deposit_percent || null,
        expected_on: f.expected_on || null,
        notes: f.notes,
        items: lines.map((l) => ({
          id: l.id ?? null,
          variant_id: l.variant_id,
          unit_code: l.unit_code,
          units_per_pack: l.units_per_pack || null,
          quantity: l.quantity,
          unit_price: l.unit_price,
        })),
      };
      return order
        ? call(
            api.PUT("/api/v1/purchase-orders/{order_id}", {
              params: { path: { order_id: order.id } },
              body: { ...body, version: order.version },
            }),
          )
        : call(
            api.POST("/api/v1/purchase-orders", {
              params: { header: { "Idempotency-Key": key } },
              body: {
                ...body,
                supplier_id: f.supplier_id,
                requisition_id: request?.id ?? null,
              },
            }),
          );
    },
    order ? "Order saved" : "Order created",
    onDone,
  );
  return (
    <form
      className="grid gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      {!order && (
        <Field label="Supplier">
          <Select required value={f.supplier_id} onChange={set("supplier_id")}>
            <option value="" disabled>
              Choose a supplier
            </option>
            {suppliers.data?.items.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </Select>
        </Field>
      )}
      <fieldset className="grid gap-4">
        <legend className="mb-2 font-semibold">Goods</legend>
        {lines.map((l, n) => {
          const variant = variants.data?.find((v) => v.id === l.variant_id);
          return (
            <div
              key={l.key}
              role="group"
              aria-label={`Line ${n + 1}`}
              className="grid gap-3 border-b pb-4 sm:grid-cols-6"
            >
              <div className="sm:col-span-6">
                <Field label="Product">
                  <Select
                    required
                    disabled={!!l.id}
                    value={l.variant_id}
                    onChange={(e) =>
                      change(l.key, {
                        variant_id: e.target.value,
                        unit_code: variants.data?.find((v) => v.id === e.target.value)?.base_unit_code ?? "",
                        units_per_pack: "",
                      })
                    }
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
                <Field label="Unit">
                  <Select
                    required
                    value={l.unit_code}
                    onChange={(e) =>
                      change(l.key, {
                        unit_code: e.target.value,
                        units_per_pack: "",
                      })
                    }
                  >
                    <option value="" disabled>
                      Choose
                    </option>
                    {units.data?.map((u) => (
                      <option key={u.code} value={u.code}>
                        {u.name}
                      </option>
                    ))}
                  </Select>
                </Field>
              </div>
              <div className="sm:col-span-2">
                <Field label="Price each">
                  <Input
                    required
                    inputMode="decimal"
                    pattern={DECIMAL}
                    value={l.unit_price}
                    onChange={(e) => change(l.key, { unit_price: e.target.value })}
                  />
                </Field>
              </div>
              {variant && l.unit_code && l.unit_code !== variant.base_unit_code && (
                <div className="sm:col-span-4">
                  <Field
                    label={`${variant.base_unit_code} in one ${l.unit_code}`}
                    hint="Leave empty to use the catalogue"
                  >
                    <Input
                      inputMode="decimal"
                      pattern={DECIMAL}
                      value={l.units_per_pack}
                      onChange={(e) => change(l.key, { units_per_pack: e.target.value })}
                    />
                  </Field>
                </div>
              )}
              {lines.length > 1 && (
                <Button
                  variant="ghost"
                  size="sm"
                  className="justify-self-start sm:col-span-2"
                  onClick={() => setLines((all) => all.filter((x) => x.key !== l.key))}
                >
                  <Trash2 aria-hidden /> Remove line {n + 1}
                </Button>
              )}
            </div>
          );
        })}
        <Button
          variant="secondary"
          size="sm"
          className="justify-self-start"
          onClick={() => setLines((all) => [...all, empty()])}
        >
          <Plus aria-hidden /> Add line
        </Button>
      </fieldset>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Currency">
          <Input
            required
            maxLength={3}
            pattern="[A-Z]{3}"
            value={f.currency}
            onChange={(e) => setF((v) => ({ ...v, currency: e.target.value.toUpperCase() }))}
          />
        </Field>
        <Field label="Discount on the whole order (optional)">
          <Input inputMode="decimal" pattern={DECIMAL} value={f.discount} onChange={set("discount")} />
        </Field>
        <Field label="Delivery terms">
          <Select value={f.incoterm} onChange={set("incoterm")}>
            {Object.entries(TERMS).map(([code, text]) => (
              <option key={code} value={code}>
                {text}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Named place">
          <Input
            required={f.incoterm !== "LOCAL"}
            maxLength={200}
            value={f.named_place}
            onChange={set("named_place")}
          />
        </Field>
        <Field label="Deposit, % (optional)">
          <Input
            inputMode="decimal"
            pattern="\d{1,3}(\.\d{1,2})?"
            value={f.deposit_percent}
            onChange={set("deposit_percent")}
          />
        </Field>
        <Field label="Goods expected on (optional)">
          <Input type="date" value={f.expected_on} onChange={set("expected_on")} />
        </Field>
      </div>
      <Field label="Payment terms (optional)">
        <Input maxLength={200} value={f.payment_terms} onChange={set("payment_terms")} />
      </Field>
      <Field label="Notes (optional)">
        <Textarea maxLength={1000} value={f.notes} onChange={set("notes")} />
      </Field>
      <p>
        Total <strong className="tabular-nums">{money(total.toFixed(2), f.currency)}</strong>
      </p>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        {order ? "Save order" : "Create draft"}
      </Button>
    </form>
  );
}
