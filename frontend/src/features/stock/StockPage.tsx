import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { Tabs, useTab } from "@/components/ui/tabs";
import { formatDate, formatDateTime } from "@/components/utils";
import { amount, estimate, money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { usePaged } from "@/services/paged";
import { WhatToBuy } from "./WhatToBuy";
import { CountForm, TransferForm } from "./forms";
import {
  ADJUSTMENTS,
  COUNTS,
  DECISIONS,
  MOVEMENTS,
  PROBLEMS,
  TRANSFERS,
  useMyWarehouses,
  useWarehouses,
} from "./labels";

const link = "font-semibold text-teal underline underline-offset-3";
const TABS = {
  stock: "Stock",
  low: "To reorder",
  buy: "What to buy",
  reservations: "Reserved",
  transfers: "Transfers",
  counts: "Counts",
  corrections: "Corrections",
  history: "Movements",
  age: "Age",
};

export default function StockPage() {
  const can = useCan();
  const mayAsk = can("requisition:create") || can("purchase:read_cost");
  const tabs = Object.fromEntries(Object.entries(TABS).filter(([t]) => t !== "buy" || mayAsk));
  const [tab, setTab] = useTab(tabs as typeof TABS, "stock");
  const places = useWarehouses();
  const none = places.data?.length === 0;
  return (
    <>
      <PageHeader
        title="Stock"
        description="Every change is a movement that stays on record. Losses and counts need a second person."
        action={
          <Link to="/warehouses" className={link}>
            Warehouses and bins
          </Link>
        }
      />
      {none ? (
        <p className="rounded-md bg-mist px-5 py-8 text-muted">
          There is no warehouse yet, so received goods are not in stock.{" "}
          {can("warehouse:manage") ? (
            <Link to="/warehouses" className={link}>
              Add the first warehouse
            </Link>
          ) : (
            "Ask the owner or the warehouse manager to add one."
          )}
        </p>
      ) : (
        <>
          <Unbooked />
          <Tabs label="Stock" tabs={tabs} current={tab} onChange={setTab} />
          {tab === "stock" && <Levels />}
          {tab === "low" && <Low />}
          {tab === "buy" && <WhatToBuy />}
          {tab === "reservations" && <Reservations />}
          {tab === "transfers" && <Transfers />}
          {tab === "counts" && <Counts />}
          {tab === "corrections" && <Corrections />}
          {tab === "history" && <Movements />}
          {tab === "age" && <Ageing />}
        </>
      )}
    </>
  );
}

function WarehouseFilter({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  const rows = useWarehouses().data ?? [];
  if (rows.length < 2) return null;
  return (
    <div className="w-60">
      <Field label="Warehouse">
        <Select value={value} onChange={(e) => onChange(e.target.value)}>
          <option value="">All</option>
          {rows.map((w) => (
            <option key={w.id} value={w.id}>
              {w.name}
            </option>
          ))}
        </Select>
      </Field>
    </div>
  );
}

/** Goods received before the first warehouse existed. */
function Unbooked() {
  const scope = useScope();
  const mine = useMyWarehouses("stock:move");
  const [choice, setChoice] = useState<Record<string, string>>({});
  const query = useQuery({
    queryKey: scope("unbooked"),
    queryFn: () => call(api.GET("/api/v1/stock/unbooked-receipts")),
    enabled: mine.length > 0,
  });
  const book = useAction(
    (r: Schemas["UnbookedOut"]) =>
      call(
        api.POST("/api/v1/receipts/{receipt_id}/book", {
          params: { path: { receipt_id: r.id } },
          body: { warehouse_id: choice[r.id] ?? mine[0]?.id ?? "", hold: false },
        }),
      ),
    "Goods are in stock",
  );
  if (!query.data?.length) return null;
  return (
    <section className="mb-8 rounded-md bg-amber-tint px-4 py-3 text-amber">
      <h2 className="font-medium">Received, but not yet in stock</h2>
      <ul>
        {query.data.map((r) => (
          <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 py-2">
            <span>
              {r.number}, {formatDate(r.received_on)}: {r.products.join("; ")}
            </span>
            <span className="flex gap-2">
              {mine.length > 1 && (
                <Select
                  aria-label={`Warehouse for ${r.number}`}
                  value={choice[r.id] ?? mine[0]?.id}
                  onChange={(e) => setChoice((c) => ({ ...c, [r.id]: e.target.value }))}
                >
                  {mine.map((w) => (
                    <option key={w.id} value={w.id}>
                      {w.name}
                    </option>
                  ))}
                </Select>
              )}
              <Button
                size="sm"
                pending={book.isPending}
                onClick={() => book.mutate(r)}
                aria-label={`Put ${r.number} into stock`}
              >
                Put into stock
              </Button>
            </span>
          </li>
        ))}
      </ul>
      <FormError error={book.error} />
    </section>
  );
}

function Levels() {
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const navigate = useNavigate();
  const [warehouse, setWarehouse] = useState("");
  const [text, setText] = useState("");
  const [search, setSearch] = useState("");
  const query = usePaged(scope("stock", "list", warehouse, search), (cursor) =>
    call(api.GET("/api/v1/stock", { params: { query: { cursor, q: search, warehouse_id: warehouse || undefined } } })),
  );
  // A scanner types the code and presses Enter, like a person.
  const find = useAction(
    (code: string) => call(api.GET("/api/v1/stock/lookup", { params: { query: { code } } })).catch(() => null),
    "",
    (hit) => (hit ? navigate(`/stock/${hit.variant_id}`) : setSearch(text)),
    [],
  );
  const value = query.rows.some((r) => r.value !== null);
  return (
    <>
      <div className="mb-5 flex flex-wrap items-end gap-4">
        <form
          role="search"
          className="flex items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (text.trim()) find.mutate(text.trim());
            else setSearch("");
          }}
        >
          <Field label="Find or scan">
            <Input
              value={text}
              maxLength={64}
              placeholder="Name or code"
              onChange={(e) => setText(e.target.value)}
            />
          </Field>
          <Button type="submit" variant="secondary" pending={find.isPending}>
            Find
          </Button>
        </form>
        <WarehouseFilter value={warehouse} onChange={setWarehouse} />
      </div>
      <QueryState
        query={query}
        isEmpty={query.rows.length === 0}
        empty={
          search
            ? "Nothing in stock fits this."
            : "Nothing in stock yet. Receive goods on an order, or enter opening stock under Corrections."
        }
      >
        <DataTable
          caption="Stock"
          rows={query.rows}
          rowKey={(r) => r.variant_id}
          columns={[
            {
              header: "Product",
              cell: (r) => (
                <>
                  <Link to={`/stock/${r.variant_id}`} className={link}>
                    {r.product}
                  </Link>
                  <span className="block text-sm text-muted">{r.sku}</span>
                </>
              ),
            },
            {
              header: "Available",
              className: "tabular-nums",
              cell: (r) => <strong>{amount(r.available, r.base_unit_code)}</strong>,
            },
            {
              header: "On hand",
              className: "tabular-nums",
              cell: (r) => (
                <>
                  {amount(r.on_hand, r.base_unit_code)}
                  {Number(r.reserved) > 0 && (
                    <span className="block text-sm text-muted">{amount(r.reserved, r.base_unit_code)} reserved</span>
                  )}
                  {Number(r.blocked) > 0 && (
                    <span className="block text-sm text-amber">
                      {amount(r.blocked, r.base_unit_code)} on hold or expired
                    </span>
                  )}
                  {Number(r.in_transit) > 0 && (
                    <span className="block text-sm text-muted">
                      {amount(r.in_transit ?? "0", r.base_unit_code)} in transit
                    </span>
                  )}
                </>
              ),
            },
            ...(value
              ? [
                  {
                    header: "Value at cost",
                    className: "tabular-nums",
                    cell: (r: Schemas["LevelOut"]) => (
                      <>
                        {money(r.value, base)}
                        {r.unit_cost && (
                          <span className="block text-sm text-muted">{estimate(r.unit_cost, base)} each</span>
                        )}
                      </>
                    ),
                  },
                ]
              : []),
          ]}
        />
        {value && warehouse && (
          <p className="mt-3 text-sm text-muted">The value is that of the whole organisation, not of this warehouse.</p>
        )}
        <LoadMore query={query} />
      </QueryState>
    </>
  );
}

function Low() {
  const scope = useScope();
  const [all, setAll] = useState(false);
  const query = useQuery({
    queryKey: scope("stock", "reorder", all),
    queryFn: () => call(api.GET("/api/v1/stock/reorder", { params: { query: { low_only: !all } } })),
  });
  const rows = query.data ?? [];
  return (
    <>
      <label className="mb-5 flex items-center gap-3">
        <input
          type="checkbox"
          className="size-5 accent-teal"
          checked={all}
          onChange={(e) => setAll(e.target.checked)}
        />
        Show all reorder levels
      </label>
      <QueryState
        query={query}
        isEmpty={rows.length === 0}
        empty={
          all ? "No reorder levels yet. Set them on the page of a product." : "Nothing is below its reorder level."
        }
      >
        <DataTable
          caption="Reorder levels"
          rows={rows}
          rowKey={(r) => r.variant_id + r.warehouse_id}
          columns={[
            {
              header: "Product",
              cell: (r) => (
                <>
                  <Link to={`/stock/${r.variant_id}`} className={link}>
                    {r.product}
                  </Link>
                  <span className="block text-sm text-muted">{r.warehouse_name}</span>
                </>
              ),
            },
            {
              header: "Available",
              className: "tabular-nums",
              cell: (r) => (
                <>
                  {amount(r.available, r.base_unit_code)} {r.is_low && <Badge tone="warn">Low</Badge>}
                </>
              ),
            },
            { header: "Minimum", className: "tabular-nums", cell: (r) => amount(r.minimum, r.base_unit_code) },
            {
              header: "Missing up to target",
              className: "tabular-nums",
              cell: (r) => amount(r.shortfall, r.base_unit_code),
            },
            {
              header: "Coming",
              className: "tabular-nums",
              cell: (r) => (
                <>
                  {r.on_order === null ? "" : `${amount(r.on_order, r.base_unit_code)} ordered, all warehouses`}
                  {Number(r.in_transit) > 0 && (
                    <span className="block">{amount(r.in_transit, r.base_unit_code)} on the way here</span>
                  )}
                </>
              ),
            },
          ]}
        />
        <p className="mt-3 text-sm text-muted">
          What is missing does not take off what is already coming. Ask for goods under Purchasing, Requests.
        </p>
      </QueryState>
    </>
  );
}

function Reservations() {
  const scope = useScope();
  const can = useCan();
  const [releasing, setReleasing] = useState<Schemas["ReservationOut"]>();
  const query = usePaged(scope("reservations", "all"), (cursor) =>
    call(api.GET("/api/v1/reservations", { params: { query: { cursor } } })),
  );
  const release = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/reservations/{reservation_id}/release", {
          params: { path: { reservation_id: releasing?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Reservation released",
    () => setReleasing(undefined),
  );
  return (
    <>
      <QueryState
        query={query}
        isEmpty={query.rows.length === 0}
        empty="Nothing is reserved. Reserve goods on the page of a product."
      >
        <DataTable
          caption="Reservations"
          rows={query.rows}
          rowKey={(r) => r.id}
          columns={[
            {
              header: "Product",
              cell: (r) => (
                <>
                  <Link to={`/stock/${r.variant_id}`} className={link}>
                    {r.product}
                  </Link>
                  <span className="block text-sm text-muted">
                    {r.number}, {r.warehouse_name}
                  </span>
                </>
              ),
            },
            {
              header: "Quantity",
              className: "tabular-nums",
              cell: (r) => (
                <>
                  {amount(r.quantity, r.base_unit_code)}
                  {r.places.map((p) => (
                    <span key={p} className="block text-sm text-muted">
                      {p}
                    </span>
                  ))}
                </>
              ),
            },
            {
              header: "For",
              cell: (r) => (
                <>
                  {r.note}
                  <span className="block text-sm text-muted">{r.created_by_name}</span>
                </>
              ),
            },
            { header: "Until", cell: (r) => formatDate(r.expires_on) },
            {
              header: "",
              cell: (r) =>
                (can("stock:reserve") || can("stock:approve")) && (
                  <Button variant="link" onClick={() => setReleasing(r)} aria-label={`Release ${r.number}`}>
                    Release
                  </Button>
                ),
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <ReasonDialog
        open={!!releasing}
        onClose={() => setReleasing(undefined)}
        title={`Release ${releasing?.number}`}
        confirm="Release goods"
        action={release}
      />
    </>
  );
}

function Transfers() {
  const scope = useScope();
  const { timezone } = useTenant();
  const mine = useMyWarehouses("stock:move");
  const navigate = useNavigate();
  const [creating, setCreating] = useState(false);
  const query = usePaged(scope("transfers", "list"), (cursor) =>
    call(api.GET("/api/v1/transfers", { params: { query: { cursor } } })),
  );
  return (
    <>
      {mine.length > 0 && (
        <Button className="mb-5" onClick={() => setCreating(true)}>
          New transfer
        </Button>
      )}
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No transfers yet.">
        <DataTable
          caption="Transfers"
          rows={query.rows}
          rowKey={(t) => t.id}
          columns={[
            {
              header: "Transfer",
              cell: (t) => (
                <>
                  <Link to={`/transfers/${t.id}`} className={link}>
                    {t.number}
                  </Link>
                  <span className="block text-sm text-muted">
                    {t.from_name} to {t.to_name}
                  </span>
                </>
              ),
            },
            { header: "Status", cell: (t) => <Badge tone={TRANSFERS[t.status][1]}>{TRANSFERS[t.status][0]}</Badge> },
            { header: "Sent", cell: (t) => (t.sent_at ? formatDateTime(t.sent_at, timezone) : "Not yet") },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog
        open={creating}
        onOpenChange={setCreating}
        title="New transfer"
        description="Goods leave when the first warehouse sends them."
      >
        <TransferForm onDone={(t) => navigate(`/transfers/${t.id}`)} />
      </Dialog>
    </>
  );
}

function Counts() {
  const scope = useScope();
  const { timezone } = useTenant();
  const mine = useMyWarehouses("stock:adjust");
  const navigate = useNavigate();
  const [creating, setCreating] = useState(false);
  const query = usePaged(scope("counts", "list"), (cursor) =>
    call(api.GET("/api/v1/stocktakes", { params: { query: { cursor } } })),
  );
  return (
    <>
      {mine.length > 0 && (
        <Button className="mb-5" onClick={() => setCreating(true)}>
          Start a count
        </Button>
      )}
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="Nothing has been counted yet.">
        <DataTable
          caption="Counts"
          rows={query.rows}
          rowKey={(c) => c.id}
          columns={[
            {
              header: "Count",
              cell: (c) => (
                <>
                  <Link to={`/counts/${c.id}`} className={link}>
                    {c.number}
                  </Link>
                  <span className="block text-sm text-muted">{c.warehouse_name}</span>
                </>
              ),
            },
            { header: "Status", cell: (c) => <Badge tone={COUNTS[c.status][1]}>{COUNTS[c.status][0]}</Badge> },
            { header: "Counted", className: "tabular-nums", cell: (c) => `${c.counted} of ${c.lines} lines` },
            {
              header: "Started",
              cell: (c) => (
                <>
                  {formatDateTime(c.created_at, timezone)}
                  <span className="block text-sm text-muted">{c.created_by_name}</span>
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
        title="Start a count"
        description="People who count do not see what the books say."
      >
        <CountForm onDone={(c) => navigate(`/counts/${c.id}`)} />
      </Dialog>
    </>
  );
}

function Corrections() {
  const scope = useScope();
  const { base_currency: base } = useTenant();
  const [rejecting, setRejecting] = useState<Schemas["AdjustmentOut"]>();
  const query = usePaged(scope("adjustments"), (cursor) =>
    call(api.GET("/api/v1/stock-adjustments", { params: { query: { cursor } } })),
  );
  const path = (id: string) => ({ params: { path: { adjustment_id: id } } });
  const approve = useAction(
    (id: string) =>
      call(api.POST("/api/v1/stock-adjustments/{adjustment_id}/approve", { ...path(id), body: { note: "" } })),
    "Correction approved and booked",
  );
  const withdraw = useAction(
    (id: string) => call(api.POST("/api/v1/stock-adjustments/{adjustment_id}/cancel", path(id))),
    "Correction withdrawn",
  );
  const reject = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/stock-adjustments/{adjustment_id}/reject", {
          ...path(rejecting?.id ?? ""),
          body: { reason },
        }),
      ),
    "Correction rejected",
    () => setRejecting(undefined),
  );
  return (
    <>
      <p className="mb-5 max-w-[65ch] text-muted">
        Report damage, losses and finds on the page of a product. Opening stock is entered there too. Nothing changes
        until somebody else approves.
      </p>
      <FormError error={approve.error ?? withdraw.error} />
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No corrections yet.">
        <ul className="border-t">
          {query.rows.map((a) => (
            <li key={a.id} className="flex flex-wrap items-start justify-between gap-4 border-b py-4">
              <div>
                <strong className="font-medium">{ADJUSTMENTS[a.kind]}</strong>{" "}
                <Badge tone={DECISIONS[a.status][1]}>{DECISIONS[a.status][0]}</Badge>
                {a.items.map((i, n) => (
                  <p key={n}>
                    {amount(i.quantity, i.base_unit_code)} {i.product}
                    <span className="text-muted">
                      , {i.bin_code}
                      {i.batch_number && `, batch ${i.batch_number}`}
                      {i.unit_cost !== null && `, ${estimate(i.unit_cost, base)} each`}
                    </span>
                  </p>
                ))}
                <p className="text-sm text-muted">
                  {a.number}, {a.warehouse_name}, {a.submitted_by_name}: {a.reason}
                  {a.decided_by_name &&
                    `. Decided by ${a.decided_by_name}${a.decision_note ? `: ${a.decision_note}` : ""}`}
                </p>
              </div>
              {a.status === "submitted" && (
                <div className="flex gap-2">
                  {a.can_decide && (
                    <>
                      <Button
                        size="sm"
                        pending={approve.isPending}
                        onClick={() => approve.mutate(a.id)}
                        aria-label={`Approve ${a.number}`}
                      >
                        Approve
                      </Button>
                      <Button
                        size="sm"
                        variant="secondary"
                        onClick={() => setRejecting(a)}
                        aria-label={`Reject ${a.number}`}
                      >
                        Reject
                      </Button>
                    </>
                  )}
                  {a.is_mine && (
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => withdraw.mutate(a.id)}
                      aria-label={`Withdraw ${a.number}`}
                    >
                      Withdraw
                    </Button>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
        <LoadMore query={query} />
      </QueryState>
      <ReasonDialog
        open={!!rejecting}
        onClose={() => setRejecting(undefined)}
        title={`Reject ${rejecting?.number}`}
        confirm="Reject correction"
        danger
        action={reject}
      />
    </>
  );
}

const signed = (value: string, unit: string) =>
  value.startsWith("-") ? `−${amount(value.slice(1), unit)}` : `+${amount(value, unit)}`;

/** Used here for everything and on the page of one product. */
export function Movements({ variantId }: { variantId?: string }) {
  const scope = useScope();
  const { base_currency: base, timezone } = useTenant();
  const [warehouse, setWarehouse] = useState("");
  const query = usePaged(scope("movements", variantId ?? "all", warehouse), (cursor) =>
    call(
      api.GET("/api/v1/stock/movements", {
        params: { query: { cursor, variant_id: variantId, warehouse_id: warehouse || undefined } },
      }),
    ),
  );
  const value = query.rows.some((m) => m.value !== null);
  return (
    <>
      <div className="mb-5">
        <WarehouseFilter value={warehouse} onChange={setWarehouse} />
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No movements here.">
        <DataTable
          caption="Movements"
          rows={query.rows}
          rowKey={(m) => m.id}
          columns={[
            {
              header: "What",
              cell: (m) => (
                <>
                  <strong className="font-medium">{MOVEMENTS[m.kind] ?? m.kind}</strong>
                  <span className="block text-sm text-muted">
                    {m.reference_number}
                    {m.note && `: ${m.note}`}
                  </span>
                </>
              ),
            },
            {
              header: "Goods",
              className: "tabular-nums",
              cell: (m) => (
                <>
                  {Number(m.quantity) !== 0 && signed(m.quantity, m.base_unit_code)}
                  {!variantId && <span className="block text-sm">{m.product}</span>}
                  <span className="block text-sm text-muted">Batch {m.batch_number}</span>
                </>
              ),
            },
            {
              header: "Where",
              cell: (m) =>
                m.bin_code ? `${m.warehouse_name}, ${m.bin_code}` : m.kind === "revaluation" ? "" : "On the way",
            },
            ...(value
              ? [
                  {
                    header: "Value",
                    className: "tabular-nums",
                    cell: (m: Schemas["MovementOut"]) =>
                      Number(m.value) !== 0 || Number(m.expense) !== 0 ? (
                        <>
                          {money(m.value, base)}
                          {m.kind === "revaluation" && Number(m.expense) !== 0 && (
                            <span className="block text-sm text-muted">
                              {money(m.expense, base)} for goods already gone
                            </span>
                          )}
                        </>
                      ) : null,
                  },
                ]
              : []),
            {
              header: "When",
              cell: (m) => (
                <>
                  {formatDateTime(m.created_at, timezone)}
                  <span className="block text-sm text-muted">{m.created_by_name}</span>
                </>
              ),
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      {!variantId && <CheckBooks />}
    </>
  );
}

function CheckBooks() {
  const can = useCan();
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("stock", "reconciliation"),
    queryFn: () => call(api.GET("/api/v1/stock/reconciliation")),
    enabled: false,
    gcTime: 0,
  });
  if (!can("warehouse:manage") && !can("purchase:read_cost")) return null;
  return (
    <section className="mt-10">
      <h2 className="mb-2 text-lg">Do the books add up?</h2>
      <p className="mb-3 max-w-[65ch] text-muted">
        Adds up every movement again and compares it with the stock shown. It says nothing about what is really on the
        shelf; a count does.
      </p>
      <Button variant="secondary" pending={query.isFetching} onClick={() => query.refetch()}>
        Check now
      </Button>
      <div role="status" className="mt-3">
        {query.data &&
          (query.data.problems.length === 0 ? (
            <p className="text-teal-dark">
              Everything agrees: {query.data.checked_products} products in {query.data.checked_places} places.
            </p>
          ) : (
            <>
              <p className="text-red">
                This is a defect in the software. Stop booking the products below and report it.
              </p>
              <ul className="list-disc pl-5">
                {query.data.problems.map((p, n) => (
                  <li key={n}>
                    {p.product}: {PROBLEMS[p.kind] ?? p.kind}, {p.detail}
                  </li>
                ))}
              </ul>
            </>
          ))}
      </div>
      <FormError error={query.error} />
    </section>
  );
}

function Ageing() {
  const scope = useScope();
  const [warehouse, setWarehouse] = useState("");
  const query = useQuery({
    queryKey: scope("stock", "ageing", warehouse),
    queryFn: () =>
      call(api.GET("/api/v1/stock/ageing", { params: { query: { warehouse_id: warehouse || undefined } } })),
  });
  const rows = query.data ?? [];
  const cell = (value: string, unit: string) =>
    Number(value) === 0 ? <span className="text-muted">None</span> : amount(value, unit);
  return (
    <>
      <div className="mb-5">
        <WarehouseFilter value={warehouse} onChange={setWarehouse} />
      </div>
      <QueryState query={query} isEmpty={rows.length === 0} empty="Nothing in stock.">
        <DataTable
          caption="How long goods have been in stock"
          rows={rows}
          rowKey={(r) => r.variant_id}
          columns={[
            {
              header: "Product",
              cell: (r) => (
                <>
                  <Link to={`/stock/${r.variant_id}`} className={link}>
                    {r.product}
                  </Link>
                  <span className="block text-sm text-muted">Oldest from {formatDate(r.oldest)}</span>
                </>
              ),
            },
            { header: "Up to 30 days", className: "tabular-nums", cell: (r) => cell(r.days_0_30, r.base_unit_code) },
            { header: "31 to 90 days", className: "tabular-nums", cell: (r) => cell(r.days_31_90, r.base_unit_code) },
            { header: "91 to 180 days", className: "tabular-nums", cell: (r) => cell(r.days_91_180, r.base_unit_code) },
            { header: "Longer", className: "tabular-nums", cell: (r) => cell(r.days_over_180, r.base_unit_code) },
          ]}
        />
      </QueryState>
    </>
  );
}
