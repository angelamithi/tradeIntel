import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input } from "@/components/ui/form";
import { Badge, DataTable, PageHeader, QueryState } from "@/components/ui/page";
import { Form } from "@/features/finance/forms";
import { money } from "@/features/research/labels";
import { useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { MODULES, type Module, count } from "./labels";
import { Checks } from "./parts";

type Plan = Schemas["PlanOut"];

export default function PlansPage() {
  const scope = useScope();
  const [editing, setEditing] = useState<Plan | "new">();
  const query = useQuery({ queryKey: scope("platform", "plans"), queryFn: () => call(api.GET("/api/v1/platform/plans")) });
  return (
    <>
      <PageHeader
        title="Plans"
        description="What a new organisation gets. A later change here does not reach organisations that already have the plan."
        action={<Button onClick={() => setEditing("new")}>New plan</Button>}
      />
      <QueryState query={query}>
        <DataTable
          caption="Plans"
          rows={query.data ?? []}
          rowKey={(p) => p.code}
          columns={[
            {
              header: "Plan",
              cell: (p) => (
                <>
                  <strong>{p.name}</strong> {!p.is_active && <Badge>Not offered</Badge>}
                  <span className="block text-sm text-muted">{p.code}</span>
                </>
              ),
            },
            { header: "Seats", cell: (p) => count(p.seat_limit) },
            { header: "Files", cell: (p) => `${count(p.storage_mb)} MB` },
            { header: "Assistant", cell: (p) => `${count(p.ai_monthly_tokens)} tokens a month` },
            { header: "Without", cell: (p) => p.modules_off.map((m) => MODULES[m as Module] ?? m).join(", ") || "Nothing" },
            {
              header: "Price",
              cell: (p) => (p.monthly_price && p.currency ? `${money(p.monthly_price, p.currency)} a month` : "Agreed with each customer"),
            },
            {
              header: "",
              cell: (p) => (
                <Button size="sm" variant="secondary" aria-label={`Change ${p.name}`} onClick={() => setEditing(p)}>
                  Change
                </Button>
              ),
            },
          ]}
        />
      </QueryState>
      <Dialog open={!!editing} onOpenChange={() => setEditing(undefined)} title={editing === "new" ? "New plan" : "Change plan"}>
        {editing && <PlanForm plan={editing === "new" ? undefined : editing} onDone={() => setEditing(undefined)} />}
      </Dialog>
    </>
  );
}

function PlanForm({ plan, onDone }: { plan?: Plan; onDone: () => void }) {
  const [f, setF] = useState({
    code: plan?.code ?? "",
    name: plan?.name ?? "",
    seats: String(plan?.seat_limit ?? 10),
    storage: String(plan?.storage_mb ?? 2048),
    tokens: String(plan?.ai_monthly_tokens ?? 1000000),
    off: (plan?.modules_off ?? []) as Module[],
    price: plan?.monthly_price ?? "",
    currency: plan?.currency ?? "KES",
    active: plan?.is_active ?? true,
  });
  const set = (patch: Partial<typeof f>) => setF((v) => ({ ...v, ...patch }));
  const save = useAction(
    () => {
      const body = {
        name: f.name,
        seat_limit: Number(f.seats),
        storage_mb: Number(f.storage),
        ai_monthly_tokens: Number(f.tokens),
        modules_off: f.off,
        monthly_price: f.price || null,
        currency: f.price ? f.currency : null,
      };
      return plan
        ? call(
            api.PUT("/api/v1/platform/plans/{code}", {
              params: { path: { code: plan.code } },
              body: { ...body, is_active: f.active, version: plan.version },
            }),
          )
        : call(api.POST("/api/v1/platform/plans", { body: { ...body, code: f.code } }));
    },
    plan ? "Plan changed" : "Plan added",
    onDone,
    ["platform"],
  );
  return (
    <Form action={save} submit={plan ? "Save plan" : "Add plan"}>
      {!plan && (
        <Field label="Code" hint="Small letters, such as growth. It cannot be changed later.">
          <Input required pattern="[a-z][a-z0-9_\-]{1,30}" value={f.code} onChange={(e) => set({ code: e.target.value })} />
        </Field>
      )}
      <Field label="Name">
        <Input required minLength={2} maxLength={120} value={f.name} onChange={(e) => set({ name: e.target.value })} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Seats">
          <Input type="number" required min={1} max={10000} value={f.seats} onChange={(e) => set({ seats: e.target.value })} />
        </Field>
        <Field label="File storage in MB">
          <Input type="number" required min={0} max={10000000} value={f.storage} onChange={(e) => set({ storage: e.target.value })} />
        </Field>
      </div>
      <Field label="Assistant tokens a month">
        <Input type="number" required min={0} max={1000000000} value={f.tokens} onChange={(e) => set({ tokens: e.target.value })} />
      </Field>
      <Checks legend="Leave out" options={MODULES} value={f.off} onChange={(off) => set({ off })} />
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Price a month (optional)" hint="Empty: agreed with each customer">
          <Input inputMode="decimal" pattern="\d+(\.\d{1,2})?" value={f.price} onChange={(e) => set({ price: e.target.value })} />
        </Field>
        <Field label="Currency">
          <Input required={!!f.price} pattern="[A-Z]{3}" maxLength={3} value={f.currency} onChange={(e) => set({ currency: e.target.value.toUpperCase() })} />
        </Field>
      </div>
      {plan && (
        <label className="flex items-center gap-3">
          <input type="checkbox" className="size-5 accent-teal" checked={f.active} onChange={(e) => set({ active: e.target.checked })} />
          Offered to new organisations
        </label>
      )}
    </Form>
  );
}
