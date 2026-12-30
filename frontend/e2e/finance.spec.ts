import type { Browser, Page } from "@playwright/test";
import { expect, signIn, test, unique } from "./support";

async function open(browser: Browser, email: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await signIn(page, email);
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  return page;
}

test("an expense from the bill to the bank statement and the reports", async ({ browser, isMobile }) => {
  test.skip(isMobile);
  test.setTimeout(150_000);
  const owner = await open(browser, "owner@savanna.example");
  const books = await open(browser, "accounts@savanna.example");
  const payee = unique("Mfano Garage");
  const row = (page: Page) => page.getByRole("row").filter({ hasText: payee });

  await test.step("the accountant enters it and cannot approve it", async () => {
    await books.getByRole("link", { name: "Money", exact: true }).click();
    await books.getByRole("button", { name: "New expense" }).click();
    await books.getByLabel("Paid to").fill(payee);
    await books.getByLabel("Kind of cost").selectOption({ label: "Repairs" });
    await books.getByLabel("What for").fill("Brakes of the van");
    await books.getByLabel(/^Amount, KES/).fill("1160");
    await books.getByRole("button", { name: "Send for approval" }).click();
    await expect(row(books).getByText("Waits for approval")).toBeVisible();
    await expect(row(books).getByRole("button", { name: /^Approve/ })).toHaveCount(0);
  });

  await test.step("the owner approves, the accountant records the payment", async () => {
    await owner.getByRole("link", { name: "Money", exact: true }).click();
    await row(owner).getByRole("button", { name: /^Approve/ }).click();
    await expect(row(owner).getByText("Approved")).toBeVisible();
    await books.getByRole("button", { name: "What we owe" }).click();
    await row(books).getByRole("button", { name: /^Record payment/ }).click();
    await books.getByLabel("Account", { exact: true }).selectOption({ label: "Bank" });
    await books.getByLabel("Reference (optional)").fill(`FT-${payee}`);
    await books.getByRole("dialog").getByRole("button", { name: "Record payment" }).click();
    await expect(row(books)).toHaveCount(0);
  });

  await test.step("it is in the books, which agree with the records", async () => {
    await books.getByRole("link", { name: "Books", exact: true }).click();
    await books.getByRole("button", { name: "Post now" }).click();
    await expect(books.getByText("The books are up to date")).toBeVisible();
    await expect(books.getByRole("row", { name: /^Repairs/ })).toBeVisible();
    await books.getByLabel("Report").selectOption({ label: "Check of the books" });
    await expect(books.getByText("The books agree with stock, invoices, payments and orders.")).toBeVisible();
    await books.getByLabel("Report").selectOption({ label: "Balance sheet" });
    const total = async (name: string) =>
      (await books.getByRole("row", { name: new RegExp(`^${name}`) }).last().getByRole("cell").textContent())?.trim();
    await expect(books.getByRole("row", { name: /^Owed and owners/ })).toBeVisible();
    expect(await total("Total")).toBeTruthy();
    const own = await books.getByRole("row", { name: /^Total [\d,.]+$/ }).getByRole("cell").textContent();
    expect(own).toBe(await total("Owed and owners"));
  });

  await test.step("the bank statement is matched by its reference", async () => {
    await books.getByRole("link", { name: "Money", exact: true }).click();
    await books.getByRole("button", { name: "Bank statements" }).click();
    await books.getByRole("button", { name: "Import statement" }).click();
    const today = new Date().toLocaleDateString("en-CA");
    const other = unique("FEE");
    await books.getByLabel("File").setInputFiles({
      name: "statement.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(`Date,Reference,Details,Amount\n${today},FT-${payee},"Garage, Nairobi","-1,160.00"\n${today},${other},Charges,-55\n`),
    });
    await expect(books.getByLabel("Column with the date")).toHaveValue("0");
    await books.getByRole("dialog").getByRole("button", { name: "Import" }).click();
    await expect(books.getByText("2 new lines, 1 matched by reference")).toBeVisible();
    await expect(books.getByRole("row").filter({ hasText: other }).getByText("Nothing similar")).toBeVisible();
    await expect(books.getByRole("row").filter({ hasText: `FT-${payee}` })).toHaveCount(0);
  });
});

test("a reported payment finds its customer, in the sandbox", async ({ browser, isMobile }) => {
  test.skip(isMobile);
  test.setTimeout(120_000);
  const owner = await open(browser, "owner@lakeside.example");
  const wrote = unique("Lipa");

  await owner.getByRole("link", { name: "Connections", exact: true }).click();
  await expect(owner.getByText(/Nothing here reaches KRA eTIMS/)).toBeVisible();
  await owner.getByRole("button", { name: "Add sandbox connection" }).click();
  const name = unique("Till");
  await owner.getByLabel("Name").fill(name);
  await owner.getByRole("button", { name: "Add", exact: true }).click();
  await expect(owner.getByRole("heading", { name: "Secret of the connection" })).toBeVisible();
  await owner.getByRole("button", { name: "I have stored it" }).click();
  await owner.getByRole("button", { name: `Try ${name}` }).click();
  await owner.getByLabel(/^Amount/).fill("321");
  await owner.getByLabel("What the payer wrote").fill(wrote);
  await owner.getByRole("button", { name: "Send", exact: true }).click();
  await expect(owner.getByText(/Sent\. It appears/)).toBeVisible();

  const row = owner.getByRole("row").filter({ hasText: wrote });
  await expect
    .poll(async () => {
      await owner.goto("/money?tab=reported");
      await expect(owner.getByRole("table", { name: "Reported payments" })).toBeVisible();
      return row.getByText("The payer named no invoice or order of ours").count();
    }, { timeout: 20_000 })
    .toBe(1);
  await expect(row.getByText("Sandbox, no real money")).toBeVisible();
  await row.getByRole("button", { name: /^Choose customer/ }).click();
  await owner.getByLabel("Customer", { exact: true }).selectOption({ index: 1 });
  await owner.getByRole("button", { name: "Record KES 321" }).click();
  await expect(row).toHaveCount(0);
  await owner.getByLabel("Show").selectOption({ label: "All messages" });
  await expect(row.getByText(/^Recorded as RCT-/)).toBeVisible();
});

test("a salesperson enters costs and sees no reports", async ({ browser, isMobile }) => {
  test.skip(isMobile);
  const rep = await open(browser, "sales@savanna.example");
  await expect(rep.getByRole("link", { name: "Books", exact: true })).toHaveCount(0);
  await rep.getByRole("link", { name: "Money", exact: true }).click();
  await expect(rep.getByRole("button", { name: "New expense" })).toBeVisible();
  await expect(rep.getByRole("navigation", { name: "Money" }).getByRole("button")).toHaveText(["Expenses"]);
  await rep.goto("/books");
  await expect(rep.getByText("Journal", { exact: true })).toHaveCount(0);
});
