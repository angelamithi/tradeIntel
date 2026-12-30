import { useNavigate } from "react-router";
import { Button } from "@/components/ui/button";
import { cn, formatDateTime } from "@/components/utils";
import { useMe, useResetSession } from "@/security/session";
import { api, call } from "@/services/api";
import { useAction } from "@/services/action";

const TONE = { info: "bg-mist", warning: "bg-amber-tint text-amber", incident: "bg-red-tint text-red" } as const;

/** What everybody has to know now, and whether somebody only looks. */
export function Banners() {
  const me = useMe();
  return (
    <>
      {(me.announcements ?? []).map((a) => (
        <p key={a.id} role={a.severity === "incident" ? "alert" : "status"} className={cn("px-4 py-2.5 md:px-10", TONE[a.severity])}>
          {a.message}
          {a.ends_at && <span className="text-sm"> Until {formatDateTime(a.ends_at)}.</span>}
        </p>
      ))}
      {me.active_tenant?.is_support && <Looking name={me.active_tenant.name} />}
    </>
  );
}

function Looking({ name }: { name: string }) {
  const reset = useResetSession();
  const navigate = useNavigate();
  // There is no organisation to go back to, so the session ends here. That is also the safest.
  const leave = useAction(
    () => call(api.POST("/api/v1/auth/logout")),
    "",
    async () => {
      await reset();
      await navigate("/login", { replace: true });
    },
    [],
  );
  return (
    <div role="status" className="flex flex-wrap items-center justify-between gap-3 bg-amber-tint px-4 py-2.5 text-amber md:px-10">
      <p>
        <strong>You are looking into {name}.</strong> Nothing can be changed, and its owners see each page you open.
      </p>
      <Button size="sm" variant="secondary" pending={leave.isPending} onClick={() => leave.mutate(undefined)}>
        Stop and sign out
      </Button>
    </div>
  );
}
