import { expect, signIn, test } from "./support";

/** After each release, on staging. Changes nothing and reads no mail. */
test("people of two organisations open their pages", async ({ browser, page, isMobile }) => {
  test.skip(isMobile);
  test.setTimeout(120_000);
  await signIn(page, "procurement@savanna.example");
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  for (const path of ["customers", "catalogue", "purchasing", "shipments", "stock", "settings"]) {
    await page.goto(`/${path}`);
    await expect(page.locator("#content h1")).toBeVisible();
    await expect(page.getByText("Loading", { exact: true })).toHaveCount(0);
    await expect(page.getByRole("alert")).toHaveCount(0);
  }
  await expect(page.getByText("Lakeside")).toHaveCount(0);

  const other = await (await browser.newContext()).newPage();
  await signIn(other, "sales@lakeside.example");
  await other.goto("/sales");
  await expect(other.locator("#content h1")).toBeVisible();
  await expect(other.getByRole("alert")).toHaveCount(0);
  await expect(other.getByText("Savanna")).toHaveCount(0);
});
