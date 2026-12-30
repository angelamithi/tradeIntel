import { readFileSync } from "node:fs";
import type { Browser, Page } from "@playwright/test";
import { expect, signIn, test, unique } from "./support";

const CLOTH = "Microfibre cloth, 40 x 40 cm, 300 GSM";

async function open(browser: Browser, email: string): Promise<Page> {
  const page = await (await browser.newContext()).newPage();
  await signIn(page, email);
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  return page;
}
const status = (page: Page, text: string) => expect(page.locator("header, #content").getByText(text, { exact: true }).first()).toBeVisible();

test("a sale from the quotation to a corrected and paid invoice", async ({ browser, isMobile }) => {
  test.skip(isMobile);
  test.setTimeout(150_000);
  const owner = await open(browser, "owner@lakeside.example");
  const rep = await open(browser, "sales@lakeside.example");
  const keeper = await open(browser, "attendant@lakeside.example");
  const books = await open(browser, "accounts@lakeside.example");
  const shop = unique("Mfano Shop");
  let order = "";
  let delivery = "";
  let invoice = "";

  await test.step("a new customer gets a quotation, printed as PDF", async () => {
    await rep.getByRole("link", { name: "Customers", exact: true }).click();
    await rep.getByRole("button", { name: "Add customer" }).click();
    const form = rep.getByRole("dialog");
    await form.getByLabel("Business name").fill(shop);
    await form.getByLabel("Town").fill("Nairobi");
    await form.getByRole("button", { name: /customer/ }).last().click();
    await rep.waitForURL(/\/customers\//);
    await expect(rep.getByText("Pays before delivery, credit limit KES 0")).toBeVisible();
    await expect(rep.getByRole("button", { name: "Payment terms" })).toHaveCount(0);
    await rep.getByRole("button", { name: "New quotation" }).click();
    await rep.getByLabel("Product").selectOption({ label: CLOTH });
    await rep.getByLabel("Sold by").selectOption("piece");
    await rep.getByLabel("Quantity").fill("10");
    await expect(rep.getByText("Empty: KES 42 from the list")).toBeVisible();
    await rep.getByRole("button", { name: "Create quotation" }).click();
    await expect(rep.getByRole("heading", { name: /^QUO-/ })).toBeVisible();
    // 10 x 42 = 420, plus the made-up 10%
    await expect(rep.getByText("KES 462", { exact: true }).last()).toBeVisible();
    const [file] = await Promise.all([rep.waitForEvent("download"), rep.getByRole("button", { name: "PDF" }).click()]);
    expect(file.suggestedFilename()).toMatch(/^QUO-.*\.pdf$/);
    expect(readFileSync(await file.path()).subarray(0, 5).toString()).toBe("%PDF-");
    await rep.getByRole("button", { name: "Mark as sent" }).click();
    await rep.getByRole("button", { name: "Make an order" }).click();
    await rep.getByLabel("Deliver from").selectOption({ label: "Nairobi store" });
    await rep.getByLabel("Deliver to (optional)").fill("Stall 9");
    await rep.getByRole("button", { name: "Create order" }).click();
    await rep.waitForURL(/\/sales\/orders\//);
    order = rep.url();
    await rep.getByRole("button", { name: "Confirm order" }).click();
    await expect(rep.getByText("The goods stay here until they are paid")).toBeVisible();
    await expect(rep.getByText("10 pieces reserved")).toBeVisible();
    await expect(rep.getByText("Expected margin")).toHaveCount(0);
  });
  const number = await rep.getByRole("heading", { level: 1 }).innerText();

  await test.step("the warehouse packs, but cannot send unpaid goods", async () => {
    await expect(keeper.getByRole("link", { name: "Sales", exact: true })).toHaveCount(0);
    await keeper.getByRole("link", { name: "Deliveries", exact: true }).click();
    await keeper.getByRole("button", { name: `Pick ${number}` }).click();
    await keeper.getByRole("button", { name: "Start picking" }).click();
    await expect(keeper.getByRole("heading", { name: /^DN-/ })).toBeVisible();
    delivery = keeper.url();
    await expect(keeper.getByText(/KES/)).toHaveCount(0);
    await keeper.getByRole("button", { name: "Everything is packed" }).click();
    await keeper.getByRole("button", { name: "Send off" }).click();
    const form = keeper.getByRole("dialog");
    await form.getByRole("button", { name: "Send off" }).click();
    await expect(form.getByText("This order has to be paid before it leaves")).toBeVisible();
  });

  await test.step("the deposit is recorded, once", async () => {
    await books.goto("/sales");
    const pay = async (code: string) => {
      await books.getByRole("button", { name: "Record payment" }).click();
      await books.getByLabel("Search by name").fill(shop);
      await books.getByLabel("Customer", { exact: true }).selectOption({ label: `${shop}, Nairobi` });
      await books.getByLabel("Amount, KES").fill("462");
      await books.getByLabel("M-Pesa code").fill(code);
      await books.getByRole("dialog").getByRole("button", { name: "Record payment" }).click();
    };
    const code = unique("FAKE").toUpperCase();
    await pay(code);
    await expect(books.getByText("Payment recorded")).toBeVisible();
    await pay(code);
    await expect(books.getByRole("dialog").getByText(/already recorded/)).toBeVisible();
    await books.keyboard.press("Escape");
    await keeper.getByRole("dialog").getByRole("button", { name: "Send off" }).click();
    await expect(keeper.getByRole("dialog")).toHaveCount(0);
    await status(keeper, "On the way");
    await keeper.getByRole("button", { name: "It arrived" }).click();
    await keeper.getByLabel("Who received it (optional)").fill("B. Mfano");
    await keeper.getByRole("button", { name: "Confirm delivery" }).click();
    await expect(keeper.getByText(/received by B. Mfano/)).toBeVisible();
  });

  await test.step("the accountant invoices, and the deposit settles it", async () => {
    await books.goto(order);
    await expect(books.getByText("Expected margin")).toBeVisible();
    await books.getByRole("button", { name: "Invoice", exact: true }).click();
    await expect(books.getByText("This is not sent to a tax authority.")).toBeVisible();
    await books.getByRole("button", { name: "Issue invoice" }).click();
    await books.waitForURL(/\/sales\/invoices\//);
    invoice = books.url();
    await status(books, "Settled");
    await rep.goto(invoice);
    await expect(rep.getByRole("heading", { name: /^INV-/ })).toBeVisible();
    await expect(rep.getByText("Gross profit")).toHaveCount(0);
  });

  await test.step("goods come back, and a second person approves the credit note", async () => {
    await keeper.goto(delivery);
    await keeper.getByRole("button", { name: "Goods came back" }).click();
    await keeper.getByRole("dialog").getByRole("textbox").first().fill("2");
    await keeper.getByLabel("Reason").fill("Wrong colour");
    await keeper.getByRole("button", { name: "Record return" }).click();
    await expect(keeper.getByText(/RET-.*2 piece/)).toBeVisible();
    await books.goto(order);
    await expect(books.getByText("2 pieces credit note missing")).toBeVisible();
    await books.goto(invoice);
    await books.getByRole("button", { name: "Correct with a credit note" }).click();
    await books.getByLabel("Units to credit").fill("2");
    await books.getByLabel("Reason").fill("Two came back");
    await books.getByRole("button", { name: "Ask for approval" }).click();
    await expect(books.getByText("Not issued yet")).toBeVisible();
    await expect(books.getByRole("button", { name: "Approve" })).toHaveCount(0);
    await owner.goto(invoice);
    await owner.getByRole("button", { name: "Approve" }).click();
    await expect(owner.getByText(/^CRN-/)).toBeVisible();
    await rep.goto("/customers");
    await rep.getByRole("link", { name: shop }).click();
    await expect(rep.getByText("KES 92.40")).toBeVisible(); // 2 x 42 plus 10%, on account
    await rep.getByRole("button", { name: "Statement" }).click();
    await expect(rep.getByRole("dialog").getByText("KES -92.40")).toBeVisible();
  });
});

test("an order beyond the discount waits for the owner", async ({ browser, isMobile }) => {
  test.skip(isMobile);
  const rep = await open(browser, "sales@lakeside.example");
  await rep.goto("/sales");
  await rep.getByRole("button", { name: "New order" }).click();
  await rep.getByLabel("Search by name").fill("Jirani");
  await rep.getByLabel("Customer", { exact: true }).selectOption({ index: 1 });
  await rep.getByLabel("Product").selectOption({ label: CLOTH });
  await rep.getByLabel("Sold by").selectOption("piece");
  await rep.getByLabel("Quantity").fill("5");
  await rep.getByLabel("Discount, %").fill("20");
  await rep.getByLabel("Deliver from").selectOption({ label: "Nairobi store" });
  await rep.getByRole("button", { name: "Create order" }).click();
  await rep.getByRole("button", { name: "Confirm order" }).click();
  await expect(rep.getByText("The price is lower than a salesperson may give")).toBeVisible();
  await expect(rep.getByRole("button", { name: "Approve" })).toHaveCount(0);
  const owner = await open(browser, "owner@lakeside.example");
  await owner.goto(rep.url());
  await owner.getByRole("button", { name: "Approve" }).click();
  await status(owner, "Confirmed");
});
