import { useQuery } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/form";
import { useScope, useTenant } from "@/security/session";
import { type Schemas, api, call } from "@/services/api";

export type Assignment = Schemas["RoleAssignment"];

export function useRoles() {
  const scope = useScope();
  return useQuery({ queryKey: scope("roles"), queryFn: () => call(api.GET("/api/v1/roles")) });
}

/** Offers only roles that the server would accept: nothing beyond what this person holds. */
export function RolePicker({ value, onChange }: { value: Assignment[]; onChange: (v: Assignment[]) => void }) {
  const scope = useScope();
  const tenant = useTenant();
  const roles = useRoles();
  const branches = useQuery({
    queryKey: scope("branches", "active"),
    queryFn: () => call(api.GET("/api/v1/branches", { params: { query: { include_inactive: false, limit: 100 } } })),
  });
  const isOwner = tenant.roles.includes("Tenant owner");
  const offered = (roles.data ?? []).filter(
    (r) => r.permissions.every((p) => tenant.permissions.includes(p)) && (isOwner || !(r.is_system && r.name === "Tenant owner")),
  );
  const set = (i: number, patch: Partial<Assignment>) =>
    onChange(value.map((a, n) => (n === i ? { ...a, ...patch } : a)));
  return (
    <fieldset className="grid gap-2">
      <legend className="mb-1.5 font-medium">Roles</legend>
      {value.map((a, i) => (
        // Rows have no identity of their own, and the controls are fully controlled.
        <div key={i} className="grid grid-cols-[1fr_auto] gap-2 border-b pb-3 sm:grid-cols-[1fr_1fr_auto] sm:border-0 sm:pb-0">
          <Select aria-label={`Role ${i + 1}`} value={a.role_id} onChange={(e) => set(i, { role_id: e.target.value })}>
            <option value="" disabled>
              Choose a role
            </option>
            {offered.map((r) => (
              <option key={r.id} value={r.id}>
                {r.name}
              </option>
            ))}
          </Select>
          <Select
            aria-label={`Where role ${i + 1} applies`}
            value={a.branch_id ?? ""}
            onChange={(e) =>
              set(i, { branch_id: e.target.value || null, scope_type: e.target.value ? "branch" : "tenant" })
            }
          >
            <option value="">Whole organisation</option>
            {(branches.data?.items ?? []).map((b) => (
              <option key={b.id} value={b.id}>
                {b.name} only
              </option>
            ))}
          </Select>
          <Button
            variant="ghost"
            size="icon"
            className="col-start-2 row-start-1 sm:col-start-3"
            aria-label={`Remove role ${i + 1}`}
            disabled={value.length === 1}
            onClick={() => onChange(value.filter((_, n) => n !== i))}
          >
            <X />
          </Button>
        </div>
      ))}
      <Button
        variant="ghost"
        size="sm"
        className="justify-self-start"
        onClick={() => onChange([...value, { role_id: "", scope_type: "tenant", branch_id: null }])}
      >
        <Plus /> Add another role
      </Button>
    </fieldset>
  );
}

export const rolesComplete = (value: Assignment[]) => value.length > 0 && value.every((a) => a.role_id);
