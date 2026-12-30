import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input, Select, applyFieldErrors } from "@/components/ui/form";
import { PageHeader, QueryState } from "@/components/ui/page";
import { Tabs, useTab } from "@/components/ui/tabs";
import { email } from "@/features/auth/schemas";
import { PrivacySettings } from "@/features/privacy/PrivacySettings";
import { sessionQuery, useCan, useScope } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";
import { AiSettings } from "./AiSettings";
import { PlanAndUse } from "./PlanAndUse";
import { SellerSettings } from "./SellerSettings";
import { SupportRequests } from "./SupportRequests";

const schema = z.object({
  name: z.string().trim().min(2, "Enter a name").max(120, "Use a shorter name"),
  contact_email: email,
  country_code: z.string().regex(/^[A-Z]{2}$/, "Use the two-letter code, such as KE"),
  base_currency: z.string().regex(/^[A-Z]{3}$/, "Use the three-letter code, such as KES"),
  timezone: z.string().min(1, "Choose a time zone"),
  stock_costing: z.enum(["fifo", "weighted_average"]),
});
type Values = z.output<typeof schema>;
const FIELDS = ["name", "contact_email", "country_code", "base_currency", "timezone", "stock_costing"] as const;

const COSTING_HINT =
  "FIFO: the oldest goods are sold first, at their own cost. Weighted average: every unit on hand costs the same. " +
  "Agree this with your accountant: it cannot be changed once goods are in stock.";

const TABS = { organisation: "Organisation", plan: "Plan and use", privacy: "Privacy", support: "Support access" };
type Tab = keyof typeof TABS;

export default function SettingsPage() {
  const can = useCan();
  const scope = useScope();
  const show: Record<Tab, boolean> = {
    organisation: true,
    plan: can("subscription:read_own"),
    privacy: can("privacy:manage"),
    support: can("support:approve"),
  };
  const tabs = Object.fromEntries(Object.entries(TABS).filter(([k]) => show[k as Tab])) as Record<Tab, string>;
  const [tab, setTab] = useTab(tabs, "organisation");
  const query = useQuery({
    queryKey: scope("tenant"),
    queryFn: () => call(api.GET("/api/v1/tenants/current")),
  });
  return (
    <>
      <PageHeader title="Settings" />
      <Tabs label="Settings" tabs={tabs} current={tab} onChange={setTab} />
      {tab === "organisation" && (
        <>
          <QueryState query={query}>
            {query.data && <TenantForm key={query.data.version} tenant={query.data} />}
          </QueryState>
          {can("tax:manage") && <SellerSettings />}
          {can("ai:manage") && <AiSettings />}
        </>
      )}
      {tab === "plan" && <PlanAndUse />}
      {tab === "privacy" && <PrivacySettings />}
      {tab === "support" && <SupportRequests />}
    </>
  );
}

function TenantForm({ tenant }: { tenant: Schemas["TenantOut"] }) {
  const can = useCan();
  const editable = can("tenant:update");
  const client = useQueryClient();
  const scope = useScope();
  const form = useForm({
    resolver: zodResolver(schema),
    defaultValues: {
      name: tenant.name,
      contact_email: tenant.contact_email,
      country_code: tenant.country_code,
      base_currency: tenant.base_currency,
      timezone: tenant.timezone,
      stock_costing: tenant.stock_costing,
    },
    disabled: !editable,
  });
  const { errors, isDirty } = form.formState;
  const save = useMutation({
    mutationFn: (body: Values) =>
      call(api.PATCH("/api/v1/tenants/current", { body: { ...body, version: tenant.version } })),
    onSuccess: async (data) => {
      client.setQueryData(scope("tenant"), data);
      await client.invalidateQueries({ queryKey: sessionQuery.queryKey });
      toast.success("Settings saved");
    },
    onError: (e) => applyFieldErrors(e, FIELDS, form.setError),
  });
  return (
    <form noValidate className="grid max-w-lg gap-4" onSubmit={form.handleSubmit((v) => save.mutate(v))}>
      <Field label="Organisation name" error={errors.name?.message}>
        <Input {...form.register("name")} />
      </Field>
      <Field label="Contact email" error={errors.contact_email?.message}>
        <Input type="email" {...form.register("contact_email")} />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Country code" error={errors.country_code?.message}>
          <Input maxLength={2} {...form.register("country_code")} />
        </Field>
        <Field label="Base currency" error={errors.base_currency?.message}>
          <Input maxLength={3} {...form.register("base_currency")} />
        </Field>
      </div>
      <Field label="Time zone" hint="Dates and times are shown in this zone" error={errors.timezone?.message}>
        <Input list="timezones" {...form.register("timezone")} />
      </Field>
      <datalist id="timezones">
        {Intl.supportedValuesOf("timeZone").map((z) => (
          <option key={z} value={z} />
        ))}
      </datalist>
      <Field label="How stock is costed" hint={COSTING_HINT} error={errors.stock_costing?.message}>
        <Select {...form.register("stock_costing")}>
          <option value="fifo">First in, first out (FIFO)</option>
          <option value="weighted_average">Weighted average</option>
        </Select>
      </Field>
      <FormError error={save.error} />
      {editable && (
        <Button type="submit" className="justify-self-start" pending={save.isPending} disabled={!isDirty}>
          Save settings
        </Button>
      )}
    </form>
  );
}
