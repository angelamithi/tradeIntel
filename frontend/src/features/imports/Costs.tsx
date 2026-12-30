import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { Badge, DataTable, QueryState } from "@/components/ui/page";
import { formatDate, formatDateTime } from "@/components/utils";
import { plain } from "@/features/opportunities/labels";
import { DECIMAL, today } from "@/features/purchasing/labels";
import { amount, estimate, money } from "@/features/research/labels";
import { useCan, useScope, useTenant } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { ApiError } from "@/services/errors";
import { Section } from "./ShipmentPage";
import { DECISION } from "./ShipmentsPage";
import { ALLOCATION, BLOCKERS, COSTS } from "./labels";

type Shipment = Schemas["ShipmentOut"];
type Cost = Schemas["CostOut"];
type Kind = Schemas["CostIn"]["kind"];
type Costing = Schemas["Costing"];
type Preset = {
  kind: Kind;
  description: string;
  amount: string;
  replaces?: Cost;
};

export function Costs({ s }: { s: Shipment }) {
  const scope = useScope();
  const can = useCan();
  const [adding, setAdding] = useState<Preset | "new">();
  const [estimating, setEstimating] = useState(false);
  const [voiding, setVoiding] = useState<Cost>();
  const path = { shipment_id: s.id };
  const query = useQuery({
    queryKey: scope("costs", s.id),
    queryFn: () => call(api.GET("/api/v1/shipments/{shipment_id}/costs", { params: { path } })),
  });
  const undo = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/shipments/{shipment_id}/costs/{cost_id}/void", {
          params: { path: { ...path, cost_id: voiding?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Cost voided",
    () => setVoiding(undefined),
  );
  const rows = query.data ?? [];
  const editable = can("shipment:manage") && s.status !== "closed" && s.status !== "cancelled";
  return (
    <>
      <Section title="Costs of bringing the goods in">
        {editable && (
          <div className="mb-4 flex flex-wrap gap-3">
            <Button onClick={() => setAdding("new")} disabled={s.items.length === 0}>
              Add cost
            </Button>
            <Button variant="secondary" onClick={() => setEstimating(true)} disabled={s.items.length === 0}>
              Estimate duties
            </Button>
          </div>
        )}
        <QueryState
          query={query}
          isEmpty={rows.length === 0}
          empty="No costs yet. The price of the goods comes from the orders; add freight, duty and everything else here."
        >
          <DataTable
            caption="Costs"
            rows={rows}
            rowKey={(c) => c.id}
            columns={[
              {
                header: "Cost",
                cell: (c) => (
                  <span className={c.voided_at ? "text-muted line-through" : undefined}>
                    <strong className="font-medium">{COSTS[c.kind as Kind]}</strong>
                    <span className="block text-sm text-muted">
                      {c.description}
                      {c.order_number && `, only ${c.order_number}`}
                    </span>
                  </span>
                ),
              },
              {
                header: "Amount",
                className: "tabular-nums",
                cell: (c) => (
                  <>
                    {money(c.amount, c.currency)}
                    {Number(c.exchange_rate) !== 1 && (
                      <span className="block text-sm text-muted">at {plain(c.exchange_rate)}</span>
                    )}
                    {c.recoverable && (
                      <span className="block text-sm text-muted">Tax you get back, not part of the cost</span>
                    )}
                  </>
                ),
              },
              {
                header: "State",
                cell: (c) =>
                  c.voided_at ? (
                    <Badge>Voided</Badge>
                  ) : c.stage === "actual" ? (
                    <>
                      <Badge tone="good">Real cost</Badge>
                      <span className="block text-sm text-muted">
                        {c.evidence}, {formatDate(c.incurred_on)}
                      </span>
                    </>
                  ) : c.is_settled ? (
                    <Badge>Estimate, settled</Badge>
                  ) : (
                    <Badge tone="warn">Estimate</Badge>
                  ),
              },
              {
                header: "Divided",
                cell: (c) => ALLOCATION[c.allocation as keyof typeof ALLOCATION],
              },
              {
                header: "",
                cell: (c) =>
                  editable &&
                  !c.voided_at && (
                    <div className="flex flex-wrap gap-x-4">
                      {c.stage === "estimate" && !c.is_settled && (
                        <Button
                          variant="link"
                          onClick={() =>
                            setAdding({
                              kind: c.kind as Kind,
                              description: c.description,
                              amount: "",
                              replaces: c,
                            })
                          }
                          aria-label={`Enter the real cost of ${c.description}`}
                        >
                          Enter real cost
                        </Button>
                      )}
                      <Button variant="link" onClick={() => setVoiding(c)} aria-label={`Void ${c.description}`}>
                        Void
                      </Button>
                    </div>
                  ),
              },
            ]}
          />
        </QueryState>
      </Section>
      <Landed s={s} />
      <Dialog
        open={!!adding}
        onOpenChange={() => setAdding(undefined)}
        title={adding && adding !== "new" && adding.replaces ? "Enter the real cost" : "Add cost"}
        description="A cost cannot be edited afterwards. Void a wrong one and add it again."
      >
        {adding && (
          <CostForm s={s} preset={adding === "new" ? undefined : adding} onDone={() => setAdding(undefined)} />
        )}
      </Dialog>
      <Dialog
        open={estimating}
        onOpenChange={setEstimating}
        title="Estimate duties"
        description="From the rates your organisation entered. Customs decides what is really due."
      >
        <Estimate
          s={s}
          onUse={(p) => {
            setEstimating(false);
            setAdding(p);
          }}
        />
      </Dialog>
      <ReasonDialog
        open={!!voiding}
        onClose={() => setVoiding(undefined)}
        title="Void cost"
        description={voiding?.description}
        confirm="Void cost"
        danger
        action={undo}
      />
    </>
  );
}

function Estimate({ s, onUse }: { s: Shipment; onUse: (p: Preset) => void }) {
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("estimate", s.id),
    queryFn: () =>
      call(
        api.GET("/api/v1/shipments/{shipment_id}/charge-estimate", {
          params: { path: { shipment_id: s.id } },
        }),
      ),
    staleTime: 0,
  });
  const e = query.data;
  return (
    <QueryState query={query}>
      {e && (
        <div className="grid gap-4">
          <p>
            Customs value {money(e.customs_value, e.base_currency)}: goods plus freight and insurance entered so far.
            Rates as of {formatDate(e.on_date)}.
          </p>
          {e.charges.length === 0 ? (
            <p className="rounded-md bg-mist px-4 py-4 text-muted">
              No rate applies. Enter rates under Shipments, Duty and tax rates.
            </p>
          ) : (
            <ul className="border-t">
              {e.charges.map((c) => (
                <li key={c.kind + c.name} className="flex flex-wrap items-start justify-between gap-3 border-b py-3">
                  <span>
                    <strong className="font-medium">{c.name}</strong> {money(c.amount, e.base_currency)}
                    {c.details.map((d) => (
                      <span key={d} className="block text-sm text-muted">
                        {d}
                      </span>
                    ))}
                  </span>
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() =>
                      onUse({
                        kind: c.kind as Kind,
                        description: `${c.name}, estimated`,
                        amount: c.amount,
                      })
                    }
                    aria-label={`Add ${c.name} as an estimate`}
                  >
                    Add as estimate
                  </Button>
                </li>
              ))}
            </ul>
          )}
          {e.without_hs_code.length > 0 && (
            <p className="text-amber">
              No HS code, so no duty is included: {e.without_hs_code.join("; ")}. Add it to the product in the
              catalogue.
            </p>
          )}
          {e.without_duty_rate.length > 0 && (
            <p className="text-amber">No duty rate for the HS code of: {e.without_duty_rate.join("; ")}.</p>
          )}
        </div>
      )}
    </QueryState>
  );
}

function CostForm({ s, preset, onDone }: { s: Shipment; preset?: Preset; onDone: () => void }) {
  const { base_currency: base } = useTenant();
  const [key] = useState(newIdempotencyKey);
  const replaces = preset?.replaces;
  const [f, setF] = useState({
    stage: preset && !replaces ? "estimate" : "actual",
    kind: preset?.kind ?? ("freight" as Kind),
    description: preset?.description ?? "",
    amount: preset?.amount ?? "",
    currency: replaces?.currency ?? base,
    rate: "",
    recoverable: replaces?.recoverable ?? false,
    allocation: (replaces?.allocation ?? "value") as Schemas["CostIn"]["allocation"],
    order_id: replaces?.order_id ?? "",
    day: today(),
    evidence: "",
    outside: "",
  });
  const set =
    (name: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
      setF((v) => ({ ...v, [name]: e.target.value }));
  const orders = [...new Map(s.items.map((i) => [i.order_id, i.order_number]))];
  const tax = f.kind === "vat" || f.kind === "other";
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/shipments/{shipment_id}/costs", {
          params: {
            path: { shipment_id: s.id },
            header: { "Idempotency-Key": key },
          },
          body: {
            kind: f.kind,
            description: f.description,
            stage: f.stage as "estimate" | "actual",
            replaces_id: replaces?.id ?? null,
            order_id: f.order_id || null,
            amount: f.amount,
            currency: f.currency,
            exchange_rate: f.rate || null,
            recoverable: tax && f.recoverable,
            allocation: f.allocation,
            incurred_on: f.day,
            evidence: f.evidence,
            outside_terms_note: f.outside || null,
          },
        }),
      ),
    "Cost added",
    onDone,
  );
  const included = save.error instanceof ApiError && save.error.code === "included_in_price";
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      {replaces && <p className="text-muted">Estimated: {money(replaces.amount, replaces.currency)}</p>}
      <div className="grid gap-4 sm:grid-cols-2">
        {!replaces && (
          <>
            <Field label="Real cost or estimate?">
              <Select value={f.stage} onChange={set("stage")}>
                <option value="actual">Real cost, with an invoice</option>
                <option value="estimate">Estimate</option>
              </Select>
            </Field>
            <Field label="Kind">
              <Select value={f.kind} onChange={set("kind")}>
                {Object.entries(COSTS).map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </Select>
            </Field>
          </>
        )}
        <Field label="Description">
          <Input required minLength={2} maxLength={120} value={f.description} onChange={set("description")} />
        </Field>
        <Field label={f.stage === "actual" ? "Invoice or entry number" : "Basis of the estimate (optional)"}>
          <Input required={f.stage === "actual"} maxLength={200} value={f.evidence} onChange={set("evidence")} />
        </Field>
        <Field label="Amount">
          <Input required inputMode="decimal" pattern={DECIMAL} value={f.amount} onChange={set("amount")} />
        </Field>
        <Field label="Currency">
          <Input
            required
            maxLength={3}
            pattern="[A-Z]{3}"
            value={f.currency}
            onChange={(e) => setF((v) => ({ ...v, currency: e.target.value.toUpperCase() }))}
          />
        </Field>
        {f.currency !== base && (
          <Field label={`${base} for one ${f.currency}`} hint="Leave empty to use the rate in the catalogue">
            <Input inputMode="decimal" pattern="\d{1,10}(\.\d{1,8})?" value={f.rate} onChange={set("rate")} />
          </Field>
        )}
        <Field label="Date">
          <Input
            type="date"
            required
            max={f.stage === "actual" ? today() : undefined}
            value={f.day}
            onChange={set("day")}
          />
        </Field>
        <Field label="Divide among the goods">
          <Select value={f.allocation} onChange={set("allocation")}>
            {Object.entries(ALLOCATION).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </Select>
        </Field>
        {orders.length > 1 && (
          <Field label="For the goods of">
            <Select value={f.order_id} onChange={set("order_id")}>
              <option value="">All orders</option>
              {orders.map(([id, number]) => (
                <option key={id} value={id}>
                  {number}
                </option>
              ))}
            </Select>
          </Field>
        )}
      </div>
      {tax && (
        <label className="flex gap-3">
          <input
            type="checkbox"
            className="mt-0.5 size-5 shrink-0 accent-teal"
            checked={f.recoverable}
            onChange={(e) => setF((v) => ({ ...v, recoverable: e.target.checked }))}
          />
          <span>
            We get this tax back
            <span className="block text-sm text-muted">
              It is then left out of the cost of the goods, but counts as money you need. Ask your accountant.
            </span>
          </span>
        </label>
      )}
      <FormError error={save.error} />
      {included && (
        <Field label="Why is it charged on top of the price?">
          <Textarea minLength={5} maxLength={500} value={f.outside} onChange={set("outside")} />
        </Field>
      )}
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Add cost
      </Button>
    </form>
  );
}

function Landed({ s }: { s: Shipment }) {
  const scope = useScope();
  const can = useCan();
  const { timezone } = useTenant();
  const [treatment, setTreatment] = useState<"absorb" | "expense">("absorb");
  const [step, setStep] = useState<"submit" | "reject" | "reopen" | "rates">();
  const close = () => setStep(undefined);
  const path = { shipment_id: s.id };
  const history = useQuery({
    queryKey: scope("landed", s.id),
    queryFn: () =>
      call(
        api.GET("/api/v1/landed-costs", {
          params: { query: { shipment_id: s.id, limit: 100 } },
        }),
      ),
  });
  const rows = history.data?.items ?? [];
  const waiting = rows.find((r) => r.status === "submitted");
  const fixed = waiting ?? (s.costing_open ? undefined : rows.find((r) => r.status === "approved"));
  const stored = useQuery({
    queryKey: scope("landed", "one", fixed?.id),
    queryFn: () =>
      call(
        api.GET("/api/v1/landed-costs/{landed_cost_id}", {
          params: { path: { landed_cost_id: fixed?.id ?? "" } },
        }),
      ),
    enabled: !!fixed,
  });
  const live = useQuery({
    queryKey: scope("costing", s.id, treatment),
    queryFn: () =>
      call(
        api.GET("/api/v1/shipments/{shipment_id}/costing", {
          params: { path, query: { loss_treatment: treatment } },
        }),
      ),
    enabled: history.isSuccess && !fixed && s.items.length > 0 && s.status !== "cancelled",
  });
  const approve = useAction(
    () =>
      call(
        api.POST("/api/v1/landed-costs/{landed_cost_id}/approve", {
          params: { path: { landed_cost_id: waiting?.id ?? "" } },
          body: { note: "" },
        }),
      ),
    "Landed cost approved",
  );
  const reject = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/landed-costs/{landed_cost_id}/reject", {
          params: { path: { landed_cost_id: waiting?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Landed cost rejected",
    close,
  );
  const reopen = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/shipments/{shipment_id}/costing/reopen", {
          params: { path },
          body: { reason },
        }),
      ),
    "Landed cost open again",
    close,
  );
  if (s.items.length === 0 || s.status === "cancelled") return null;
  const c = fixed ? stored.data?.costing : live.data;
  const manage = can("shipment:manage");
  return (
    <Section title="Landed cost">
      <QueryState query={fixed ? stored : live}>
        {c && (
          <>
            {fixed ? (
              <p className="mb-4">
                <Badge tone={DECISION[fixed.status][1]}>{DECISION[fixed.status][0]}</Badge>{" "}
                <span className="text-muted">
                  Version {fixed.version}, submitted by {fixed.submitted_by_name} on{" "}
                  {formatDateTime(fixed.created_at, timezone)}
                  {fixed.decided_by_name && `, approved by ${fixed.decided_by_name}`}. {fixed.note}
                </span>
              </p>
            ) : (
              c.blockers.length > 0 && (
                <div className="mb-5 max-w-3xl rounded-md bg-amber-tint px-4 py-3 text-amber">
                  <p className="font-medium">Preliminary. Before it can be submitted:</p>
                  <ul className="mt-1 list-disc pl-5">
                    {c.blockers.map((b) => (
                      <li key={b}>{BLOCKERS[b] ?? b}</li>
                    ))}
                  </ul>
                </div>
              )
            )}
            <CostingTable c={c} />
            <div className="mt-5 flex flex-wrap gap-3">
              {waiting?.can_decide && (
                <>
                  <Button pending={approve.isPending} onClick={() => approve.mutate(undefined)}>
                    Approve landed cost
                  </Button>
                  <Button variant="secondary" onClick={() => setStep("reject")}>
                    Reject
                  </Button>
                </>
              )}
              {!fixed && manage && (
                <>
                  <Button disabled={c.blockers.length > 0} onClick={() => setStep("submit")}>
                    Submit for approval
                  </Button>
                  <Button variant="secondary" onClick={() => setStep("rates")}>
                    Set exchange rates
                  </Button>
                </>
              )}
              {!s.costing_open && !waiting && can("landed_cost:approve") && (
                <Button variant="secondary" onClick={() => setStep("reopen")}>
                  Reopen for an adjustment
                </Button>
              )}
            </div>
            <div className="mt-3 max-w-2xl">
              <FormError error={approve.error} />
              {waiting && !waiting.can_decide && (
                <p className="text-muted">Somebody else with the right to approve landed costs has to decide.</p>
              )}
            </div>
            <Dialog
              open={step === "submit"}
              onOpenChange={close}
              title="Submit landed cost"
              description="Costs, receipts and orders of this shipment are locked until it is decided."
            >
              <SubmitForm s={s} c={c} treatment={treatment} onTreatment={setTreatment} onDone={close} />
            </Dialog>
            <Dialog
              open={step === "rates"}
              onOpenChange={close}
              title="Exchange rates for the goods"
              description="Without these, the rate in force on the day of arrival is used."
            >
              <RatesForm s={s} c={c} onDone={close} />
            </Dialog>
          </>
        )}
      </QueryState>
      <ReasonDialog
        open={step === "reject"}
        onClose={close}
        title="Reject landed cost"
        confirm="Reject landed cost"
        danger
        action={reject}
      />
      <ReasonDialog
        open={step === "reopen"}
        onClose={close}
        title="Reopen landed cost"
        description="For late or wrong costs. The approved figures stay valid until an adjustment is approved."
        confirm="Reopen"
        action={reopen}
      />
    </Section>
  );
}

function CostingTable({ c }: { c: Costing }) {
  const cur = c.base_currency;
  const received = c.lines.some((l) => l.accepted !== null);
  const totals: [string, string][] = [
    ["Goods", c.goods],
    ["Costs", c.charges],
    ["Landed cost", c.total],
    ...(Number(c.written_off) > 0 ? ([["Written off", c.written_off]] as [string, string][]) : []),
    ...(Number(c.recoverable) > 0 ? ([["Tax you get back", c.recoverable]] as [string, string][]) : []),
    ["Money needed", c.cash_needed],
  ];
  return (
    <>
      <dl className="mb-5 grid max-w-3xl grid-cols-2 gap-y-3 border-y py-3 sm:grid-cols-3">
        {totals.map(([name, value]) => (
          <div key={name}>
            <dt className="text-sm text-muted">{name}</dt>
            <dd className="font-semibold tabular-nums">{money(value, cur)}</dd>
          </div>
        ))}
      </dl>
      <DataTable
        caption="Landed cost per product"
        rows={c.lines}
        rowKey={(l) => l.shipment_item_id}
        columns={[
          {
            header: "Product",
            cell: (l) => (
              <>
                <strong className="font-medium">{l.product}</strong>
                <span className="block text-sm text-muted">
                  {l.order_number}
                  {l.order_currency !== cur && `, ${l.order_currency} at ${plain(l.exchange_rate)}`}
                </span>
              </>
            ),
          },
          {
            header: received ? "Accepted" : "Sent",
            className: "tabular-nums",
            cell: (l) => (
              <>
                {amount(l.accepted ?? l.shipped, l.base_unit_code)}
                {Number(l.loss_percent) > 0 && (
                  <span className="block text-sm text-amber">{plain(l.loss_percent, "%")} lost or refused</span>
                )}
              </>
            ),
          },
          {
            header: "Goods",
            className: "tabular-nums",
            cell: (l) => money(l.goods, cur),
          },
          {
            header: "Costs",
            className: "tabular-nums",
            cell: (l) => money(l.charges, cur),
          },
          {
            header: "Cost of one",
            className: "tabular-nums",
            cell: (l) => (
              <>
                <strong>{l.unit_cost === null ? "None accepted" : estimate(l.unit_cost, cur)}</strong>
                {l.previous_unit_cost !== null && l.previous_unit_cost !== l.unit_cost && (
                  <span className="block text-sm text-muted">
                    Approved before: {estimate(l.previous_unit_cost, cur)}
                  </span>
                )}
              </>
            ),
          },
        ]}
      />
      {c.reconciliation.some((r) => Number(r.estimated) > 0 && Number(r.actual) > 0) && (
        <details className="mt-3">
          <summary className="cursor-pointer font-medium text-teal">Estimates and real costs compared</summary>
          <div className="mt-2 max-w-3xl">
            <DataTable
              caption="Estimates and real costs"
              rows={c.reconciliation}
              rowKey={(r) => r.kind}
              columns={[
                { header: "Cost", cell: (r) => COSTS[r.kind as Kind] },
                {
                  header: "Estimated",
                  className: "tabular-nums",
                  cell: (r) => money(r.estimated, cur),
                },
                {
                  header: "Real",
                  className: "tabular-nums",
                  cell: (r) => money(r.actual, cur),
                },
                {
                  header: "Difference",
                  className: "tabular-nums",
                  cell: (r) => money(r.difference, cur),
                },
              ]}
            />
          </div>
        </details>
      )}
    </>
  );
}

function SubmitForm({
  s,
  c,
  treatment,
  onTreatment,
  onDone,
}: {
  s: Shipment;
  c: Costing;
  treatment: "absorb" | "expense";
  onTreatment: (t: "absorb" | "expense") => void;
  onDone: () => void;
}) {
  const [note, setNote] = useState("");
  const loss = c.lines.some((l) => Number(l.loss_percent) > 0);
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/shipments/{shipment_id}/costing/submit", {
          params: { path: { shipment_id: s.id } },
          body: { loss_treatment: treatment, note, total: c.total },
        }),
      ),
    "Landed cost submitted",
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
      <p>
        Landed cost <strong className="tabular-nums">{money(c.total, c.base_currency)}</strong>
      </p>
      {loss && (
        <Field
          label="Cost of lost and refused goods"
          hint="Your accountant should decide. Unusual losses are normally written off."
        >
          <Select value={treatment} onChange={(e) => onTreatment(e.target.value as "absorb" | "expense")}>
            <option value="absorb">Spread over the good units</option>
            <option value="expense">Write off as a loss</option>
          </Select>
        </Field>
      )}
      <Field label={c.needs_loss_note ? "What was lost, and why is it treated this way?" : "Note (optional)"}>
        <Textarea
          required={c.needs_loss_note}
          minLength={c.needs_loss_note ? 5 : 0}
          maxLength={1000}
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Submit for approval
      </Button>
    </form>
  );
}

function RatesForm({ s, c, onDone }: { s: Shipment; c: Costing; onDone: () => void }) {
  const currencies = [...new Set(c.lines.map((l) => l.order_currency))].filter((x) => x !== c.base_currency);
  const [rates, setRates] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const save = useAction(
    () =>
      call(
        api.PUT("/api/v1/shipments/{shipment_id}/goods-rates", {
          params: { path: { shipment_id: s.id } },
          body: {
            version: s.version,
            rates: Object.fromEntries(Object.entries(rates).filter(([, v]) => v)),
            note,
          },
        }),
      ),
    "Exchange rates saved",
    onDone,
  );
  if (currencies.length === 0)
    return <p className="text-muted">All orders are in {c.base_currency}, so no rate is needed.</p>;
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      {currencies.map((x) => (
        <Field key={x} label={`${c.base_currency} for one ${x}`} hint="Leave empty to go back to the rate on arrival">
          <Input
            inputMode="decimal"
            pattern="\d{1,10}(\.\d{1,8})?"
            value={rates[x] ?? ""}
            onChange={(e) => setRates((r) => ({ ...r, [x]: e.target.value }))}
          />
        </Field>
      ))}
      <Field label="Where do they come from?">
        <Input required minLength={5} maxLength={200} value={note} onChange={(e) => setNote(e.target.value)} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Save rates
      </Button>
    </form>
  );
}
