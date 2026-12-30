import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Navigate } from "react-router";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Textarea } from "@/components/ui/form";
import { Badge, PageHeader, QueryState } from "@/components/ui/page";
import { formatDate, formatDateTime } from "@/components/utils";
import { Form } from "@/features/finance/forms";
import { count, size } from "@/features/platform/labels";
import { isNative } from "@/native/platform";
import { useMe, useResetSession, useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";

/** Also for an organisation that is suspended or closed. Then it is the only page that still works. */
export default function LeavingPage() {
  const me = useMe();
  const scope = useScope();
  const allowed = me.active_tenant ? me.active_tenant.permissions.includes("tenant:export") : !!me.can_leave;
  const query = useQuery({
    queryKey: scope("leaving"),
    queryFn: () => call(api.GET("/api/v1/leaving")),
    enabled: allowed,
  });
  if (!allowed) return <Navigate to="/" replace />;
  return (
    <>
      <PageHeader title="Your records" description={query.data ? `Everything that was recorded in ${query.data.name}.` : undefined} />
      <Exports />
      <QueryState query={query}>{query.data && <Closing state={query.data} />}</QueryState>
    </>
  );
}

const STATUS = {
  queued: ["Waiting", "warn"],
  running: ["Being made", "warn"],
  ready: ["Ready", "good"],
  failed: ["Failed", "bad"],
  removed: ["Removed", "plain"],
} as const;

function Exports() {
  const scope = useScope();
  const [files, setFiles] = useState(true);
  const [asking, setAsking] = useState(false);
  const [password, setPassword] = useState("");
  const query = useQuery({
    queryKey: scope("leaving-exports"),
    queryFn: () => call(api.GET("/api/v1/leaving/exports")),
    refetchInterval: (q) => (q.state.data?.some((e) => e.status === "queued" || e.status === "running") ? 4000 : false),
  });
  const start = useAction(
    () => call(api.POST("/api/v1/leaving/exports", { body: { with_files: files, password } })),
    "The copy is being made. You get a mail when it is ready.",
    () => {
      setAsking(false);
      setPassword("");
    },
    ["leaving-exports"],
  );
  // The browser saves the file itself, because it can be larger than the memory of a page.
  const save = useAction(
    async (id: string) => {
      await call(api.GET("/api/v1/auth/me"));
      window.location.assign(`/api/v1/leaving/exports/${id}/content`);
    },
    "",
    undefined,
    [],
  );
  const busy = query.data?.some((e) => e.status === "queued" || e.status === "running");
  return (
    <section className="max-w-2xl">
      <h2 className="text-lg">Take a copy</h2>
      <p className="mt-1 mb-4 max-w-prose text-muted">
        One ZIP file with every record, as tables for a spreadsheet and as JSON, with photos and files. It can be downloaded for 7 days. It holds
        prices and personal data, so keep it safe.
      </p>
      <Button disabled={busy} onClick={() => setAsking(true)}>
        Make a copy
      </Button>
      <div className="mt-5">
        <QueryState query={query} isEmpty={query.data?.length === 0} empty="No copies yet.">
          <ul className="border-t">
            {query.data?.map((e) => (
              <li key={e.id} className="flex flex-wrap items-center justify-between gap-3 border-b py-3">
                <div>
                  {formatDateTime(e.created_at)} <Badge tone={STATUS[e.status][1]}>{STATUS[e.status][0]}</Badge>
                  <p className="text-sm text-muted">
                    {e.status === "ready" &&
                      `${count(e.rows ?? 0)} records, ${size(e.byte_size ?? 0)}, until ${e.expires_at ? formatDate(e.expires_at) : ""}`}
                    {e.status === "failed" && (e.problem === "too_large" ? "Too large. Try it without photos and files." : "Try again. If it fails again, tell support.")}
                    {!e.with_files && e.status !== "failed" && " Without photos and files."}
                  </p>
                </div>
                {e.status === "ready" &&
                  (isNative ? (
                    <span className="text-sm text-muted">Download it on a computer</span>
                  ) : (
                    <Button size="sm" pending={save.isPending && save.variables === e.id} onClick={() => save.mutate(e.id)}>
                      Download
                    </Button>
                  ))}
              </li>
            ))}
          </ul>
        </QueryState>
      </div>
      <FormError error={save.error} />
      <Dialog open={asking} onOpenChange={setAsking} title="Make a copy of all records" description="At most 3 a day. That you took it is in the activity log.">
        <Form action={start} submit="Make the copy">
          <label className="flex items-center gap-3">
            <input type="checkbox" className="size-5 accent-teal" checked={files} onChange={(e) => setFiles(e.target.checked)} />
            With photos and files
          </label>
          <Field label="Your password" hint="So that nobody else can take it from an open screen">
            <Input type="password" required autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
          </Field>
        </Form>
      </Dialog>
    </section>
  );
}

function Closing({ state: s }: { state: Schemas["LeavingOut"] }) {
  const reset = useResetSession();
  const [open, setOpen] = useState(false);
  const c = s.closure?.status === "withdrawn" ? null : s.closure;
  const stop = useAction(() => call(api.POST("/api/v1/leaving/withdraw")), "The organisation stays", undefined, ["leaving"]);
  if (!s.can_close && !c) return null;
  return (
    <section className="mt-12 max-w-2xl border-t pt-5">
      <h2 className="text-lg">Close the organisation</h2>
      {c?.status === "requested" ? (
        <div className="mt-3 rounded-md bg-amber-tint px-4 py-3">
          <p>
            <strong>It closes on {formatDate(c.closes_at)}.</strong> Until then everybody can work. The records can be erased from{" "}
            {formatDate(c.erase_after)} on.
          </p>
          {s.can_close && (
            <Button size="sm" className="mt-3" pending={stop.isPending} onClick={() => stop.mutate(undefined)}>
              Do not close
            </Button>
          )}
          <FormError error={stop.error} />
        </div>
      ) : c?.status === "closed" ? (
        <p className="mt-2 max-w-prose">
          It is closed. {c.hold_reason ? "The records are kept for now." : `The records can be erased from ${formatDate(c.erase_after)} on.`} To
          open it again, contact TradeIntel before that.
        </p>
      ) : (
        <>
          <p className="mt-1 mb-3 max-w-prose text-muted">
            It closes {s.closing_days} days after you ask, and you can change your mind until then. {s.erasing_days} days later the records are
            erased for good. Books and invoices have to be kept for years by law: take a copy first.
          </p>
          <Button variant="danger" onClick={() => setOpen(true)}>
            Close the organisation
          </Button>
        </>
      )}
      <Dialog open={open} onOpenChange={setOpen} title="Close the organisation?" description="All owners get a mail about it.">
        <CloseForm
          name={s.name}
          onDone={async () => {
            setOpen(false);
            await reset();
          }}
        />
      </Dialog>
    </section>
  );
}

function CloseForm({ name, onDone }: { name: string; onDone: () => void }) {
  const [f, setF] = useState({ name: "", reason: "", password: "" });
  const close = useAction(() => call(api.POST("/api/v1/leaving/close", { body: f })), "Closing was requested", onDone, ["leaving"]);
  return (
    <Form action={close} submit="Ask to close it">
      <Field label="Name of the organisation" hint={`Type: ${name}`}>
        <Input required autoComplete="off" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} />
      </Field>
      <Field label="Reason">
        <Textarea required minLength={3} maxLength={500} value={f.reason} onChange={(e) => setF({ ...f, reason: e.target.value })} />
      </Field>
      <Field label="Your password">
        <Input type="password" required autoComplete="current-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} />
      </Field>
    </Form>
  );
}
