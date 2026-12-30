import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input } from "@/components/ui/form";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { formatDateTime } from "@/components/utils";
import { DECIMAL } from "@/features/purchasing/labels";
import { amount } from "@/features/research/labels";
import { useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { TRANSFERS } from "./labels";

type Transfer = Schemas["TransferOut"];

export default function TransferPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("transfers", "one", id),
    queryFn: () => call(api.GET("/api/v1/transfers/{transfer_id}", { params: { path: { transfer_id: id } } })),
  });
  return (
    <>
      <Link to="/stock?tab=transfers" className="mb-3 inline-block text-teal underline underline-offset-3">
        All transfers
      </Link>
      <QueryState query={query}>{query.data && <Detail t={query.data} />}</QueryState>
    </>
  );
}

function Detail({ t }: { t: Transfer }) {
  const { timezone } = useTenant();
  const [step, setStep] = useState<"receive" | "lost" | "cancel">();
  const close = () => setStep(undefined);
  const path = { params: { path: { transfer_id: t.id } } };
  const send = useAction(() => call(api.POST("/api/v1/transfers/{transfer_id}/send", path)), "Goods sent");
  const lost = useAction(
    (reason: string) => call(api.POST("/api/v1/transfers/{transfer_id}/write-off", { ...path, body: { reason } })),
    "Missing goods written off",
    close,
  );
  const cancel = useAction(
    (reason: string) => call(api.POST("/api/v1/transfers/{transfer_id}/cancel", { ...path, body: { reason } })),
    "Transfer cancelled",
    close,
  );
  return (
    <>
      <PageHeader
        title={t.number}
        description={`${t.from_name} to ${t.to_name}`}
        action={<Badge tone={TRANSFERS[t.status][1]}>{TRANSFERS[t.status][0]}</Badge>}
      />
      <div className="flex flex-wrap gap-3">
        {t.can_send && (
          <Button pending={send.isPending} onClick={() => send.mutate(undefined)}>
            Send the goods
          </Button>
        )}
        {t.can_receive && <Button onClick={() => setStep("receive")}>Receive goods</Button>}
        {t.can_write_off && (
          <Button variant="secondary" onClick={() => setStep("lost")}>
            The rest is lost
          </Button>
        )}
        {t.status === "requested" && (
          <Button variant="ghost" onClick={() => setStep("cancel")}>
            Cancel transfer
          </Button>
        )}
      </div>
      <div className="mt-3 max-w-2xl">
        <FormError error={send.error} />
      </div>
      <p className="mt-4 text-muted">
        Requested by {t.requested_by_name}
        {t.sent_by_name && t.sent_at && `, sent by ${t.sent_by_name} on ${formatDateTime(t.sent_at, timezone)}`}
        {t.received_by_name && `, received by ${t.received_by_name}`}. {t.note}
      </p>
      {t.loss_reason && <p className="mt-1 text-amber">Written off: {t.loss_reason}</p>}
      <div className="mt-8">
        {t.items.length === 0 ? (
          <DataTable
            caption="Goods asked for"
            rows={t.lines}
            rowKey={(i) => i.variant_id}
            columns={[
              { header: "Product", cell: (i) => <strong className="font-medium">{i.product}</strong> },
              { header: "Asked for", className: "tabular-nums", cell: (i) => amount(i.quantity, i.base_unit_code) },
            ]}
          />
        ) : (
          <DataTable
            caption="Goods sent"
            rows={t.items}
            rowKey={(i) => i.id}
            columns={[
              {
                header: "Product",
                cell: (i) => (
                  <>
                    <strong className="font-medium">{i.product}</strong>
                    <span className="block text-sm text-muted">Batch {i.batch_number}</span>
                  </>
                ),
              },
              { header: "Sent", className: "tabular-nums", cell: (i) => amount(i.sent, i.base_unit_code) },
              {
                header: "Arrived",
                className: "tabular-nums",
                cell: (i) => (
                  <>
                    {amount(i.received, i.base_unit_code)}
                    {Number(i.open) > 0 && (
                      <span className="block text-sm text-amber">{amount(i.open, i.base_unit_code)} on the way</span>
                    )}
                    {Number(i.lost) > 0 && (
                      <span className="block text-sm text-red">{amount(i.lost, i.base_unit_code)} lost</span>
                    )}
                  </>
                ),
              },
            ]}
          />
        )}
      </div>
      <Dialog
        open={step === "receive"}
        onOpenChange={close}
        title="Receive goods"
        description="Count what arrived. What is missing stays on the way until it comes or is written off."
      >
        <ReceiveForm t={t} onDone={close} />
      </Dialog>
      <ReasonDialog
        open={step === "lost"}
        onClose={close}
        title="Write off what is missing"
        description="It leaves the stock at its cost. This cannot be undone; goods that turn up later are entered as found."
        confirm="Write off"
        danger
        action={lost}
      />
      <ReasonDialog
        open={step === "cancel"}
        onClose={close}
        title="Cancel transfer"
        confirm="Cancel transfer"
        danger
        action={cancel}
      />
    </>
  );
}

function ReceiveForm({ t, onDone }: { t: Transfer; onDone: () => void }) {
  const [key] = useState(newIdempotencyKey);
  const rows = t.items.filter((i) => Number(i.open) > 0);
  const [good, setGood] = useState<Record<string, string>>({});
  const [bad, setBad] = useState<Record<string, string>>({});
  const items = rows.flatMap((i) => [
    ...(Number(good[i.id]) > 0 ? [{ item_id: i.id, quantity: good[i.id] ?? "", hold: false }] : []),
    ...(Number(bad[i.id]) > 0 ? [{ item_id: i.id, quantity: bad[i.id] ?? "", hold: true }] : []),
  ]);
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/transfers/{transfer_id}/receive", {
          params: { path: { transfer_id: t.id }, header: { "Idempotency-Key": key } },
          body: { items },
        }),
      ),
    "Goods received",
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
      {rows.map((i) => (
        <fieldset key={i.id} className="grid gap-3 border-b pb-4 sm:grid-cols-2">
          <legend className="mb-1 font-medium">
            {i.product}, batch {i.batch_number}
          </legend>
          <p className="text-sm text-muted sm:col-span-2">On the way: {amount(i.open, i.base_unit_code)}</p>
          <Field label={`Arrived in good order, ${i.base_unit_code}`}>
            <Input
              inputMode="decimal"
              pattern={DECIMAL}
              value={good[i.id] ?? ""}
              onChange={(e) => setGood((v) => ({ ...v, [i.id]: e.target.value }))}
            />
          </Field>
          <Field label="Arrived, but to be checked" hint="Goes on hold">
            <Input
              inputMode="decimal"
              pattern={DECIMAL}
              value={bad[i.id] ?? ""}
              onChange={(e) => setBad((v) => ({ ...v, [i.id]: e.target.value }))}
            />
          </Field>
        </fieldset>
      ))}
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending} disabled={items.length === 0}>
        Record arrival
      </Button>
    </form>
  );
}
