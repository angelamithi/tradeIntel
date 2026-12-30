import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useDeferredValue, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input, Textarea } from "@/components/ui/form";
import { Badge, DataTable, LoadMore, QueryState, StatusBadge } from "@/components/ui/page";
import { useCan, useMe, useScope } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";
import { usePaged } from "@/services/paged";
import { type Assignment, RolePicker, rolesComplete } from "./RolePicker";

type Member = Schemas["MemberOut"];
type Command = "suspend" | "reactivate" | "remove";

export const RoleNames = ({ roles }: { roles: Schemas["AssignmentOut"][] }) => (
  <>
    {roles.length === 0 && <span className="text-muted">No roles</span>}
    {roles.map((r) => (
      <span key={`${r.role_id}${r.branch_id}`} className="block">
        {r.role_name}
        {r.branch_name && <span className="text-muted">, {r.branch_name} only</span>}
      </span>
    ))}
  </>
);

export function MembersPanel() {
  const scope = useScope();
  const can = useCan();
  const me = useMe();
  const [search, setSearch] = useState("");
  const q = useDeferredValue(search.trim());
  const [selected, setSelected] = useState<Member>();
  const query = usePaged(scope("members", q), (cursor) =>
    call(api.GET("/api/v1/memberships", { params: { query: { cursor, q: q || undefined } } })),
  );
  const canManage = can("membership:manage") || (can("role:assign") && can("role:read_all"));
  return (
    <>
      <div className="mb-5 max-w-sm">
        <Field label="Search by name or email">
          <Input type="search" maxLength={100} value={search} onChange={(e) => setSearch(e.target.value)} />
        </Field>
      </div>
      <QueryState query={query} isEmpty={query.rows.length === 0} empty="Nobody matches that search.">
        <DataTable
          caption="Members"
          rows={query.rows}
          rowKey={(m) => m.id}
          columns={[
            {
              header: "Person",
              cell: (m) => (
                <span className="inline-block">
                  <strong className="block">{m.full_name}</strong>
                  <span className="break-all text-muted">{m.email}</span>
                </span>
              ),
            },
            { header: "Roles", cell: (m) => <RoleNames roles={m.roles} /> },
            {
              header: "Two-step sign-in",
              cell: (m) => (m.mfa_enabled ? <Badge tone="good">On</Badge> : <Badge>Off</Badge>),
            },
            { header: "Status", cell: (m) => <StatusBadge status={m.status} /> },
            {
              header: "Actions",
              cell: (m) =>
                canManage &&
                m.user_id !== me.user.id && (
                  <Button variant="link" onClick={() => setSelected(m)} aria-label={`Manage ${m.full_name}`}>
                    Manage
                  </Button>
                ),
            },
          ]}
        />
        <LoadMore query={query} />
      </QueryState>
      <Dialog
        open={!!selected}
        onOpenChange={() => setSelected(undefined)}
        title={selected?.full_name ?? ""}
        description={selected?.email}
      >
        {selected && <ManageMember member={selected} onDone={() => setSelected(undefined)} />}
      </Dialog>
    </>
  );
}

function ManageMember({ member, onDone }: { member: Member; onDone: () => void }) {
  const can = useCan();
  const client = useQueryClient();
  const scope = useScope();
  const [roles, setRoles] = useState<Assignment[]>(() =>
    member.roles.map((r) => ({
      role_id: r.role_id,
      branch_id: r.branch_id,
      scope_type: r.branch_id ? "branch" : "tenant",
    })),
  );
  const [command, setCommand] = useState<Command>();
  const [reason, setReason] = useState("");
  const path = { membership_id: member.id };

  const finish = async (message: string) => {
    await client.invalidateQueries({ queryKey: scope() });
    toast.success(message);
    onDone();
  };
  const saveRoles = useMutation({
    mutationFn: () =>
      call(api.PUT("/api/v1/memberships/{membership_id}/roles", { params: { path }, body: { roles } })),
    onSuccess: () => finish("Roles saved"),
  });
  const run = useMutation({
    mutationFn: (c: Command) =>
      call(api.POST(`/api/v1/memberships/{membership_id}/${c}`, { params: { path }, body: { reason } })),
    onSuccess: (_, c) => finish({ suspend: "Member suspended", reactivate: "Member reactivated", remove: "Member removed" }[c]),
  });

  if (command) {
    const copy = {
      suspend: ["They lose access straight away. You can reactivate them later.", "Suspend member"],
      reactivate: ["They get back the roles they had.", "Reactivate member"],
      remove: ["They lose access straight away. To return, they need a new invitation.", "Remove member"],
    }[command];
    return (
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          run.mutate(command);
        }}
      >
        <p>{copy[0]}</p>
        <Field label="Reason" hint="Kept in the activity log">
          <Textarea required minLength={3} maxLength={500} autoFocus value={reason} onChange={(e) => setReason(e.target.value)} />
        </Field>
        <FormError error={run.error} />
        <div className="flex flex-wrap gap-3">
          <Button type="submit" variant={command === "reactivate" ? "primary" : "danger"} pending={run.isPending}>
            {copy[1]}
          </Button>
          <Button variant="secondary" onClick={() => setCommand(undefined)}>
            Back
          </Button>
        </div>
      </form>
    );
  }
  return (
    <div className="grid gap-6">
      {can("role:assign") && can("role:read_all") && (
        <div className="grid gap-4">
          <RolePicker value={roles} onChange={setRoles} />
          <FormError error={saveRoles.error} />
          <Button
            className="justify-self-start"
            pending={saveRoles.isPending}
            disabled={!rolesComplete(roles)}
            onClick={() => saveRoles.mutate()}
          >
            Save roles
          </Button>
        </div>
      )}
      {can("membership:manage") && (
        <div className="flex flex-wrap gap-3 border-t pt-5">
          {member.status === "active" ? (
            <Button variant="secondary" onClick={() => setCommand("suspend")}>
              Suspend
            </Button>
          ) : (
            <Button variant="secondary" onClick={() => setCommand("reactivate")}>
              Reactivate
            </Button>
          )}
          <Button variant="secondary" className="text-red" onClick={() => setCommand("remove")}>
            Remove
          </Button>
        </div>
      )}
    </div>
  );
}
