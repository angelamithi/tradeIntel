import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Select, Textarea } from "@/components/ui/form";
import { Badge, LoadMore, QueryState } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { Form } from "@/features/finance/forms";
import { today } from "@/features/purchasing/labels";
import { Retention } from "@/features/settings/Retention";
import { useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";
import { usePaged } from "@/services/paged";
import { BASES, KINDS, LANGUAGES, WHERE } from "./labels";

type Request = Schemas["PrivacyRequestOut"];
type Kind = Schemas["PrivacyRequestIn"]["kind"];
type Activity = Schemas["ActivityOut"];
const KEYS = ["privacy-requests", "privacy-notices", "processing"];

export function PrivacySettings() {
  return (
    <div className="grid max-w-3xl gap-12">
      <Requests />
      <FindPerson />
      <Notices />
      <Processing />
      <Retention />
    </div>
  );
}

// --- Requests ---

function Requests() {
  const scope = useScope();
  const [adding, setAdding] = useState(false);
  const [closing, setClosing] = useState<Request>();
  const [all, setAll] = useState(false);
  const query = usePaged(scope("privacy-requests", all), (cursor) =>
    call(api.GET("/api/v1/privacy/requests", { params: { query: { cursor, open_only: !all } } })),
  );
  return (
    <section>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg">Requests of people about their data</h2>
        <Button size="sm" onClick={() => setAdding(true)}>
          New request
        </Button>
      </div>
      <p className="mb-3 max-w-prose text-muted">
        Write down each one, also when it came by telephone. The days to answer follow the Kenyan data protection rules of 2021. Have a lawyer
        confirm them for you.
      </p>
      <label className="mb-3 flex items-center gap-3">
        <input type="checkbox" className="size-5 accent-teal" checked={all} onChange={(e) => setAll(e.target.checked)} />
        Show closed ones too
      </label>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty={all ? "No requests yet." : "Nobody waits for an answer."}>
        <ul className="border-t">
          {query.rows.map((r) => (
            <li key={r.id} className="flex flex-wrap items-start justify-between gap-3 border-b py-3">
              <div className="min-w-0 flex-1">
                <strong>{r.number}</strong>{" "}
                <Badge tone={r.status === "open" ? (r.is_late ? "bad" : "warn") : "plain"}>
                  {r.status === "open" ? (r.is_late ? `Late since ${formatDate(r.due_on)}` : `Answer by ${formatDate(r.due_on)}`) : r.status === "done" ? "Done" : "Refused"}
                </Badge>
                <p>
                  {r.person ?? "Name removed after a year"}: {KINDS[r.kind][0].toLowerCase()}
                </p>
                <p className="text-sm text-muted">
                  {[r.contact, `received ${formatDate(r.received_on)}`, r.customer_name].filter(Boolean).join(", ")}
                </p>
                {r.details && <p className="text-sm">{r.details}</p>}
                {r.outcome && <p className="text-sm">Answer: {r.outcome}</p>}
                {r.status === "open" && <p className="mt-1 text-sm text-muted">{KINDS[r.kind][1]}</p>}
                {r.customer_id && r.status === "open" && (
                  <Link to={`/customers/${r.customer_id}`} className="text-sm text-teal underline underline-offset-3">
                    Open the customer
                  </Link>
                )}
              </div>
              {r.status === "open" && (
                <Button size="sm" variant="secondary" aria-label={`Close ${r.number}`} onClick={() => setClosing(r)}>
                  Close
                </Button>
              )}
            </li>
          ))}
        </ul>
        <LoadMore query={query} />
      </QueryState>
      <Dialog open={adding} onOpenChange={setAdding} title="New request">
        <RequestForm onDone={() => setAdding(false)} />
      </Dialog>
      <Dialog open={!!closing} onOpenChange={() => setClosing(undefined)} title={`Close ${closing?.number}`}>
        {closing && <CloseForm request={closing} onDone={() => setClosing(undefined)} />}
      </Dialog>
    </section>
  );
}

function RequestForm({ onDone }: { onDone: () => void }) {
  const [f, setF] = useState({ kind: "access" as Kind, person: "", contact: "", details: "", received_on: today() });
  const set = (patch: Partial<typeof f>) => setF((v) => ({ ...v, ...patch }));
  const save = useAction(() => call(api.POST("/api/v1/privacy/requests", { body: f })), "Request written down", onDone, KEYS);
  return (
    <Form action={save} submit="Write down">
      <Field label="What they want">
        <Select value={f.kind} onChange={(e) => set({ kind: e.target.value as Kind })}>
          {(Object.keys(KINDS) as Kind[]).map((k) => (
            <option key={k} value={k}>
              {KINDS[k][0]}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Name">
        <Input required minLength={2} maxLength={120} value={f.person} onChange={(e) => set({ person: e.target.value })} />
      </Field>
      <Field label="How to reach them">
        <Input required minLength={3} maxLength={200} value={f.contact} onChange={(e) => set({ contact: e.target.value })} />
      </Field>
      <Field label="Received on">
        <Input type="date" required max={today()} value={f.received_on} onChange={(e) => set({ received_on: e.target.value })} />
      </Field>
      <Field label="Details (optional)">
        <Textarea maxLength={1000} value={f.details} onChange={(e) => set({ details: e.target.value })} />
      </Field>
    </Form>
  );
}

function CloseForm({ request: r, onDone }: { request: Request; onDone: () => void }) {
  const [f, setF] = useState({ done: true, identity_note: "", outcome: "" });
  const save = useAction(
    () => call(api.POST("/api/v1/privacy/requests/{request_id}/close", { params: { path: { request_id: r.id } }, body: f })),
    "Request closed",
    onDone,
    KEYS,
  );
  return (
    <Form action={save} submit="Close request">
      <Field label="Result">
        <Select value={f.done ? "done" : "refused"} onChange={(e) => setF({ ...f, done: e.target.value === "done" })}>
          <option value="done">Done as they asked</option>
          <option value="refused">Refused, for a reason that the law allows</option>
        </Select>
      </Field>
      <Field label={f.done ? "How you checked who asked" : "How you checked who asked (optional)"} hint="So that nobody gets the data of another person">
        <Input required={f.done} minLength={f.done ? 3 : 0} maxLength={1000} value={f.identity_note} onChange={(e) => setF({ ...f, identity_note: e.target.value })} />
      </Field>
      <Field label="What you answered">
        <Textarea required minLength={3} maxLength={1000} value={f.outcome} onChange={(e) => setF({ ...f, outcome: e.target.value })} />
      </Field>
    </Form>
  );
}

// --- Finding a person ---

function FindPerson() {
  const [text, setText] = useState("");
  const find = useAction((q: string) => call(api.POST("/api/v1/privacy/find", { body: { text: q } })), "", undefined, []);
  const copy = useAction(
    (id: string) => call(api.POST("/api/v1/privacy/customers/{customer_id}/copy", { params: { path: { customer_id: id } } })),
    "File saved on this device",
    (data) => {
      const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
      const a = Object.assign(document.createElement("a"), { href: url, download: "personal-data.json" });
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
    },
    [],
  );
  return (
    <section>
      <h2 className="text-lg">Find a person</h2>
      <p className="mt-1 mb-3 max-w-prose text-muted">
        Looks for a name or telephone number in customers, suppliers, deliveries and requests. Notes of visits are not searched. That you looked
        is in the activity log, but not what for.
      </p>
      <form
        className="flex max-w-lg flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          find.mutate(text);
        }}
      >
        <div className="min-w-52 flex-1">
          <Field label="Name or number">
            <Input required minLength={3} maxLength={60} autoComplete="off" value={text} onChange={(e) => setText(e.target.value)} />
          </Field>
        </div>
        <Button type="submit" pending={find.isPending}>
          Find
        </Button>
      </form>
      <div className="mt-3">
        <FormError error={find.error ?? copy.error} />
      </div>
      <div role="status">
        {find.data?.length === 0 && <p className="rounded-md bg-mist px-4 py-3 text-muted">Nothing found.</p>}
        {!!find.data?.length && (
          <ul className="border-t">
            {find.data.map((f, i) => {
              const customer = f.where === "customer" || f.where === "customer_contact" || f.where === "invoice_details";
              const to = customer ? `/customers/${f.id}` : f.where === "supplier_contact" ? `/suppliers/${f.id}` : f.where === "delivery" ? `/deliveries/${f.id}` : "";
              return (
                <li key={`${f.where}${f.id}${i}`} className="flex flex-wrap items-center justify-between gap-3 border-b py-3">
                  <div>
                    <span className="text-sm text-muted">{WHERE[f.where]}</span>
                    <p>
                      {to ? (
                        <Link to={to} className="font-semibold text-teal underline underline-offset-3">
                          {f.name}
                        </Link>
                      ) : (
                        <strong>{f.name}</strong>
                      )}
                    </p>
                    <p className="text-sm">{f.detail}</p>
                  </div>
                  {customer && (
                    <Button size="sm" variant="secondary" pending={copy.isPending && copy.variables === f.id} onClick={() => copy.mutate(f.id)}>
                      Copy for the person
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </section>
  );
}

// --- Notices ---

function Notices() {
  const scope = useScope();
  const query = useQuery({ queryKey: scope("privacy-notices"), queryFn: () => call(api.GET("/api/v1/privacy/notices")) });
  return (
    <section>
      <h2 className="text-lg">What people are told</h2>
      <p className="mt-1 mb-3 max-w-prose text-muted">
        Shown next to the place where names and numbers are entered, also without a connection. Say who you are, what for, how long, and how to
        have it deleted.
      </p>
      <QueryState query={query}>
        <div className="grid gap-6">
          {(Object.keys(LANGUAGES) as (keyof typeof LANGUAGES)[]).map((l) => {
            const now = query.data?.find((n) => n.language === l);
            return <NoticeForm key={`${l}${now?.version ?? 0}`} language={l} now={now} />;
          })}
        </div>
      </QueryState>
    </section>
  );
}

function NoticeForm({ language, now }: { language: Schemas["NoticeIn"]["language"]; now?: Schemas["PrivacyNoticeOut"] }) {
  const [text, setText] = useState(now?.text ?? "");
  const save = useAction(() => call(api.POST("/api/v1/privacy/notices", { body: { language, text } })), "Notice published", undefined, KEYS);
  return (
    <form
      className="grid gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate(undefined);
      }}
    >
      <Field
        label={LANGUAGES[language]}
        hint={now ? `Version ${now.version}, since ${formatDate(now.published_at)}. Earlier versions are kept.` : "None yet"}
      >
        <Textarea required minLength={40} maxLength={3000} rows={5} lang={language} value={text} onChange={(e) => setText(e.target.value)} />
      </Field>
      <FormError error={save.error} />
      <Button type="submit" size="sm" className="justify-self-start" pending={save.isPending} disabled={text.trim() === (now?.text ?? "")}>
        Publish {LANGUAGES[language]}
      </Button>
    </form>
  );
}

// --- Record of processing ---

function Processing() {
  const scope = useScope();
  const [editing, setEditing] = useState<Activity | "new">();
  const query = useQuery({ queryKey: scope("processing"), queryFn: () => call(api.GET("/api/v1/privacy/processing")) });
  return (
    <section>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-lg">What you do with personal data</h2>
        <Button size="sm" onClick={() => setEditing("new")}>
          New entry
        </Button>
      </div>
      <p className="mb-3 max-w-prose text-muted">The record that the Data Commissioner may ask for. Look through it once a year.</p>
      <QueryState query={query} isEmpty={query.data?.length === 0} empty="Nothing written down yet.">
        <ul className="border-t">
          {query.data?.map((a) => (
            <li key={a.id} className="flex flex-wrap items-start justify-between gap-3 border-b py-3">
              <div className="min-w-0 flex-1">
                <strong>{a.name}</strong> {!a.is_active && <Badge>Ended</Badge>}
                <p>{a.purpose}</p>
                <p className="text-sm text-muted">
                  {BASES[a.basis]}. {a.people}: {a.data}. Kept for {a.kept_for}.{a.recipients && ` Given to: ${a.recipients}.`}
                  {a.abroad && ` Abroad: ${a.abroad}.`} {a.reviewed_on ? `Looked through on ${formatDate(a.reviewed_on)}.` : "Never looked through."}
                </p>
              </div>
              <Button size="sm" variant="secondary" aria-label={`Change ${a.name}`} onClick={() => setEditing(a)}>
                Change
              </Button>
            </li>
          ))}
        </ul>
      </QueryState>
      <Dialog open={!!editing} onOpenChange={() => setEditing(undefined)} title={editing === "new" ? "New entry" : "Change entry"}>
        {editing && <ActivityForm activity={editing === "new" ? undefined : editing} onDone={() => setEditing(undefined)} />}
      </Dialog>
    </section>
  );
}

function ActivityForm({ activity: a, onDone }: { activity?: Activity; onDone: () => void }) {
  const [f, setF] = useState({
    name: a?.name ?? "",
    purpose: a?.purpose ?? "",
    basis: (a?.basis ?? "legitimate_interests") as Schemas["ActivityIn"]["basis"],
    people: a?.people ?? "",
    data: a?.data ?? "",
    recipients: a?.recipients ?? "",
    kept_for: a?.kept_for ?? "",
    abroad: a?.abroad ?? "",
    reviewed_on: a?.reviewed_on ?? "",
  });
  const [active, setActive] = useState(a?.is_active ?? true);
  const set = (patch: Partial<typeof f>) => setF((v) => ({ ...v, ...patch }));
  const save = useAction(
    () => {
      const body = { ...f, reviewed_on: f.reviewed_on || null };
      return a
        ? call(
            api.PUT("/api/v1/privacy/processing/{activity_id}", {
              params: { path: { activity_id: a.id } },
              body: { ...body, version: a.version, is_active: active },
            }),
          )
        : call(api.POST("/api/v1/privacy/processing", { body }));
    },
    "Entry saved",
    onDone,
    KEYS,
  );
  const text = (key: "name" | "purpose" | "people" | "data" | "kept_for", label: string, hint?: string) => (
    <Field label={label} hint={hint}>
      <Input required minLength={key === "name" || key === "kept_for" ? 2 : 3} maxLength={key === "name" ? 120 : key === "kept_for" ? 200 : 1000} value={f[key]} onChange={(e) => set({ [key]: e.target.value })} />
    </Field>
  );
  return (
    <Form action={save} submit="Save entry">
      {text("name", "Name", "Such as: Visits to shops")}
      {text("purpose", "What for")}
      <Field label="Why it is allowed" hint="Ask a lawyer if you are not sure">
        <Select value={f.basis} onChange={(e) => set({ basis: e.target.value as typeof f.basis })}>
          {Object.entries(BASES).map(([k, label]) => (
            <option key={k} value={k}>
              {label}
            </option>
          ))}
        </Select>
      </Field>
      {text("people", "Whose data")}
      {text("data", "Which data")}
      {text("kept_for", "Kept for how long")}
      <Field label="Given to (optional)">
        <Input maxLength={1000} value={f.recipients} onChange={(e) => set({ recipients: e.target.value })} />
      </Field>
      <Field label="Sent abroad (optional)" hint="Where to, and what protects it there">
        <Input maxLength={1000} value={f.abroad} onChange={(e) => set({ abroad: e.target.value })} />
      </Field>
      <Field label="Looked through on (optional)">
        <Input type="date" value={f.reviewed_on} onChange={(e) => set({ reviewed_on: e.target.value })} />
      </Field>
      {a && (
        <label className="flex items-center gap-3">
          <input type="checkbox" className="size-5 accent-teal" checked={active} onChange={(e) => setActive(e.target.checked)} />
          We still do this
        </label>
      )}
    </Form>
  );
}
