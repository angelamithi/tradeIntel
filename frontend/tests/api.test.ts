import { beforeEach, describe, expect, it, vi } from "vitest";
import { type Me, api, call, reload, setIdentity } from "@/services/api";
import { ApiError } from "@/services/errors";

const me = (csrf: string, tenant: string | null = "t-a", user = "u-1") =>
  ({ csrf_token: csrf, user: { id: user }, active_tenant: tenant ? { id: tenant } : null }) as unknown as Me;

const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

type Handler = (r: Request) => Response;
let log: string[];

/** Minimal fake server: maps "METHOD path" to a handler and records the order of calls. */
function serve(routes: Record<string, Handler>) {
  log = [];
  vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init);
    const key = `${request.method} ${new URL(request.url).pathname.replace("/api/v1", "")}`;
    log.push(key);
    const handler = routes[key];
    if (!handler) throw new Error(`Unexpected ${key}`);
    return handler(request);
  });
}

const addBranch = () => call(api.POST("/api/v1/branches", { body: { code: "NBO", name: "Nairobi" } }));

beforeEach(() => {
  setIdentity(me("csrf-1"));
  reload.now = vi.fn();
});

describe("api client", () => {
  it("sends the CSRF token and expected tenant, and no token of its own", async () => {
    serve({
      "POST /branches": (r) => {
        expect(r.headers.get("x-csrf-token")).toBe("csrf-1");
        expect(r.headers.get("x-expected-tenant")).toBe("t-a");
        expect(r.headers.get("authorization")).toBeNull();
        return json(201, { id: "b" });
      },
    });
    await expect(addBranch()).resolves.toEqual({ id: "b" });
  });

  it("refreshes once for parallel requests, then retries each with its body", async () => {
    let fresh = false;
    const bodies: unknown[] = [];
    serve({
      "GET /auth/me": () => (fresh ? json(200, me("csrf-2")) : json(401, { code: "unauthenticated" })),
      "POST /auth/refresh": () => {
        fresh = true;
        return json(200, { tokens: null });
      },
      "POST /branches": (r) => {
        if (!fresh || r.headers.get("x-csrf-token") !== "csrf-2") return json(401, { code: "unauthenticated" });
        bodies.push(r.body);
        return json(201, { id: "b" });
      },
    });
    await Promise.all([addBranch(), addBranch(), addBranch()]);
    expect(log.filter((l) => l === "POST /auth/refresh")).toHaveLength(1);
    expect(bodies).toHaveLength(3);
    expect(bodies.every(Boolean)).toBe(true);
  });

  it("does not refresh when another tab already did", async () => {
    serve({
      "GET /auth/me": () => json(200, me("csrf-2")),
      "POST /branches": (r) =>
        r.headers.get("x-csrf-token") === "csrf-2" ? json(201, { id: "b" }) : json(403, { code: "csrf_failed" }),
    });
    await addBranch();
    expect(log).not.toContain("POST /auth/refresh");
  });

  it.each([
    ["organisation", me("csrf-2", "t-b")],
    ["person", me("csrf-2", "t-a", "u-2")],
  ])("reloads instead of retrying when another tab changed the %s", async (_, other) => {
    serve({
      "GET /auth/me": () => json(200, other),
      "POST /branches": () => json(403, { code: "csrf_failed", detail: "x" }),
    });
    await expect(addBranch()).rejects.toBeInstanceOf(ApiError);
    expect(reload.now).toHaveBeenCalledOnce();
    expect(log.filter((l) => l === "POST /branches")).toHaveLength(1);
  });

  it("reloads when the server says the organisation changed", async () => {
    serve({ "POST /branches": () => json(409, { code: "tenant_changed", detail: "x" }) });
    await expect(addBranch()).rejects.toMatchObject({ code: "tenant_changed" });
    expect(reload.now).toHaveBeenCalledOnce();
  });

  it.each(["GET /auth/me", "POST /auth/refresh"])("does not sign out when %s is busy", async (busy) => {
    const answers: Record<string, () => Response> = {
      "GET /auth/me": () => json(401, { code: "unauthenticated" }),
      "POST /auth/refresh": () => json(200, {}),
      "POST /branches": () => json(401, { code: "unauthenticated" }),
      [busy]: () => json(503, { code: "overloaded", detail: "The service is busy" }),
    };
    serve(answers);
    await expect(addBranch()).rejects.toMatchObject({ status: 503, code: "overloaded" });
  });

  it("treats a wrong password as an answer, not as an expired session", async () => {
    serve({ "POST /auth/login": () => json(401, { code: "invalid_credentials", detail: "Email or password is incorrect" }) });
    const login = call(api.POST("/api/v1/auth/login", { body: { email: "a@b.example", password: "x" } }));
    await expect(login).rejects.toMatchObject({ code: "invalid_credentials" });
    expect(log).toEqual(["POST /auth/login"]);
  });

  it("does not retry an ordinary refusal", async () => {
    serve({ "POST /branches": () => json(403, { code: "permission_denied", detail: "No" }) });
    await expect(addBranch()).rejects.toMatchObject({ status: 403, message: "No" });
    expect(log).toEqual(["POST /branches"]);
  });
});
