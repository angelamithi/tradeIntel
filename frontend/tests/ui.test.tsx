import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it } from "vitest";
import { Field, Input } from "@/components/ui/form";
import { EventList } from "@/features/audit/EventList";
import { describeChanges } from "@/features/audit/describe";
import { AppShell } from "@/layouts/AppShell";
import { sessionQuery } from "@/security/session";
import type { Me, Schemas } from "@/services/api";

afterEach(cleanup);

function session(permissions: string[], extra: Partial<Me> = {}): Me {
  return {
    user: { id: "u", email: "u@a.example", full_name: "Amina Wekesa", mfa_enabled: true },
    memberships: [{ tenant_id: "t", tenant_name: "Savanna", tenant_status: "active" }],
    active_tenant: {
      id: "t",
      name: "Savanna",
      base_currency: "KES",
      timezone: "Africa/Nairobi",
      roles: ["Test role"],
      permissions,
      branch_permissions: {},
      is_support: false,
    },
    tenant_blocked: null,
    is_platform_admin: false,
    mfa_verified: true,
    csrf_token: "x",
    support_tenants: [],
    can_leave: false,
    announcements: [],
    ...extra,
  };
}

function show(me: Me, ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(sessionQuery.queryKey, me);
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("navigation", () => {
  const links = () => new Set(screen.getAllByRole("link").map((l) => l.textContent));

  it("shows a marketer only what they can open", () => {
    show(session(["tenant:read_own", "branch:read_all"]), <AppShell />);
    expect(links()).toContain("Branches");
    for (const hidden of ["People", "Roles", "Activity", "Organisations"]) expect(links()).not.toContain(hidden);
  });

  it("shows the platform console only to platform administrators", () => {
    show(session([], { is_platform_admin: true }), <AppShell />);
    expect(links()).toContain("Organisations");
  });

  it("offers switching only with more than one organisation", () => {
    show(session([]), <AppShell />);
    expect(screen.queryByText("Switch organisation")).toBeNull();
  });
});

describe("audit entries", () => {
  it("renders hostile text as text", () => {
    const event = {
      id: "e",
      created_at: "2026-12-28T09:00:00Z",
      actor_type: "user",
      actor_email: "a@b.example",
      action: "membership.suspended",
      outcome: "success",
      reason: "<img src=x onerror=alert(1)>",
      changes: { status: ["active", "suspended"] },
    } as unknown as Schemas["AuditEventOut"];
    const { container } = show(session([]), <EventList events={[event]} />);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.getByText(/onerror=alert/)).toBeInTheDocument();
    expect(screen.getByText("status: active to suspended")).toBeInTheDocument();
    expect(screen.getByText("28 Dec 2026, 12:00")).toBeInTheDocument();
  });

  it("describes changes", () => {
    expect(describeChanges({ town: [null, "Westlands"], added: ["a", "b"], roles: [[], []] })).toEqual([
      "town: none to Westlands",
      "added: a, b",
    ]);
  });
});

it("links errors and hints to the input", () => {
  render(
    <Field label="Code" hint="Short" error="Too long">
      <Input />
    </Field>,
  );
  const input = screen.getByLabelText("Code");
  expect(input).toHaveAttribute("aria-invalid", "true");
  expect(input).toHaveAccessibleDescription("Short Too long");
});
