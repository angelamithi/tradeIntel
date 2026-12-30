import { expect, linkFrom, signIn, test, totp, unique } from "./support";

const NEW_PASSWORD = "Mvua-nyingi-2026";

test("a new organisation from creation to a revoked member", async ({ browser, page }) => {
  test.setTimeout(240_000);
  const slug = unique("e2e");
  const owner = `owner@${slug}.example`;
  const marketer = `marketer@${slug}.example`;
  const name = `Maji Traders ${slug}`;

  await test.step("platform administrator creates the organisation", async () => {
    await signIn(page, "platform.admin@tradeintel.example");
    await page.getByRole("button", { name: "Create organisation" }).click();
    const dialog = page.getByRole("dialog");
    await dialog.getByLabel("Name", { exact: true }).fill(name);
    await dialog.getByLabel("Short name").fill(slug);
    await dialog.getByLabel("Owner email").fill(owner);
    await dialog.getByRole("button", { name: "Create organisation" }).click();
    await expect(page.getByRole("heading", { name })).toBeVisible();
    await expect(page.getByText("0 of 10 in use")).toBeVisible();
  });

  const ownerContext = await browser.newContext();
  const ownerPage = await ownerContext.newPage();
  await test.step("owner accepts, then must turn on two-step sign-in", async () => {
    await ownerPage.goto(await linkFrom(owner));
    await expect(ownerPage.getByRole("heading", { name: `Join ${name}` })).toBeVisible();
    expect(ownerPage.url()).not.toContain("token");
    await ownerPage.getByLabel("Your name").fill("Zawadi Owner");
    await ownerPage.getByLabel("Password").fill(NEW_PASSWORD);
    await ownerPage.getByRole("button", { name: "Create account and join" }).click();
    await expect(ownerPage.getByRole("heading", { name: "Sign in" })).toBeVisible();
    await signIn(ownerPage, owner, { password: NEW_PASSWORD });
    await expect(ownerPage.getByText("you need to turn this on before you can continue")).toBeVisible();
    await ownerPage.goto("/people");
    await expect(ownerPage).toHaveURL(/\/account$/);

    await ownerPage.getByRole("button", { name: "Turn on" }).click();
    await ownerPage.getByLabel("Your password").fill(NEW_PASSWORD);
    await ownerPage.getByRole("button", { name: "Continue" }).click();
    await ownerPage.getByText("I cannot scan it").click();
    const secret = await ownerPage.getByText("Enter this key in the app:").locator("strong").innerText();
    await ownerPage.getByLabel("Code").fill(await totp(owner, secret));
    await ownerPage.getByRole("button", { name: "Turn on" }).click();
    await expect(ownerPage.getByText("Save these recovery codes")).toBeVisible();
    await ownerPage.getByRole("button", { name: "I have saved them" }).click();
    await ownerPage.getByRole("link", { name: "Overview" }).click();
    await expect(ownerPage.getByRole("heading", { name: "Welcome, Zawadi" })).toBeVisible();
  });

  await test.step("owner adds a branch and invites a marketer limited to it", async () => {
    await ownerPage.getByRole("link", { name: "Branches" }).click();
    await ownerPage.getByRole("button", { name: "Add branch" }).click();
    const dialog = ownerPage.getByRole("dialog");
    await dialog.getByLabel("Code").fill("nbo");
    await dialog.getByLabel("Name").fill("Nairobi");
    await dialog.getByRole("button", { name: "Add branch" }).click();
    await expect(ownerPage.getByRole("cell", { name: "NBO" })).toBeVisible();

    await ownerPage.getByRole("link", { name: "People" }).click();
    await ownerPage.getByRole("button", { name: "Invite someone" }).click();
    await ownerPage.getByRole("dialog").getByLabel("Email").fill(marketer);
    await ownerPage.getByLabel("Role 1", { exact: true }).selectOption("Field marketer");
    await ownerPage.getByRole("button", { name: "Send invitation" }).click();
    await expect(ownerPage.getByText("is on its way")).toBeVisible();
  });

  const marketerContext = await browser.newContext();
  const marketerPage = await marketerContext.newPage();
  await test.step("marketer joins and sees only what the role allows", async () => {
    await marketerPage.goto(await linkFrom(marketer));
    await marketerPage.getByLabel("Your name").fill("Baraka Marketer");
    await marketerPage.getByLabel("Password").fill(NEW_PASSWORD);
    await marketerPage.getByRole("button", { name: "Create account and join" }).click();
    await signIn(marketerPage, marketer, { password: NEW_PASSWORD });
    await expect(marketerPage.getByRole("heading", { name: "Welcome, Baraka" })).toBeVisible();
    for (const hidden of ["People", "Roles", "Activity"]) {
      await expect(marketerPage.getByRole("link", { name: hidden })).toHaveCount(0);
    }
  });

  await test.step("owner suspends the marketer, who loses access at once", async () => {
    await ownerPage.reload();
    await ownerPage.getByRole("button", { name: "Manage Baraka Marketer" }).click();
    await ownerPage.getByRole("button", { name: "Suspend" }).click();
    await ownerPage.getByLabel("Reason").fill("Contract ended");
    await ownerPage.getByRole("button", { name: "Suspend member" }).click();
    await expect(ownerPage.getByText("Member suspended")).toBeVisible();
    await marketerPage.reload();
    await expect(marketerPage.getByRole("heading", { name: "You no longer have access" })).toBeVisible();
    await ownerPage.getByRole("link", { name: "Activity" }).click();
    await expect(ownerPage.getByText("Reason: Contract ended")).toBeVisible();
  });
  await ownerContext.close();
  await marketerContext.close();
});

test("password reset by email", async ({ page }) => {
  const address = "warehouse@lakeside.example";
  await page.goto("/login");
  await page.getByRole("link", { name: "Forgot your password?" }).click();
  await page.getByLabel("Email").fill(address);
  await page.getByRole("button", { name: "Email me a link" }).click();
  await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();
  await page.goto(await linkFrom(address));
  await page.getByLabel("New password").fill("password1234");
  await page.getByRole("button", { name: "Change password" }).click();
  await expect(page.getByText("Choose a less predictable password")).toBeVisible();
  const seeded = process.env.TI_SEED_PASSWORD ?? "";
  await page.getByLabel("New password").fill(seeded);
  await page.getByRole("button", { name: "Change password" }).click();
  await signIn(page, address);
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
});
