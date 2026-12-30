import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { FormError } from "@/components/ui/form";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { amount, estimate, money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { Movements } from "./StockPage";
import { CorrectionForm, MoveForm, OpeningForm, ReserveForm, RuleForm } from "./forms";
import { COST_STATUS, useMyWarehouses, useWarehouses } from "./labels";

type Place = Schemas["PlaceOut"];

export default function ProductStockPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("stock", "one", id),
    queryFn: () => call(api.GET("/api/v1/stock/{variant_id}", { params: { path: { variant_id: id } } })),
  });
  return (
    <>
      <Link to="/stock" className="mb-3 inline-block text-teal underline underline-offset-3">
        All stock
      </Link>
      <QueryState query={query}>{query.data && <Detail key={id} s={query.data} />}</QueryState>
    </>
  );
}

function Detail({ s }: { s: Schemas["StockDetail"] }) {
  const can = useCan();
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const [open, setOpen] = useState<"reserve" | "opening" | "level">();
  const [moving, setMoving] = useState<Place>();
  const [correcting, setCorrecting] = useState<Place>();
  const [rule, setRule] = useState<Schemas["ReorderOut"]>();
  const reserve = useMyWarehouses("stock:reserve").length > 0;
  const adjust = useMyWarehouses("stock:adjust").length > 0;
  const branch = new Map((useWarehouses().data ?? []).map((w) => [w.id, w.branch_id]));
  const unit = s.base_unit_code;
  const rules = useQuery({
    queryKey: scope("stock", "reorder", s.variant_id),
    queryFn: () =>
      call(api.GET("/api/v1/stock/reorder", { params: { query: { low_only: false, variant_id: s.variant_id } } })),
  });
  const recost = useAction(
    (id: string) => call(api.POST("/api/v1/stock/batches/{batch_id}/recost", { params: { path: { batch_id: id } } })),
    "Batch valued",
  );
  const close = () => {
    setOpen(undefined);
    setMoving(undefined);
    setCorrecting(undefined);
    setRule(undefined);
  };
  const figures: [string, string][] = [
    ["Available", amount(s.available, unit)],
    ["On hand", amount(s.on_hand, unit)],
    ["Reserved", amount(s.reserved, unit)],
    ["On hold or expired", amount(s.blocked, unit)],
    ...(s.in_transit !== null ? ([["In transit", amount(s.in_transit, unit)]] as [string, string][]) : []),
    ...(s.value !== null ? ([["Value at cost", money(s.value, base)]] as [string, string][]) : []),
  ];
  return (
    <>
      <PageHeader title={s.product} description={s.sku} />
      <div className="flex flex-wrap gap-3">
        {reserve && <Button onClick={() => setOpen("reserve")}>Reserve</Button>}
        {adjust && can("purchase:read_cost") && (
          <Button variant="secondary" onClick={() => setOpen("opening")}>
            Enter opening stock
          </Button>
        )}
      </div>
      <dl className="mt-6 grid max-w-3xl grid-cols-2 gap-y-3 border-y py-3 sm:grid-cols-3">
        {figures.map(([name, value]) => (
          <div key={name}>
            <dt className="text-sm text-muted">{name}</dt>
            <dd className="font-semibold tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
      {s.unit_cost && (
        <p className="mt-2 text-sm text-muted">
          {estimate(s.unit_cost, base)} each on average. Goods are issued by{" "}
          {s.costing_method === "fifo" ? "first in, first out" : "weighted average"}.
        </p>
      )}

      <h2 className="mt-10 mb-3 text-lg">Where it is</h2>
      {s.places.length === 0 ? (
        <p className="rounded-md bg-mist px-5 py-6 text-muted">None here at the moment.</p>
      ) : (
        <DataTable
          caption="Places"
          rows={s.places}
          rowKey={(p) => p.batch_id + p.bin_id}
          columns={[
            {
              header: "Place",
              cell: (p) => (
                <>
                  <strong className="font-medium">
                    {p.warehouse_name}, {p.bin_code}
                  </strong>{" "}
                  {p.is_hold && <Badge tone="warn">On hold</Badge>} {p.is_expired && <Badge tone="bad">Expired</Badge>}
                </>
              ),
            },
            {
              header: "Quantity",
              className: "tabular-nums",
              cell: (p) => (
                <>
                  {amount(p.on_hand, unit)}
                  {Number(p.reserved) > 0 && (
                    <span className="block text-sm text-muted">{amount(p.reserved, unit)} reserved</span>
                  )}
                </>
              ),
            },
            {
              header: "Batch",
              cell: (p) => (
                <>
                  {p.batch_number}
                  <span className="block text-sm text-muted">
                    {formatDate(p.received_on)}
                    {p.lot && `, lot ${p.lot}`}
                    {p.expires_on && `, usable until ${formatDate(p.expires_on)}`}
                  </span>
                </>
              ),
            },
            {
              header: "",
              cell: (p) => (
                <div className="flex flex-wrap gap-x-4">
                  {can("stock:move", branch.get(p.warehouse_id)) && (
                    <Button
                      variant="link"
                      onClick={() => setMoving(p)}
                      aria-label={`Move batch ${p.batch_number} in ${p.bin_code}`}
                    >
                      Move
                    </Button>
                  )}
                  {can("stock:adjust", branch.get(p.warehouse_id)) && (
                    <Button
                      variant="link"
                      onClick={() => setCorrecting(p)}
                      aria-label={`Correct batch ${p.batch_number} in ${p.bin_code}`}
                    >
                      Correct
                    </Button>
                  )}
                </div>
              ),
            },
          ]}
        />
      )}

      {s.value !== null && s.batches.length > 0 && (
        <>
          <h2 className="mt-10 mb-3 text-lg">What the batches cost</h2>
          <DataTable
            caption="Batches"
            rows={s.batches}
            rowKey={(b) => b.id}
            columns={[
              { header: "Batch", cell: (b) => <strong className="font-medium">{b.number}</strong> },
              { header: "Came in", className: "tabular-nums", cell: (b) => amount(b.quantity_in, unit) },
              { header: "Cost then", className: "tabular-nums", cell: (b) => money(b.value_in, base) },
              {
                header: "State",
                cell: (b) => (
                  <>
                    <Badge tone={COST_STATUS[b.cost_status]?.[1]}>{COST_STATUS[b.cost_status]?.[0]}</Badge>
                    {b.cost_status === "missing" && can("landed_cost:approve") && (
                      <Button variant="link" className="block" onClick={() => recost.mutate(b.id)}>
                        The rate is entered now, value it
                      </Button>
                    )}
                  </>
                ),
              },
            ]}
          />
          <FormError error={recost.error} />
        </>
      )}

      <h2 className="mt-10 mb-3 text-lg">Reorder levels</h2>
      {rules.data && rules.data.length > 0 ? (
        <ul className="max-w-3xl border-t">
          {rules.data.map((r) => (
            <li key={r.warehouse_id} className="flex flex-wrap items-center justify-between gap-3 border-b py-2.5">
              <span>
                {r.warehouse_name}: at least {amount(r.minimum, unit)}, fill up to {amount(r.target, unit)}{" "}
                {r.is_low && <Badge tone="warn">Low</Badge>}
              </span>
              {can("warehouse:manage") && (
                <Button
                  variant="link"
                  onClick={() => setRule(r)}
                  aria-label={`Change reorder level for ${r.warehouse_name}`}
                >
                  Change
                </Button>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-muted">None set.</p>
      )}
      {can("warehouse:manage") && (
        <Button variant="secondary" className="mt-3" onClick={() => setOpen("level")}>
          Set reorder level
        </Button>
      )}

      <h2 className="mt-10 mb-3 text-lg">Movements</h2>
      <Movements variantId={s.variant_id} />

      <Dialog
        open={open === "reserve"}
        onOpenChange={close}
        title="Reserve goods"
        description="What expires first is taken first, then the oldest."
      >
        <ReserveForm stock={s} onDone={close} />
      </Dialog>
      <Dialog
        open={open === "opening"}
        onOpenChange={close}
        title="Enter opening stock"
        description="Only for goods that were here before TradeIntel. Everything else comes in by a receipt."
      >
        <OpeningForm stock={s} onDone={close} />
      </Dialog>
      <Dialog
        open={open === "level" || !!rule}
        onOpenChange={close}
        title="Reorder level"
        description={rule?.warehouse_name}
      >
        <RuleForm stock={s} rule={rule} onDone={close} />
      </Dialog>
      <Dialog
        open={!!moving}
        onOpenChange={close}
        title="Move goods"
        description={
          moving && `Batch ${moving.batch_number}, from ${moving.bin_code}. To another warehouse, use a transfer.`
        }
      >
        {moving && <MoveForm place={moving} unit={unit} onDone={close} />}
      </Dialog>
      <Dialog
        open={!!correcting}
        onOpenChange={close}
        title="Correct the stock"
        description={
          correcting && `Batch ${correcting.batch_number} in ${correcting.bin_code}. Somebody else has to approve.`
        }
      >
        {correcting && <CorrectionForm place={correcting} unit={unit} onDone={close} />}
      </Dialog>
    </>
  );
}
