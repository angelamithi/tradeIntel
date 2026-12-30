import { useQueries, useQuery } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { Link, useParams } from "react-router";
import { Documents } from "@/components/Documents";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { plain } from "@/features/opportunities/labels";
import { DECIMAL, today } from "@/features/purchasing/labels";
import { amount } from "@/features/research/labels";
import { useCan, useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { Costs } from "./Costs";
import { ShipmentForm } from "./ShipmentsPage";
import { CUSTOMS, MILESTONES, MODES, SHIPMENT } from "./labels";

type Shipment = Schemas["ShipmentOut"];

export default function ShipmentPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("shipment", id),
    queryFn: () =>
      call(
        api.GET("/api/v1/shipments/{shipment_id}", {
          params: { path: { shipment_id: id } },
        }),
      ),
  });
  return (
    <>
      <Link to="/shipments" className="mb-3 inline-block text-teal underline underline-offset-3">
        All shipments
      </Link>
      <QueryState query={query}>{query.data && <Detail s={query.data} />}</QueryState>
    </>
  );
}

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-10">
      <h2 className="mb-3 text-lg">{title}</h2>
      {children}
    </section>
  );
}

function Detail({ s }: { s: Shipment }) {
  const can = useCan();
  const [step, setStep] = useState<"edit" | "goods" | "event" | "cancel">();
  const [voiding, setVoiding] = useState<Schemas["EventOut"]>();
  const close = () => setStep(undefined);
  const path = { shipment_id: s.id };
  const cancel = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/shipments/{shipment_id}/cancel", {
          params: { path },
          body: { reason },
        }),
      ),
    "Shipment cancelled",
    close,
  );
  const undo = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/shipments/{shipment_id}/events/{event_id}/void", {
          params: { path: { ...path, event_id: voiding?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Milestone voided",
    () => setVoiding(undefined),
  );
  const open = !["closed", "cancelled"].includes(s.status);
  const manage = can("shipment:manage") && open;
  const counted = s.items.some((i) => Number(i.received) > 0);
  const facts: [string, string][] = [
    ["Transport", [MODES[s.mode as keyof typeof MODES], s.carrier].filter(Boolean).join(", ")],
    ["Route", s.origin || s.destination ? `${s.origin || "Not known"} to ${s.destination || "not known"}` : ""],
    ["Reference", [s.transport_reference, s.containers].filter(Boolean).join(", ")],
    [
      "Departure",
      s.departed_on
        ? `Left ${formatDate(s.departed_on)}`
        : s.expected_departure
          ? `Expected ${formatDate(s.expected_departure)}`
          : "",
    ],
    [
      "Arrival",
      s.arrived_on
        ? `Arrived ${formatDate(s.arrived_on)}`
        : s.expected_arrival
          ? `Expected ${formatDate(s.expected_arrival)}${s.is_late ? ", late" : ""}`
          : "",
    ],
    ["Customs", `${CUSTOMS[s.customs_status]}${s.customs_reference ? `, ${s.customs_reference}` : ""}`],
  ];
  return (
    <>
      <PageHeader
        title={s.number}
        description={s.orders.length > 0 && `Goods of ${s.orders.join(", ")}`}
        action={<Badge tone={SHIPMENT[s.status][1]}>{SHIPMENT[s.status][0]}</Badge>}
      />
      {manage && (
        <div className="flex flex-wrap gap-3">
          <Button onClick={() => setStep("event")} disabled={s.items.length === 0}>
            Add milestone
          </Button>
          <Button variant="secondary" onClick={() => setStep("goods")} disabled={counted}>
            {s.items.length === 0 ? "Add goods" : "Change goods"}
          </Button>
          <Button variant="secondary" onClick={() => setStep("edit")}>
            Edit details
          </Button>
          {!counted && (
            <Button variant="ghost" onClick={() => setStep("cancel")}>
              Cancel shipment
            </Button>
          )}
        </div>
      )}
      <dl className="mt-6 max-w-3xl border-t">
        {facts
          .filter(([, v]) => v)
          .map(([name, value]) => (
            <div key={name} className="grid gap-x-4 border-b py-2.5 sm:grid-cols-[9rem_1fr]">
              <dt className="text-muted">{name}</dt>
              <dd>{value}</dd>
            </div>
          ))}
      </dl>

      <Section title="Goods">
        {s.items.length === 0 ? (
          <p className="rounded-md bg-mist px-5 py-6 text-muted">
            No goods yet. Goods of several orders can travel together.
          </p>
        ) : (
          <DataTable
            caption="Goods in this shipment"
            rows={s.items}
            rowKey={(i) => i.id}
            columns={[
              {
                header: "Product",
                cell: (i) => (
                  <>
                    <strong className="font-medium">{i.product}</strong>
                    <span className="block text-sm text-muted">
                      {i.order_number}, {i.supplier_name}
                    </span>
                  </>
                ),
              },
              {
                header: "Sent",
                className: "tabular-nums",
                cell: (i) => amount(i.quantity, i.base_unit_code),
              },
              {
                header: "Weight and volume",
                className: "tabular-nums",
                cell: (i) =>
                  [i.weight_kg && `${plain(i.weight_kg)} kg`, i.volume_m3 && `${plain(i.volume_m3)} m³`]
                    .filter(Boolean)
                    .join(", ") || <span className="text-muted">Not entered</span>,
              },
              {
                header: "Counted",
                className: "tabular-nums",
                cell: (i) =>
                  Number(i.received) === 0 ? (
                    <span className="text-muted">Not yet</span>
                  ) : (
                    <>
                      {amount(i.received, i.base_unit_code)}
                      {Number(i.rejected) > 0 && (
                        <span className="block text-sm text-amber">{amount(i.rejected, i.base_unit_code)} refused</span>
                      )}
                      {Number(i.short) > Number(i.rejected) && (
                        <span className="block text-sm text-amber">
                          {amount(String(Number(i.short) - Number(i.rejected)), i.base_unit_code)} missing
                        </span>
                      )}
                    </>
                  ),
              },
            ]}
          />
        )}
      </Section>

      <Section title="Milestones">
        {s.events.length === 0 ? (
          <p className="rounded-md bg-mist px-5 py-6 text-muted">Nothing has happened yet.</p>
        ) : (
          <ol className="max-w-3xl border-t">
            {s.events.map((e) => (
              <li key={e.id} className="grid items-start gap-x-4 border-b py-2.5 sm:grid-cols-[9rem_1fr_auto]">
                <span className="text-muted">{formatDate(e.occurred_on)}</span>
                <span className={e.voided_at ? "text-muted line-through" : undefined}>
                  {MILESTONES[e.kind as keyof typeof MILESTONES]}
                  {(e.place || e.note) && (
                    <span className="block text-sm text-muted">{[e.place, e.note].filter(Boolean).join(", ")}</span>
                  )}
                </span>
                {manage && !e.voided_at && (
                  <Button
                    variant="link"
                    className="text-sm"
                    onClick={() => setVoiding(e)}
                    aria-label={`Void ${MILESTONES[e.kind as keyof typeof MILESTONES]}`}
                  >
                    Void
                  </Button>
                )}
              </li>
            ))}
          </ol>
        )}
      </Section>

      {can("purchase:read_cost") && (
        <>
          <Costs s={s} />
          <Section title="Files">
            <Documents owner="shipment" id={s.id} editable={can("shipment:manage")} />
          </Section>
        </>
      )}

      <Dialog open={step === "edit"} onOpenChange={close} title={`Edit ${s.number}`}>
        <ShipmentForm shipment={s} onDone={close} />
      </Dialog>
      <Dialog
        open={step === "goods"}
        onOpenChange={close}
        title="Goods in this shipment"
        description="From approved orders. Leave a line empty if it does not travel with this shipment."
      >
        <GoodsForm s={s} onDone={close} />
      </Dialog>
      <Dialog open={step === "event"} onOpenChange={close} title="Add milestone">
        <EventForm s={s} onDone={close} />
      </Dialog>
      <ReasonDialog
        open={step === "cancel"}
        onClose={close}
        title="Cancel shipment"
        description="Its goods can then travel with another shipment."
        confirm="Cancel shipment"
        danger
        action={cancel}
      />
      <ReasonDialog
        open={!!voiding}
        onClose={() => setVoiding(undefined)}
        title="Void milestone"
        description="For a mistake. Status and dates are worked out again."
        confirm="Void milestone"
        action={undo}
      />
    </>
  );
}

function EventForm({ s, onDone }: { s: Shipment; onDone: () => void }) {
  const [f, setF] = useState({
    kind: s.status === "planned" ? "departed" : s.status === "in_transit" ? "arrived" : "customs_released",
    day: today(),
    place: "",
    note: "",
  });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/shipments/{shipment_id}/events", {
          params: { path: { shipment_id: s.id } },
          body: {
            kind: f.kind as Schemas["EventIn"]["kind"],
            occurred_on: f.day,
            place: f.place,
            note: f.note,
          },
        }),
      ),
    "Milestone added",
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
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="What happened?">
          <Select value={f.kind} onChange={(e) => setF((v) => ({ ...v, kind: e.target.value }))}>
            {Object.entries(MILESTONES).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Date">
          <Input
            type="date"
            required
            max={today()}
            value={f.day}
            onChange={(e) => setF((v) => ({ ...v, day: e.target.value }))}
          />
        </Field>
      </div>
      <Field label="Place (optional)">
        <Input maxLength={200} value={f.place} onChange={(e) => setF((v) => ({ ...v, place: e.target.value }))} />
      </Field>
      <Field label="Note (optional)">
        <Input maxLength={200} value={f.note} onChange={(e) => setF((v) => ({ ...v, note: e.target.value }))} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Add milestone
      </Button>
    </form>
  );
}

interface Goods {
  quantity: string;
  weight: string;
  volume: string;
}

function GoodsForm({ s, onDone }: { s: Shipment; onDone: () => void }) {
  const scope = useScope();
  const rows = useQuery({
    queryKey: scope("orders", "shippable"),
    queryFn: () =>
      call(
        api.GET("/api/v1/purchase-orders", {
          params: {
            query: {
              status: ["approved", "confirmed", "partially_received"],
              limit: 50,
            },
          },
        }),
      ),
  });
  const orders = useQueries({
    queries: (rows.data?.items ?? []).map((o) => ({
      queryKey: scope("order", o.id),
      queryFn: () =>
        call(
          api.GET("/api/v1/purchase-orders/{order_id}", {
            params: { path: { order_id: o.id } },
          }),
        ),
    })),
  });
  const [goods, setGoods] = useState<Record<string, Goods>>(() =>
    Object.fromEntries(
      s.items.map((i) => [
        i.order_item_id,
        {
          quantity: plain(i.quantity),
          weight: i.weight_kg ? plain(i.weight_kg) : "",
          volume: i.volume_m3 ? plain(i.volume_m3) : "",
        },
      ]),
    ),
  );
  const get = (id: string) => goods[id] ?? { quantity: "", weight: "", volume: "" };
  const set = (id: string, patch: Partial<Goods>) => setGoods((g) => ({ ...g, [id]: { ...get(id), ...patch } }));
  const save = useAction(
    () =>
      call(
        api.PUT("/api/v1/shipments/{shipment_id}/items", {
          params: { path: { shipment_id: s.id } },
          body: {
            version: s.version,
            items: Object.entries(goods)
              .filter(([, g]) => Number(g.quantity) > 0)
              .map(([id, g]) => ({
                order_item_id: id,
                quantity: g.quantity,
                weight_kg: g.weight || null,
                volume_m3: g.volume || null,
              })),
          },
        }),
      ),
    "Goods saved",
    onDone,
  );
  const ready = orders.map((q) => q.data).filter((o) => o !== undefined);
  return (
    <QueryState query={rows} isEmpty={rows.data?.items.length === 0} empty="No approved orders with goods to come.">
      <form
        className="grid gap-5"
        onSubmit={(e) => {
          e.preventDefault();
          save.mutate(undefined);
        }}
      >
        {ready.map((o) => (
          <fieldset key={o.id} className="grid gap-3 border-b pb-4">
            <legend className="mb-1 font-semibold">
              {o.number}, {o.supplier_name}
            </legend>
            {o.items.map((i) => {
              const here = s.items.find((x) => x.order_item_id === i.id);
              const free = Math.max(Number(i.ordered_units) - Number(i.shipped_units) + Number(here?.quantity ?? 0), 0);
              return (
                <div key={i.id} role="group" aria-label={i.product} className="grid gap-3 sm:grid-cols-3">
                  <p className="sm:col-span-3">
                    {i.product}
                    <span className="block text-sm text-muted">
                      Up to {amount(String(free), i.base_unit_code)} still to be sent
                    </span>
                  </p>
                  <Field label={`Quantity, ${i.base_unit_code}`}>
                    <Input
                      inputMode="decimal"
                      pattern={DECIMAL}
                      value={get(i.id).quantity}
                      onChange={(e) => set(i.id, { quantity: e.target.value })}
                    />
                  </Field>
                  <Field label="Weight, kg">
                    <Input
                      inputMode="decimal"
                      pattern={DECIMAL}
                      value={get(i.id).weight}
                      onChange={(e) => set(i.id, { weight: e.target.value })}
                    />
                  </Field>
                  <Field label="Volume, m³">
                    <Input
                      inputMode="decimal"
                      pattern={DECIMAL}
                      value={get(i.id).volume}
                      onChange={(e) => set(i.id, { volume: e.target.value })}
                    />
                  </Field>
                </div>
              );
            })}
          </fieldset>
        ))}
        <p className="text-sm text-muted">Weight and volume of the whole line, needed only to divide costs by them.</p>
        <FormError error={save.error} />
        <Button type="submit" className="justify-self-start" pending={save.isPending}>
          Save goods
        </Button>
      </form>
    </QueryState>
  );
}
