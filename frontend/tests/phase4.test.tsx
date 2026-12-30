import { readFileSync } from "node:fs";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ReasonDialog } from "@/components/ReasonDialog";
import { describeAction } from "@/features/audit/describe";
import { BLOCKERS } from "@/features/imports/labels";

afterEach(cleanup);
const backend = (path: string) => readFileSync(`../backend/app/domains/${path}`, "utf8");

describe("words for what the server reports", () => {
  it("explains every reason that stops a landed cost", () => {
    const codes = [...backend("imports/service.py").matchAll(/blockers\.append\("(\w+)"\)/g)].map((m) => m[1]);
    expect(codes.length).toBeGreaterThan(5);
    expect(codes.filter((c) => !BLOCKERS[c as string])).toEqual([]);
  });

  it("names every event of purchasing, imports, stock and sales in the activity log", () => {
    const code = ["purchasing/service.py", "purchasing/routes.py", "imports/service.py", "imports/routes.py", "quality/routes.py", "documents/service.py", "documents/routes.py", "inventory/service.py", "customers/merge.py", "sales/settings.py", "sales/orders.py", "sales/deliveries.py", "sales/billing.py"]
      .map(backend)
      .join("\n");
    const found = [...code.matchAll(/"((?:requisition|purchase_order|supplier_payment|goods_receipt|shipment|landed_cost|charge_rate|sample|inspection|document|warehouse|bin|stock|reservation|transfer|stocktake|stock_adjustment|reorder_rule|customer|sales_settings|sales_tax|product_tax|price_list|price|customer_terms|quotation|sales_order|delivery|sales_return|invoice|credit_note|customer_payment)\.\w+)"/g)];
    const names = [...new Set(found.map((m) => m[1] as string))];
    expect(names.length).toBeGreaterThan(80);
    expect(names.filter((n) => n !== "document.check" && describeAction(n) === n)).toEqual([]);
  });
});

it("does nothing until a reason is given", () => {
  const mutate = vi.fn();
  const action = { mutate, isPending: false, error: null, reset: vi.fn() } as unknown as React.ComponentProps<typeof ReasonDialog>["action"];
  render(<ReasonDialog open onClose={() => undefined} title="Void" confirm="Void it" action={action} />);
  expect(screen.getByLabelText("Reason")).toBeRequired();
  fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Entered twice" } });
  fireEvent.click(screen.getByRole("button", { name: "Void it" }));
  expect(mutate).toHaveBeenCalledWith("Entered twice");
});
