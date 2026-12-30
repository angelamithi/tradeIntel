import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Field, Input, Select } from "@/components/ui/form";
import { Form } from "@/features/finance/forms";
import { useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { MODULES, type Module } from "./labels";
import { Checks } from "./parts";

/** Choosing a plan fills in its limits. Each can be changed for this organisation. */
export function PlanForm({ tenant: t, onDone }: { tenant: Schemas["PlatformTenantOut"]; onDone: () => void }) {
  const scope = useScope();
  const plans = useQuery({ queryKey: scope("platform", "plans"), queryFn: () => call(api.GET("/api/v1/platform/plans")) });
  const [f, setF] = useState({
    plan: t.plan_code,
    seats: String(t.seat_limit),
    storage: String(t.storage_mb),
    tokens: String(t.ai_monthly_tokens),
    off: t.modules_off as Module[],
  });
  const set = (patch: Partial<typeof f>) => setF((v) => ({ ...v, ...patch }));
  const save = useAction(
    () =>
      call(
        api.PUT("/api/v1/platform/tenants/{tenant_id}/subscription", {
          params: { path: { tenant_id: t.id } },
          body: {
            plan_code: f.plan,
            seat_limit: Number(f.seats),
            storage_mb: Number(f.storage),
            ai_monthly_tokens: Number(f.tokens),
            modules_off: f.off,
            version: t.subscription_version,
          },
        }),
      ),
    "Plan changed",
    onDone,
    ["platform"],
  );
  const newOff = f.off.filter((m) => !t.modules_off.includes(m));
  return (
    <Form action={save} submit="Change plan">
      <Field label="Plan" hint="Choosing one fills in its limits">
        <Select
          value={f.plan}
          onChange={(e) => {
            const p = plans.data?.find((x) => x.code === e.target.value);
            set(
              p
                ? {
                    plan: p.code,
                    seats: String(p.seat_limit),
                    storage: String(p.storage_mb),
                    tokens: String(p.ai_monthly_tokens),
                    off: p.modules_off as Module[],
                  }
                : { plan: e.target.value },
            );
          }}
        >
          {!plans.data?.some((p) => p.code === f.plan) && <option value={f.plan}>{f.plan}</option>}
          {plans.data
            ?.filter((p) => p.is_active || p.code === t.plan_code)
            .map((p) => (
              <option key={p.code} value={p.code}>
                {p.name}
              </option>
            ))}
        </Select>
      </Field>
      <Field
        label="Seats"
        hint={Number(f.seats) < t.seats_used ? "Fewer than are in use. Nobody is removed, but nobody can join." : undefined}
      >
        <Input type="number" required min={1} max={10000} value={f.seats} onChange={(e) => set({ seats: e.target.value })} />
      </Field>
      <Field label="File storage in MB">
        <Input type="number" required min={0} max={10000000} value={f.storage} onChange={(e) => set({ storage: e.target.value })} />
      </Field>
      <Field label="Assistant tokens a month">
        <Input type="number" required min={0} max={1000000000} value={f.tokens} onChange={(e) => set({ tokens: e.target.value })} />
      </Field>
      <Checks legend="Leave out" options={MODULES} value={f.off} onChange={(off) => set({ off })} />
      {newOff.length > 0 && (
        <p className="rounded-md bg-amber-tint px-3 py-2 text-amber">
          Members lose this at once: {newOff.map((m) => MODULES[m]).join(", ")}. Nothing is deleted.
        </p>
      )}
    </Form>
  );
}
