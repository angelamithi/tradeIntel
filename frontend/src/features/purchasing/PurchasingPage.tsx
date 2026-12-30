import { useQuery } from "@tanstack/react-query";
import { Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { Tabs, useTab } from "@/components/ui/tabs";
import { formatDate } from "@/components/utils";
import { amount, money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { usePaged } from "@/services/paged";
import { OrderForm } from "./OrderForm";
import { DECIMAL, ORDER, REQUEST } from "./labels";

type Request = Schemas["RequisitionOut"];
type OrderStatus = Schemas["OrderRow"]["status"];

export default function PurchasingPage() {
  const can = useCan();
  const orders = ["purchase:read_cost", "purchase:manage", "purchase:approve", "purchase:receive"].some((p) => can(p));
  const requests = ["requisition:create", "requisition:approve", "purchase:manage"].some((p) => can(p));
  const all = {
    ...(orders && { orders: "Orders", received: "Received goods" }),
    ...(requests && { requests: "Requests" }),
  } as Record<string, string>;
  const [tab, setTab] = useTab(all, orders ? "orders" : "requests");
  return (
    <>
      <PageHeader
        title="Purchasing"
        description="Who prepares an order cannot approve it. Every change after approval needs a new approval."
      />
      <Tabs label="Purchasing" tabs={all} current={tab} onChange={setTab} />
      {tab === "orders" && <Orders />}
      {tab === "received" && <Received />}
      {tab === "requests" && <Requests />}
    </>
  );
}

const FILTERS: Record<string, [string, OrderStatus[] | undefined]> = {
  open: ["Open", ["draft", "pending", "approved", "confirmed", "partially_received", "received"]],
  pending: ["Waiting for approval", ["pending"]],
  coming: ["Goods to come", ["approved", "confirmed", "partially_received"]],
  all: ["All", undefined],
};

function Orders() {
  const scope = useScope();
  const can = useCan();
  const navigate = useNavigate();
  const [filter, setFilter] = useState("open");
  const [creating, setCreating] = useState(false);
  const query = usePaged(scope("orders", filter), (cursor) =>
    call(
      api.GET("/api/v1/purchase-orders", {
        params: { query: { cursor, status: FILTERS[filter]?.[1] } },
      }),
    ),
  );
  const prices = can("purchase:read_cost") || can("purchase:manage") || can("purchase:approve");
  return (
    <>
      <div className="mb-5 flex flex-wrap items-end justify-between gap-4">
        <div className="w-60">
          <Field label="Show">
            <Select value={filter} onChange={(e) => setFilter(e.target.value)}>
              {Object.entries(FILTERS).map(([id, [text]]) => (
                <option key={id} value={id}>
                  {text}
                </option>
              ))}
            </Select>
          </Field>
        </div>
        {can("purchase:manage") && <Button onClick={() => setCreating(true)}>New order</Button>}
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No orders here.">
        <DataTable
          caption="Purchase orders"
          rows={query.rows}
          rowKey={(o) => o.id}
          columns={[
            {
              header: "Order",
              cell: (o) => (
                <>
                  <Link to={`/purchasing/${o.id}`} className="font-semibold text-teal underline underline-offset-3">
                    {o.number}
                  </Link>
                  <span className="block text-muted">{o.supplier_name}</span>
                </>
              ),
            },
            {
              header: "Status",
              cell: (o) => <Badge tone={ORDER[o.status][1]}>{ORDER[o.status][0]}</Badge>,
            },
            ...(prices
              ? [
                  {
                    header: "Total",
                    className: "tabular-nums",
                    cell: (o: Schemas["OrderRow"]) => money(o.total, o.currency),
                  },
                  {
                    header: "Still to pay",
                    className: "tabular-nums",
                    cell: (o: Schemas["OrderRow"]) => money(o.balance, o.currency),
                  },
                ]
              : []),
            {
              header: "Goods expected",
              cell: (o) => (
                <>
                  {o.expected_on ? formatDate(o.expected_on) : "No date"} {o.is_late && <Badge tone="bad">Late</Badge>}
                </>
              ),
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog
        open={creating}
        onOpenChange={setCreating}
        title="New order"
        description="Starts as a draft. Nothing is sent to the supplier."
      >
        <OrderForm onDone={(o) => navigate(`/purchasing/${o.id}`)} />
      </Dialog>
    </>
  );
}

function Received() {
  const scope = useScope();
  const query = usePaged(scope("receipts", "all"), (cursor) =>
    call(api.GET("/api/v1/receipts", { params: { query: { cursor } } })),
  );
  return (
    <QueryState
      query={query}
      isEmpty={query.rows.length === 0}
      empty="Nothing received yet. Open an order to receive its goods."
    >
      <DataTable
        caption="Received goods"
        rows={query.rows}
        rowKey={(r) => r.id}
        columns={[
          {
            header: "Receipt",
            cell: (r) => (
              <>
                <strong>{r.number}</strong> {r.voided_at && <Badge tone="bad">Voided</Badge>}
                <span className="block text-sm text-muted">
                  {formatDate(r.received_on)}, {r.received_by_name}
                </span>
              </>
            ),
          },
          {
            header: "Order",
            cell: (r) => (
              <>
                <Link to={`/purchasing/${r.order_id}`} className="text-teal underline underline-offset-3">
                  {r.order_number}
                </Link>
                <span className="block text-sm text-muted">{r.supplier_name}</span>
              </>
            ),
          },
          {
            header: "Goods",
            cell: (r) =>
              r.items.map((i) => (
                <span key={i.id} className="block">
                  {amount(i.received, i.base_unit_code)} {i.product}
                  {Number(i.rejected) > 0 && (
                    <span className="block text-sm text-amber">
                      {amount(i.rejected, i.base_unit_code)} refused: {i.rejection_reason}
                    </span>
                  )}
                </span>
              )),
          },
        ]}
      />
      <LoadMore query={query} />
    </QueryState>
  );
}

function Requests() {
  const scope = useScope();
  const can = useCan();
  const { timezone } = useTenant();
  const navigate = useNavigate();
  const [creating, setCreating] = useState(false);
  const [ordering, setOrdering] = useState<Request>();
  const [rejecting, setRejecting] = useState<Request>();
  const query = usePaged(scope("requisitions"), (cursor) =>
    call(api.GET("/api/v1/requisitions", { params: { query: { cursor } } })),
  );
  const path = (r?: Request) => ({
    params: { path: { requisition_id: r?.id ?? "" } },
  });
  const approve = useAction(
    (r: Request) =>
      call(
        api.POST("/api/v1/requisitions/{requisition_id}/approve", {
          ...path(r),
          body: { note: "" },
        }),
      ),
    "Request approved",
  );
  const cancel = useAction(
    (r: Request) => call(api.POST("/api/v1/requisitions/{requisition_id}/cancel", path(r))),
    "Request cancelled",
  );
  const reject = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/requisitions/{requisition_id}/reject", {
          ...path(rejecting),
          body: { reason },
        }),
      ),
    "Request rejected",
    () => setRejecting(undefined),
  );
  return (
    <>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-4">
        <p className="text-muted">Ask for goods. Someone else decides, then they are ordered.</p>
        {can("requisition:create") && <Button onClick={() => setCreating(true)}>Request goods</Button>}
      </div>
      <FormError error={approve.error ?? cancel.error} />
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No requests yet.">
        <DataTable
          caption="Requests"
          rows={query.rows}
          rowKey={(r) => r.id}
          columns={[
            {
              header: "Request",
              cell: (r) => (
                <>
                  <strong>{r.number}</strong>
                  <span className="block text-sm text-muted">
                    {r.requested_by_name}, {formatDate(r.created_at, timezone)}
                  </span>
                </>
              ),
            },
            {
              header: "Goods",
              cell: (r) => (
                <>
                  {r.items.map((i) => (
                    <span key={i.variant_id} className="block">
                      {amount(i.quantity, i.base_unit_code)} {i.product}
                    </span>
                  ))}
                  <span className="block text-sm text-muted">
                    {r.reason}
                    {r.needed_by && `, needed by ${formatDate(r.needed_by)}`}
                  </span>
                </>
              ),
            },
            {
              header: "Status",
              cell: (r) => (
                <>
                  <Badge tone={REQUEST[r.status][1]}>{REQUEST[r.status][0]}</Badge>
                  {r.decision_note && <span className="block text-sm text-muted">{r.decision_note}</span>}
                </>
              ),
            },
            {
              header: "Next",
              cell: (r) => (
                <div className="flex flex-wrap gap-2">
                  {r.status === "submitted" && !r.is_mine && can("requisition:approve") && (
                    <>
                      <Button size="sm" onClick={() => approve.mutate(r)} aria-label={`Approve ${r.number}`}>
                        Approve
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => setRejecting(r)}
                        aria-label={`Reject ${r.number}`}
                      >
                        Reject
                      </Button>
                    </>
                  )}
                  {r.status === "approved" && can("purchase:manage") && (
                    <Button size="sm" onClick={() => setOrdering(r)} aria-label={`Order ${r.number}`}>
                      Order
                    </Button>
                  )}
                  {["submitted", "approved"].includes(r.status) && r.is_mine && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => cancel.mutate(r)}
                      aria-label={`Cancel ${r.number}`}
                    >
                      Cancel
                    </Button>
                  )}
                </div>
              ),
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog open={creating} onOpenChange={setCreating} title="Request goods">
        <RequestForm onDone={() => setCreating(false)} />
      </Dialog>
      <Dialog open={!!ordering} onOpenChange={() => setOrdering(undefined)} title={`Order for ${ordering?.number}`}>
        {ordering && <OrderForm request={ordering} onDone={(o) => navigate(`/purchasing/${o.id}`)} />}
      </Dialog>
      <ReasonDialog
        open={!!rejecting}
        onClose={() => setRejecting(undefined)}
        title={`Reject ${rejecting?.number}`}
        confirm="Reject request"
        danger
        action={reject}
      />
    </>
  );
}

function RequestForm({ onDone }: { onDone: () => void }) {
  const scope = useScope();
  const [key] = useState(newIdempotencyKey);
  const [reason, setReason] = useState("");
  const [needed, setNeeded] = useState("");
  const [items, setItems] = useState([{ key: "0", variant_id: "", quantity: "" }]);
  const variants = useQuery({
    queryKey: scope("variants", "active"),
    queryFn: () =>
      call(
        api.GET("/api/v1/variants", {
          params: { query: { active_only: true } },
        }),
      ),
  });
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/requisitions", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            reason,
            needed_by: needed || null,
            items: items.map(({ variant_id, quantity }) => ({
              variant_id,
              quantity,
            })),
          },
        }),
      ),
    "Request sent",
    onDone,
  );
  const change = (k: string, patch: object) =>
    setItems((all) => all.map((i) => (i.key === k ? { ...i, ...patch } : i)));
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      {items.map((i, n) => (
        <div
          key={i.key}
          role="group"
          aria-label={`Line ${n + 1}`}
          className="grid items-end gap-3 sm:grid-cols-[1fr_9rem_auto]"
        >
          <Field label="Product">
            <Select required value={i.variant_id} onChange={(e) => change(i.key, { variant_id: e.target.value })}>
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
          <Field
            label={`Quantity${i.variant_id ? `, ${variants.data?.find((v) => v.id === i.variant_id)?.base_unit_code}` : ""}`}
          >
            <Input
              required
              inputMode="decimal"
              pattern={DECIMAL}
              value={i.quantity}
              onChange={(e) => change(i.key, { quantity: e.target.value })}
            />
          </Field>
          {items.length > 1 && (
            <Button
              variant="ghost"
              size="icon"
              aria-label={`Remove line ${n + 1}`}
              onClick={() => setItems((all) => all.filter((x) => x.key !== i.key))}
            >
              <Trash2 />
            </Button>
          )}
        </div>
      ))}
      <Button
        variant="secondary"
        size="sm"
        className="justify-self-start"
        onClick={() => setItems((all) => [...all, { key: crypto.randomUUID(), variant_id: "", quantity: "" }])}
      >
        <Plus aria-hidden /> Add product
      </Button>
      <Field label="Why is it needed?">
        <Textarea required minLength={5} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <Field label="Needed by (optional)">
        <Input type="date" value={needed} onChange={(e) => setNeeded(e.target.value)} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Send request
      </Button>
    </form>
  );
}
