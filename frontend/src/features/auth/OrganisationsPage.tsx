import { useMutation } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router";
import { Button } from "@/components/ui/button";
import { FormError } from "@/components/ui/form";
import { StatusBadge } from "@/components/ui/page";
import { PlainLayout } from "@/layouts/PlainLayout";
import { useMe, useResetSession } from "@/security/session";
import { api, call } from "@/services/api";

export default function OrganisationsPage() {
  const me = useMe();
  const reset = useResetSession();
  const navigate = useNavigate();
  const choose = useMutation({
    mutationFn: (tenant_id: string) => call(api.POST("/api/v1/auth/switch-tenant", { body: { tenant_id } })),
    onSuccess: async () => {
      await reset();
      await navigate("/", { replace: true });
    },
  });
  return (
    <PlainLayout title="Choose an organisation" intro={`Signed in as ${me.user.email}`}>
      {me.memberships.length === 0 && (
        <p className="mb-5">You do not belong to an organisation yet. Ask an administrator to invite you.</p>
      )}
      <ul className="mb-5 grid gap-2">
        {me.memberships.map((m) => {
          const usable = m.tenant_status === "active" || m.tenant_status === "trial";
          return (
            <li key={m.tenant_id}>
              <button
                type="button"
                disabled={choose.isPending}
                onClick={() => choose.mutate(m.tenant_id)}
                className="flex min-h-14 w-full cursor-pointer items-center justify-between gap-3 rounded-md border border-[#8a9bab] px-4 text-left font-semibold hover:border-teal hover:bg-teal-tint disabled:cursor-not-allowed disabled:opacity-60"
              >
                {m.tenant_name}
                {m.tenant_id === me.active_tenant?.id ? (
                  <span className="text-sm font-medium text-teal">Current</span>
                ) : (
                  !usable && <StatusBadge status={m.tenant_status} />
                )}
              </button>
            </li>
          );
        })}
      </ul>
      <FormError error={choose.error} />
      <Button asChild variant="link">
        <Link to="/account">Your account</Link>
      </Button>
    </PlainLayout>
  );
}
