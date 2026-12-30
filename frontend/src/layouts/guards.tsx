import { useQuery } from "@tanstack/react-query";
import { Link, Navigate, Outlet, useLocation, useRouteError } from "react-router";
import { Button } from "@/components/ui/button";
import { errorMessage } from "@/services/errors";
import { sessionQuery, useCan, useMe } from "@/security/session";
import { PlainLayout } from "./PlainLayout";

export function RequireSession() {
  const session = useQuery(sessionQuery);
  const location = useLocation();
  if (session.isPending) return null;
  if (session.error && !session.data) {
    return (
      <PlainLayout title="TradeIntel cannot be reached">
        <p className="mb-4">{errorMessage(session.error)}</p>
        <div className="flex flex-wrap items-center gap-5">
          <Button onClick={() => session.refetch()}>Try again</Button>
          <Link to="/field" className="text-teal underline underline-offset-3">
            Record surveys without a connection
          </Link>
        </div>
      </PlainLayout>
    );
  }
  if (!session.data) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return <Outlet />;
}

const BLOCKED: Record<string, [title: string, text: string]> = {
  tenant_suspended: ["This organisation is suspended", "Contact TradeIntel support to restore access."],
  tenant_closed: ["This organisation is closed", "Its account has ended."],
  not_a_member: ["You no longer have access", "An administrator of the organisation can restore it."],
};

/** Any one of these permissions opens the page. The server still checks every request. */
const PAGE_PERMISSIONS: Record<string, string[]> = {
  "/customers": ["customer:read_own", "customer:read_all"],
  "/research": ["survey:read_own", "survey:read_all"],
  "/catalogue": ["catalogue:read_all"],
  "/people": ["membership:read_all", "invitation:read_all"],
  "/roles": ["role:read_all"],
  "/branches": ["branch:read_all"],
  "/activity": ["audit:read_all"],
  "/settings": ["tenant:read_own"],
};

function RequirePagePermission() {
  const can = useCan();
  const needed = PAGE_PERMISSIONS[`/${useLocation().pathname.split("/")[1]}`];
  if (!needed || needed.some((p) => can(p))) return <Outlet />;
  return (
    <div className="max-w-prose">
      <h1 className="text-2xl">You do not have access to this page</h1>
      <p className="mt-2 mb-5">Your roles do not include it. An administrator of your organisation can change that.</p>
      <Button asChild>
        <Link to="/">Go to the overview</Link>
      </Button>
    </div>
  );
}

export function RequireTenant() {
  const me = useMe();
  if (me.active_tenant) return <RequirePagePermission />;
  if (me.tenant_blocked === "mfa_required") return <Navigate to="/account" replace />;
  if (me.tenant_blocked === "no_active_tenant") {
    const consoleOnly = me.is_platform_admin && me.memberships.length === 0;
    return <Navigate to={consoleOnly ? "/platform" : "/organisations"} replace />;
  }
  const [title, text] = BLOCKED[me.tenant_blocked ?? ""] ?? ["This organisation is unavailable", ""];
  return (
    <div className="max-w-prose">
      <h1 className="text-2xl">{title}</h1>
      <p className="mt-2 mb-5">{text}</p>
      {me.can_leave && (
        <p className="mb-5">
          <Link to="/leaving" className="text-teal underline underline-offset-3">
            Take a copy of the records
          </Link>
        </p>
      )}
      {me.memberships.length > 1 && (
        <Button asChild>
          <Link to="/organisations">Choose another organisation</Link>
        </Button>
      )}
    </div>
  );
}

export function RequirePlatform() {
  const me = useMe();
  if (!me.is_platform_admin) return <Navigate to="/" replace />;
  if (!me.mfa_verified) return <Navigate to="/account" replace />;
  return <Outlet />;
}

export function NotFound() {
  return (
    <PlainLayout title="Page not found">
      <p className="mb-5">The address may be wrong, or the page may have moved.</p>
      <Button asChild>
        <Link to="/">Go to the overview</Link>
      </Button>
    </PlainLayout>
  );
}

export function RouteError() {
  const error = useRouteError();
  return (
    <PlainLayout title="This page could not be shown">
      <p className="mb-5">{errorMessage(error)}</p>
      <Button onClick={() => window.location.reload()}>Reload</Button>
    </PlainLayout>
  );
}
