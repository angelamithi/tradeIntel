import { type QueryKey, queryOptions, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";
import { type Me, announceSessionChange, api, call, setIdentity } from "@/services/api";
import { ApiError } from "@/services/errors";

export const sessionQuery = queryOptions({
  queryKey: ["session"],
  queryFn: async (): Promise<Me | null> => {
    try {
      const me = await call(api.GET("/api/v1/auth/me"));
      setIdentity(me);
      return me;
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        setIdentity(null);
        return null;
      }
      throw error;
    }
  },
  staleTime: 60_000,
  // Also tried when the browser believes it is offline. Otherwise the page would wait forever instead of
  // finding out and offering the offline part.
  networkMode: "always",
  retry: (count, error) => error instanceof ApiError && error.status >= 500 && count < 2,
});

/** The signed-in session. Use only below RequireSession. */
export function useMe(): Me {
  const { data } = useQuery(sessionQuery);
  if (!data) throw new Error("useMe needs an authenticated session");
  return data;
}

/** The active organisation. Use only below RequireTenant. */
export function useTenant() {
  const tenant = useMe().active_tenant;
  if (!tenant) throw new Error("useTenant needs an active organisation");
  return tenant;
}

/** Decides what to show. The server decides what is allowed. */
export function useCan() {
  const tenant = useTenant();
  return useCallback(
    (permission: string, branchId?: string) =>
      tenant.permissions.includes(permission) ||
      (branchId
        ? (tenant.branch_permissions[branchId] ?? []).includes(permission)
        : Object.values(tenant.branch_permissions).some((p) => p.includes(permission))),
    [tenant],
  );
}

/** Query key prefix with person and organisation, so that cached data can never cross either. */
export function useScope(): (...parts: unknown[]) => QueryKey {
  const me = useMe();
  const user = me.user.id;
  const tenant = me.active_tenant?.id ?? "none";
  return useCallback((...parts: unknown[]) => ["scope", user, tenant, ...parts], [user, tenant]);
}

/** Call after anything that changes who is signed in or which organisation is active. */
export function useResetSession() {
  const client = useQueryClient();
  return useCallback(async () => {
    setIdentity(null);
    announceSessionChange();
    // Drop everything first: nothing from the previous person or organisation may be shown again.
    client.removeQueries({ predicate: (q) => q.queryKey[0] !== "session" });
    await client.fetchQuery({ ...sessionQuery, staleTime: 0 });
  }, [client]);
}
