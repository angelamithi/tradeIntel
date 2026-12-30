import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useNavigate } from "react-router";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Textarea } from "@/components/ui/form";
import { Badge, LoadMore, QueryState } from "@/components/ui/page";
import { formatDate, formatDateTime } from "@/components/utils";
import { Form } from "@/features/finance/forms";
import { money } from "@/features/research/labels";
import { useMe, useResetSession, useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { usePaged } from "@/services/paged";
import { AREAS, type Area, CHARGE, SUPPORT } from "./labels";
import { Checks } from "./parts";

type Tenant = Schemas["PlatformTenantOut"];

export function TenantAccount({ tenant }: { tenant: Tenant }) {
  return (
    <div className="mt-10 grid max-w-2xl gap-10">
      {tenant.closure_status && tenant.closure_status !== "withdrawn" && <Leaving tenant={tenant} />}
      <Charges tenant={tenant} />
      {tenant.closure_status !== "erased" && <Support tenant={tenant} />}
    </div>
  );
}

function Leaving({ tenant: t }: { tenant: Tenant }) {
  const scope = useScope();
  const [holding, setHolding] = useState(false);
  const path = { params: { path: { tenant_id: t.id } } };
  const query = useQuery({
    queryKey: scope("platform", "closure", t.id),
    queryFn: () => call(api.GET("/api/v1/platform/tenants/{tenant_id}/closure", path)),
  });
  const hold = useAction(
    (reason: string | null) => call(api.PUT("/api/v1/platform/tenants/{tenant_id}/closure/hold", { ...path, body: { reason } })),
    "Saved",
    () => setHolding(false),
    ["platform"],
  );
  const c = query.data;
  return (
    <section>
      <h2 className="mb-2 text-lg">Leaving</h2>
      <QueryState query={query}>
        {c && (
          <div className="border-y py-3">
            <p>
              {c.status === "requested" && `Asked to be closed. It closes on ${formatDate(c.closes_at)}.`}
              {c.status === "closed" && `Closed. The records may be erased from ${formatDate(c.erase_after)} on.`}
              {c.status === "erased" && c.erased_at && `The records were erased on ${formatDate(c.erased_at)}.`}
            </p>
            {c.status !== "erased" && <p className="text-muted">Reason: {c.reason}</p>}
            {c.hold_reason && (
              <p className="mt-2">
                <Badge tone="warn">Erasing is on hold</Badge> {c.hold_reason}
              </p>
            )}
            {c.status !== "erased" && (
              <Button
                size="sm"
                variant="secondary"
                className="mt-3"
                pending={hold.isPending && !holding}
                onClick={() => (c.hold_reason ? hold.mutate(null) : setHolding(true))}
              >
                {c.hold_reason ? "Lift the hold" : "Put erasing on hold"}
              </Button>
            )}
          </div>
        )}
      </QueryState>
      <ReasonDialog
        open={holding}
        onClose={() => setHolding(false)}
        title="Put erasing on hold"
        description="For example because a law or a dispute requires the records. Nothing is erased until you lift it."
        confirm="Put on hold"
        action={hold}
      />
    </section>
  );
}

function Charges({ tenant: t }: { tenant: Tenant }) {
  const scope = useScope();
  const [adding, setAdding] = useState(false);
  const [paying, setPaying] = useState<Schemas["ChargeOut"]>();
  const [cancelling, setCancelling] = useState<Schemas["ChargeOut"]>();
  const query = usePaged(scope("platform", "charges", t.id), (cursor) =>
    call(api.GET("/api/v1/platform/charges", { params: { query: { cursor, tenant_id: t.id } } })),
  );
  const cancel = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/platform/charges/{charge_id}/cancel", {
          params: { path: { charge_id: cancelling?.id ?? "" } },
          body: { reason },
        }),
      ),
    "Charge cancelled",
    () => setCancelling(undefined),
    ["platform"],
  );
  return (
    <section>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg">Charges</h2>
        {t.closure_status !== "erased" && (
          <Button size="sm" onClick={() => setAdding(true)}>
            New charge
          </Button>
        )}
      </div>
      <p className="mb-3 text-muted">Entered and marked as paid by hand. No money is collected here.</p>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No charges yet.">
        <ul className="border-t">
          {query.rows.map((c) => (
            <li key={c.id} className="flex flex-wrap items-start justify-between gap-3 border-b py-3">
              <div className="min-w-0">
                <strong>{c.number}</strong> <Badge tone={CHARGE[c.status][1]}>{CHARGE[c.status][0]}</Badge>
                <p>
                  {c.description}, {money(c.amount, c.currency)}
                </p>
                <p className="text-sm text-muted">
                  {formatDate(c.period_from)} to {formatDate(c.period_to)},{" "}
                  {c.paid_on ? `paid on ${formatDate(c.paid_on)}${c.reference && ` (${c.reference})`}` : `due on ${formatDate(c.due_on)}`}
                </p>
              </div>
              {c.status === "open" && (
                <div className="flex gap-2">
                  <Button size="sm" variant="secondary" aria-label={`Mark ${c.number} as paid`} onClick={() => setPaying(c)}>
                    Paid
                  </Button>
                  <Button size="sm" variant="ghost" aria-label={`Cancel ${c.number}`} onClick={() => setCancelling(c)}>
                    Cancel
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
        <LoadMore query={query} />
      </QueryState>
      <Dialog open={adding} onOpenChange={setAdding} title="New charge" description="The organisation sees it in its settings.">
        <ChargeForm tenant={t} onDone={() => setAdding(false)} />
      </Dialog>
      <Dialog open={!!paying} onOpenChange={() => setPaying(undefined)} title={`${paying?.number} is paid`}>
        {paying && <PaidForm charge={paying} onDone={() => setPaying(undefined)} />}
      </Dialog>
      <ReasonDialog
        open={!!cancelling}
        onClose={() => setCancelling(undefined)}
        title={`Cancel ${cancelling?.number}`}
        confirm="Cancel charge"
        danger
        action={cancel}
      />
    </section>
  );
}

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

function ChargeForm({ tenant: t, onDone }: { tenant: Tenant; onDone: () => void }) {
  const [f, setF] = useState(() => {
    const now = new Date();
    return {
      description: `Use of TradeIntel, plan ${t.plan_code}`,
      period_from: iso(new Date(now.getFullYear(), now.getMonth(), 1)),
      period_to: iso(new Date(now.getFullYear(), now.getMonth() + 1, 0)),
      amount: "",
      currency: t.base_currency,
      due_on: iso(new Date(now.getTime() + 14 * 86_400_000)),
    };
  });
  const set = (patch: Partial<typeof f>) => setF((v) => ({ ...v, ...patch }));
  const save = useAction(
    () => call(api.POST("/api/v1/platform/tenants/{tenant_id}/charges", { params: { path: { tenant_id: t.id } }, body: f })),
    "Charge entered",
    onDone,
    ["platform"],
  );
  return (
    <Form action={save} submit="Enter charge">
      <Field label="For">
        <Input required minLength={3} maxLength={200} value={f.description} onChange={(e) => set({ description: e.target.value })} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="From">
          <Input type="date" required value={f.period_from} onChange={(e) => set({ period_from: e.target.value })} />
        </Field>
        <Field label="To">
          <Input type="date" required min={f.period_from} value={f.period_to} onChange={(e) => set({ period_to: e.target.value })} />
        </Field>
        <Field label="Amount">
          <Input required inputMode="decimal" pattern="\d+(\.\d{1,2})?" value={f.amount} onChange={(e) => set({ amount: e.target.value })} />
        </Field>
        <Field label="Currency">
          <Input required pattern="[A-Z]{3}" maxLength={3} value={f.currency} onChange={(e) => set({ currency: e.target.value.toUpperCase() })} />
        </Field>
      </div>
      <Field label="Due on">
        <Input type="date" required value={f.due_on} onChange={(e) => set({ due_on: e.target.value })} />
      </Field>
    </Form>
  );
}

function PaidForm({ charge: c, onDone }: { charge: Schemas["ChargeOut"]; onDone: () => void }) {
  const [paid_on, setPaidOn] = useState(() => iso(new Date()));
  const [reference, setReference] = useState("");
  const save = useAction(
    () =>
      call(api.POST("/api/v1/platform/charges/{charge_id}/paid", { params: { path: { charge_id: c.id } }, body: { paid_on, reference } })),
    "Marked as paid",
    onDone,
    ["platform"],
  );
  return (
    <Form action={save} submit="Mark as paid">
      <Field label="Paid on">
        <Input type="date" required value={paid_on} onChange={(e) => setPaidOn(e.target.value)} />
      </Field>
      <Field label="Reference (optional)">
        <Input maxLength={60} value={reference} onChange={(e) => setReference(e.target.value)} />
      </Field>
    </Form>
  );
}

function Support({ tenant: t }: { tenant: Tenant }) {
  const scope = useScope();
  const me = useMe();
  const reset = useResetSession();
  const navigate = useNavigate();
  const [asking, setAsking] = useState(false);
  const query = usePaged(scope("platform", "support", t.id), (cursor) =>
    call(api.GET("/api/v1/platform/support-access", { params: { query: { cursor, tenant_id: t.id } } })),
  );
  const back = useAction(
    (id: string) =>
      call(api.POST("/api/v1/platform/support-access/{access_id}/give-back", { params: { path: { access_id: id } } })),
    "Given back",
    undefined,
    ["platform"],
  );
  const enter = useAction(
    () => call(api.POST("/api/v1/auth/switch-tenant", { body: { tenant_id: t.id } })),
    "",
    async () => {
      await reset();
      await navigate("/");
    },
    [],
  );
  const waiting = query.rows.some((r) => r.is_mine && (r.is_active || r.status === "requested"));
  const may = (me.support_tenants ?? []).some((x) => x.tenant_id === t.id) || query.rows.some((r) => r.is_mine && r.is_active);
  return (
    <section>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg">Support access</h2>
        {!waiting && (t.status === "active" || t.status === "trial") && (
          <Button size="sm" onClick={() => setAsking(true)}>
            Ask to look
          </Button>
        )}
      </div>
      <p className="mb-3 text-muted">An owner or administrator there decides. You can look and never change anything, and they see each page you open.</p>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="Nobody asked yet.">
        <ul className="border-t">
          {query.rows.map((r) => {
            const over = r.status === "approved" && !r.is_active;
            const [label, tone] = SUPPORT[over ? "ended" : r.status];
            return (
              <li key={r.id} className="flex flex-wrap items-start justify-between gap-3 border-b py-3">
                <div className="min-w-0 flex-1">
                  <strong>{r.user_name}</strong> <Badge tone={tone}>{label}</Badge>
                  <p>{r.reason}</p>
                  <p className="text-sm text-muted">
                    {r.areas.map((a) => AREAS[a]).join(", ")}, {r.is_active && r.expires_at ? `until ${formatDateTime(r.expires_at)}` : `${r.hours} hours`}
                  </p>
                </div>
                {r.is_mine && (r.is_active || r.status === "requested") && (
                  <div className="flex gap-2">
                    {r.is_active && may && (
                      <Button size="sm" pending={enter.isPending} onClick={() => enter.mutate(undefined)}>
                        Look
                      </Button>
                    )}
                    <Button size="sm" variant="secondary" pending={back.isPending} onClick={() => back.mutate(r.id)}>
                      {r.is_active ? "Give back" : "Withdraw"}
                    </Button>
                  </div>
                )}
              </li>
            );
          })}
        </ul>
        <LoadMore query={query} />
      </QueryState>
      <Dialog open={asking} onOpenChange={setAsking} title={`Ask to look into ${t.name}`} description="Ask only for what you need. The owners get a mail.">
        <AskForm tenant={t} onDone={() => setAsking(false)} />
      </Dialog>
    </section>
  );
}

function AskForm({ tenant: t, onDone }: { tenant: Tenant; onDone: () => void }) {
  const [reason, setReason] = useState("");
  const [areas, setAreas] = useState<Area[]>([]);
  const [hours, setHours] = useState("8");
  const ask = useAction(
    () =>
      call(
        api.POST("/api/v1/platform/tenants/{tenant_id}/support-access", {
          params: { path: { tenant_id: t.id } },
          body: { reason, areas, hours: Number(hours) },
        }),
      ),
    "The owners were asked",
    onDone,
    ["platform"],
  );
  return (
    <Form action={ask} submit="Ask">
      <Field label="Reason" hint="Write no names of people and no secrets">
        <Textarea required minLength={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <Checks legend="What you need to see" options={AREAS} value={areas} onChange={setAreas} />
      <Field label="Hours" hint="At most 72, counted from when they allow it">
        <Input type="number" required min={1} max={72} value={hours} onChange={(e) => setHours(e.target.value)} />
      </Field>
    </Form>
  );
}
