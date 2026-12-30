import { readFileSync } from "node:fs";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Paper } from "@/components/Paper";
import { CREDIT, DELIVERY, METHODS, QUOTE, REASONS, SALE } from "@/features/sales/labels";
import { MOVEMENTS } from "@/features/stock/labels";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  Reflect.deleteProperty(navigator, "canShare");
  Reflect.deleteProperty(navigator, "share");
});
const backend = (path: string) => readFileSync(`../backend/app/domains/${path}`, "utf8");
const words = (text: string) => [...text.matchAll(/'(\w+)'/g)].map((m) => m[1] as string);

describe("words for what the server reports", () => {
  it("covers every state in the database", () => {
    const states = [...backend("sales/models.py").matchAll(/"status IN \(([^)]*)\)"/g)].map((m) => words(m[1] as string));
    expect(states).toHaveLength(4);
    const known = [QUOTE, SALE, DELIVERY, CREDIT].map((l) => Object.keys(l).sort());
    expect(known).toEqual(states.map((s) => s.sort()));
    const methods = /method IN \(([^)]*)\)/.exec(backend("sales/models.py"))?.[1] as string;
    expect(Object.keys(METHODS).sort()).toEqual(words(methods).sort());
  });

  it("explains every reason for an approval and names sales in the stock history", () => {
    const found = backend("sales/orders.py").matchAll(/found\.(?:append|add)\("(\w+)"\)/g);
    expect([...found].map((m) => m[1] as string).sort()).toEqual(Object.keys(REASONS).sort());
    const kinds = [...backend("sales/deliveries.py").matchAll(/kind="(\w+)"/g)].map((m) => m[1] as string);
    expect(kinds).toEqual(["sale", "customer_return"]);
    for (const k of kinds) expect(MOVEMENTS[k]).toBeTruthy();
  });
});

describe("papers", () => {
  const load = () => Promise.resolve(new Blob(["%PDF-"]));

  it("offers only the download where files cannot be shared", () => {
    render(<Paper name="INV-1" label="PDF" load={load} />);
    expect(screen.getByRole("button", { name: "PDF" })).toBeVisible();
    expect(screen.queryByRole("button", { name: "Share PDF" })).toBeNull();
  });

  it("hands the file to the share sheet, and says nothing when that is closed", async () => {
    const share = vi.fn().mockRejectedValue(new DOMException("closed", "AbortError"));
    Object.assign(navigator, { canShare: () => true, share });
    render(<Paper name="INV-1" label="PDF" load={load} />);
    fireEvent.click(screen.getByRole("button", { name: "Share PDF" }));
    await waitFor(() => expect(share).toHaveBeenCalledOnce());
    const file = (share.mock.calls[0]?.[0] as { files: File[] }).files[0] as File;
    expect([file.name, file.type]).toEqual(["INV-1.pdf", "application/pdf"]);
    await waitFor(() => expect(screen.getByRole("button", { name: "PDF" })).toBeEnabled());
  });
});
