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

export function InviteButton() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button onClick={() => setOpen(true)}>Invite someone</Button>
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title="Invite someone"
        description="They get an email with a link that works for 72 hours."
      >
        <InviteForm onDone={() => setOpen(false)} />
      </Dialog>
    </>
  );
}

function InviteForm({ onDone }: { onDone: () => void }) {
  const client = useQueryClient();
  const scope = useScope();
  const [email, setEmail] = useState("");
  const [roles, setRoles] = useState<Assignment[]>([{ role_id: "", scope_type: "tenant", branch_id: null }]);
  const [key, setKey] = useState(newIdempotencyKey);
  const invite = useMutation({
    mutationFn: () =>
      call(
        api.POST("/api/v1/invitations", {
          params: { header: { "Idempotency-Key": key } },
          body: { email, roles },
        }),
      ),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: scope("invitations") });
      toast.success(`Invitation for ${email} is on its way`);
      onDone();
    },
    // After an answer from the server, a corrected form is a new action. After a lost connection, a retry is
    // the same action and must keep its key.
    onError: (e) => e instanceof ApiError && setKey(newIdempotencyKey()),
  });
  const emailError = invite.error instanceof ApiError && invite.error.fields.find((f) => f.field === "email");
  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        invite.mutate();
      }}
    >
      <Field label="Email" error={emailError ? "Enter a valid email address" : undefined}>
        <Input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
      </Field>
      <RolePicker value={roles} onChange={setRoles} />
      {!emailError && <FormError error={invite.error} />}
      <Button type="submit" pending={invite.isPending} disabled={!rolesComplete(roles)}>
        Send invitation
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
    <QueryState query={query} isEmpty={query.rows.length === 0} empty="No invitations yet. Invite someone to start.">
      <DataTable
        caption="Invitations"
        rows={query.rows}
        rowKey={(i) => i.id}
        columns={[
          { header: "Email", cell: (i) => <strong className="break-all">{i.email}</strong> },
          { header: "Roles", cell: (i) => <RoleNames roles={i.roles} /> },
          { header: "Status", cell: (i) => <StatusBadge status={i.status} /> },
          { header: "Link expires", cell: (i) => (open(i) ? formatDateTime(i.expires_at, timezone) : "") },
          {
            header: "Actions",
            cell: (i) =>
              open(i) && (
                <span className="inline-flex gap-4">
                  {can("invitation:create") && (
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
      <LoadMore query={query} />
    </QueryState>
  );
}
