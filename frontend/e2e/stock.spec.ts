import type { Browser, Page } from "@playwright/test";
import { expect, signIn, test, unique } from "./support";

const CLOTH = "Microfibre cloth, 40 x 40 cm, 300 GSM";

async function open(browser: Browser, email: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await signIn(page, email);
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  return page;
}
const figure = (page: Page, name: string) => page.locator("dl > div").filter({ hasText: new RegExp(`^${name}`) }).locator("dd");

test("stock from opening to a transfer, a count and a correction", async ({ browser, isMobile }) => {
  test.skip(isMobile);
  test.setTimeout(120_000);
  const owner = await open(browser, "owner@lakeside.example");
  const manager = await open(browser, "warehouse@lakeside.example");
  const keeper = await open(browser, "attendant@lakeside.example");
  const code = unique("B").toUpperCase().slice(-10);
  let product = "";

  await test.step("a new bin and opening stock, approved by somebody else", async () => {
    await owner.getByRole("link", { name: "Stock", exact: true }).click();
    await owner.getByRole("link", { name: "Warehouses and bins" }).click();
    await owner.getByRole("button", { name: /^Add bin to/ }).first().click();
    await owner.getByLabel("Code").fill(code);
    await owner.getByRole("dialog").getByRole("button", { name: "Add bin" }).click();
    await expect(owner.getByText(code, { exact: true })).toBeVisible();
    const warehouse = (await owner.getByRole("list").filter({ hasText: code }).last().getAttribute("aria-label"))?.replace("Bins of ", "") ?? "";
    await owner.goto("/stock");
    await owner.getByRole("link", { name: CLOTH }).click();
    await expect(owner.getByRole("heading", { name: CLOTH })).toBeVisible();
    product = owner.url();
    await owner.getByRole("button", { name: "Enter opening stock" }).click();
    await owner.getByRole("dialog").getByLabel("Warehouse").selectOption({ label: warehouse });
    await owner.getByLabel("Bin", { exact: true }).selectOption({ label: code });
    await owner.getByLabel("Quantity, piece").fill("100");
    await owner.getByLabel("Cost of one, KES").fill("10");
    await owner.getByLabel("Where do these figures come from?").fill(`Shelf list ${code}`);
    await owner.getByRole("button", { name: "Send for approval" }).click();
    await owner.goto("/stock?tab=corrections");
    const mine = owner.getByRole("listitem").filter({ hasText: `Shelf list ${code}` });
    await expect(mine.getByText("Waits for approval")).toBeVisible();
    await expect(mine.getByRole("button", { name: /^Approve/ })).toHaveCount(0);
    await manager.goto("/stock?tab=corrections");
    await manager.getByRole("listitem").filter({ hasText: `Shelf list ${code}` }).getByRole("button", { name: /^Approve/ }).click();
    await expect(manager.getByText("Correction approved and booked")).toBeVisible();
  });

  await test.step("the attendant moves goods, and sees no money", async () => {
    await keeper.goto(product);
    const row = keeper.getByRole("table", { name: "Places" }).getByRole("row").filter({ hasText: `, ${code}` });
    await expect(row.getByText("100 pieces")).toBeVisible();
    await expect(keeper.getByText(/KES/)).toHaveCount(0);
    await row.getByRole("button", { name: /^Move/ }).click();
    await keeper.getByLabel("To bin").selectOption({ label: "HOLD (on hold)" });
    await keeper.getByLabel("Quantity, piece").fill("10");
    await keeper.getByRole("dialog").getByRole("button", { name: "Move goods" }).click();
    await expect(row.getByText("90 pieces")).toBeVisible();
    // Off hold is for people who judge quality.
    await keeper.getByRole("button", { name: /^Move batch .* in HOLD/ }).first().click();
    await expect(keeper.getByText("No other bin you may use")).toBeVisible();
    await keeper.keyboard.press("Escape");
  });

  await test.step("damage is reported and approved", async () => {
    await owner.goto(product);
    const before = await figure(owner, "On hand").innerText();
    await keeper.getByRole("button", { name: new RegExp(`^Correct batch .* in ${code}`) }).click();
    await keeper.getByLabel("Quantity, piece").fill("5");
    await keeper.getByLabel("Explain").fill(`Torn, shelf ${code}`);
    await keeper.getByRole("button", { name: "Send for approval" }).click();
    await manager.goto("/stock?tab=corrections");
    await manager.getByRole("listitem").filter({ hasText: `Torn, shelf ${code}` }).getByRole("button", { name: /^Approve/ }).click();
    await expect(manager.getByText("Correction approved and booked")).toBeVisible();
    await owner.goto(product);
    await expect(owner.getByText("Damaged").first()).toBeVisible();
    await expect(figure(owner, "On hand")).not.toHaveText(before);
  });

  await test.step("a scanned code opens the product", async () => {
    await keeper.goto("/stock");
    await keeper.getByLabel("Find or scan").fill("MF-4040-300");
    await keeper.keyboard.press("Enter");
    await expect(keeper.getByRole("heading", { name: CLOTH })).toBeVisible();
  });

  await test.step("a transfer arrives short and the rest is written off", async () => {
    await manager.goto("/stock?tab=transfers");
    await manager.getByRole("button", { name: "New transfer" }).click();
    await manager.getByLabel("From").selectOption({ index: 1 });
    await manager.getByLabel("To", { exact: true }).selectOption({ index: 1 });
    await manager.getByRole("group", { name: "Product 1" }).getByLabel("Product").selectOption({ index: 1 });
    await manager.getByLabel("Quantity", { exact: true }).fill("12");
    await manager.getByRole("button", { name: "Create transfer" }).click();
    await manager.waitForURL(/\/transfers\//);
    await manager.getByRole("button", { name: "Send the goods" }).click();
    await expect(manager.getByText("On the way", { exact: true })).toBeVisible();
    await keeper.goto(manager.url());
    await keeper.getByRole("button", { name: "Receive goods" }).click();
    await keeper.getByLabel(/^Arrived in good order/).first().fill("9");
    await keeper.getByRole("button", { name: "Record arrival" }).click();
    await expect(keeper.getByText("3 pieces on the way")).toBeVisible();
    await expect(manager.getByRole("button", { name: "The rest is lost" })).toHaveCount(0);
    await owner.goto(manager.url());
    await owner.getByRole("button", { name: "The rest is lost" }).click();
    await owner.getByLabel("Reason").fill("Not on the lorry");
    await owner.getByRole("button", { name: "Write off", exact: true }).click();
    await expect(owner.getByText("Finished")).toBeVisible();
    await expect(owner.getByText("3 pieces lost")).toBeVisible();
  });

  await test.step("a blind count finds a difference", async () => {
    await manager.goto("/stock?tab=counts");
    await manager.getByRole("button", { name: "Start a count" }).click();
    await manager.getByRole("dialog").getByLabel("Warehouse").selectOption({ index: 1 });
    await manager.getByRole("button", { name: "Start count" }).click();
    await manager.waitForURL(/\/counts\//);
    await expect(manager.getByText("Being counted")).toBeVisible();
    await keeper.goto(manager.url());
    const boxes = keeper.getByLabel(/^Counted, /);
    await expect(boxes.first()).toBeVisible();
    const n = await boxes.count();
    for (let i = 0; i < n; i++) await boxes.nth(i).fill("400");
    await keeper.getByRole("button", { name: "Save counts" }).click();
    await keeper.getByRole("button", { name: "Send for approval" }).click();
    await expect(keeper.getByText("Somebody who did not count has to decide.")).toBeVisible();
    await manager.reload();
    await expect(manager.getByText(/too many|missing/).first()).toBeVisible();
    await manager.getByRole("button", { name: "Count again" }).click();
    await manager.getByLabel("Reason").fill("All the same number");
    await manager.getByRole("button", { name: "Send back" }).click();
    await expect(manager.getByText("Being counted")).toBeVisible();
    await manager.getByRole("button", { name: "Cancel count" }).click();
    await manager.getByLabel("Reason").fill("End of the test");
    await manager.getByRole("dialog").getByRole("button", { name: "Cancel count" }).click();
    await expect(manager.getByText("Cancelled", { exact: true })).toBeVisible();
  });

  await test.step("the books add up", async () => {
    await owner.goto("/stock?tab=history");
    await owner.getByRole("button", { name: "Check now" }).click();
    await expect(owner.getByText(/^Everything agrees/)).toBeVisible();
  });
});

test("goods are reserved and released", async ({ page, isMobile }) => {
  test.skip(isMobile);
  await signIn(page, "sales@savanna.example");
  await page.getByRole("link", { name: "Stock", exact: true }).click();
  await page.getByRole("link", { name: CLOTH }).click();
  const note = unique("Offer");
  await page.getByRole("button", { name: "Reserve", exact: true }).click();
  await page.getByRole("dialog").getByLabel("Warehouse").selectOption({ label: "Nairobi store" });
  await page.getByLabel("Quantity, piece").fill("999999");
  await page.getByLabel("For what?").fill(note);
  await page.getByRole("dialog").getByRole("button", { name: "Reserve" }).click();
  await expect(page.getByText(/Only .* are available/)).toBeVisible();
  await page.getByLabel("Quantity, piece").fill("10");
  await page.getByRole("dialog").getByRole("button", { name: "Reserve" }).click();
  await page.goto("/stock?tab=reservations");
  const row = page.getByRole("row").filter({ hasText: note });
  await row.getByRole("button", { name: /^Release/ }).click();
  await page.getByLabel("Reason").fill("Not needed");
  await page.getByRole("button", { name: "Release goods" }).click();
  await expect(row).toHaveCount(0);
});
