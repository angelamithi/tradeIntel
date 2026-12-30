import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { amount } from "@/features/research/labels";
import { WarehouseSelect } from "@/features/stock/forms";
import { useWarehouses } from "@/features/stock/labels";
import { useCan, useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { ApiError } from "@/services/errors";
import { DECIMAL, today } from "./labels";

type Order = Schemas["OrderOut"];
interface Line {
  received: string;
  rejected: string;
  why: string;
  hold: boolean;
  lot: string;
  expires: string;
}
const EMPTY: Line = { received: "", rejected: "", why: "", hold: false, lot: "", expires: "" };

/** Counts what arrived, in base units. A second click cannot record it twice. */
export function ReceiveForm({ order, onDone }: { order: Order; onDone: () => void }) {
  const scope = useScope();
  const can = useCan();
  const [key] = useState(newIdempotencyKey);
  const [day, setDay] = useState(today());
  const [shipment, setShipment] = useState("");
  const [note, setNote] = useState("");
  const [over, setOver] = useState("");
  const [counts, setCounts] = useState<Record<string, Line>>({});
  const places = (useWarehouses().data ?? []).filter((w) => w.is_active);
  const [warehouse, setWarehouse] = useState("");
  const ships = useQuery({
    queryKey: scope("shipments", "receivable"),
    queryFn: () =>
      call(
        api.GET("/api/v1/shipments", {
          params: {
            query: {
              status: ["in_transit", "arrived", "cleared", "delivered"],
              limit: 100,
            },
          },
        }),
      ),
    enabled: can("shipment:read_all"),
  });
  const mine = ships.data?.items.filter((s) => s.orders.includes(order.number)) ?? [];
  const get = (id: string) => counts[id] ?? EMPTY;
  const set = (id: string, patch: Partial<Line>) =>
    setCounts((c) => ({ ...c, [id]: { ...get(id), ...patch } }));
  const filled = order.items.filter((i) => Number(get(i.id).received) > 0);
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/receipts", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            order_id: order.id,
            shipment_id: shipment || null,
            warehouse_id: warehouse || null,
            received_on: day,
            note,
            over_receipt_reason: over || null,
            items: filled.map((i) => ({
              order_item_id: i.id,
              received: get(i.id).received,
              rejected: get(i.id).rejected || "0",
              rejection_reason: get(i.id).why || null,
              hold: get(i.id).hold,
              lot: get(i.id).lot || null,
              expires_on: get(i.id).expires || null,
            })),
          },
        }),
      ),
    "Goods received",
    onDone,
  );
  const tooMany = save.error instanceof ApiError && save.error.code === "over_receipt";
  return (
    <form
      className="grid gap-5"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      {mine.length > 0 && (
        <Field label="Shipment" hint="Needed for the landed cost of imported goods">
          <Select value={shipment} onChange={(e) => setShipment(e.target.value)}>
            <option value="">Not from a shipment</option>
            {mine.map((s) => (
              <option key={s.id} value={s.id}>
                {s.number}, {s.transport_reference || s.carrier || s.mode}
              </option>
            ))}
          </Select>
        </Field>
      )}
      {places.length > 1 && (
        <WarehouseSelect label="Into which warehouse?" value={warehouse} rows={places} onChange={setWarehouse} />
      )}
      {order.items.map((i) => (
        <fieldset key={i.id} className="grid gap-3 border-b pb-4">
          <legend className="mb-1 font-medium">{i.product}</legend>
          <p className="text-sm text-muted">Still open: {amount(i.outstanding_units, i.base_unit_code)}</p>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label={`Arrived, ${i.base_unit_code}`}>
              <Input
                inputMode="decimal"
                pattern={DECIMAL}
                value={get(i.id).received}
                onChange={(e) => set(i.id, { received: e.target.value })}
              />
            </Field>
            <Field label="Of these refused">
              <Input
                inputMode="decimal"
                pattern={DECIMAL}
                value={get(i.id).rejected}
                onChange={(e) => set(i.id, { rejected: e.target.value })}
              />
            </Field>
          </div>
          {Number(get(i.id).rejected) > 0 && (
            <Field label="Why were they refused?">
              <Input
                required
                minLength={5}
                maxLength={500}
                value={get(i.id).why}
                onChange={(e) => set(i.id, { why: e.target.value })}
              />
            </Field>
          )}
          {places.length > 0 && Number(get(i.id).received) > 0 && (
            <>
              <label className="flex gap-3">
                <input
                  type="checkbox"
                  className="mt-0.5 size-5 shrink-0 accent-teal"
                  checked={get(i.id).hold}
                  onChange={(e) => set(i.id, { hold: e.target.checked })}
                />
                <span>
                  Keep on hold
                  <span className="block text-sm text-muted">Until the quality is checked, nobody can reserve or send it.</span>
                </span>
              </label>
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label="Lot (optional)">
                  <Input maxLength={60} value={get(i.id).lot} onChange={(e) => set(i.id, { lot: e.target.value })} />
                </Field>
                <Field label="Usable until (optional)">
                  <Input type="date" value={get(i.id).expires} onChange={(e) => set(i.id, { expires: e.target.value })} />
                </Field>
              </div>
            </>
          )}
        </fieldset>
      ))}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Received on">
          <Input type="date" required max={today()} value={day} onChange={(e) => setDay(e.target.value)} />
        </Field>
        <Field label="Note (optional)">
          <Input maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} />
        </Field>
      </div>
      <FormError error={save.error} />
      {tooMany && can("purchase:over_receive") && (
        <Field label="Why do you accept more than was ordered?">
          <Input minLength={5} maxLength={500} value={over} onChange={(e) => setOver(e.target.value)} />
        </Field>
      )}
      <Button type="submit" className="justify-self-start" pending={save.isPending} disabled={filled.length === 0}>
        Record receipt
      </Button>
    </form>
  );
}
