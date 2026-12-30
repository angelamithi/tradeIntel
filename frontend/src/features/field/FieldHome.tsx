import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ClipboardPlus, RefreshCw } from "lucide-react";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input } from "@/components/ui/form";
import { Badge, PageHeader, QueryState, StatusBadge } from "@/components/ui/page";
import { formatDate, formatDateTime } from "@/components/utils";
import { draftTitle, newDraft } from "@/offline/draft";
import { useField } from "@/offline/FieldContext";
import { DRAFT_DAYS, getStore } from "@/offline/store";
import type { Draft } from "@/offline/types";
import { sessionQuery, useScope } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";
import { errorMessage } from "@/services/errors";

export default function FieldHome() {
  const field = useField();
  const navigate = useNavigate();
  const signedIn = !!useQuery(sessionQuery).data;

  async function start() {
    const draft = newDraft(field.profile, field.data?.base_currency ?? field.profile.baseCurrency);
    await (await getStore()).saveDraft(draft);
    await navigate(`/field/surveys/${draft.id}`);
  }
  return (
    <>
      <PageHeader
        title="Surveys"
        description={`Recording as ${field.profile.userName}`}
        action={
          <Button onClick={start}>
            <ClipboardPlus /> New survey
          </Button>
        }
      />
      <div className="grid max-w-3xl gap-9">
        <OnDevice />
        {signedIn && field.online && <Online />}
      </div>
    </>
  );
}

const DRAFT_LABEL = { draft: "Not finished", ready: "Waiting to be sent", failed: "Needs attention" } as const;
const DRAFT_TONE = { draft: "plain", ready: "warn", failed: "bad" } as const;

function OnDevice() {
  const { drafts, online, syncing, last, sync, data } = useField();
  const waiting = drafts?.filter((d) => d.status === "ready").length ?? 0;
  const state = syncing
    ? "Sending"
    : !online || last?.stopped === "offline"
      ? "No connection. You can keep recording, and surveys are sent when the connection returns."
      : last?.stopped === "denied"
        ? "The server did not accept this sign-in. Your surveys are kept. Sign in again or ask your supervisor."
        : last?.stopped === "busy"
          ? "The server is busy. Sending continues in a minute."
          : waiting
            ? `${waiting} waiting to be sent`
            : "Everything finished has been sent";
  return (
    <section>
      <h2 className="mb-2 text-lg">On this device</h2>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <p role="status" className="max-w-[55ch] text-muted">
          {state}
        </p>
        <Button variant="secondary" size="sm" pending={syncing} onClick={() => sync(true)}>
          <RefreshCw /> Send now
        </Button>
      </div>
      {drafts && drafts.length > 0 ? (
        <ul className="border-t">
          {drafts.map((d) => (
            <DraftRow key={d.id} draft={d} />
          ))}
        </ul>
      ) : (
        <p className="rounded-md bg-mist px-5 py-6 text-muted">No unsent surveys. Start one with New survey.</p>
      )}
      <p className="mt-3 text-sm text-muted">
        {data
          ? `Products and businesses were updated ${formatDateTime(data.generated_at)}. `
          : "Open this page once with a connection to load products and businesses. "}
        Unsent surveys are deleted {DRAFT_DAYS} days after the last change.
      </p>
    </section>
  );
}

function DraftRow({ draft }: { draft: Draft }) {
  return (
    <li className="border-b py-3">
      <Link to={`/field/surveys/${draft.id}`} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
        <span className="font-semibold text-teal underline underline-offset-3">{draftTitle(draft.data)}</span>
        <Badge tone={DRAFT_TONE[draft.status]}>{DRAFT_LABEL[draft.status]}</Badge>
      </Link>
      <p className="text-sm text-muted">Visited {formatDateTime(draft.data.visited_at)}</p>
      {draft.status === "failed" && <p className="mt-1 text-red">{draft.error}</p>}
    </li>
  );
}

function Online() {
  const scope = useScope();
  const sent = useQuery({
    queryKey: scope("surveys", "mine"),
    queryFn: () => call(api.GET("/api/v1/surveys", { params: { query: { mine: true, limit: 20 } } })),
  });
  const followUps = useQuery({
    queryKey: scope("follow-ups"),
    queryFn: () => call(api.GET("/api/v1/follow-ups")),
  });
  const rows = sent.data?.items ?? [];
  // Rejected ones first: they are the ones that need something from the marketer.
  const ordered = [...rows.filter((s) => s.status === "rejected"), ...rows.filter((s) => s.status !== "rejected")];
  return (
    <>
      <section>
        <h2 className="mb-2 text-lg">Sent by you</h2>
        <QueryState query={sent} isEmpty={rows.length === 0} empty="Nothing sent yet.">
          <ul className="border-t">
            {ordered.map((s) => (
              <li key={s.id} className="border-b py-3">
                <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
                  <Link to={`/research/${s.id}`} className="font-semibold text-teal underline underline-offset-3">
                    {s.customer_name}
                  </Link>
                  <StatusBadge status={s.status} />
                </div>
                <p className="text-sm text-muted">
                  {s.town}, visited {formatDate(s.visited_at)}, {s.product_count}{" "}
                  {s.product_count === 1 ? "product" : "products"}
                </p>
                {s.rejection_reason && <p className="mt-1">To correct: {s.rejection_reason}</p>}
              </li>
            ))}
          </ul>
        </QueryState>
      </section>
      <section>
        <h2 className="mb-2 text-lg">Follow-ups</h2>
        <QueryState query={followUps} isEmpty={followUps.data?.length === 0} empty="No open follow-ups.">
          <ul className="border-t">
            {followUps.data?.map((f) => (
              <FollowUpRow key={f.id} item={f} />
            ))}
          </ul>
        </QueryState>
      </section>
    </>
  );
}

function FollowUpRow({ item }: { item: Schemas["FollowUpOut"] }) {
  const [open, setOpen] = useState(false);
  const [outcome, setOutcome] = useState("");
  const [error, setError] = useState<unknown>();
  const client = useQueryClient();
  const scope = useScope();
  const late = item.due_on < new Date().toISOString().slice(0, 10);
  return (
    <li className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b py-3">
      <div>
        <p className="font-semibold">{item.customer_name}</p>
        <p className="text-sm text-muted">
          Due {formatDate(item.due_on)} {late && <Badge tone="bad">Late</Badge>}
        </p>
        {item.note && <p>{item.note}</p>}
      </div>
      <Button variant="link" onClick={() => setOpen(true)} aria-label={`Finish follow-up with ${item.customer_name}`}>
        Finish
      </Button>
      <Dialog open={open} onOpenChange={setOpen} title={`Follow-up with ${item.customer_name}`}>
        <form
          className="grid gap-4"
          onSubmit={async (e) => {
            e.preventDefault();
            try {
              await call(
                api.POST("/api/v1/follow-ups/{follow_up_id}/finish", {
                  params: { path: { follow_up_id: item.id } },
                  body: { outcome },
                }),
              );
              toast.success("Follow-up finished");
              await client.invalidateQueries({ queryKey: scope("follow-ups") });
            } catch (err) {
              setError(err);
              toast.error(errorMessage(err));
            }
          }}
        >
          <Field label="What came out of it?">
            <Input required minLength={2} maxLength={500} value={outcome} onChange={(e) => setOutcome(e.target.value)} />
          </Field>
          <FormError error={error} />
          <Button type="submit">Finish follow-up</Button>
        </form>
      </Dialog>
    </li>
  );
}
