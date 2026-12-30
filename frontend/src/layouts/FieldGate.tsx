import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo } from "react";
import { Navigate, Outlet } from "react-router";
import { Button } from "@/components/ui/button";
import { FieldProvider } from "@/offline/FieldContext";
import { OFFLINE_DAYS, loadProfile, saveProfile } from "@/offline/store";
import { sessionQuery } from "@/security/session";
import { errorMessage } from "@/services/errors";
import { AppShell } from "./AppShell";
import { PlainLayout, Wordmark } from "./PlainLayout";

const offlineProfile = { queryKey: ["offline-profile"], queryFn: loadProfile, networkMode: "always", staleTime: 0 } as const;

/**
 * Entry to the field pages. With a connection it is an ordinary signed-in page. Without one it uses the profile
 * stored at the last visit, which allows recording surveys and nothing else.
 */
export function FieldGate() {
  const session = useQuery(sessionQuery);
  const me = session.data;
  const tenant = me?.active_tenant;
  // Counts failures instead of looking at the current state. A retry in the background makes the state "pending"
  // again, and the page must not disappear for that while somebody is typing.
  const unreachable = !me && session.data === undefined && session.errorUpdateCount > 0;
  const stored = useQuery({ ...offlineProfile, enabled: unreachable });

  const profile = useMemo(
    () =>
      me && tenant
        ? {
            userId: me.user.id,
            tenantId: tenant.id,
            userName: me.user.full_name,
            tenantName: tenant.name,
            baseCurrency: tenant.base_currency,
          }
        : null,
    [me, tenant],
  );
  const allowed = tenant?.permissions.includes("survey:create") ?? false;
  useEffect(() => {
    if (profile && allowed) void saveProfile(profile);
  }, [profile, allowed]);

  if (me) {
    if (!profile || !allowed) return <Navigate to="/" replace />;
    return (
      <FieldProvider key={`${profile.userId}/${profile.tenantId}`} profile={profile} signedIn>
        <AppShell />
      </FieldProvider>
    );
  }
  if (session.data === undefined && (!unreachable || stored.isPending)) return null;
  if (!unreachable) return <Navigate to="/login" replace state={{ from: "/field" }} />;
  if (!stored.data) {
    return (
      <PlainLayout title="Sign in needed">
        <p className="mb-4">
          {errorMessage(session.error)} Surveys can be recorded without a connection for {OFFLINE_DAYS} days after you
          last opened this page while signed in.
        </p>
        <Button onClick={() => session.refetch()}>Try again</Button>
      </PlainLayout>
    );
  }
  return (
    <FieldProvider profile={stored.data} signedIn={false}>
      <header className="on-navy flex items-center justify-between gap-3 bg-navy px-4 py-3 text-white">
        <Wordmark />
        <span className="tag-plate max-w-[55vw] truncate py-1.5 pr-3 pl-7 text-sm font-bold text-navy">
          {stored.data.tenantName}
        </span>
      </header>
      <main id="content" className="mx-auto w-full max-w-3xl px-4 pt-6 pb-16">
        <Outlet />
      </main>
    </FieldProvider>
  );
}
