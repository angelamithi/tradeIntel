import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { toast } from "sonner";
import { ReasonDialog } from "@/components/ReasonDialog";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Textarea } from "@/components/ui/form";
import { PageHeader, QueryState, StatusBadge } from "@/components/ui/page";
import { formatDate } from "@/components/utils";
import { TenantAccount } from "./TenantAccount";
import { PlanForm } from "./PlanForm";
import { MODULES, type Module, size } from "./labels";
import { Row, Usage } from "./parts";
import { useScope } from "@/security/session";
import { useAction } from "@/services/action";
import { type Schemas, api, call } from "@/services/api";

type Tenant = Schemas["PlatformTenantOut"];
type Command = "suspend" | "activate" | "close";

const COMMANDS: Record<Command, { button: string; done: string; text: string; from: string[] }> = {
  activate: {
    button: "Activate",
    done: "Organisation activated",
    text: "Members can sign in to it and work normally.",
    from: ["trial", "suspended", "closed"],
  },
  suspend: {
    button: "Suspend",
    done: "Organisation suspended",
    text: "All members lose access straight away. Data is kept.",
    from: ["trial", "active"],
  },
  close: {
    button: "Close",
    done: "Organisation closed",
    text: "All members lose access. Owners can still take a copy of the records. They can be erased 90 days from now, and until then the organisation can be opened again.",
    from: ["trial", "active", "suspended"],
  },
};

export default function TenantPage() {
  const id = useParams().id ?? "";
  const scope = useScope();
  const query = useQuery({
    queryKey: scope("platform", "tenant", id),
    queryFn: () => call(api.GET("/api/v1/platform/tenants/{tenant_id}", { params: { path: { tenant_id: id } } })),
  });
  return (
    <>
      <Link to="/platform" className="mb-3 inline-block text-teal underline underline-offset-3">
        All organisations
      </Link>
      <QueryState query={query}>{query.data && <Detail tenant={query.data} />}</QueryState>
    </>
  );
}

function Detail({ tenant: t }: { tenant: Tenant }) {
  const [command, setCommand] = useState<Command>();
  const [editing, setEditing] = useState(false);
  const [renewing, setRenewing] = useState(false);
  const [ending, setEnding] = useState(false);
  const commands = t.closure_status === "erased" ? [] : (Object.keys(COMMANDS) as Command[]);
  const waitingForOwner = t.seats_used === 0 && (t.status === "trial" || t.status === "active");
  return (
    <>
      <PageHeader title={t.name} description="You can manage the account. The organisation's own data is not visible here." />
      <dl className="mb-6 max-w-2xl border-t">
        <Row label="Status">
          <StatusBadge status={t.status} /> {t.status_reason && <span className="ml-2">{t.status_reason}</span>}
        </Row>
        <Row label="Short name">{t.slug}</Row>
        <Row label="Contact">{t.contact_email}</Row>
        <Row label="Plan">{t.plan_code}</Row>
        <Row label="Seats">
          <Usage used={t.seats_used} limit={t.seat_limit} />
        </Row>
        <Row label="Files">
          <Usage used={t.storage_used_bytes} limit={t.storage_mb * 1024 * 1024} show={size} />
        </Row>
        <Row label="Assistant tokens this month">
          <Usage used={t.ai_tokens_used} limit={t.ai_monthly_tokens} />
        </Row>
        {t.modules_off.length > 0 && <Row label="Without">{t.modules_off.map((m) => MODULES[m as Module] ?? m).join(", ")}</Row>}
        {t.status === "trial" && t.trial_ends_at && <Row label="Trial ends">{formatDate(t.trial_ends_at)}</Row>}
        <Row label="Country and currency">
          {t.country_code}, {t.base_currency}
        </Row>
        <Row label="Created">{formatDate(t.created_at)}</Row>
      </dl>
      <div className="flex flex-wrap gap-3">
        {t.status !== "closed" && <Button onClick={() => setEditing(true)}>Change plan</Button>}
        {waitingForOwner && (
          <Button variant="secondary" onClick={() => setRenewing(true)}>
            Send owner invitation again
          </Button>
        )}
        {t.status !== "closed" && (
          <Button variant="secondary" onClick={() => setEnding(true)}>
            Sign everyone out
          </Button>
        )}
        {commands
          .filter((c) => COMMANDS[c].from.includes(t.status))
          .map((c) => (
            <Button key={c} variant="secondary" className={c === "close" ? "text-red" : ""} onClick={() => setCommand(c)}>
              {COMMANDS[c].button}
            </Button>
          ))}
      </div>
      <Dialog
        open={!!command}
        onOpenChange={() => setCommand(undefined)}
        title={command ? `${COMMANDS[command].button} ${t.name}?` : ""}
        description={command && COMMANDS[command].text}
      >
        {command && <CommandForm tenant={t} command={command} onDone={() => setCommand(undefined)} />}
      </Dialog>
      <Dialog
        open={renewing}
        onOpenChange={setRenewing}
        title="Send owner invitation again"
        description="The earlier link stops working. Correct the address if it was wrong."
      >
        <RenewForm tenant={t} onDone={() => setRenewing(false)} />
      </Dialog>
      <EndSessions tenant={t} open={ending} onClose={() => setEnding(false)} />
      <TenantAccount tenant={t} />
      <Dialog open={editing} onOpenChange={setEditing} title="Change plan">
        <PlanForm tenant={t} onDone={() => setEditing(false)} />
      </Dialog>
    </>
  );
}

function EndSessions({ tenant, open, onClose }: { tenant: Tenant; open: boolean; onClose: () => void }) {
  const end = useAction(
    (reason: string) =>
      call(
        api.POST("/api/v1/platform/tenants/{tenant_id}/end-sessions", {
          params: { path: { tenant_id: tenant.id } },
          body: { reason },
        }),
      ),
    "Its members have to sign in again",
    onClose,
    ["platform"],
  );
  return (
    <ReasonDialog
      open={open}
      onClose={onClose}
      title={`Sign everyone out of ${tenant.name}?`}
      description="Everyone who works there now has to sign in again. The organisation can see the reason."
      confirm="Sign everyone out"
      danger
      action={end}
    />
  );
}

function useSaved(onDone: () => void) {
  const client = useQueryClient();
  const scope = useScope();
  return async (message: string) => {
    await client.invalidateQueries({ queryKey: scope("platform") });
    toast.success(message);
    onDone();
  };
}

function CommandForm({ tenant, command, onDone }: { tenant: Tenant; command: Command; onDone: () => void }) {
  const [reason, setReason] = useState("");
  const saved = useSaved(onDone);
  const run = useMutation({
    mutationFn: () =>
      call(
        api.POST(`/api/v1/platform/tenants/{tenant_id}/${command}`, {
          params: { path: { tenant_id: tenant.id } },
          body: { reason },
        }),
      ),
    onSuccess: () => saved(COMMANDS[command].done),
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        run.mutate();
      }}
    >
      <Field label="Reason" hint="The organisation can see this in its activity log">
        <Textarea required minLength={3} maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} />
      </Field>
      <FormError error={run.error} />
      <Button type="submit" variant={command === "activate" ? "primary" : "danger"} pending={run.isPending}>
        {COMMANDS[command].button} organisation
      </Button>
    </form>
  );
}

function RenewForm({ tenant, onDone }: { tenant: Tenant; onDone: () => void }) {
  const [email, setEmail] = useState(tenant.contact_email);
  const saved = useSaved(onDone);
  const send = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/platform/tenants/{tenant_id}/renew-owner-invitation", {
          params: { path: { tenant_id: tenant.id } },
          body: { owner_email: email },
        }),
      ),
    onSuccess: () => saved("A new link is on its way"),
  });
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        send.mutate();
      }}
    >
      <Field label="Owner email">
        <Input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
      </Field>
      <FormError error={send.error} />
      <Button type="submit" pending={send.isPending}>
        Send invitation
      </Button>
    </form>
  );
}
