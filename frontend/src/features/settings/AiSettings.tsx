import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Field, FormError, Input } from "@/components/ui/form";
import { QueryState } from "@/components/ui/page";
import { useScope } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";

type Settings = Schemas["AiSettingsOut"];

export function AiSettings() {
  const scope = useScope();
  const query = useQuery({ queryKey: scope("ai", "settings"), queryFn: () => call(api.GET("/api/v1/ai/settings")) });
  return (
    <section className="mt-12 max-w-lg" aria-labelledby="assistant-settings">
      <h2 id="assistant-settings" className="text-lg">
        Assistant
      </h2>
      <p className="mt-1 mb-4 text-muted">Answers questions from your records. It is off until you turn it on.</p>
      <QueryState query={query}>{query.data && <Form key={query.data.version} settings={query.data} />}</QueryState>
    </section>
  );
}

function Form({ settings }: { settings: Settings }) {
  const client = useQueryClient();
  const scope = useScope();
  const [form, setForm] = useState({
    enabled: settings.enabled,
    share_remarks: settings.share_remarks,
    limit: String(settings.monthly_token_limit),
  });
  const [read, setRead] = useState(settings.enabled);
  const save = useMutation({
    mutationFn: () =>
      call(
        api.PUT("/api/v1/ai/settings", {
          body: {
            version: settings.version,
            enabled: form.enabled,
            share_remarks: form.share_remarks,
            monthly_token_limit: Number(form.limit),
            acknowledged: form.enabled && read,
          },
        }),
      ),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: scope("ai") });
      toast.success("Assistant settings saved");
    },
  });
  const check = "mt-0.5 size-5 shrink-0 accent-teal";
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <label className="flex gap-3">
        <input type="checkbox" className={check} checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />
        Use the assistant in this organisation
      </label>
      {form.enabled && (
        <>
          <label className="flex gap-3 rounded-md bg-mist p-4">
            <input type="checkbox" required className={check} checked={read} onChange={(e) => setRead(e.target.checked)} />
            <span>
              I understand that questions, product names, prices, costs and survey totals are sent to an AI provider outside this server,
              possibly in another country. Names of suppliers, customers and people are not sent, unless someone types them into a
              question.
            </span>
          </label>
          <label className="flex gap-3">
            <input
              type="checkbox"
              className={check}
              checked={form.share_remarks}
              onChange={(e) => setForm({ ...form, share_remarks: e.target.checked })}
            />
            <span>
              Also send what buyers said in surveys
              <span className="block text-sm text-muted">
                Phone numbers and addresses are removed, but a name inside a sentence can slip through.
              </span>
            </span>
          </label>
          <Field label="Monthly limit in tokens" hint={`A question needs a few thousand and sets aside 30,000 while it runs. At most ${settings.ceiling.toLocaleString("en-GB")}.`}>
            <Input type="number" required min={0} max={settings.ceiling} step={1000} value={form.limit} onChange={(e) => setForm({ ...form, limit: e.target.value })} />
          </Field>
        </>
      )}
      <FormError error={save.error} />
      <Button type="submit" className="justify-self-start" pending={save.isPending}>
        Save assistant settings
      </Button>
    </form>
  );
}
