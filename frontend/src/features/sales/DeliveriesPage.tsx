import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { Tabs, useTab } from "@/components/ui/tabs";
import { formatDateTime } from "@/components/utils";
import { plain } from "@/features/opportunities/labels";
import { DECIMAL } from "@/features/purchasing/labels";
import { amount } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { usePaged } from "@/services/paged";
import { DELIVERY, isMore, link } from "./labels";

const ALL = { pick: "To pick", list: "Deliveries" };

export default function DeliveriesPage() {
  const can = useCan();
  const inBranch = Object.values(useTenant().branch_permissions).some((p) => p.includes("delivery:manage"));
  const handles = can("delivery:manage") || inBranch; // The right may cover some branches only
  const [chosen, setTab] = useTab(ALL, "pick");
  const tab = handles ? chosen : "list";
  return (
    <>
      <PageHeader title="Deliveries" description="Goods leave the stock when a delivery is sent off." />
      {handles && <Tabs label="Deliveries" tabs={ALL} current={tab} onChange={setTab} />}
      {tab === "pick" ? <ToPick /> : <List />}
    </>
  );
}

function ToPick() {
  const scope = useScope();
  const [picking, setPicking] = useState<Schemas["PickOut"]>();
  const go = useNavigate();
  const query = useQuery({
    queryKey: scope("to-pick"),
    queryFn: () => call(api.GET("/api/v1/deliveries/to-pick")),
    refetchInterval: 60_000,
  });
  return (
    <QueryState query={query} isEmpty={query.data?.length === 0} empty="Nothing to pick. Confirmed orders appear here.">
      <ul className="border-t">
        {query.data?.map((o) => (
          <li key={o.order_id} className="flex flex-wrap items-start justify-between gap-4 border-b py-4">
            <div>
              <h2 className="font-semibold">
                {o.order_number}, {o.customer_name}
              </h2>
              <p className="text-sm text-muted">
                From {o.warehouse_name}
                {o.deliver_to && ` to ${o.deliver_to}`}
              </p>
              <ul className="mt-2">
                {o.lines.map((l) => (
                  <li key={l.order_item_id}>
                    {l.product}: {isMore(l.reserved) && <strong>{amount(l.reserved, l.base_unit_code)}</strong>}
                    {isMore(l.missing) && (
                      <span className="text-red"> {amount(l.missing, l.base_unit_code)} not in stock</span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
            <Button aria-label={`Pick ${o.order_number}`} onClick={() => setPicking(o)}>
              Pick
            </Button>
          </li>
        ))}
      </ul>
      <Dialog
        open={!!picking}
        onOpenChange={() => setPicking(undefined)}
        title={`Pick ${picking?.order_number ?? ""}`}
        description="Change a quantity to send only a part. The rest stays reserved."
      >
        {picking && <PickForm o={picking} onDone={(id) => go(`/deliveries/${id}`)} />}
      </Dialog>
    </QueryState>
  );
}

function PickForm({ o, onDone }: { o: Schemas["PickOut"]; onDone: (id: string) => void }) {
  const [key] = useState(newIdempotencyKey);
  const [f, setF] = useState<Record<string, string>>({});
  // Nothing changed: take all that is reserved, also goods that arrive meanwhile.
  const changed = Object.keys(f).length > 0;
  const items = o.lines
    .map((l) => ({ order_item_id: l.order_item_id, quantity: f[l.order_item_id] ?? plain(l.reserved) }))
    .filter((l) => Number(l.quantity) > 0);
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/deliveries", {
          params: { header: { "Idempotency-Key": key } },
          body: { order_id: o.order_id, items: changed ? items : null },
        }),
      ),
    "Delivery started",
    (d) => onDone(d.id),
  );
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      {o.lines.map((l) => (
        <Field key={l.order_item_id} label={`${l.product}, ${l.base_unit_code}`}>
          <Input
            inputMode="decimal"
            pattern={DECIMAL}
            value={f[l.order_item_id] ?? plain(l.reserved)}
            onChange={(e) => setF({ ...f, [l.order_item_id]: e.target.value })}
          />
        </Field>
      ))}
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending} disabled={changed && items.length === 0}>
        Start picking
      </Button>
    </form>
  );
}

function List() {
  const scope = useScope();
  const { timezone } = useTenant();
  const [q, setQ] = useState("");
  const query = usePaged(scope("deliveries", q), (cursor) =>
    call(api.GET("/api/v1/deliveries", { params: { query: { cursor, q: q || undefined } } })),
  );
  return (
    <>
      <div className="mb-5 max-w-sm">
        <Field label="Delivery, order or customer">
          <Input type="search" maxLength={60} value={q} onChange={(e) => setQ(e.target.value)} />
        </Field>
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No deliveries here.">
        <DataTable
          caption="Deliveries"
          rows={query.rows}
          rowKey={(d) => d.id}
          columns={[
            {
              header: "Delivery",
              cell: (d) => (
                <Link to={`/deliveries/${d.id}`} className={link}>
                  {d.number}
                </Link>
              ),
            },
            { header: "Order", cell: (d) => d.order_number },
            { header: "Customer", cell: (d) => d.customer_name },
            { header: "From", cell: (d) => d.warehouse_name },
            { header: "Left", cell: (d) => (d.dispatched_at ? formatDateTime(d.dispatched_at, timezone) : "Not yet") },
            { header: "Status", cell: (d) => <Badge tone={DELIVERY[d.status][1]}>{DELIVERY[d.status][0]}</Badge> },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
    </>
  );
}
