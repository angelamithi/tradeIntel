import { readFileSync } from "node:fs";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it } from "vitest";
import { describeAction } from "@/features/audit/describe";
import { CHECKS, SWITCHES, since, size } from "@/features/platform/labels";
import { Usage } from "@/features/platform/parts";
import { NoticeText } from "@/features/privacy/Notice";
import { Banners } from "@/layouts/Banners";
import { RequireTenant } from "@/layouts/guards";
import { sessionQuery } from "@/security/session";
import type { Me } from "@/services/api";

afterEach(cleanup);

const me = (extra: Partial<Me>): Me => ({
  user: { id: "u", email: "u@a.example", full_name: "Amina Wekesa", mfa_enabled: true },
  memberships: [{ tenant_id: "t", tenant_name: "Savanna", tenant_status: "closed" }],
  active_tenant: null,
  tenant_blocked: null,
  is_platform_admin: false,
  mfa_verified: true,
  csrf_token: "x",
  support_tenants: [],
  can_leave: false,
  announcements: [],
  ...extra,
});

function show(session: Me, ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(sessionQuery.queryKey, session);
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("an organisation that is closed", () => {
  it("offers the records to those who may take them, and to nobody else", () => {
    show(me({ tenant_blocked: "tenant_closed", can_leave: true }), <RequireTenant />);
    expect(screen.getByRole("link", { name: "Take a copy of the records" }).getAttribute("href")).toBe("/leaving");
    cleanup();
    show(me({ tenant_blocked: "tenant_closed" }), <RequireTenant />);
    expect(screen.queryByRole("link", { name: /copy/ })).toBeNull();
  });
});

describe("banners", () => {
  it("show messages as text and say that support only looks", () => {
    const tenant = { id: "t", name: "Savanna", base_currency: "KES", timezone: "Africa/Nairobi", roles: [], permissions: [], branch_permissions: {}, is_support: true };
    const a = { id: "1", severity: "incident" as const, message: "<b>Mail is late</b>", starts_at: "2026-12-29T10:00:00Z", ends_at: null };
    show(me({ active_tenant: tenant, announcements: [a] }), <Banners />);
    expect(screen.getByRole("alert").textContent).toBe("<b>Mail is late</b>");
    expect(screen.getByRole("status").textContent).toContain("You are looking into Savanna");
  });
});

describe("words and numbers", () => {
  it("shows sizes, ages and limits", () => {
    expect([size(1), size(5 * 1024 ** 2), size(3 * 1024 ** 3)]).toEqual(["1 KB", "5.0 MB", "3.0 GB"]);
    const now = Date.parse("2026-12-29T12:00:00Z");
    expect(["2026-12-29T11:59:50Z", "2026-12-29T11:59:00Z", "2026-12-29T09:00:00Z", "2026-12-20T12:00:00Z"].map((t) => since(t, now))).toEqual([
      "less than a minute", "1 minute", "3 hours", "9 days",
    ]);
    render(<Usage used={95} limit={100} />);
    expect(screen.getByText("Almost used up")).toBeTruthy();
    render(<Usage used={5} limit={0} />);
    expect(screen.getByText("Used up")).toBeTruthy();
  });

  it("has words for each check, switch and recorded action", () => {
    const health = readFileSync("../backend/app/domains/platform/health.py", "utf8");
    const expected = /EXPECTED[^{]*\{([^}]*)\}/.exec(health)?.[1] ?? "";
    const names = [...expected.matchAll(/"(\w+)":/g)].map((m) => m[1]);
    expect(names.length).toBeGreaterThan(5);
    expect(names.filter((n) => !CHECKS[n ?? ""])).toEqual([]);
    expect(Object.keys(SWITCHES).sort()).toEqual(["ai", "exports", "fiscal", "payments"]);
    for (const action of ["support.viewed", "tenant_export.downloaded", "closure.requested", "privacy.searched", "tenant.erased"])
      expect(describeAction(action)).not.toBe(action);
  });

  it("marks the language of a notice, and stays away without one", () => {
    const { container } = render(<NoticeText notices={[{ language: "sw", text: "Tunaandika jina lako" }]} />);
    expect(container.querySelector('p[lang="sw"]')?.textContent).toContain("Tunaandika");
    cleanup();
    expect(render(<NoticeText notices={[]} />).container.innerHTML).toBe("");
  });
});

describe("native projects", () => {
  const manifest = readFileSync("android/app/src/main/AndroidManifest.xml", "utf8");
  const plist = readFileSync("ios/App/App/Info.plist", "utf8");

  it("keep data out of backups and use no plain connections", () => {
    expect(manifest).toContain('android:allowBackup="false"');
    expect(manifest).toContain('android:usesCleartextTraffic="false"');
    expect(readFileSync("android/app/src/main/res/xml/data_extraction_rules.xml", "utf8").match(/<exclude/g)).toHaveLength(8);
    expect(plist).not.toContain("NSAllowsArbitraryLoads");
  });

  it("ask for nothing but the network and the place while in use", () => {
    const asked = [...manifest.matchAll(/uses-permission android:name="android\.permission\.(\w+)"/g)].map((m) => m[1]);
    expect(asked.sort()).toEqual(["ACCESS_COARSE_LOCATION", "ACCESS_FINE_LOCATION", "ACCESS_NETWORK_STATE", "INTERNET"]);
    for (const key of ["NSCameraUsageDescription", "NSLocationWhenInUseUsageDescription", "NSPhotoLibraryUsageDescription"]) expect(plist).toContain(key);
    expect(plist).not.toContain("NSLocationAlways");
  });
});
