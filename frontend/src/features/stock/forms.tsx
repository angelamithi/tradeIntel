import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { DECIMAL, today } from "@/features/purchasing/labels";
import { amount } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { ADJUSTMENTS, type Warehouse, useMyWarehouses, useWarehouses } from "./labels";

type Detail = Schemas["StockDetail"];
type Place = Schemas["PlaceOut"];

const submit = (run: () => void) => (e: React.FormEvent) => {
  e.preventDefault();
  run();
};
const free = (p: Place) => String(Number(p.on_hand) - Number(p.reserved));

export function WarehouseSelect({
  label,
  value,
  rows,
  onChange,
}: {
  label: string;
  value: string;
  rows: Warehouse[];
  onChange: (id: string) => void;
}) {
  return (
    <Field label={label}>
      <Select required value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="" disabled>
          Choose a warehouse
        </option>
        {rows.map((w) => (
          <option key={w.id} value={w.id}>
            {w.name}
          </option>
        ))}
      </Select>
    </Field>
  );
}

export function TransferForm({ onDone }: { onDone: (t: Schemas["TransferOut"]) => void }) {
  const scope = useScope();
  const [key] = useState(newIdempotencyKey);
  const all = (useWarehouses().data ?? []).filter((w) => w.is_active);
  const mine = useMyWarehouses("stock:move");
  const [f, setF] = useState({ from: "", to: "", note: "" });
  const [lines, setLines] = useState([{ variant: "", quantity: "" }]);
  const stock = useQuery({
    queryKey: scope("stock", "pick", f.from),
    queryFn: () => call(api.GET("/api/v1/stock", { params: { query: { warehouse_id: f.from, limit: 100 } } })),
    enabled: !!f.from,
  });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/transfers", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            from_warehouse_id: f.from,
            to_warehouse_id: f.to,
            note: f.note,
            lines: lines.map((l) => ({ variant_id: l.variant, quantity: l.quantity })),
          },
        }),
      ),
    "Transfer created",
    onDone,
  );
  const set = (i: number, patch: Partial<{ variant: string; quantity: string }>) =>
    setLines((ls) => ls.map((l, n) => (n === i ? { ...l, ...patch } : l)));
  const involved = mine.some((w) => w.id === f.from || w.id === f.to);
  return (
    <form className="grid gap-4" onSubmit={submit(() => save.mutate(undefined))}>
      <div className="grid gap-4 sm:grid-cols-2">
        <WarehouseSelect
          label="From"
          value={f.from}
          rows={all.filter((w) => w.id !== f.to)}
          onChange={(from) => setF({ ...f, from })}
        />
        <WarehouseSelect
          label="To"
          value={f.to}
          rows={all.filter((w) => w.id !== f.from)}
          onChange={(to) => setF({ ...f, to })}
        />
      </div>
      {lines.map((l, i) => (
        <div key={i} role="group" aria-label={`Product ${i + 1}`} className="grid gap-4 sm:grid-cols-[1fr_9rem]">
          <Field label="Product">
            <Select required value={l.variant} onChange={(e) => set(i, { variant: e.target.value })}>
              <option value="" disabled>
                {f.from ? "Choose a product" : "Choose the warehouse first"}
              </option>
              {stock.data?.items.map((s) => (
                <option key={s.variant_id} value={s.variant_id}>
                  {s.product} ({amount(s.available, s.base_unit_code)})
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Quantity">
            <Input
              required
              inputMode="decimal"
              pattern={DECIMAL}
              value={l.quantity}
              onChange={(e) => set(i, { quantity: e.target.value })}
            />
          </Field>
        </div>
      ))}
      <Button
        variant="ghost"
        className="justify-self-start"
        onClick={() => setLines((ls) => [...ls, { variant: "", quantity: "" }])}
      >
        <Plus className="size-4" aria-hidden /> Add product
      </Button>
      <Field label="Note (optional)">
        <Input maxLength={200} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending} disabled={!involved}>
        Create transfer
      </Button>
    </form>
  );
}

export function CountForm({ onDone }: { onDone: (c: Schemas["StocktakeOut"]) => void }) {
  const scope = useScope();
  const mine = useMyWarehouses("stock:adjust");
  const [f, setF] = useState({ warehouse: mine.length === 1 ? (mine[0]?.id ?? "") : "", category: "", note: "" });
  const categories = useQuery({ queryKey: scope("categories"), queryFn: () => call(api.GET("/api/v1/categories")) });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/stocktakes", {
          body: { warehouse_id: f.warehouse, category_id: f.category || null, note: f.note },
        }),
      ),
    "Count started",
    onDone,
  );
  return (
    <form className="grid gap-4" onSubmit={submit(() => save.mutate(undefined))}>
      <WarehouseSelect
        label="Warehouse"
        value={f.warehouse}
        rows={mine}
        onChange={(warehouse) => setF({ ...f, warehouse })}
      />
      <Field label="What">
        <Select value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })}>
          <option value="">Everything in this warehouse</option>
          {categories.data?.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Note (optional)">
        <Input maxLength={200} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Start count
      </Button>
    </form>
  );
}

export function MoveForm({ place, unit, onDone }: { place: Place; unit: string; onDone: () => void }) {
  const can = useCan();
  const [key] = useState(newIdempotencyKey);
  const warehouse = useWarehouses().data?.find((w) => w.id === place.warehouse_id);
  // Taking goods off hold is a quality decision.
  const bins =
    warehouse?.bins.filter(
      (b) => b.is_active && b.id !== place.bin_id && (!place.is_hold || b.is_hold || can("quality:record")),
    ) ?? [];
  const [f, setF] = useState({ to: "", quantity: free(place), note: "" });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/stock/moves", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            batch_id: place.batch_id,
            from_bin_id: place.bin_id,
            to_bin_id: f.to,
            quantity: f.quantity,
            note: f.note,
          },
        }),
      ),
    "Goods moved",
    onDone,
  );
  return (
    <form className="grid gap-4" onSubmit={submit(() => save.mutate(undefined))}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="To bin" hint={bins.length === 0 ? "No other bin you may use" : undefined}>
          <Select required value={f.to} onChange={(e) => setF({ ...f, to: e.target.value })}>
            <option value="" disabled>
              Choose a bin
            </option>
            {bins.map((b) => (
              <option key={b.id} value={b.id}>
                {b.code}
                {b.is_hold ? " (on hold)" : ""}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={`Quantity, ${unit}`}>
          <Input
            required
            inputMode="decimal"
            pattern={DECIMAL}
            value={f.quantity}
            onChange={(e) => setF({ ...f, quantity: e.target.value })}
          />
        </Field>
      </div>
      <Field label="Note (optional)">
        <Input maxLength={200} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Move goods
      </Button>
    </form>
  );
}

export function ReserveForm({ stock, onDone }: { stock: Detail; onDone: () => void }) {
  const [key] = useState(newIdempotencyKey);
  const mine = useMyWarehouses("stock:reserve");
  const later = new Date();
  later.setDate(later.getDate() + 7);
  const [f, setF] = useState({
    warehouse: mine.length === 1 ? (mine[0]?.id ?? "") : "",
    quantity: "",
    note: "",
    until: later.toLocaleDateString("en-CA"),
  });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/reservations", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            variant_id: stock.variant_id,
            warehouse_id: f.warehouse,
            quantity: f.quantity,
            note: f.note,
            expires_on: f.until,
          },
        }),
      ),
    "Goods reserved",
    onDone,
  );
  return (
    <form className="grid gap-4" onSubmit={submit(() => save.mutate(undefined))}>
      <WarehouseSelect
        label="Warehouse"
        value={f.warehouse}
        rows={mine}
        onChange={(warehouse) => setF({ ...f, warehouse })}
      />
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={`Quantity, ${stock.base_unit_code}`}>
          <Input
            required
            inputMode="decimal"
            pattern={DECIMAL}
            value={f.quantity}
            onChange={(e) => setF({ ...f, quantity: e.target.value })}
          />
        </Field>
        <Field label="Until" hint="Then the goods are free again">
          <Input
            type="date"
            required
            min={today()}
            value={f.until}
            onChange={(e) => setF({ ...f, until: e.target.value })}
          />
        </Field>
      </div>
      <Field label="For what?" hint="No phone numbers">
        <Input
          required
          minLength={3}
          maxLength={500}
          value={f.note}
          onChange={(e) => setF({ ...f, note: e.target.value })}
        />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Reserve
      </Button>
    </form>
  );
}

/** Damage, loss and so on for goods in one place. */
export function CorrectionForm({ place, unit, onDone }: { place: Place; unit: string; onDone: () => void }) {
  const [key] = useState(newIdempotencyKey);
  const [f, setF] = useState({ kind: "damage" as Schemas["AdjustmentIn"]["kind"], quantity: "", reason: "" });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/stock-adjustments", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            warehouse_id: place.warehouse_id,
            kind: f.kind,
            reason: f.reason,
            items: [{ batch_id: place.batch_id, bin_id: place.bin_id, quantity: f.quantity }],
          },
        }),
      ),
    "Sent for approval",
    onDone,
  );
  return (
    <form className="grid gap-4" onSubmit={submit(() => save.mutate(undefined))}>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="What happened?">
          <Select value={f.kind} onChange={(e) => setF({ ...f, kind: e.target.value as typeof f.kind })}>
            {Object.entries(ADJUSTMENTS)
              .filter(([k]) => k !== "opening")
              .map(([k, text]) => (
                <option key={k} value={k}>
                  {text}
                </option>
              ))}
          </Select>
        </Field>
        <Field label={`Quantity, ${unit}`}>
          <Input
            required
            inputMode="decimal"
            pattern={DECIMAL}
            value={f.quantity}
            onChange={(e) => setF({ ...f, quantity: e.target.value })}
          />
        </Field>
      </div>
      <Field label="Explain">
        <Textarea
          required
          minLength={3}
          maxLength={500}
          value={f.reason}
          onChange={(e) => setF({ ...f, reason: e.target.value })}
        />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Send for approval
      </Button>
    </form>
  );
}

export function OpeningForm({ stock, onDone }: { stock: Detail; onDone: () => void }) {
  const { base_currency: base } = useTenant();
  const [key] = useState(newIdempotencyKey);
  const mine = useMyWarehouses("stock:adjust");
  const [f, setF] = useState({
    warehouse: mine.length === 1 ? (mine[0]?.id ?? "") : "",
    bin: "",
    quantity: "",
    cost: "",
    reason: "",
    lot: "",
    expires: "",
  });
  const bins = mine.find((w) => w.id === f.warehouse)?.bins.filter((b) => b.is_active) ?? [];
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/stock-adjustments", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            warehouse_id: f.warehouse,
            kind: "opening",
            reason: f.reason,
            items: [
              {
                variant_id: stock.variant_id,
                bin_id: f.bin,
                quantity: f.quantity,
                unit_cost: f.cost,
                lot: f.lot || null,
                expires_on: f.expires || null,
              },
            ],
          },
        }),
      ),
    "Sent for approval",
    onDone,
  );
  const set = (name: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setF((v) => ({ ...v, [name]: e.target.value }));
  return (
    <form className="grid gap-4" onSubmit={submit(() => save.mutate(undefined))}>
      <div className="grid gap-4 sm:grid-cols-2">
        <WarehouseSelect
          label="Warehouse"
          value={f.warehouse}
          rows={mine}
          onChange={(warehouse) => setF({ ...f, warehouse, bin: "" })}
        />
        <Field label="Bin">
          <Select required value={f.bin} onChange={set("bin")}>
            <option value="" disabled>
              Choose a bin
            </option>
            {bins.map((b) => (
              <option key={b.id} value={b.id}>
                {b.code}
                {b.is_hold ? " (on hold)" : ""}
              </option>
            ))}
          </Select>
        </Field>
        <Field label={`Quantity, ${stock.base_unit_code}`}>
          <Input required inputMode="decimal" pattern={DECIMAL} value={f.quantity} onChange={set("quantity")} />
        </Field>
        <Field label={`Cost of one, ${base}`} hint="What it cost to buy and bring in">
          <Input required inputMode="decimal" pattern="\d{1,10}(\.\d{1,6})?" value={f.cost} onChange={set("cost")} />
        </Field>
        <Field label="Lot (optional)">
          <Input maxLength={60} value={f.lot} onChange={set("lot")} />
        </Field>
        <Field label="Usable until (optional)">
          <Input type="date" value={f.expires} onChange={set("expires")} />
        </Field>
      </div>
      <Field label="Where do these figures come from?">
        <Input required minLength={3} maxLength={500} value={f.reason} onChange={set("reason")} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Send for approval
      </Button>
    </form>
  );
}

export function RuleForm({ stock, rule, onDone }: { stock: Detail; rule?: Schemas["ReorderOut"]; onDone: () => void }) {
  const rows = (useWarehouses().data ?? []).filter((w) => w.is_active);
  const tidy = (v?: string) => (v ? String(Number(v)) : "");
  const [f, setF] = useState({
    warehouse: rule?.warehouse_id ?? (rows.length === 1 ? (rows[0]?.id ?? "") : ""),
    minimum: tidy(rule?.minimum),
    target: tidy(rule?.target),
  });
  const save = useAction(
    () =>
      call(
        api.PUT("/api/v1/stock/reorder", {
          body: { warehouse_id: f.warehouse, variant_id: stock.variant_id, minimum: f.minimum, target: f.target },
        }),
      ),
    "Reorder level saved",
    onDone,
  );
  const remove = useAction(
    () =>
      call(
        api.POST("/api/v1/stock/reorder/remove", { body: { warehouse_id: f.warehouse, variant_id: stock.variant_id } }),
      ),
    "Reorder level removed",
    onDone,
  );
  return (
    <form className="grid gap-4" onSubmit={submit(() => save.mutate(undefined))}>
      {!rule && (
        <WarehouseSelect
          label="Warehouse"
          value={f.warehouse}
          rows={rows}
          onChange={(warehouse) => setF({ ...f, warehouse })}
        />
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={`Minimum, ${stock.base_unit_code}`} hint="Below this the product is shown as low">
          <Input
            required
            inputMode="decimal"
            pattern={DECIMAL}
            value={f.minimum}
            onChange={(e) => setF({ ...f, minimum: e.target.value })}
          />
        </Field>
        <Field label={`Target, ${stock.base_unit_code}`} hint="Fill up to this">
          <Input
            required
            inputMode="decimal"
            pattern={DECIMAL}
            value={f.target}
            onChange={(e) => setF({ ...f, target: e.target.value })}
          />
        </Field>
      </div>
      <FormError error={save.error ?? remove.error} />
      <div className="flex gap-3">
        <Button type="submit" pending={save.isPending}>
          Save level
        </Button>
        {rule && (
          <Button variant="ghost" pending={remove.isPending} onClick={() => remove.mutate(undefined)}>
            Remove
          </Button>
        )}
      </div>
    </form>
  );
}
