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
import { plain } from "@/features/opportunities/labels";
import { today } from "@/features/purchasing/labels";
import { money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { usePaged } from "@/services/paged";
import { MODES, SHIPMENT } from "./labels";

type ShipmentStatus = Schemas["ShipmentRow"]["status"];
export const DECISION: Record<Schemas["LandedCostRow"]["status"], [string, "good" | "warn" | "bad" | "plain"]> = {
  submitted: ["Waits for approval", "warn"],
  approved: ["Approved", "good"],
  rejected: ["Rejected", "bad"],
  superseded: ["Replaced", "plain"],
};

export default function ShipmentsPage() {
  const can = useCan();
  const tabs = {
    ...(can("shipment:read_all") && { shipments: "Shipments" }),
    ...(can("purchase:read_cost") && { landed: "Landed costs" }),
    ...((can("purchase:read_cost") || can("customs:manage")) && {
      rates: "Duty and tax rates",
    }),
  } as Record<string, string>;
  const [tab, setTab] = useTab(tabs, "shipments");
  return (
    <>
      <PageHeader
        title="Shipments"
        description="Goods on their way, what they cost to bring in, and what each unit costs in the end."
      />
      <Tabs label="Shipments" tabs={tabs} current={tab} onChange={setTab} />
      {tab === "shipments" && <Shipments />}
      {tab === "landed" && <Landed />}
      {tab === "rates" && <Rates />}
    </>
  );
}

const FILTERS: Record<string, [string, ShipmentStatus[] | undefined]> = {
  open: ["Not settled", ["planned", "in_transit", "arrived", "cleared", "delivered"]],
  moving: ["On the way", ["in_transit", "arrived", "cleared"]],
  all: ["All", undefined],
};

function Shipments() {
  const scope = useScope();
  const can = useCan();
  const navigate = useNavigate();
  const [filter, setFilter] = useState("open");
  const [creating, setCreating] = useState(false);
  const query = usePaged(scope("shipments", "list", filter), (cursor) =>
    call(
      api.GET("/api/v1/shipments", {
        params: { query: { cursor, status: FILTERS[filter]?.[1] } },
      }),
    ),
  );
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
        {can("shipment:manage") && <Button onClick={() => setCreating(true)}>New shipment</Button>}
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No shipments here.">
        <DataTable
          caption="Shipments"
          rows={query.rows}
          rowKey={(s) => s.id}
          columns={[
            {
              header: "Shipment",
              cell: (s) => (
                <>
                  <Link to={`/shipments/${s.id}`} className="font-semibold text-teal underline underline-offset-3">
                    {s.number}
                  </Link>
                  <span className="block text-sm text-muted">
                    {MODES[s.mode as keyof typeof MODES]}
                    {s.origin && s.destination && `, ${s.origin} to ${s.destination}`}
                  </span>
                </>
              ),
            },
            {
              header: "Status",
              cell: (s) => <Badge tone={SHIPMENT[s.status][1]}>{SHIPMENT[s.status][0]}</Badge>,
            },
            {
              header: "Orders",
              cell: (s) => s.orders.join(", ") || <span className="text-muted">No goods yet</span>,
            },
            {
              header: "Arrival",
              cell: (s) =>
                s.arrived_on ? (
                  `Arrived ${formatDate(s.arrived_on)}`
                ) : (
                  <>
                    {s.expected_arrival ? `Expected ${formatDate(s.expected_arrival)}` : "No date"}{" "}
                    {s.is_late && <Badge tone="bad">Late</Badge>}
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
        title="New shipment"
        description="Add the goods in the next step."
      >
        <ShipmentForm onDone={(s) => navigate(`/shipments/${s.id}`)} />
      </Dialog>
    </>
  );
}

export function ShipmentForm({
  shipment,
  onDone,
}: {
  shipment?: Schemas["ShipmentOut"];
  onDone: (s: Schemas["ShipmentOut"]) => void;
}) {
  const [key] = useState(newIdempotencyKey);
  const [f, setF] = useState({
    mode: (shipment?.mode ?? "sea") as Schemas["ShipmentIn"]["mode"],
    carrier: shipment?.carrier ?? "",
    transport_reference: shipment?.transport_reference ?? "",
    containers: shipment?.containers ?? "",
    customs_reference: shipment?.customs_reference ?? "",
    origin: shipment?.origin ?? "",
    destination: shipment?.destination ?? "",
    expected_departure: shipment?.expected_departure ?? "",
    expected_arrival: shipment?.expected_arrival ?? "",
  });
  const save = useAction(
    () => {
      const body = {
        ...f,
        expected_departure: f.expected_departure || null,
        expected_arrival: f.expected_arrival || null,
      };
      return shipment
        ? call(
            api.PATCH("/api/v1/shipments/{shipment_id}", {
              params: { path: { shipment_id: shipment.id } },
              body: { ...body, version: shipment.version },
            }),
          )
        : call(
            api.POST("/api/v1/shipments", {
              params: { header: { "Idempotency-Key": key } },
              body,
            }),
          );
    },
    shipment ? "Shipment saved" : "Shipment created",
    onDone,
  );
  const text = (name: keyof typeof f, label: string, type = "text") => (
    <Field label={label}>
      <Input
        type={type}
        maxLength={200}
        value={f[name]}
        onChange={(e) => setF((v) => ({ ...v, [name]: e.target.value }))}
      />
    </Field>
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
        <Field label="Transport">
          <Select value={f.mode} onChange={(e) => setF((v) => ({ ...v, mode: e.target.value as typeof f.mode }))}>
            {Object.entries(MODES).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        {text("carrier", "Carrier (optional)")}
        {text("origin", "From (optional)")}
        {text("destination", "To (optional)")}
        {text("transport_reference", "Bill of lading or waybill (optional)")}
        {text("containers", "Containers (optional)")}
        {text("expected_departure", "Expected to leave (optional)", "date")}
        {text("expected_arrival", "Expected to arrive (optional)", "date")}
        {text("customs_reference", "Customs entry number (optional)")}
      </div>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        {shipment ? "Save shipment" : "Create shipment"}
      </Button>
    </form>
  );
}

function Landed() {
  const scope = useScope();
  const { timezone } = useTenant();
  const query = usePaged(scope("landed", "list"), (cursor) =>
    call(api.GET("/api/v1/landed-costs", { params: { query: { cursor } } })),
  );
  return (
    <QueryState
      query={query}
      isEmpty={query.rows.length === 0}
      empty="No landed costs yet. Open a delivered shipment to submit one."
    >
      <DataTable
        caption="Landed costs"
        rows={query.rows}
        rowKey={(c) => c.id}
        columns={[
          {
            header: "Shipment",
            cell: (c) => (
              <>
                <Link
                  to={`/shipments/${c.shipment_id}`}
                  className="font-semibold text-teal underline underline-offset-3"
                >
                  {c.shipment_number}
                </Link>
                <span className="block text-sm text-muted">
                  {c.version === 1 ? "First version" : `Adjustment, version ${c.version}`}
                </span>
              </>
            ),
          },
          {
            header: "Status",
            cell: (c) => (
              <>
                <Badge tone={DECISION[c.status][1]}>{DECISION[c.status][0]}</Badge>
                {c.decided_by_name && <span className="block text-sm text-muted">{c.decided_by_name}</span>}
              </>
            ),
          },
          {
            header: "Total",
            className: "tabular-nums",
            cell: (c) => money(c.total, c.base_currency),
          },
          {
            header: "Submitted",
            cell: (c) => (
              <>
                {formatDateTime(c.created_at, timezone)}
                <span className="block text-sm text-muted">{c.submitted_by_name}</span>
              </>
            ),
          },
        ]}
      />
      <LoadMore query={query} />
    </QueryState>
  );
}

const KIND = { duty: "Import duty", levy: "Levy", vat: "Tax (VAT)" } as const;

function Rates() {
  const scope = useScope();
  const can = useCan();
  const [adding, setAdding] = useState(false);
  const [withdrawing, setWithdrawing] = useState<Schemas["ChargeRateOut"]>();
  const query = usePaged(scope("rates"), (cursor) =>
    call(api.GET("/api/v1/charge-rates", { params: { query: { cursor } } })),
  );
  const withdraw = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/charge-rates/{rate_id}/withdraw", {
          params: { path: { rate_id: withdrawing?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Rate withdrawn",
    () => setWithdrawing(undefined),
    ["rates", "estimate"],
  );
  return (
    <>
      <div className="mb-5 flex flex-wrap items-center justify-between gap-4">
        <p className="max-w-[65ch] text-muted">
          TradeIntel comes without any rates. Enter those that apply to you, with the source, and let your clearing
          agent check them. They are used for estimates only; what customs charges is what counts.
        </p>
        {can("customs:manage") && <Button onClick={() => setAdding(true)}>Add rate</Button>}
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No rates yet, so duties cannot be estimated.">
        <DataTable
          caption="Duty and tax rates"
          rows={query.rows}
          rowKey={(r) => r.id}
          columns={[
            {
              header: "Rate",
              cell: (r) => (
                <>
                  <strong>{r.name}</strong> {r.withdrawn_at && <Badge>Withdrawn</Badge>}
                  <span className="block text-sm text-muted">
                    {KIND[r.kind as keyof typeof KIND]}, {r.hs_code ? `HS code ${r.hs_code}` : "all goods"}
                  </span>
                </>
              ),
            },
            {
              header: "Percent",
              className: "tabular-nums",
              cell: (r) => (
                <>
                  {plain(r.percent, "%")}
                  <span className="block text-sm text-muted">
                    {r.basis === "customs_value" ? "of the customs value" : "of value, duty and levies"}
                  </span>
                </>
              ),
            },
            {
              header: "Valid",
              cell: (r) =>
                `From ${formatDate(r.effective_from)}${r.effective_to ? ` to ${formatDate(r.effective_to)}` : ""}`,
            },
            {
              header: "Source",
              cell: (r) => <span className="break-words">{r.source}</span>,
            },
            {
              header: "",
              cell: (r) =>
                can("customs:manage") &&
                !r.withdrawn_at && (
                  <Button variant="link" onClick={() => setWithdrawing(r)} aria-label={`Withdraw ${r.name}`}>
                    Withdraw
                  </Button>
                ),
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog
        open={adding}
        onOpenChange={setAdding}
        title="Add rate"
        description="A new rate from a later day replaces the one with the same name."
      >
        <RateForm onDone={() => setAdding(false)} />
      </Dialog>
      <ReasonDialog
        open={!!withdrawing}
        onClose={() => setWithdrawing(undefined)}
        title={`Withdraw ${withdrawing?.name}`}
        confirm="Withdraw rate"
        danger
        action={withdraw}
      />
    </>
  );
}

function RateForm({ onDone }: { onDone: () => void }) {
  const scope = useScope();
  const variants = useQuery({
    queryKey: scope("variants", "all"),
    queryFn: () => call(api.GET("/api/v1/variants")),
  });
  const codes = [...new Set(variants.data?.map((v) => v.hs_code).filter((c): c is string => !!c))].sort();
  const [f, setF] = useState({
    hs_code: "",
    kind: "duty",
    name: "",
    percent: "",
    basis: "customs_value",
    from: today(),
    to: "",
    source: "",
  });
  const set = (name: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setF((v) => ({ ...v, [name]: e.target.value }));
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/charge-rates", {
          body: {
            hs_code: f.hs_code || null,
            kind: f.kind as "duty" | "levy" | "vat",
            name: f.name,
            percent: f.percent,
            basis: f.basis as "customs_value" | "customs_value_and_charges",
            effective_from: f.from,
            effective_to: f.to || null,
            source: f.source,
          },
        }),
      ),
    "Rate added",
    onDone,
    ["rates", "estimate"],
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
        <Field label="Kind">
          <Select value={f.kind} onChange={set("kind")}>
            {Object.entries(KIND).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Name" hint="As it is called on the customs entry">
          <Input required minLength={2} maxLength={120} value={f.name} onChange={set("name")} />
        </Field>
        <Field
          label="HS code (optional)"
          hint={codes.length ? "Leave empty for all goods" : "No product has a code yet. Empty means all goods"}
        >
          <Input inputMode="numeric" pattern="\d{4,12}" list="hs-codes" value={f.hs_code} onChange={set("hs_code")} />
        </Field>
        <Field label="Percent">
          <Input
            required
            inputMode="decimal"
            pattern="\d{1,4}(\.\d{1,4})?"
            value={f.percent}
            onChange={set("percent")}
          />
        </Field>
      </div>
      <datalist id="hs-codes">
        {codes.map((c) => (
          <option key={c} value={c} />
        ))}
      </datalist>
      <Field label="Charged on">
        <Select value={f.basis} onChange={set("basis")}>
          <option value="customs_value">Customs value (goods, freight and insurance)</option>
          <option value="customs_value_and_charges">Customs value plus duty and levies</option>
        </Select>
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Valid from">
          <Input type="date" required value={f.from} onChange={set("from")} />
        </Field>
        <Field label="Valid until (optional)">
          <Input type="date" min={f.from} value={f.to} onChange={set("to")} />
        </Field>
      </div>
      <Field label="Source" hint="Law, notice or tariff book with its date, so that others can check it">
        <Input required minLength={5} maxLength={300} value={f.source} onChange={set("source")} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Add rate
      </Button>
    </form>
  );
}
