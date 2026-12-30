import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, Input, Select, Textarea } from "@/components/ui/form";
import { Badge, LoadMore, PageHeader, QueryState } from "@/components/ui/page";
import { formatDateTime } from "@/components/utils";
import { Form } from "@/features/finance/forms";
import { useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { usePaged } from "@/services/paged";
import { SWITCHES } from "./labels";

export default function IncidentsPage() {
  return (
    <>
      <PageHeader title="Incidents" description="For the moment when something goes wrong. Each step is recorded." />
      <Switches />
      <Announcements />
      <EndSessions />
    </>
  );
}

function Switches() {
  const scope = useScope();
  const [changing, setChanging] = useState<Schemas["SwitchOut"]>();
  const query = useQuery({
    queryKey: scope("platform", "switches"),
    queryFn: () => call(api.GET("/api/v1/platform/switches")),
  });
  const save = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/platform/switches/{name}", {
          params: { path: { name: changing?.name as "ai" } },
          body: { enabled: !changing?.enabled, reason },
        }),
      ),
    changing?.enabled ? "Stopped" : "Allowed again",
    () => setChanging(undefined),
    ["platform"],
  );
  const [name, off] = SWITCHES[changing?.name ?? ""] ?? ["", ""];
  return (
    <section className="max-w-2xl">
      <h2 className="mb-2 text-lg">Stop a feature for everyone</h2>
      <QueryState query={query}>
        <ul className="border-t">
          {query.data?.map((s) => {
            const label = SWITCHES[s.name]?.[0] ?? s.name;
            return (
              <li key={s.name} className="flex flex-wrap items-center justify-between gap-4 border-b py-3">
                <div>
                  <strong>{label}</strong> <Badge tone={s.enabled ? "good" : "bad"}>{s.enabled ? "Allowed" : "Stopped"}</Badge>
                  <p className="text-sm text-muted">
                    {s.reason}, {formatDateTime(s.changed_at)}
                  </p>
                </div>
                <Button
                  size="sm"
                  variant={s.enabled ? "danger" : "secondary"}
                  aria-label={`${s.enabled ? "Stop" : "Allow again"}: ${label}`}
                  onClick={() => setChanging(s)}
                >
                  {s.enabled ? "Stop" : "Allow again"}
                </Button>
              </li>
            );
          })}
        </ul>
      </QueryState>
      <ReasonDialog
        key={changing?.name}
        open={!!changing}
        onClose={() => setChanging(undefined)}
        title={changing?.enabled ? `Stop: ${name}` : `Allow again: ${name}`}
        description={changing?.enabled ? off : "Every organisation that uses it can go on."}
        confirm={changing?.enabled ? "Stop for everyone" : "Allow again"}
        danger={changing?.enabled}
        action={save}
      />
    </section>
  );
}

const SEVERITY = { info: ["Information", "plain"], warning: ["Warning", "warn"], incident: ["Disturbance", "bad"] } as const;

function Announcements() {
  const scope = useScope();
  const [adding, setAdding] = useState(false);
  const query = usePaged(scope("platform", "announcements"), (cursor) =>
    call(api.GET("/api/v1/platform/announcements", { params: { query: { cursor } } })),
  );
  const end = useAction(
    (id: string) =>
      call(api.POST("/api/v1/platform/announcements/{announcement_id}/end", { params: { path: { announcement_id: id } } })),
    "Message taken down",
    undefined,
    ["platform"],
  );
  const [now] = useState(Date.now);
  return (
    <section className="mt-10 max-w-2xl">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg">Messages to everyone</h2>
        <Button size="sm" onClick={() => setAdding(true)}>
          New message
        </Button>
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="No messages yet. One shows at the top of every page.">
        <ul className="border-t">
          {query.rows.map((a) => {
            const over = !!a.ends_at && new Date(a.ends_at).getTime() <= now;
            return (
              <li key={a.id} className="flex flex-wrap items-start justify-between gap-4 border-b py-3">
                <div className="min-w-0 flex-1">
                  <Badge tone={over ? "plain" : SEVERITY[a.severity][1]}>{over ? "Over" : SEVERITY[a.severity][0]}</Badge>
                  <p className="mt-1">{a.message}</p>
                  <p className="text-sm text-muted">
                    {formatDateTime(a.starts_at)}
                    {a.ends_at && ` to ${formatDateTime(a.ends_at)}`}
                  </p>
                </div>
                {!over && (
                  <Button size="sm" variant="secondary" pending={end.isPending && end.variables === a.id} onClick={() => end.mutate(a.id)}>
                    Take down
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
        <LoadMore query={query} />
      </QueryState>
      <Dialog open={adding} onOpenChange={setAdding} title="Message to everyone" description="Shows at the top of every page for all who are signed in.">
        <AnnouncementForm onDone={() => setAdding(false)} />
      </Dialog>
    </section>
  );
}

function AnnouncementForm({ onDone }: { onDone: () => void }) {
  const [severity, setSeverity] = useState<Schemas["AnnouncementIn"]["severity"]>("info");
  const [message, setMessage] = useState("");
  const [ends, setEnds] = useState("");
  const save = useAction(
    () =>
      call(
        api.POST("/api/v1/platform/announcements", {
          body: { severity, message, ends_at: ends ? new Date(ends).toISOString() : null },
        }),
      ),
    "Message published",
    onDone,
    ["platform"],
  );
  return (
    <Form action={save} submit="Publish message">
      <Field label="Kind">
        <Select value={severity} onChange={(e) => setSeverity(e.target.value as typeof severity)}>
          {Object.entries(SEVERITY).map(([k, [label]]) => (
            <option key={k} value={k}>
              {label}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Message" hint="Say what happens, whom it concerns and when it ends">
        <Textarea required minLength={5} maxLength={300} value={message} onChange={(e) => setMessage(e.target.value)} />
      </Field>
      <Field label="Shown until (optional)" hint="In your own time zone. Empty: until you take it down">
        <Input type="datetime-local" value={ends} onChange={(e) => setEnds(e.target.value)} />
      </Field>
    </Form>
  );
}

function EndSessions() {
  const [open, setOpen] = useState(false);
  const end = useAction(
    (reason: string) => call(api.POST("/api/v1/platform/end-all-sessions", { body: { reason } })),
    "Everyone else was signed out",
    () => setOpen(false),
    ["platform"],
  );
  return (
    <section className="mt-10 max-w-2xl border-t pt-5">
      <h2 className="text-lg">Sign everyone out</h2>
      <p className="mt-1 mb-3 max-w-prose text-muted">
        When sessions may have been stolen. Everyone but you has to sign in again. Surveys that were not sent stay on the telephones.
      </p>
      <Button variant="danger" onClick={() => setOpen(true)}>
        Sign everyone out
      </Button>
      <ReasonDialog open={open} onClose={() => setOpen(false)} title="Sign everyone out?" confirm="Sign everyone out" danger action={end} />
    </section>
  );
}
