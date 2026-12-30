import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Field, FormError, Input } from "@/components/ui/form";
import { Badge, PageHeader, QueryState } from "@/components/ui/page";
import { useRoles } from "@/features/people/RolePicker";
import { useCan, useScope } from "@/security/session";
import { type Schemas, api, call, newIdempotencyKey } from "@/services/api";
import { ApiError } from "@/services/errors";

type Role = Schemas["RoleOut"];
interface Draft {
  role?: Role;
  name: string;
  description: string;
  permissions: string[];
}

function usePermissions() {
  const scope = useScope();
  return useQuery({
    queryKey: scope("permissions"),
    queryFn: () => call(api.GET("/api/v1/permissions")),
    staleTime: Infinity,
  });
}

export default function RolesPage() {
  const can = useCan();
  const roles = useRoles();
  const permissions = usePermissions();
  const [draft, setDraft] = useState<Draft>();
  const label = (code: string) => permissions.data?.find((p) => p.code === code)?.description ?? code;
  return (
    <>
      <PageHeader
        title="Roles"
        description="Default roles stay fixed and gain permissions as new modules arrive. Copy one to adjust it."
        action={
          can("role:manage") && (
            <Button onClick={() => setDraft({ name: "", description: "", permissions: [] })}>Create role</Button>
          )
        }
      />
      <QueryState query={roles}>
        <ul className="border-t">
          {roles.data?.map((r) => (
            <li key={r.id} className="grid gap-x-8 gap-y-2 border-b py-4 md:grid-cols-[18rem_1fr_auto]">
              <div>
                <h2 className="text-base">
                  {r.name} {!r.is_system && <Badge>Custom</Badge>}
                </h2>
                <p className="text-muted">{r.description}</p>
                <p className="mt-1 text-sm text-muted">
                  {r.member_count} {r.member_count === 1 ? "member" : "members"}
                </p>
              </div>
              <details>
                <summary className="cursor-pointer py-1 text-teal">
                  {r.permissions.length} {r.permissions.length === 1 ? "permission" : "permissions"}
                </summary>
                <ul className="mt-1 grid gap-0.5 text-muted">
                  {r.permissions.map((p) => (
                    <li key={p}>{label(p)}</li>
                  ))}
                </ul>
              </details>
              {can("role:manage") && (
                <div>
                  <Button
                    variant="link"
                    aria-label={r.is_system ? `Copy ${r.name}` : `Edit ${r.name}`}
                    onClick={() =>
                      setDraft({
                        role: r.is_system ? undefined : r,
                        name: r.is_system ? `${r.name} (copy)` : r.name,
                        description: r.description,
                        permissions: r.permissions,
                      })
                    }
                  >
                    {r.is_system ? "Copy" : "Edit"}
                  </Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      </QueryState>
      <Dialog
        open={!!draft}
        onOpenChange={() => setDraft(undefined)}
        title={draft?.role ? "Edit role" : "Create role"}
        description="You can only include permissions that you hold yourself."
      >
        {draft && (
          <RoleForm draft={draft} permissions={permissions.data ?? []} onDone={() => setDraft(undefined)} />
        )}
      </Dialog>
    </>
  );
}

function RoleForm({
  draft,
  permissions,
  onDone,
}: {
  draft: Draft;
  permissions: Schemas["PermissionOut"][];
  onDone: () => void;
}) {
  const can = useCan();
  const client = useQueryClient();
  const scope = useScope();
  const [name, setName] = useState(draft.name);
  const [description, setDescription] = useState(draft.description);
  const [chosen, setChosen] = useState(() => new Set(draft.permissions));
  const [key, setKey] = useState(newIdempotencyKey);
  const { role } = draft;

  const finish = async (message: string) => {
    await client.invalidateQueries({ queryKey: scope() });
    toast.success(message);
    onDone();
  };
  const save = useMutation({
    mutationFn: () => {
      const body = { name, description, permissions: [...chosen] };
      return role
        ? call(
            api.PUT("/api/v1/roles/{role_id}", {
              params: { path: { role_id: role.id } },
              body: { ...body, version: role.version },
            }),
          )
        : call(api.POST("/api/v1/roles", { params: { header: { "Idempotency-Key": key } }, body }));
    },
    onSuccess: () => finish(role ? "Role saved" : "Role created"),
    onError: (e) => e instanceof ApiError && setKey(newIdempotencyKey()),
  });
  const remove = useMutation({
    mutationFn: (id: string) => call(api.DELETE("/api/v1/roles/{role_id}", { params: { path: { role_id: id } } })),
    onSuccess: () => finish("Role deleted"),
  });
  const toggle = (code: string) =>
    setChosen((prev) => {
      const next = new Set(prev);
      if (!next.delete(code)) next.add(code);
      return next;
    });

  return (
    <form
      className="grid gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <Field label="Name">
        <Input required minLength={2} maxLength={60} value={name} onChange={(e) => setName(e.target.value)} />
      </Field>
      <Field label="Description (optional)">
        <Input maxLength={300} value={description} onChange={(e) => setDescription(e.target.value)} />
      </Field>
      <fieldset>
        <legend className="mb-1 font-medium">Permissions</legend>
        <p className="mb-2 text-sm text-muted">Sensitive permissions require two-step sign-in.</p>
        <div className="border-t">
          {permissions.map((p) => (
            <label key={p.code} className="flex min-h-10 items-center gap-3 border-b py-1.5">
              <input
                type="checkbox"
                className="size-5 accent-teal"
                checked={chosen.has(p.code)}
                disabled={!can(p.code)}
                onChange={() => toggle(p.code)}
              />
              <span className="grow">{p.description}</span>
              {p.privileged && <Badge tone="warn">Sensitive</Badge>}
            </label>
          ))}
        </div>
      </fieldset>
      <FormError error={save.error ?? remove.error} />
      <div className="flex flex-wrap justify-between gap-3">
        <Button type="submit" pending={save.isPending}>
          {role ? "Save role" : "Create role"}
        </Button>
        {role && (
          <Button
            variant="secondary"
            className="text-red"
            pending={remove.isPending}
            disabled={role.member_count > 0}
            title={role.member_count > 0 ? "Remove the role from its members first" : undefined}
            onClick={() => remove.mutate(role.id)}
          >
            Delete role
          </Button>
        )}
      </div>
    </form>
  );
}
