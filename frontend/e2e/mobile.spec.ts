import { expect, signIn, test } from "./support";

test("phone navigation through the bottom bar and menu", async ({ page, isMobile }) => {
  test.skip(!isMobile);
  await signIn(page, "supervisor@savanna.example");
  const bar = page.getByRole("navigation", { name: "Main" });
  await bar.getByRole("link", { name: "Customers" }).click();
  await expect(page.getByRole("link", { name: /Upendo/ })).toBeVisible();
  await bar.getByRole("button", { name: "Menu" }).click();
  await page.getByRole("dialog").getByRole("link", { name: "Settings" }).click();
  await expect(page.getByRole("heading", { name: "Settings" })).toBeVisible();
  await expect(page.getByRole("dialog")).toHaveCount(0);
});
