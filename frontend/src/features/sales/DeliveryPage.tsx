import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { Documents } from "@/components/Documents";
import { Paper } from "@/components/Paper";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Textarea } from "@/components/ui/form";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { formatDate, formatDateTime } from "@/components/utils";
import { DECIMAL, today } from "@/features/purchasing/labels";
import { amount } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { DELIVERY, isMore, link } from "./labels";
import { papers } from "./papers";
import { Section } from "./parts";

type Delivery = Schemas["DeliveryOut"];

export default function DeliveryPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("delivery", id),
    queryFn: () => call(api.GET("/api/v1/deliveries/{delivery_id}", { params: { path: { delivery_id: id } } })),
  });
  return (
    <>
      <Link to="/deliveries?tab=list" className="mb-3 inline-block text-teal underline underline-offset-3">
        All deliveries
      </Link>
      <QueryState query={query}>{query.data && <Detail d={query.data} />}</QueryState>
    </>
  );
}

function Detail({ d }: { d: Delivery }) {
  const can = useCan();
  const { timezone } = useTenant();
  const [step, setStep] = useState<"dispatch" | "deliver" | "return" | "cancel">();
  const close = () => setStep(undefined);
  const path = { params: { path: { delivery_id: d.id } } };
  const pack = useAction(() => call(api.POST("/api/v1/deliveries/{delivery_id}/pack", path)), "Delivery packed");
  const cancel = useAction(
    (reason: string) => call(api.POST("/api/v1/deliveries/{delivery_id}/cancel", { ...path, body: { reason } })),
    "Delivery cancelled",
    close,
  );
  const left = d.status === "dispatched" || d.status === "delivered";
  return (
    <>
      <PageHeader
        title={d.number}
        description={
          <>
            For {d.customer_name}, order{" "}
            {can("sale:read") ? (
              <Link to={`/sales/orders/${d.order_id}`} className={link}>
                {d.order_number}
              </Link>
            ) : (
              d.order_number
            )}
          </>
        }
        action={<Badge tone={DELIVERY[d.status][1]}>{DELIVERY[d.status][0]}</Badge>}
      />
      <div className="flex flex-wrap gap-3">
        {d.can_manage && d.status === "picking" && (
          <Button pending={pack.isPending} onClick={() => pack.mutate(undefined)}>
            Everything is packed
          </Button>
        )}
        {d.can_manage && d.status === "packed" && <Button onClick={() => setStep("dispatch")}>Send off</Button>}
        {d.can_manage && d.status === "dispatched" && <Button onClick={() => setStep("deliver")}>It arrived</Button>}
        {d.status !== "cancelled" && <Paper name={d.number} label="Delivery note" load={papers.delivery(d.id)} />}
        {d.can_manage && left && (
          <Button variant="secondary" onClick={() => setStep("return")}>
            Goods came back
          </Button>
        )}
        {d.can_manage && (d.status === "picking" || d.status === "packed") && (
          <Button variant="ghost" onClick={() => setStep("cancel")}>
            Cancel delivery
          </Button>
        )}
      </div>
      <div className="mt-3 max-w-2xl">
        <FormError error={pack.error} />
      </div>
      <dl className="mt-6 grid max-w-3xl gap-x-8 gap-y-2 sm:grid-cols-[10rem_1fr]">
        <dt className="text-muted">From</dt>
        <dd>{d.warehouse_name}</dd>
        <dt className="text-muted">To</dt>
        <dd>{d.deliver_to || "Not written on the order"}</dd>
        <dt className="text-muted">Picked by</dt>
        <dd>
          {d.created_by_name}
          {d.packed_by_name && `, packed by ${d.packed_by_name}`}
        </dd>
        {d.dispatched_at && (
          <>
            <dt className="text-muted">Left</dt>
            <dd>
              {formatDateTime(d.dispatched_at, timezone)}, {d.dispatched_by_name}
              {d.carrier && `, with ${d.carrier}`}
            </dd>
          </>
        )}
        {d.delivered_on && (
          <>
            <dt className="text-muted">Arrived</dt>
            <dd>
              {formatDate(d.delivered_on)}
              {d.received_by_name && `, received by ${d.received_by_name}`}. {d.delivery_note}
            </dd>
          </>
        )}
        {d.cancel_reason && (
          <>
            <dt className="text-muted">Cancelled</dt>
            <dd>{d.cancel_reason}</dd>
          </>
        )}
      </dl>
      <div className="mt-8">
        <DataTable
          caption="Goods"
          rows={d.items}
          rowKey={(i) => i.id}
          columns={[
            {
              header: "Product",
              cell: (i) => (
                <>
                  <strong className="font-medium">{i.product}</strong>
                  <span className="block text-sm text-muted">{i.sku}</span>
                </>
              ),
            },
            { header: "Bin", cell: (i) => i.bin_code },
            { header: "Batch", cell: (i) => i.batch_number },
            {
              header: "Quantity",
              className: "tabular-nums",
              cell: (i) => (
                <>
                  <strong>{amount(i.quantity, i.base_unit_code)}</strong>
                  {isMore(i.returned) && (
                    <span className="block text-sm text-amber">{amount(i.returned, i.base_unit_code)} came back</span>
                  )}
                </>
              ),
            },
          ]}
        />
      </div>
      {d.returns.length > 0 && (
        <Section title="Came back">
          <ul className="border-t">
            {d.returns.map((r) => (
              <li key={r.id} className="border-b py-2.5">
                <strong className="font-medium">{r.number}</strong>, {formatDateTime(r.created_at, timezone)},{" "}
                {r.created_by_name}: {r.lines.join("; ")}
                <span className="block text-sm text-muted">{r.reason}</span>
              </li>
            ))}
          </ul>
        </Section>
      )}
      {left && (
        <Section title="Proof of delivery">
          <p className="mb-3 text-muted">
            The signed delivery note, or a photo of the goods. Do not photograph people or identity cards.
          </p>
          <Documents owner="delivery" id={d.id} editable={d.can_manage} />
        </Section>
      )}
      <Dialog
        open={step === "dispatch"}
        onOpenChange={close}
        title="Send off"
        description="The goods leave the stock. Afterwards they can only come back as a return."
      >
        <DispatchForm d={d} onDone={close} />
      </Dialog>
      <Dialog open={step === "deliver"} onOpenChange={close} title="It arrived">
        <DeliverForm d={d} onDone={close} />
      </Dialog>
      <Dialog
        open={step === "return"}
        onOpenChange={close}
        title="Goods came back"
        description="They go on hold, where they are checked before they are sold again."
      >
        <ReturnForm d={d} onDone={close} />
      </Dialog>
      <ReasonDialog
        open={step === "cancel"}
        onClose={close}
        title="Cancel delivery"
        description="Put the goods back into their bins. They stay reserved for the order."
        confirm="Cancel delivery"
        danger
        action={cancel}
      />
    </>
  );
}

function DispatchForm({ d, onDone }: { d: Delivery; onDone: () => void }) {
  const [carrier, setCarrier] = useState("");
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/deliveries/{delivery_id}/dispatch", {
          params: { path: { delivery_id: d.id } },
          body: { carrier },
        }),
      ),
    "Goods sent off",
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
      <Field label="Carrier or vehicle (optional)">
        <Input maxLength={200} value={carrier} onChange={(e) => setCarrier(e.target.value)} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Send off
      </Button>
    </form>
  );
}

function DeliverForm({ d, onDone }: { d: Delivery; onDone: () => void }) {
  const [f, setF] = useState({ delivered_on: today(), received_by_name: "", note: "" });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/deliveries/{delivery_id}/deliver", {
          params: { path: { delivery_id: d.id } },
          body: { ...f, received_by_name: f.received_by_name || null },
        }),
      ),
    "Delivery confirmed",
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
      <Field label="Day">
        <Input
          type="date"
          required
          max={today()}
          value={f.delivered_on}
          onChange={(e) => setF({ ...f, delivered_on: e.target.value })}
        />
      </Field>
      <Field label="Who received it (optional)" hint="Only the name. It is deleted after the period set for contacts.">
        <Input
          maxLength={80}
          value={f.received_by_name}
          onChange={(e) => setF({ ...f, received_by_name: e.target.value })}
        />
      </Field>
      <Field label="Remark (optional)">
        <Input maxLength={200} value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Confirm delivery
      </Button>
    </form>
  );
}

function ReturnForm({ d, onDone }: { d: Delivery; onDone: () => void }) {
  const [key] = useState(newIdempotencyKey);
  const [reason, setReason] = useState("");
  const [f, setF] = useState<Record<string, string>>({});
  const rows = d.items.filter((i) => Number(i.quantity) > Number(i.returned));
  const items = rows.flatMap((i) =>
    Number(f[i.id]) > 0 ? [{ delivery_item_id: i.id, quantity: f[i.id] ?? "" }] : [],
  );
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/deliveries/{delivery_id}/returns", {
          params: { path: { delivery_id: d.id }, header: { "Idempotency-Key": key } },
          body: { reason, items },
        }),
      ),
    "Goods are back, on hold",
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
      {rows.map((i) => (
        <Field
          key={i.id}
          label={`${i.product}, batch ${i.batch_number}`}
          hint={`At most ${amount(String(Number(i.quantity) - Number(i.returned)), i.base_unit_code)}`}
        >
          <Input
            inputMode="decimal"
            pattern={DECIMAL}
            value={f[i.id] ?? ""}
            onChange={(e) => setF({ ...f, [i.id]: e.target.value })}
          />
        </Field>
      ))}
      <Field label="Reason">
        <Textarea required minLength={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending} disabled={items.length === 0}>
        Record return
      </Button>
    </form>
  );
}
