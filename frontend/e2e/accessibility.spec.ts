import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, signIn, test } from "./support";

const SHOTS = process.env.E2E_SCREENSHOT_DIR;

async function check(page: Page, name: string, info: { project: { name: string } }) {
  await expect(page.getByText("Loading", { exact: true })).toHaveCount(0);
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"]).analyze();
  expect.soft(violations.map((v) => `${name}: ${v.id} ${v.nodes[0]?.html}`)).toEqual([]);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect.soft(overflow, `${name} scrolls sideways`).toBeLessThanOrEqual(0);
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/${info.project.name}-${name}.png` });
}

test("public pages", async ({ page }, info) => {
  for (const [path, name] of [["/login", "login"], ["/forgot-password", "forgot"], ["/accept-invitation", "bad-link"]] as const) {
    await page.goto(path);
    await expect(page.getByRole("heading").first()).toBeVisible();
    await check(page, name, info);
  }
});

test("workspace pages", async ({ page }, info) => {
  test.setTimeout(180_000);
  // Different people per project: each authenticator code works once.
  await signIn(page, info.project.name === "mobile" ? "admin@savanna.example" : "owner@savanna.example");
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  await check(page, "overview", info);
  for (const path of [
    "customers", "customers?tab=assignments", "research", "research?tab=all", "research?tab=people", "opportunities", "opportunities?tab=saved",
    "opportunities?tab=assumptions", "suppliers", "suppliers?tab=offers", "assistant", "sales", "sales?tab=quotations", "sales?tab=invoices", "sales?tab=credits",
    "sales?tab=payments", "sales?tab=owed", "deliveries", "deliveries?tab=list", "prices", "catalogue", "money", "money?tab=owed", "money?tab=paid", "money?tab=refunds", "money?tab=reported",
    "money?tab=bank", "books", "books?tab=journal", "books?tab=hand", "books?tab=accounts", "books?tab=months", "connections", "stock?tab=buy",
    "catalogue?tab=categories", "catalogue?tab=rates", "people", "people?tab=invitations", "roles", "branches", "activity", "settings", "settings?tab=plan", "settings?tab=privacy", "settings?tab=support", "leaving", "account",
  ]) {
    await page.goto(`/${path}`);
    await expect(page.locator("#content h1")).toBeVisible();
    await check(page, path.replace("?tab=", "-"), info);
  }
  for (const [list, link, name] of [
    ["/customers", /Upendo/, "customer"],
    ["/catalogue", /Microfibre cloth/, "product"],
    ["/research?tab=all", /Upendo/, "survey"],
    ["/opportunities", /Microfibre cloth/, "opportunity"],
    ["/sales", /^SO-/, "sales-order"],
    ["/sales?tab=quotations", /^QUO-/, "quotation"],
    ["/sales?tab=invoices", /^INV-/, "invoice"],
    ["/deliveries?tab=list", /^DN-/, "delivery"],
  ] as const) {
    await page.goto(list);
    await page.getByRole("link", { name: link }).first().click();
    await expect(page.locator("#content h1")).toHaveText(link);
    await check(page, name, info);
  }
  await page.goto("/research?tab=prices");
  await page.getByLabel("Product").selectOption({ label: "Microfibre cloth, 40 x 40 cm, 300 GSM" });
  await expect(page.getByText("Median")).toBeVisible();
  await check(page, "prices", info);
  await page.goto("/suppliers?tab=compare");
  await page.getByLabel("Product").selectOption({ label: "Microfibre cloth, 40 x 40 cm, 300 GSM" });
  await expect(page.getByText("Cheapest")).toBeVisible();
  await check(page, "compare", info);
  await page.goto("/suppliers?tab=offers");
  await page.getByRole("button", { name: "Add offer" }).click();
  await check(page, "offer-dialog", info);
  await page.goto("/sales");
  await page.getByRole("button", { name: "New order" }).click();
  await check(page, "order-dialog", info);
  await page.goto("/books?tab=hand");
  await page.getByRole("button", { name: "New entry" }).click();
  await check(page, "journal-dialog", info);
  await page.goto("/money");
  await page.getByRole("button", { name: "New expense" }).click();
  await check(page, "expense-dialog", info);
  await page.goto("/books");
  for (const report of ["Balance sheet", "Cash flow", "Sales tax", "Trial balance", "Check of the books"]) {
    await page.getByLabel("Report").selectOption({ label: report });
    await check(page, `report-${report.toLowerCase().replaceAll(" ", "-")}`, info);
  }
  await page.goto("/people");
  await page.getByRole("button", { name: "Invite someone" }).click();
  await expect(page.getByLabel("Role 1", { exact: true })).toBeVisible();
  await check(page, "invite-dialog", info);
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Invite someone" })).toBeFocused();
  await page.goto("/roles");
  await page.getByRole("button", { name: "Create role" }).click();
  await check(page, "role-dialog", info);
});

test("field pages", async ({ page }, info) => {
  await signIn(page, "marketer@savanna.example");
  await page.goto("/field");
  await expect(page.getByRole("heading", { name: "Sent by you" })).toBeVisible();
  await check(page, "field", info);
  await page.getByRole("button", { name: "New survey" }).click();
  await page.getByLabel("New business").check();
  await page.getByLabel("Name (optional)").fill("Test Person");
  await page.getByText("Supplier, quality and interest").click();
  await page.getByRole("button", { name: "Finish and send" }).click();
  await expect(page.getByText("Some answers are missing")).toBeVisible();
  await check(page, "field-survey", info);
  await page.getByRole("button", { name: "Delete from this device" }).click();
  await page.getByRole("button", { name: "Yes, delete it" }).click();
  await expect(page.getByText("No unsent surveys")).toBeVisible();
});

test("purchasing and shipment pages", async ({ page }, info) => {
  await signIn(page, "procurement@savanna.example");
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  for (const path of ["purchasing", "purchasing?tab=requests", "shipments", "shipments?tab=landed", "shipments?tab=rates", "suppliers?tab=samples"]) {
    await page.goto(`/${path}`);
    await expect(page.locator("#content h1")).toBeVisible();
    await check(page, path.replace("?tab=", "-"), info);
  }
  for (const [list, link, ready, name] of [
    ["/purchasing", /^PO-/, "Files", "order"],
    ["/shipments", /^SHP-/, "Landed cost", "shipment"],
    ["/suppliers", /Example Textiles/, "Samples", "supplier"],
  ] as const) {
    await page.goto(list);
    await page.getByRole("link", { name: link }).last().click();
    await expect(page.locator("#content").getByRole("heading", { name: ready, exact: true })).toBeVisible();
    await check(page, name, info);
  }
});

test("stock pages", async ({ page }, info) => {
  await signIn(page, "warehouse@savanna.example");
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  for (const path of ["stock", "stock?tab=low", "stock?tab=reservations", "stock?tab=transfers", "stock?tab=counts", "stock?tab=corrections", "stock?tab=history", "stock?tab=age", "warehouses"]) {
    await page.goto(`/${path}`);
    await expect(page.locator("#content h1")).toBeVisible();
    await check(page, path.replace("?tab=", "-"), info);
  }
  for (const [list, link, ready, name] of [
    ["/stock", /Microfibre cloth/, "Where it is", "product-stock"],
    ["/stock?tab=transfers", /^TRF-/, /^TRF-/, "transfer"],
  ] as const) {
    await page.goto(list);
    await page.getByRole("link", { name: link }).last().click();
    await expect(page.locator("#content").getByRole("heading", { name: ready })).toBeVisible();
    await check(page, name, info);
  }
});

test("platform pages", async ({ page }, info) => {
  await signIn(page, "platform.admin@tradeintel.example");
  await expect(page.getByRole("heading", { name: "Organisations" })).toBeVisible();
  await check(page, "platform", info);
  await page.getByRole("link", { name: /Savanna Supplies/ }).click();
  await expect(page.getByRole("button", { name: "Change plan" })).toBeVisible();
  await check(page, "platform-tenant", info);
  await page.getByRole("button", { name: "Change plan" }).click();
  await check(page, "platform-plan-dialog", info);
  for (const path of ["incidents", "plans", "health", "activity"]) {
    await page.goto(`/platform/${path}`);
    await expect(page.locator("#content h1")).toBeVisible();
    await check(page, `platform-${path}`, info);
  }
  await page.goto("/platform/plans");
  await page.getByRole("button", { name: "New plan" }).click();
  await check(page, "platform-new-plan", info);
});
