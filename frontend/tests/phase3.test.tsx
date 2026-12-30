import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it } from "vitest";
import { AnswerView } from "@/features/assistant/AnswerView";
import { ScoreBar } from "@/features/opportunities/ScoreBar";
import { plain } from "@/features/opportunities/labels";
import { AppShell } from "@/layouts/AppShell";
import { sessionQuery } from "@/security/session";
import type { Me, Schemas } from "@/services/api";

afterEach(cleanup);

function show(permissions: string[], ui: React.ReactNode) {
  const me = {
    user: { id: "u", email: "u@a.example", full_name: "Amina", mfa_enabled: true },
    memberships: [],
    active_tenant: {
      id: "t", name: "Savanna", base_currency: "KES", timezone: "Africa/Nairobi", roles: [], permissions, branch_permissions: {},
    },
    is_platform_admin: false,
  } as unknown as Me; // prettier-ignore
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(sessionQuery.queryKey, me);
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>,
  );
}

const fact = (ref: string, extra: Partial<Schemas["Fact"]>): Schemas["Fact"] => ({
  ref, label: "L", value: "V", unit: "", about: null, supplier: null, hidden: false, source_type: "opportunity", source_id: "v1", ...extra,
}); // prettier-ignore

describe("assistant answers", () => {
  const result: Schemas["Result"] = {
    points: [
      { text: "The margin of {P1} is {F2}.", refs: ["P1", "F2"] },
      { text: "<img src=x onerror=alert(1)> [click](https://evil.example) {F9}", refs: [] },
    ],
    limits: "",
    withheld: 2,
    facts: [
      fact("P1", { label: "Product", value: "<b>Cloth</b>", source_type: "product" }),
      fact("F2", { label: "Expected gross margin", value: "30", unit: "%", about: "P1" }),
    ],
  };

  it("puts figures from the records into the text and links to their source", () => {
    show(["opportunity:read_all"], <AnswerView result={result} />);
    expect(screen.getAllByRole("listitem")[0]).toHaveTextContent("The margin of <b>Cloth</b> is 30%.");
    expect(screen.getByRole("link", { name: /Expected gross margin/, hidden: true })).toHaveAttribute("href", "/opportunities/v1");
    expect(screen.getByText(/2 sentences were left out/)).toBeInTheDocument();
  });

  it("links figures about orders and shipments to their pages", () => {
    const facts = [fact("F1", { source_type: "shipment" }), fact("F2", { source_type: "purchase_order" })];
    show([], <AnswerView result={{ points: [{ text: "{F1} and {F2}", refs: ["F1", "F2"] }], limits: "", withheld: 0, facts }} />);
    expect(screen.getAllByRole("link", { hidden: true }).map((a) => a.getAttribute("href"))).toEqual(["/shipments/v1", "/purchasing/v1"]);
  });

  it("never turns what the model wrote into markup or a link", () => {
    const { container } = show([], <AnswerView result={result} />);
    expect(container.querySelector("img, b, a, script")).toBeNull();
    expect(screen.getByText(/onerror=alert/)).toBeInTheDocument();
  });
});

describe("costs in the navigation", () => {
  it("are offered only with the matching permission", () => {
    show(["tenant:read_own", "survey:create"], <AppShell />);
    for (const name of ["Opportunities", "Suppliers", "Assistant"]) expect(screen.queryAllByRole("link", { name })).toEqual([]);
    cleanup();
    show(["opportunity:read_all", "supplier:read_cost", "ai:use"], <AppShell />);
    for (const name of ["Opportunities", "Suppliers", "Assistant"]) expect(screen.getAllByRole("link", { name }).length).toBeGreaterThan(0);
  });
});

describe("scores", () => {
  it("say what is still open", () => {
    render(<ScoreBar score="42.5" best="80.0" />);
    expect(screen.getByText("42.5")).toBeInTheDocument();
    expect(screen.getByText("of 100, up to 80 possible")).toBeInTheDocument();
  });
  it("are written without needless zeros", () => {
    expect([plain("73.0"), plain("100"), plain("0.50", "%"), plain(null)]).toEqual(["73", "100", "0.5%", "Not known"]);
  });
});

describe("amounts", () => {
  it("read naturally", async () => {
    const { amount, estimate } = await import("@/features/research/labels");
    expect([amount("1.000000", "piece"), amount("5000", "piece"), amount("3", "box"), amount("2.5", "kg")]).toEqual([
      "1 piece", "5,000 pieces", "3 boxes", "2.5 kg",
    ]); // prettier-ignore
    expect([estimate("38.793103", "KES"), estimate("0.012345", "KES"), estimate(null, "KES")]).toEqual(["KES 38.79", "KES 0.0123", "Not known"]);
  });
});
