import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useDeferredValue, useState } from "react";
import { useForm } from "react-hook-form";
import { Link, useNavigate } from "react-router";
import { toast } from "sonner";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select, applyFieldErrors } from "@/components/ui/form";
import { DataTable, LoadMore, PageHeader, QueryState, StatusBadge } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { email } from "@/features/auth/schemas";
import { useScope } from "@/security/session";
import { api, call } from "@/services/api";
import { usePaged } from "@/services/paged";

const STATUSES = ["trial", "active", "suspended", "closed"] as const;
type Status = (typeof STATUSES)[number];

export default function TenantsPage() {
  const scope = useScope();
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState<Status | "">("");
  const [creating, setCreating] = useState(false);
  const q = useDeferredValue(search.trim());
  const overview = useQuery({
    queryKey: scope("platform", "overview"),
    queryFn: () => call(api.GET("/api/v1/platform/overview")),
  });
  const query = usePaged(scope("platform", "tenants", q, status), (cursor) =>
    call(
      api.GET("/api/v1/platform/tenants", {
        params: { query: { cursor, q: q || undefined, status: status || undefined } },
      }),
    ),
  );
  const o = overview.data;
  return (
    <>
      <PageHeader
        title="Organisations"
        description={
          o &&
          `${STATUSES.filter((s) => o.tenants_by_status[s])
            .map((s) => `${o.tenants_by_status[s]} ${s}`)
            .join(", ")}. ${o.active_members} active members in total.`
        }
        action={<Button onClick={() => setCreating(true)}>Create organisation</Button>}
      />
      <div className="mb-5 grid max-w-xl gap-4 sm:grid-cols-[2fr_1fr]">
        <Field label="Search by name">
          <Input type="search" maxLength={100} value={search} onChange={(e) => setSearch(e.target.value)} />
        </Field>
        <Field label="Status">
          <Select value={status} onChange={(e) => setStatus(e.target.value as Status | "")}>
            <option value="">Any</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s.charAt(0).toUpperCase() + s.slice(1)}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No organisation matches.">
        <DataTable
          caption="Organisations"
          rows={query.rows}
          rowKey={(t) => t.id}
          columns={[
            {
              header: "Name",
              cell: (t) => (
                <Link to={`/platform/tenants/${t.id}`} className="font-semibold text-teal underline underline-offset-3">
                  {t.name}
                </Link>
              ),
            },
            { header: "Status", cell: (t) => <StatusBadge status={t.status} /> },
            { header: "Plan", cell: (t) => t.plan_code },
            { header: "Seats", cell: (t) => `${t.seats_used} of ${t.seat_limit}`, className: "tabular-nums" },
            { header: "Created", cell: (t) => formatDate(t.created_at) },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog
        open={creating}
        onOpenChange={setCreating}
        title="Create organisation"
        description="The owner gets an email invitation."
      >
        <CreateForm />
      </Dialog>
    </>
  );
}

const schema = z.object({
  name: z.string().trim().min(2, "Enter a name").max(120, "Use a shorter name"),
  slug: z.string().regex(/^[a-z0-9][a-z0-9-]{1,48}[a-z0-9]$/, "Use 3 to 50 lowercase letters, digits or hyphens"),
  owner_email: email,
  plan_code: z.string().min(1, "Choose a plan"),
  trial_days: z.coerce.number<string>("Enter a number").int().min(0, "0 or more").max(90, "At most 90"),
});

function CreateForm() {
  const client = useQueryClient();
  const scope = useScope();
  const navigate = useNavigate();
  const plans = useQuery({ queryKey: scope("platform", "plans"), queryFn: () => call(api.GET("/api/v1/platform/plans")) });
  const form = useForm({
    resolver: zodResolver(schema),
    defaultValues: { name: "", slug: "", owner_email: "", plan_code: "starter", trial_days: "14" },
  });
  const create = useMutation({
    mutationFn: (v: z.output<typeof schema>) =>
      call(
        api.POST("/api/v1/platform/tenants", {
          body: { ...v, country_code: "KE", base_currency: "KES", timezone: "Africa/Nairobi" },
        }),
      ),
    onSuccess: async (t) => {
      await client.invalidateQueries({ queryKey: scope("platform") });
      toast.success("Organisation created");
      await navigate(`/platform/tenants/${t.id}`);
    },
    onError: (e) => applyFieldErrors(e, ["name", "slug", "owner_email", "plan_code"], form.setError),
  });
  const { errors } = form.formState;
  return (
    <form noValidate className="grid gap-4" onSubmit={form.handleSubmit((v) => create.mutate(v))}>
      <Field label="Name" error={errors.name?.message}>
        <Input {...form.register("name")} />
      </Field>
      <Field label="Short name" hint="Permanent. For example savanna-supplies" error={errors.slug?.message}>
        <Input autoCapitalize="none" {...form.register("slug")} />
      </Field>
      <Field label="Owner email" error={errors.owner_email?.message}>
        <Input type="email" {...form.register("owner_email")} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Plan" error={errors.plan_code?.message}>
          <Select {...form.register("plan_code")}>
            {!plans.data && <option value="starter">Starter</option>}
            {plans.data
              ?.filter((p) => p.is_active)
              .map((p) => (
                <option key={p.code} value={p.code}>
                  {p.name}, {p.seat_limit} seats
                </option>
              ))}
          </Select>
        </Field>
        <Field label="Trial days" error={errors.trial_days?.message}>
          <Input inputMode="numeric" {...form.register("trial_days")} />
        </Field>
      </div>
      <p className="text-sm text-muted">Starts with Kenya, KES and Nairobi time. The owner can change these.</p>
      <FormError error={create.error} />
      <Button type="submit" pending={create.isPending}>
        Create organisation
      </Button>
    </form>
  );
}
