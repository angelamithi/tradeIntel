import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input } from "@/components/ui/form";
import { DataTable, LoadMore, QueryState, StatusBadge } from "@/components/ui/page";
import { formatDateTime } from "@/components/utils";
import { useCan, useScope, useTenant } from "@/security/session";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { ApiError, errorMessage } from "@/services/errors";
import { usePaged } from "@/services/paged";
import { RoleNames } from "./Members";
import { type Assignment, RolePicker, rolesComplete } from "./RolePicker";

type Invitation = Schemas["InvitationOut"];

type Made = Schemas["TemporaryPasswordOut"];

export function AddPeople() {
  const [open, setOpen] = useState<"by-hand" | "email">();
  const [made, setMade] = useState<Made>();
  const close = () => {
    setOpen(undefined);
    setMade(undefined);
  };
  return (
    <div className="flex flex-wrap gap-3">
      <Button onClick={() => setOpen("by-hand")}>Add person</Button>
      <Button variant="secondary" onClick={() => setOpen("email")}>
        Invite someone
      </Button>
      <Dialog
        open={open === "by-hand"}
        onOpenChange={close}
        title={made ? "Person added" : "Add person"}
        description={made ? undefined : "You get a temporary password to pass on. No email is sent."}
      >
        {made ? <TemporaryPassword made={made} onDone={close} /> : <PersonForm byHand onMade={setMade} onDone={close} />}
      </Dialog>
      <Dialog
        open={open === "email"}
        onOpenChange={close}
        title="Invite someone"
        description="They get an email with a link that works for 72 hours."
      >
        <PersonForm onDone={close} />
      </Dialog>
    </div>
  );
}

function TemporaryPassword({ made, onDone }: { made: Made; onDone: () => void }) {
  const { timezone, name } = useTenant();
  const { email, expires_at } = made.invitation;
  const until = formatDateTime(expires_at, timezone);
  const text = [
    `${name} on TradeIntel`,
    `Address: ${window.location.origin}/login`,
    `Email: ${email}`,
    `Temporary password: ${made.temporary_password}`,
    `Works once, until ${until}. You then choose your own password.`,
  ].join("\n");
  return (
    <div className="grid gap-4">
      <p>
        Pass this on to them yourself. <strong>It is shown only now.</strong> They sign in with it once and choose their
        own password, which nobody else sees.
      </p>
      <dl className="grid gap-3 rounded-md border bg-mist p-4">
        <div>
          <dt className="text-sm text-muted">Email</dt>
          <dd className="font-medium break-all">{email}</dd>
        </div>
        <div>
          <dt className="text-sm text-muted">Temporary password</dt>
          <dd className="font-mono text-lg break-all">{made.temporary_password}</dd>
        </div>
        <div>
          <dt className="text-sm text-muted">Works until</dt>
          <dd>{until}</dd>
        </div>
      </dl>
      <div className="flex flex-wrap gap-3">
        <Button
          onClick={() =>
            navigator.clipboard.writeText(text).then(
              () => toast.success("Copied"),
              () => toast.error("Copying is not allowed here. Select the text instead."),
            )
          }
        >
          Copy to send
        </Button>
        <Button variant="secondary" onClick={onDone}>
          Done
        </Button>
      </div>
    </div>
  );
}

function PersonForm({ byHand, onMade, onDone }: { byHand?: boolean; onMade?: (m: Made) => void; onDone: () => void }) {
  const client = useQueryClient();
  const scope = useScope();
  const [email, setEmail] = useState("");
  const [roles, setRoles] = useState<Assignment[]>([{ role_id: "", scope_type: "tenant", branch_id: null }]);
  const [key, setKey] = useState(newIdempotencyKey);
  const save = useMutation({
    mutationFn: async () => {
      const body = { email, roles };
      if (byHand) return call(api.POST("/api/v1/invitations/by-hand", { body }));
      await call(api.POST("/api/v1/invitations", { params: { header: { "Idempotency-Key": key } }, body }));
    },
    onSuccess: async (made) => {
      await client.invalidateQueries({ queryKey: scope("invitations") });
      if (made) return onMade?.(made);
      toast.success(`Invitation for ${email} is on its way`);
      onDone();
    },
    // After an answer from the server, a corrected form is a new action. After a lost connection, a retry is
    // the same action and must keep its key.
    onError: (e) => e instanceof ApiError && setKey(newIdempotencyKey()),
  });
  const emailError = save.error instanceof ApiError && save.error.fields.find((f) => f.field === "email");
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <Field label="Email" error={emailError ? "Enter a valid email address" : undefined}>
        <Input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
      </Field>
      <RolePicker value={roles} onChange={setRoles} />
      {!emailError && <FormError error={save.error} />}
      <Button type="submit" pending={save.isPending} disabled={!rolesComplete(roles)}>
        {byHand ? "Add person" : "Send invitation"}
      </Button>
    </form>
  );
}

export function InvitationsPanel() {
  const scope = useScope();
  const can = useCan();
  const { timezone } = useTenant();
  const client = useQueryClient();
  const query = usePaged(scope("invitations", "all"), (cursor) =>
    call(api.GET("/api/v1/invitations", { params: { query: { cursor } } })),
  );
  const [made, setMade] = useState<Made>();
  const renew = useMutation({
    mutationFn: (id: string) =>
      call(api.POST("/api/v1/invitations/{invitation_id}/temporary-password", { params: { path: { invitation_id: id } } })),
    onSuccess: async (m) => {
      setMade(m);
      await client.invalidateQueries({ queryKey: scope("invitations") });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const act = useMutation({
    mutationFn: async ({ id, command }: { id: string; command: "resend" | "revoke" }) => {
      const params = { path: { invitation_id: id } };
      if (command === "resend") await call(api.POST("/api/v1/invitations/{invitation_id}/resend", { params }));
      else await call(api.POST("/api/v1/invitations/{invitation_id}/revoke", { params }));
    },
    onSuccess: async (_, { command }) => {
      await client.invalidateQueries({ queryKey: scope("invitations") });
      toast.success(command === "resend" ? "A new link is on its way" : "Invitation revoked");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const open = (i: Invitation) => i.status === "pending" || i.status === "expired";
  return (
    <QueryState query={query} isEmpty={query.rows.length === 0} empty="Nobody is waiting to join. Add a person to start.">
      <DataTable
        caption="Invitations"
        rows={query.rows}
        rowKey={(i) => i.id}
        columns={[
          { header: "Email", cell: (i) => <strong className="break-all">{i.email}</strong> },
          { header: "Roles", cell: (i) => <RoleNames roles={i.roles} /> },
          { header: "Status", cell: (i) => <StatusBadge status={i.status} /> },
          { header: "How", cell: (i) => (i.by_hand ? "Temporary password" : "Email") },
          { header: "Works until", cell: (i) => (open(i) ? formatDateTime(i.expires_at, timezone) : "") },
          {
            header: "Actions",
            cell: (i) =>
              open(i) && (
                <span className="inline-flex flex-wrap gap-4">
                  {can("invitation:create") && (
                    <Button
                      variant="link"
                      disabled={renew.isPending}
                      aria-label={`New temporary password for ${i.email}`}
                      onClick={() => renew.mutate(i.id)}
                    >
                      New temporary password
                    </Button>
                  )}
                  {can("invitation:create") && !i.by_hand && (
                    <Button
                      variant="link"
                      disabled={act.isPending}
                      aria-label={`Send a new link to ${i.email}`}
                      onClick={() => act.mutate({ id: i.id, command: "resend" })}
                    >
                      Send again
                    </Button>
                  )}
                  {can("invitation:void") && (
                    <Button
                      variant="link"
                      className="text-red hover:text-red"
                      disabled={act.isPending}
                      aria-label={`Revoke the invitation for ${i.email}`}
                      onClick={() => act.mutate({ id: i.id, command: "revoke" })}
                    >
                      Revoke
                    </Button>
                  )}
                </span>
              ),
          },
        ]}
      />
      <Dialog open={!!made} onOpenChange={() => setMade(undefined)} title="New temporary password">
        {made && <TemporaryPassword made={made} onDone={() => setMade(undefined)} />}
      </Dialog>
      <LoadMore query={query} />
    </QueryState>
  );
}
