import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { Badge, DataTable, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { amount, money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";

type Suggestion = Schemas["Suggestion"];
const link = "font-semibold text-teal underline underline-offset-3";
const REASONS: Record<Suggestion["reason"], string> = {
  buy: "Buy now",
  enough: "Enough for now",
  no_sales: "Not sold in this time",
  short_history: "Too few days of sales to say",
  no_lead_time: "Delivery time unknown. Enter an offer of a supplier",
};

/** Plain arithmetic on recorded sales, see docs/replenishment.md. A person decides and asks for the goods. */
export function WhatToBuy() {
  const can = useCan();
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const [days, setDays] = useState("90");
  const [cover, setCover] = useState("30");
  const [picked, setPicked] = useState<string[]>([]);
  const [asking, setAsking] = useState(false);
  const query = useQuery({
    queryKey: scope("replenishment", days, cover),
    queryFn: () =>
      call(api.GET("/api/v1/stock/replenishment", { params: { query: { days: Number(days), cover: Number(cover) } } })),
  });
  const rows = query.data ?? [];
  const chosen = rows.filter((r) => picked.includes(r.variant_id) && r.suggested);
  const total = chosen.reduce((s, r) => s + Number(r.order_cost ?? 0), 0);
  return (
    <>
      <div className="mb-5 flex flex-wrap items-end gap-4">
        <Field label="Count sales of the last">
          <Select value={days} onChange={(e) => setDays(e.target.value)}>
            {["30", "90", "180", "365"].map((d) => (
              <option key={d} value={d}>
                {d} days
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Buy enough for">
          <Select value={cover} onChange={(e) => setCover(e.target.value)}>
            {["14", "30", "60", "90"].map((d) => (
              <option key={d} value={d}>
                {d} days more
              </option>
            ))}
          </Select>
        </Field>
        {can("requisition:create") && (
          <Button disabled={chosen.length === 0} onClick={() => setAsking(true)}>
            Request {chosen.length || ""} {chosen.length === 1 ? "product" : "products"}
          </Button>
        )}
        {total > 0 && <span className="pb-2 text-muted">About {money(total.toFixed(2), base)}</span>}
      </div>
      <QueryState query={query} isEmpty={rows.length === 0} empty="No products in stock yet.">
        <DataTable
          caption="What to buy"
          rows={rows}
          rowKey={(r) => r.variant_id}
          columns={[
            {
              header: "Product",
              cell: (r) => (
                <span className="flex items-start gap-3">
                  {can("requisition:create") && Number(r.suggested) > 0 && (
                    <input
                      type="checkbox"
                      className="mt-0.5 size-5 shrink-0 accent-teal"
                      aria-label={`Request ${r.product}`}
                      checked={picked.includes(r.variant_id)}
                      onChange={(e) =>
                        setPicked(e.target.checked ? [...picked, r.variant_id] : picked.filter((x) => x !== r.variant_id))
                      }
                    />
                  )}
                  <span>
                    <Link to={`/stock/${r.variant_id}`} className={link}>
                      {r.product}
                    </Link>
                    <span className="block text-sm text-muted">
                      {amount(r.per_day, r.base_unit_code)} a day{!r.is_reliable && r.per_day !== "0.00" && ", few sales"}
                    </span>
                  </span>
                </span>
              ),
            },
            {
              header: "There is",
              className: "tabular-nums",
              cell: (r) => (
                <>
                  {amount(r.in_stock, r.base_unit_code)}
                  {Number(r.promised) > 0 && <span className="block text-sm text-muted">{amount(r.promised, r.base_unit_code)} promised</span>}
                  {Number(r.on_order) > 0 && <span className="block text-sm text-muted">{amount(r.on_order, r.base_unit_code)} coming</span>}
                </>
              ),
            },
            { header: "Lasts", cell: (r) => (r.lasts_days === null ? "-" : `${r.lasts_days} days`) },
            {
              header: "Delivery takes",
              cell: (r) =>
                r.lead_days === null ? "-" : (
                  <>
                    {r.lead_days} days
                    <span className="block text-sm text-muted">{r.lead_source === "orders" ? "as before" : "says the offer"}</span>
                  </>
                ),
            },
            {
              header: "Suggestion",
              cell: (r) => (
                <>
                  <Badge tone={r.reason === "buy" ? "warn" : "plain"}>{REASONS[r.reason]}</Badge>
                  {Number(r.suggested) > 0 && (
                    <span className="block font-semibold tabular-nums">{amount(r.suggested ?? "0", r.base_unit_code)}</span>
                  )}
                  {r.reason === "enough" && r.order_by && (
                    <span className="block text-sm text-muted">Order by {formatDate(r.order_by)}</span>
                  )}
                </>
              ),
            },
            {
              header: "Best offer",
              cell: (r) =>
                r.supplier_name && (
                  <>
                    {r.supplier_name}
                    {r.order_cost && <span className="block text-sm text-muted tabular-nums">about {money(r.order_cost, base)}</span>}
                  </>
                ),
            },
          ]}
        />
        <p className="mt-3 max-w-[70ch] text-sm text-muted">
          Worked out from recorded sales, with 14 days to spare. It knows nothing of seasons, promotions or a large customer who
          leaves.
        </p>
      </QueryState>
      <Dialog open={asking} onOpenChange={setAsking} title="Request goods" description="Somebody else decides about the request.">
        <Request rows={chosen} onDone={() => (setAsking(false), setPicked([]))} />
      </Dialog>
    </>
  );
}

function Request({ rows, onDone }: { rows: Suggestion[]; onDone: () => void }) {
  const [key] = useState(newIdempotencyKey);
  const [reason, setReason] = useState("Runs out before new goods arrive");
  const [quantity, setQuantity] = useState(Object.fromEntries(rows.map((r) => [r.variant_id, String(Number(r.suggested))])));
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/requisitions", {
          params: { header: { "Idempotency-Key": key } },
          body: {
            reason,
            needed_by: null,
            items: rows.map((r) => ({ variant_id: r.variant_id, quantity: quantity[r.variant_id] ?? "" })),
          },
        }),
      ),
    "Request sent",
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
      {rows.map((r) => (
        <Field key={r.variant_id} label={`${r.product}, ${r.base_unit_code}`}>
          <Input
            required
            inputMode="decimal"
            pattern={"\\d{1,12}(\\.\\d{1,3})?"}
            value={quantity[r.variant_id] ?? ""}
            onChange={(e) => setQuantity({ ...quantity, [r.variant_id]: e.target.value })}
          />
        </Field>
      ))}
      <Field label="Why">
        <Textarea required minLength={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Send request
      </Button>
    </form>
  );
}
