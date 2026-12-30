import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { Paper } from "@/components/Paper";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input } from "@/components/ui/form";
import { Badge, PageHeader, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { WarehouseSelect } from "@/features/stock/forms";
import { useWarehouses } from "@/features/stock/labels";
import { useCan, useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { SaleForm } from "./SaleForm";
import { QUOTE, link } from "./labels";
import { papers } from "./papers";
import { LineTable, Totals } from "./parts";

export default function QuotationPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("quotation", id),
    queryFn: () => call(api.GET("/api/v1/quotations/{quotation_id}", { params: { path: { quotation_id: id } } })),
  });
  return (
    <>
      <Link to="/sales?tab=quotations" className="mb-3 inline-block text-teal underline underline-offset-3">
        All quotations
      </Link>
      <QueryState query={query}>{query.data && <Detail q={query.data} />}</QueryState>
    </>
  );
}

function Detail({ q }: { q: Schemas["QuotationOut"] }) {
  const can = useCan();
  const go = useNavigate();
  const [step, setStep] = useState<"edit" | "order" | "decline" | "cancel">();
  const close = () => setStep(undefined);
  const path = { params: { path: { quotation_id: q.id } } };
  const send = useAction(
    () => call(api.POST("/api/v1/quotations/{quotation_id}/send", { ...path, body: { version: q.version } })),
    "Marked as sent",
  );
  const decline = useAction(
    (reason: string) => call(api.POST("/api/v1/quotations/{quotation_id}/decline", { ...path, body: { reason } })),
    "Quotation declined",
    close,
  );
  const cancel = useAction(
    (reason: string) => call(api.POST("/api/v1/quotations/{quotation_id}/cancel", { ...path, body: { reason } })),
    "Quotation cancelled",
    close,
  );
  const sell = can("sale:create");
  return (
    <>
      <PageHeader
        title={q.number}
        description={
          <>
            For{" "}
            <Link to={`/customers/${q.customer_id}`} className="text-teal underline underline-offset-3">
              {q.customer_name}
            </Link>
            , valid until {formatDate(q.valid_until)}
            {q.is_expired && <strong className="text-red">, expired</strong>}
          </>
        }
        action={<Badge tone={QUOTE[q.status][1]}>{QUOTE[q.status][0]}</Badge>}
      />
      <div className="flex flex-wrap gap-3">
        {sell && q.status === "draft" && (
          <>
            <Button pending={send.isPending} onClick={() => send.mutate(undefined)}>
              Mark as sent
            </Button>
            <Button variant="secondary" onClick={() => setStep("edit")}>
              Edit
            </Button>
          </>
        )}
        {sell && q.status === "sent" && !q.is_expired && <Button onClick={() => setStep("order")}>Make an order</Button>}
        <Paper name={q.number} label="PDF" load={papers.quotation(q.id)} />
        {sell && q.status === "sent" && (
          <Button variant="secondary" onClick={() => setStep("decline")}>
            Customer declined
          </Button>
        )}
        {sell && ["draft", "sent"].includes(q.status) && (
          <Button variant="ghost" onClick={() => setStep("cancel")}>
            Cancel quotation
          </Button>
        )}
      </div>
      <div className="mt-3 max-w-2xl">
        <FormError error={send.error} />
      </div>
      {q.status === "draft" && (
        <p className="mt-4 text-muted">Send the PDF yourself, then mark it as sent. After that its prices are fixed.</p>
      )}
      {q.order_id && (
        <p className="mt-4">
          Became order{" "}
          <Link to={`/sales/orders/${q.order_id}`} className={link}>
            {q.order_number}
          </Link>
        </p>
      )}
      {q.close_reason && <p className="mt-4 text-muted">Reason: {q.close_reason}</p>}
      {q.note && <p className="mt-4 text-muted">Note: {q.note}</p>}
      <div className="mt-8">
        <LineTable rows={q.items} currency={q.currency} />
        <Totals of={q} />
      </div>
      <Dialog open={step === "edit"} onOpenChange={close} title={`Edit ${q.number}`}>
        <SaleForm kind="quotation" quote={q} onDone={close} />
      </Dialog>
      <Dialog
        open={step === "order"}
        onOpenChange={close}
        title="Make an order"
        description="Takes over the products and prices of the quotation."
      >
        <OrderFrom q={q} onDone={(id) => go(`/sales/orders/${id}`)} />
      </Dialog>
      <ReasonDialog
        open={step === "decline"}
        onClose={close}
        title="Customer declined"
        confirm="Mark as declined"
        action={decline}
      />
      <ReasonDialog
        open={step === "cancel"}
        onClose={close}
        title="Cancel quotation"
        confirm="Cancel quotation"
        danger
        action={cancel}
      />
    </>
  );
}

function OrderFrom({ q, onDone }: { q: Schemas["QuotationOut"]; onDone: (id: string) => void }) {
  const rows = (useWarehouses().data ?? []).filter((w) => w.is_active);
  const [f, setF] = useState({ warehouse: "", deliver_to: "", reference: "" });
  const warehouse = f.warehouse || (rows.length === 1 ? (rows[0]?.id ?? "") : "");
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/quotations/{quotation_id}/order", {
          params: { path: { quotation_id: q.id } },
          body: { warehouse_id: warehouse, deliver_to: f.deliver_to, customer_reference: f.reference },
        }),
      ),
    "Order created",
    (o) => onDone(o.id),
  );
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      <WarehouseSelect label="Deliver from" value={warehouse} rows={rows} onChange={(id) => setF({ ...f, warehouse: id })} />
      <Field label="Deliver to (optional)">
        <Input maxLength={500} value={f.deliver_to} onChange={(e) => setF({ ...f, deliver_to: e.target.value })} />
      </Field>
      <Field label="Customer's order number (optional)">
        <Input maxLength={200} value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Create order
      </Button>
    </form>
  );
}
