import type { Page } from "@playwright/test";
import { expect, signIn, test, unique } from "./support";

const PHOTO = {
  name: "label.png",
  mimeType: "image/png",
  buffer: Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAEAAAAAwCAIAAAAuKetIAAAAU0lEQVR4nO3PQQ3AIADAQMAATnmifyJ4XJb0FLRz3zP+bOmAVw1oDWgNaA1oDWgNaA1oDWgNaA1oDWgNaA1oDWgNaA1oDWgNaA1oDWgNaA1oDWgfRuIBUzh9pNcAAAAASUVORK5CYII=",
    "base64",
  ),
};

async function fillSurvey(page: Page, shop: string, price: string) {
  await page.getByRole("button", { name: "New survey" }).click();
  await page.getByLabel("New business").check();
  await page.getByLabel("Business name").fill(shop);
  await page.getByLabel("Town").fill("Nairobi");
  await page.getByLabel("Category").selectOption({ label: "Microfibre and cleaning" });
  await page.getByLabel("Product", { exact: true }).selectOption({ label: "Microfibre cloth, 40 x 40 cm, 300 GSM" });
  await page.getByLabel("Price is for one").selectOption("carton");
  await page.getByLabel("They pay (KES)").fill(price);
}

test("a survey made offline arrives once, is rejected, corrected and approved", async ({ page, context, browser, isMobile }) => {
  test.setTimeout(150_000);
  // Different organisations, so that the two projects do not meet.
  const domain = isMobile ? "lakeside.example" : "savanna.example";
  const shop = unique("Offline shop");
  await signIn(page, `marketer@${domain}`);
  await page.goto("/field");
  await expect(page.getByText(/Products and businesses were updated/)).toBeVisible();
  await page.evaluate(() => navigator.serviceWorker.ready.then(() => undefined));
  await page.reload();
  await expect(page.getByRole("heading", { name: "Sent by you" })).toBeVisible();

  await test.step("record without a connection, across a reload", async () => {
    await context.setOffline(true);
    await page.goto("/field");
    await expect(page.getByText("Recording as Brian Kiptoo")).toBeVisible({ timeout: 20_000 });
    await fillSurvey(page, shop, "8000");
    await page.locator("input[type=file]").setInputFiles(PHOTO);
    await expect(page.getByAltText("Photo 1")).toBeVisible();
    await expect(page.getByText("Saved on this device.")).toBeVisible();
    await page.reload();
    await expect(page.getByLabel("They pay (KES)")).toHaveValue("8000", { timeout: 20_000 });
    await expect(page.getByAltText("Photo 1")).toBeVisible();
    await page.getByRole("button", { name: "Finish and send" }).click();
    await expect(page.getByText("Waiting to be sent", { exact: true })).toBeVisible();
    await expect(page.getByText("No connection. You can keep recording")).toBeVisible();
  });

  await test.step("it is sent by itself when the connection returns", async () => {
    await context.setOffline(false);
    await expect(page.getByText("Survey sent")).toBeVisible({ timeout: 30_000 });
    await expect(page.getByText("No unsent surveys")).toBeVisible();
    await page.reload();
    await expect(page.getByRole("link", { name: shop })).toHaveCount(1);
  });

  const other = await browser.newContext();
  const supervisor = await other.newPage();
  await test.step("the supervisor sees figures and photo, and rejects", async () => {
    await signIn(supervisor, `supervisor@${domain}`);
    await supervisor.goto("/research");
    await supervisor.getByRole("link", { name: shop }).click();
    await expect(supervisor.getByText("KES 8,000 per carton")).toBeVisible();
    await expect(supervisor.getByText("KES 40 per piece")).toBeVisible();
    await supervisor.getByRole("button", { name: "Open photo 1" }).click();
    await expect(supervisor.getByRole("dialog").getByRole("img")).toBeVisible();
    await supervisor.keyboard.press("Escape");
    await supervisor.getByRole("button", { name: "Reject" }).click();
    await supervisor.getByLabel("What has to be corrected?").fill("Is this price per carton of 200?");
    await supervisor.getByRole("button", { name: "Reject survey" }).click();
    await expect(supervisor.getByText("Survey rejected")).toBeVisible();
  });

  await test.step("the marketer corrects it", async () => {
    await page.reload();
    await expect(page.getByText("To correct: Is this price per carton of 200?")).toBeVisible();
    await page.getByRole("link", { name: shop }).click();
    await page.getByRole("button", { name: "Correct this survey" }).click();
    await page.getByLabel("They pay (KES)").fill("9000");
    await page.getByRole("button", { name: "Finish and send" }).click();
    await expect(page.getByText("Survey sent")).toBeVisible();
  });

  await test.step("the supervisor approves the correction", async () => {
    await supervisor.reload();
    await expect(supervisor.getByText("KES 9,000 per carton")).toBeVisible();
    await supervisor.getByRole("button", { name: "Approve" }).click();
    await expect(supervisor.getByText("Survey approved")).toBeVisible();
    await expect(supervisor.getByText("Corrected by Brian Kiptoo")).toBeVisible();
  });
  await other.close();
});

test("signing out asks about unsent surveys and then leaves nothing behind", async ({ page, context, isMobile }) => {
  test.skip(isMobile);
  await signIn(page, "marketer@lakeside.example");
  await page.goto("/field");
  await expect(page.getByText(/Products and businesses were updated/)).toBeVisible();
  await fillSurvey(page, unique("Unsent"), "100");
  await expect(page.getByText("Saved on this device.")).toBeVisible();
  await page.getByRole("link", { name: "Overview" }).click();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "One survey was not sent" })).toBeVisible();
  await page.getByRole("button", { name: "Delete and sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
  const left = await page.evaluate(async () => {
    const db = await new Promise<IDBDatabase>((done) => {
      const r = indexedDB.open("tradeintel-field");
      r.onsuccess = () => done(r.result);
    });
    const counts: number[] = [];
    for (const name of Array.from(db.objectStoreNames)) {
      counts.push(
        await new Promise((done) => {
          const r = db.transaction(name).objectStore(name).count();
          r.onsuccess = () => done(r.result);
        }),
      );
    }
    return counts;
  });
  expect(left.every((n) => n === 0)).toBe(true);
  // Without a stored profile there is no offline access either.
  await context.setOffline(true);
  await page.goto("/field");
  await expect(page.getByRole("heading", { name: "Sign in needed" })).toBeVisible({ timeout: 20_000 });
  await context.setOffline(false);
});

test("a suspended marketer keeps the survey but cannot send it", async ({ page, context, browser, isMobile }) => {
  test.skip(isMobile);
  test.setTimeout(150_000);
  const admin = await (await browser.newContext()).newPage();
  await signIn(admin, "admin@lakeside.example");
  await signIn(page, "marketer@lakeside.example");
  await page.goto("/field");
  await expect(page.getByText(/Products and businesses were updated/)).toBeVisible();
  await page.evaluate(() => navigator.serviceWorker.ready.then(() => undefined));
  await context.setOffline(true);
  await fillSurvey(page, unique("Suspended"), "100");
  await page.getByRole("button", { name: "Finish and send" }).click();
  await expect(page.getByText("Waiting to be sent", { exact: true })).toBeVisible();

  const command = async (button: string, confirm: string) => {
    await admin.goto("/people");
    await admin.getByRole("button", { name: "Manage Brian Kiptoo" }).click();
    await admin.getByRole("button", { name: button }).click();
    await admin.getByLabel("Reason").fill("End to end test");
    await admin.getByRole("button", { name: confirm }).click();
    await expect(admin.getByRole("dialog")).toHaveCount(0);
  };
  await command("Suspend", "Suspend member");
  await context.setOffline(false);
  await expect(page.getByText("The server did not accept this sign-in")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText("Waiting to be sent", { exact: true })).toBeVisible();
  await command("Reactivate", "Reactivate member");
  await page.getByRole("button", { name: "Send now" }).click();
  await expect(page.getByText("Survey sent")).toBeVisible();
  await admin.context().close();
});
