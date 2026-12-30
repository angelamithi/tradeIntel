import AxeBuilder from "@axe-core/playwright";
import { expect, signIn, test, unique } from "./support";

test("a person added by hand signs in once with a temporary password and chooses their own", async ({ browser, page, isMobile }, info) => {
  test.skip(isMobile);
  test.setTimeout(120_000);
  const address = `${unique("hand")}@savanna.example`;
  await signIn(page, "owner@savanna.example");
  await page.goto("/people");
  await page.getByRole("button", { name: "Add person" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Email").fill(address);
  await dialog.getByLabel("Role 1", { exact: true }).selectOption("Field marketer");
  await dialog.getByRole("button", { name: "Add person" }).click();
  await expect(dialog.getByText("Person added")).toBeVisible();
  const temporary = await dialog.locator("dd.font-mono").innerText();
  expect(temporary).toMatch(/^[a-z2-9]{4}(-[a-z2-9]{4}){4}$/);
  expect((await new AxeBuilder({ page }).include("[role=dialog]").analyze()).violations).toEqual([]);
  await page.screenshot({ path: info.outputPath("person-added.png") });
  await dialog.getByRole("button", { name: "Done" }).click();

  const other = await (await browser.newContext()).newPage();
  const enter = async (password: string) => {
    await other.goto("/login");
    await other.getByLabel("Email").fill(address);
    await other.getByLabel("Password").fill(password);
    await other.getByRole("button", { name: "Sign in" }).click();
  };
  await enter(temporary);
  await expect(other.getByRole("heading", { name: /^Join Savanna/ })).toBeVisible();
  expect(other.url()).not.toContain(temporary);
  await other.getByLabel("Your name").fill("Neema Mpya");
  await other.getByLabel("Choose a password").fill("Embe-ngazi-mto-9");
  await other.getByRole("button", { name: "Create account and join" }).click();
  await expect(other.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await enter("Embe-ngazi-mto-9");
  await expect(other.getByRole("heading", { name: "Welcome, Neema" })).toBeVisible();

  await page.reload();
  await expect(page.getByText("Neema Mpya")).toBeVisible();
  await page.goto("/people?tab=invitations");
  await expect(page.getByRole("row", { name: new RegExp(address) })).toContainText("Temporary password");
});
