import { expect, signIn, test, unique } from "./support";

const CLOTH = "Microfibre cloth, 40 x 40 cm, 300 GSM";

test("from a supplier offer to a ranked product and a saved list", async ({ page, isMobile }) => {
  test.skip(isMobile);
  const supplier = unique("Pwani Traders");
  await signIn(page, "procurement@lakeside.example");
  await page.getByRole("link", { name: "Suppliers" }).click();
  await page.getByRole("button", { name: "Add supplier" }).click();
  await page.getByLabel("Name", { exact: true }).fill(supplier);
  await page.getByLabel("Country code").fill("ke");
  await expect(page.getByText("Kenya", { exact: true }).last()).toBeVisible();
  await page.getByRole("dialog").getByRole("button", { name: "Add supplier" }).click();
  await expect(page.getByText("Supplier added")).toBeVisible();

  await page.getByRole("button", { name: "Offers", exact: true }).click();
  await page.getByRole("button", { name: "Add offer" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Supplier").selectOption({ label: supplier });
  await dialog.getByLabel("Product").selectOption({ label: CLOTH });
  await dialog.getByLabel("Price").fill("20");
  await dialog.getByLabel("Smallest order, in piece").fill("100");
  await dialog.getByLabel("Days until delivery").fill("3");
  await dialog.getByRole("button", { name: "Add offer" }).click();
  const row = page.getByRole("row", { name: new RegExp(supplier) });
  // Other costs were left empty, so there is no total instead of one that is too low.
  await expect(row.getByText("Not known: freight, duty and other costs not entered")).toBeVisible();
  await row.getByRole("button", { name: "Withdraw" }).click();
  await page.getByLabel("Reason").fill("Costs were missing");
  await page.getByRole("dialog").getByRole("button", { name: "Withdraw offer" }).click();
  await expect(row.getByText("Withdrawn")).toBeVisible();

  await page.getByRole("link", { name: "Opportunities" }).click();
  await page.getByRole("link", { name: CLOTH }).click();
  await expect(page.getByText("KES 26.25 per piece, estimate for Example Textiles")).toBeVisible();
  await page.getByLabel("Competition").selectOption("Very weak");
  await page.getByRole("button", { name: "Save judgement" }).click();
  await expect(page.getByRole("row", { name: /Competition/ })).toContainText("100");

  await page.getByRole("link", { name: "All opportunities" }).click();
  await page.getByRole("button", { name: "Save this list" }).click();
  const list = unique("Shortlist");
  await page.getByRole("dialog").getByLabel("Name").fill(list);
  await page.getByRole("dialog").getByRole("button", { name: "Save list" }).click();
  await expect(page.getByText("List saved")).toBeVisible();
  await page.getByRole("button", { name: "Saved lists" }).click();
  await page.getByRole("button", { name: list }).click();
  await expect(page.getByText("Nothing here changes any more")).toBeVisible();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Ranking" }).click();
  await page.getByRole("button", { name: "Export as CSV" }).click();
  expect((await download).suggestedFilename()).toBe("opportunities.csv");
});

test("a question is answered by the worker with figures from the records", async ({ page, isMobile }) => {
  test.skip(isMobile);
  await signIn(page, "procurement@lakeside.example");
  await page.getByRole("link", { name: "Assistant" }).click();
  await expect(page.getByText(/No AI model is connected/)).toBeVisible();
  const question = `${unique("What should we import")} for Jane 0712 345 678?`;
  await page.getByLabel("Question").fill(question);
  await page.getByRole("button", { name: "Ask" }).click();
  const entry = page.getByRole("listitem").filter({ hasText: "for Jane [number]?" }).first();
  await expect(entry.getByText(/Score, with unknown parts counted as zero/).first()).toBeVisible({ timeout: 30_000 });
  await entry.getByText("Where the figures come from").click();
  await entry.getByRole("link", { name: /Open the record for Score/ }).first().click();
  await expect(page.getByRole("heading", { name: "How the score is made up" })).toBeVisible();
});

test("supervisors see the market but no costs", async ({ page, isMobile }) => {
  test.skip(isMobile);
  await signIn(page, "supervisor@lakeside.example");
  await expect(page.getByText("businesses surveyed")).toBeVisible();
  await expect(page.getByRole("link", { name: "Opportunities" })).toHaveCount(0);
  await expect(page.getByText("Best opportunities")).toHaveCount(0);
  const answers = page.waitForResponse((r) => r.url().includes("/api/v1/opportunities"));
  await page.goto("/opportunities");
  expect((await answers).status()).toBe(403);
  await expect(page.getByRole("alert")).toBeVisible();
});

test("the emergency switch stops the assistant for everyone", async ({ page, isMobile, browser }) => {
  test.skip(isMobile);
  await signIn(page, "platform.admin@tradeintel.example");
  await page.getByRole("link", { name: "Incidents" }).click();
  const change = async (button: string, confirm: string) => {
    await page.getByRole("button", { name: button }).click();
    await page.getByLabel("Reason").fill("Browser test");
    await page.getByRole("dialog").getByRole("button", { name: confirm }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  };
  await change("Stop: AI assistant", "Stop for everyone");
  try {
    const context = await browser.newContext();
    const other = await context.newPage();
    await signIn(other, "accounts@lakeside.example");
    await other.getByRole("link", { name: "Assistant" }).click();
    await expect(other.getByText("switched off for everyone")).toBeVisible();
    await expect(other.getByLabel("Question")).toHaveCount(0);
    await context.close();
  } finally {
    await change("Allow again: AI assistant", "Allow again");
  }
  await expect(page.getByText("Stopped", { exact: true })).toHaveCount(0);
});
