import { expect, signIn, test } from "./support";

test("a person in two organisations never sees one inside the other", async ({ page, context }) => {
  await signIn(page, "grace.shared@consultants.example");
  await page.getByRole("button", { name: /Savanna/ }).click();
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  await page.getByRole("link", { name: "People" }).click();
  await expect(page.getByRole("heading", { name: "People" })).toBeVisible();
  await expect(page.getByText("owner@savanna.example")).toBeVisible();
  await expect(page.getByText("lakeside.example")).toHaveCount(0);

  // A second tab switches organisation. The first must follow instead of showing or changing the old one.
  const second = await context.newPage();
  await second.goto("/organisations");
  await second.getByRole("button", { name: /Lakeside/ }).click();
  await expect(second.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  await expect(second.getByRole("link", { name: "People" })).toHaveCount(0);
  await expect(page.getByText("owner@savanna.example")).toHaveCount(0);
  await expect(page.getByText(/Lakeside Traders/).first()).toBeVisible();
  await expect(page.getByText("You do not have access to this page")).toBeVisible();
  await expect(second.getByText("Mombasa")).toHaveCount(0);
  await second.getByRole("link", { name: "Branches" }).click();
  await expect(second.getByRole("cell", { name: "Kisumu depot" })).toBeVisible();
});

test("nothing sensitive is kept in browser storage", async ({ page }) => {
  await signIn(page, "accounts@savanna.example");
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  await page.evaluate(() => navigator.serviceWorker.ready.then(() => undefined));
  await page.reload();
  await page.getByRole("link", { name: "Branches" }).click();
  await expect(page.getByRole("cell", { name: "Nairobi branch" })).toBeVisible();
  const stored = await page.evaluate(async () => {
    const urls: string[] = [];
    for (const name of await caches.keys()) {
      for (const r of await (await caches.open(name)).keys()) urls.push(r.url);
    }
    return { local: localStorage.length, session: sessionStorage.length, urls, cookie: document.cookie };
  });
  expect(stored.local + stored.session).toBe(0);
  expect(stored.cookie).toBe("");
  expect(stored.urls.length).toBeGreaterThan(5);
  expect(stored.urls.filter((u) => u.includes("/api/"))).toEqual([]);
});

test("signing out ends the session and clears the screen", async ({ page }) => {
  await signIn(page, "sales@savanna.example");
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  await page.goBack();
  await page.goto("/branches");
  await expect(page).toHaveURL(/\/login$/);
});

test("an expired access token is renewed without interrupting the person", async ({ page, context }) => {
  await signIn(page, "procurement@savanna.example");
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  await context.clearCookies({ name: /access/ });
  await page.getByRole("link", { name: "Branches" }).click();
  await expect(page.getByRole("cell", { name: "Nairobi branch" })).toBeVisible();
});
