import { readFileSync } from "node:fs";
import { PASSWORD, expect, signIn, test, unique } from "./support";

test("support looks only after the owner allowed it, and changes nothing", async ({ browser, page, isMobile }) => {
  test.skip(isMobile);
  test.setTimeout(180_000);
  // Seeded: support asked to see the stock of Lakeside.
  await signIn(page, "platform.admin@tradeintel.example");
  await page.getByRole("link", { name: /Lakeside/ }).click();
  await expect(page.getByText("Waiting for a decision")).toBeVisible();
  await expect(page.getByRole("button", { name: "Look", exact: true })).toHaveCount(0);

  const owner = await (await browser.newContext()).newPage();
  await signIn(owner, "owner@lakeside.example");
  await owner.goto("/settings?tab=support");
  await owner.getByRole("button", { name: "Decide what to show" }).click();
  await expect(owner.getByRole("dialog").getByLabel("Stock")).toBeChecked();
  await owner.getByRole("button", { name: "Allow looking" }).click();
  await expect(owner.getByRole("button", { name: "End access now" })).toBeVisible();

  await page.reload();
  await page.getByRole("button", { name: "Look", exact: true }).click();
  await expect(page.getByText("You are looking into Lakeside")).toBeVisible();
  await expect(page.getByRole("link", { name: "Money" })).toHaveCount(0);
  await page.getByRole("link", { name: "Stock" }).click();
  await expect(page.getByRole("link", { name: /Microfibre cloth/ }).first()).toBeVisible();

  await owner.goto("/activity");
  await expect(owner.getByText("Support opened a page").first()).toBeVisible();
  await owner.goto("/settings?tab=support");
  await owner.getByRole("button", { name: "End access now" }).click();
  await expect(owner.getByRole("button", { name: "End access now" })).toHaveCount(0);
  await page.reload();
  await expect(page.getByRole("heading", { name: "You no longer have access" })).toBeVisible();
});

test("an owner takes a copy and changes their mind about closing", async ({ page, isMobile }) => {
  test.skip(isMobile);
  test.setTimeout(120_000);
  await signIn(page, "owner@lakeside.example");
  await page.goto("/leaving");
  await page.getByRole("button", { name: "Make a copy" }).click();
  await page.getByLabel("Your password").fill(PASSWORD);
  await page.getByRole("button", { name: "Make the copy" }).click();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download" }).first().click({ timeout: 60_000 });
  const file = await (await download).path();
  expect(readFileSync(file).subarray(0, 2).toString()).toBe("PK");

  await page.getByRole("button", { name: "Close the organisation" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name of the organisation").fill("Something else");
  await dialog.getByLabel("Reason").fill("Browser test");
  await dialog.getByLabel("Your password").fill(PASSWORD);
  await dialog.getByRole("button", { name: "Ask to close it" }).click();
  await expect(dialog.getByRole("alert")).toContainText("not the name");
  await dialog.getByLabel("Name of the organisation").fill("Lakeside Traders Ltd (fictional)");
  await dialog.getByRole("button", { name: "Ask to close it" }).click();
  await expect(page.getByText(/It closes on/)).toBeVisible();
  await page.getByRole("button", { name: "Do not close" }).click();
  await expect(page.getByText(/It closes on/)).toHaveCount(0);
});

test("a request about personal data from start to end", async ({ page, isMobile }) => {
  test.skip(isMobile);
  await signIn(page, "admin@lakeside.example");
  await page.goto("/settings?tab=privacy");
  const person = `Person ${unique("p")}`;
  await page.getByRole("button", { name: "New request" }).click();
  await page.getByLabel("Name", { exact: true }).fill(person);
  await page.getByLabel("How to reach them").fill("0700000123");
  await page.getByRole("button", { name: "Write down" }).click();
  await expect(page.getByText(new RegExp(person))).toBeVisible();
  await page.getByLabel("Name or number").fill(person);
  await page.getByRole("button", { name: "Find", exact: true }).click();
  await expect(page.getByText("Earlier request")).toBeVisible();
  await page.getByRole("listitem").filter({ hasText: `${person}:` }).getByRole("button", { name: /^Close/ }).click();
  await page.getByLabel("How you checked who asked").fill("Called the number");
  await page.getByLabel("What you answered").fill("Nothing is kept besides this request");
  await page.getByRole("button", { name: "Close request" }).click();
  await expect(page.getByText(`${person}: wants`)).toHaveCount(0);
});

test("a message reaches people, and a part that is left out disappears", async ({ browser, page, isMobile }) => {
  test.skip(isMobile);
  test.setTimeout(120_000);
  await signIn(page, "platform.admin@tradeintel.example");
  await page.getByRole("link", { name: "Incidents" }).click();
  const message = `Work on the system ${unique("m")}`;
  await page.getByRole("button", { name: "New message" }).click();
  await page.getByLabel("Message", { exact: true }).fill(message);
  await page.getByRole("button", { name: "Publish message" }).click();
  await expect(page.getByRole("listitem").filter({ hasText: message })).toBeVisible();

  const leaveOut = async (checked: boolean) => {
    await page.goto("/platform");
    await page.getByRole("link", { name: /Lakeside/ }).click();
    await page.getByRole("button", { name: "Change plan" }).click();
    await page.getByRole("dialog").getByLabel("Books").setChecked(checked);
    await page.getByRole("dialog").getByRole("button", { name: "Change plan" }).click();
    await expect(page.getByRole("dialog")).toHaveCount(0);
  };
  await leaveOut(true);
  const other = await (await browser.newContext()).newPage();
  try {
    await signIn(other, "accounts@lakeside.example");
    await expect(other.getByText(message)).toBeVisible();
    await expect(other.getByRole("link", { name: "Books" })).toHaveCount(0);
  } finally {
    await leaveOut(false);
  }
  await page.goto("/platform/incidents");
  await page.getByRole("listitem").filter({ hasText: message }).getByRole("button", { name: "Take down" }).click();
  await other.reload();
  await expect(other.getByRole("link", { name: "Books" })).toBeVisible();
  await expect(other.getByText(message)).toHaveCount(0);
});
