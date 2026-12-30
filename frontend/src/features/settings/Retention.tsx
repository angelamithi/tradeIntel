import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input } from "@/components/ui/form";
import { QueryState } from "@/components/ui/page";
import { useScope } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";

type Policy = Schemas["RetentionIn"];

const FIELDS = [
  ["contact_months", "People at customers", "months after the last activity, then deleted", 36],
  ["location_days", "Exact location of customers", "days, then rounded to about a kilometre", 180],
  ["photo_months", "Survey photos", "months, then deleted", 24],
  ["rejected_photo_days", "Photos of rejected surveys", "days after the rejection, then deleted", 180],
] as const;

export function Retention() {
  const scope = useScope();
  const query = useQuery({ queryKey: scope("retention"), queryFn: () => call(api.GET("/api/v1/privacy/retention")) });
  return (
    <section className="max-w-lg">
      <h2 className="text-lg">How long personal data is kept</h2>
      <p className="mt-1 mb-4 text-muted">Applied once a day. Prices and businesses are not personal data and stay.</p>
      <QueryState query={query}>{query.data && <Form key={query.data.version} policy={query.data} />}</QueryState>
    </section>
  );
}

function Form({ policy }: { policy: Policy }) {
  const client = useQueryClient();
  const scope = useScope();
  const [form, setForm] = useState(policy);
  const save = useMutation({
    mutationFn: () => call(api.PUT("/api/v1/privacy/retention", { body: form })),
    onSuccess: (data) => {
      client.setQueryData(scope("retention"), data);
      toast.success("Periods saved");
    },
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      {FIELDS.map(([name, label, hint, max]) => (
        <Field key={name} label={label} hint={`${hint}. At most ${max}.`}>
          <Input
            type="number"
            required
            min={1}
            max={max}
            value={form[name]}
            onChange={(e) => setForm((f) => ({ ...f, [name]: Number(e.target.value) }))}
          />
        </Field>
      ))}
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Save periods
      </Button>
    </form>
  );
}
