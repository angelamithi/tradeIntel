/**
 * Typed API client.
 *
 * Tokens stay in HttpOnly cookies that this code cannot read. The CSRF token and the identity of the session are
 * held in memory only. Tokens rotate, so an unsafe request can fail with `csrf_failed` after another tab
 * refreshed. `recover` handles that, and it stops when the other tab changed the person or the organisation.
 */
import createClient from "openapi-fetch";
import { apiOrigin, isNative } from "@/native/platform";
import { toApiError } from "./errors";
import type { components, paths } from "./schema";

export type Schemas = components["schemas"];
export type Me = Schemas["MeOut"];

interface Identity {
  csrf: string;
  userId: string;
  tenantId: string | null;
}

let identity: Identity | null = null;

export function setIdentity(me: Me | null): void {
  identity = me && { csrf: me.csrf_token, userId: me.user.id, tenantId: activeTenantId(me) };
}

const activeTenantId = (me: Me) => me.active_tenant?.id ?? null;

/** Tabs share the session cookie, so a change in one must reach the others. */
const channel = typeof BroadcastChannel === "undefined" ? null : new BroadcastChannel("ti-session");
export const reload = { now: () => window.location.reload() };
channel?.addEventListener("message", () => reload.now());
export function announceSessionChange(): void {
  channel?.postMessage("changed");
}

/** The native app has no cookies. It sends a bearer token from the Keychain or Keystore instead. */
async function authHeaders(): Promise<Record<string, string>> {
  if (!isNative) return {};
  const tokens = await (await import("@/native/tokens")).readTokens();
  return { "X-Client-Type": "native", ...(tokens ? { Authorization: `Bearer ${tokens.access_token}` } : {}) };
}

/** Sign-in, refresh and tenant switch answer the native app with new tokens. Browsers get cookies and null. */
async function keepTokens(response: Response): Promise<void> {
  if (!isNative || !response.ok || !response.headers.get("content-type")?.includes("json")) return;
  const body = (await response.clone().json()) as { tokens?: { access_token: string; refresh_token: string } | null };
  if (body?.tokens) await (await import("@/native/tokens")).writeTokens(body.tokens);
}

async function refreshBody(): Promise<string> {
  if (!isNative) return "{}";
  const tokens = await (await import("@/native/tokens")).readTokens();
  return JSON.stringify({ refresh_token: tokens?.refresh_token ?? null });
}

/** Null means signed out. Any other failure throws: a busy server must not look like the end of a session. */
async function fetchMe(): Promise<Me | null> {
  const r = await fetch(`${apiOrigin}/api/v1/auth/me`, {
    credentials: "same-origin",
    headers: await authHeaders(),
  });
  if (r.ok) return (await r.json()) as Me;
  if (r.status === 401) return null;
  throw toApiError(r.status, await r.json().catch(() => null));
}

let recovering: Promise<boolean> | null = null;

/**
 * Get a working session back, at most once at a time in this tab and, through a web lock, across tabs. That
 * matters because sending one refresh token twice looks like theft and signs the person out.
 */
function recover(): Promise<boolean> {
  recovering ??= withLock(async () => {
    // Another tab may have refreshed while we waited for the lock.
    let me = await fetchMe();
    if (!me) {
      const r = await fetch(`${apiOrigin}/api/v1/auth/refresh`, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", ...(isNative ? { "X-Client-Type": "native" } : {}) },
        body: await refreshBody(),
      });
      if (r.status === 401) return false;
      if (!r.ok) throw toApiError(r.status, await r.json().catch(() => null));
      await keepTokens(r);
      me = await fetchMe();
    }
    if (!me) return false;
    if (identity && (identity.userId !== me.user.id || identity.tenantId !== activeTenantId(me))) {
      reload.now();
      return false;
    }
    setIdentity(me);
    return true;
  }).finally(() => {
    recovering = null;
  });
  return recovering;
}

function withLock<T>(task: () => Promise<T>): Promise<T> {
  return navigator.locks ? (navigator.locks.request("ti-refresh", task) as Promise<T>) : task();
}

/** Endpoints where a 401 is an answer about the submitted credentials, not an expired session. */
const NO_RECOVERY = ["/auth/login", "/auth/mfa/verify", "/auth/refresh", "/auth/invitations/"];

async function withIdentity(request: Request): Promise<Request> {
  const headers = new Headers(request.headers);
  for (const [name, value] of Object.entries(await authHeaders())) headers.set(name, value);
  if (!isNative && request.method !== "GET" && identity) headers.set("X-CSRF-Token", identity.csrf);
  if (identity?.tenantId) headers.set("X-Expected-Tenant", identity.tenantId);
  return new Request(request, { headers });
}

async function send(request: Request): Promise<Response> {
  const response = await fetch(await withIdentity(request.clone()));
  await keepTokens(response);
  const path = new URL(request.url).pathname;
  if (response.status !== 401 && response.status !== 403 && response.status !== 409) return response;
  const code = await response
    .clone()
    .json()
    .then((b: { code?: string }) => b.code)
    .catch(() => undefined);
  if (code === "tenant_changed") {
    reload.now();
    return response;
  }
  const expired = response.status === 401 && !NO_RECOVERY.some((p) => path.includes(p));
  if ((expired || code === "csrf_failed") && (await recover())) return fetch(await withIdentity(request));
  return response;
}

export const api = createClient<paths>({
  baseUrl: apiOrigin,
  credentials: "same-origin",
  fetch: send,
});

/** Unwrap an openapi-fetch result, throwing ApiError on failure. */
export async function call<T>(
  result: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  const { data, error, response } = await result;
  if (!response.ok) throw toApiError(response.status, error);
  return data as T;
}

/** One key per intended action. Reuse it when retrying, so that a retry cannot create a duplicate. */
export const newIdempotencyKey = () => crypto.randomUUID();
