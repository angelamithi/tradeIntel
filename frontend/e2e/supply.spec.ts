import { expect, signIn, test, unique } from "./support";

const CLOTH = "Microfibre cloth, 40 x 40 cm, 300 GSM";
const PDF =
  "%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\nxref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000052 00000 n \n0000000101 00000 n \ntrailer<</Size 4/Root 1 0 R>>\nstartxref\n164\n%%EOF\n";

test("from a request to an approved landed cost", async ({ page, browser, isMobile }) => {
  test.skip(isMobile);
  test.setTimeout(180_000);
  const open = async (email: string) => {
    const p = await (await browser.newContext({ acceptDownloads: true })).newPage();
    await signIn(p, email);
    await expect(p.getByRole("heading", { name: /Welcome/ })).toBeVisible();
    return p;
  };
  const sales = await open("sales@lakeside.example");
  const owner = await open("owner@lakeside.example");
  const store = await open("warehouse@lakeside.example");
  const books = await open("accounts@lakeside.example");
  await signIn(page, "procurement@lakeside.example");
  const reason = unique("Customers ask for more");

  await test.step("sales asks, procurement approves and orders", async () => {
    await sales.getByRole("link", { name: "Purchasing", exact: true }).click();
    await sales.getByRole("button", { name: "Request goods" }).click();
    await sales.getByLabel("Product").selectOption({ label: CLOTH });
    await sales.getByLabel("Quantity, piece").fill("1000");
    await sales.getByLabel("Why is it needed?").fill(reason);
    await sales.getByRole("button", { name: "Send request" }).click();
    await expect(sales.getByText(reason)).toBeVisible();
    await expect(sales.getByRole("button", { name: "Orders", exact: true })).toHaveCount(0);

    await page.getByRole("link", { name: "Purchasing", exact: true }).click();
    await page.getByRole("button", { name: "Requests" }).click();
    const row = page.getByRole("row").filter({ hasText: reason });
    await row.getByRole("button", { name: /^Approve/ }).click();
    await row.getByRole("button", { name: /^Order/ }).click();
    const form = page.getByRole("dialog");
    await form.getByLabel("Supplier").selectOption({ label: "Example Textiles (fictional)" });
    await form.getByLabel("Price each").fill("20");
    await form.getByLabel("Delivery terms").selectOption({ label: "FOB, loaded on the ship" });
    await form.getByLabel("Named place").fill("Ningbo");
    await expect(form.getByText("KES 20,000")).toBeVisible();
    await form.getByRole("button", { name: "Create draft" }).click();
    await page.getByRole("button", { name: "Send for approval" }).click();
    await expect(page.getByText("Waits for approval")).toBeVisible();
    await expect(page.getByRole("button", { name: "Approve order" })).toHaveCount(0);
  });
  const orderUrl = page.url();
  const number = await page.locator("#content h1").innerText();

  await test.step("the owner approves, the accountant pays a deposit", async () => {
    await owner.goto(orderUrl);
    await owner.getByRole("button", { name: "Approve order" }).click();
    await expect(owner.getByText("Approved", { exact: true }).first()).toBeVisible();
    await books.goto(orderUrl);
    await books.getByRole("button", { name: "Record payment" }).click();
    await books.getByLabel("Amount, KES").fill("6000");
    await books.getByLabel("Bank or transfer reference").fill("TT 0099");
    await books.getByRole("dialog").getByRole("button", { name: "Record payment" }).click();
    await expect(books.getByRole("dialog")).toHaveCount(0);
    await expect(books.getByText("KES 14,000")).toBeVisible();
  });

  await test.step("a PDF is checked before it can be opened", async () => {
    await page.reload();
    await page.getByRole("button", { name: "Add file" }).click();
    await page.getByLabel("File", { exact: true }).setInputFiles({
      name: "Proforma 7.pdf",
      mimeType: "application/pdf",
      buffer: Buffer.from(PDF),
    });
    await page.getByRole("dialog").getByRole("button", { name: "Add file" }).click();
    await expect(page.getByText("Being checked")).toBeVisible();
    await expect(page.getByText("Not scanned for viruses")).toBeVisible({
      timeout: 30_000,
    });
    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download Proforma 7" }).click();
    expect((await download).suggestedFilename()).toBe("Proforma 7.pdf");
  });

  await test.step("the goods travel", async () => {
    await page.getByRole("link", { name: "Shipments", exact: true }).click();
    await page.getByRole("button", { name: "New shipment" }).click();
    await page.getByLabel("Bill of lading or waybill (optional)").fill("BL 55");
    await page.getByRole("button", { name: "Create shipment" }).click();
    await page.getByRole("button", { name: "Add goods" }).click();
    const goods = page.getByRole("group", { name: new RegExp(number) }).getByRole("group", { name: CLOTH });
    await goods.getByLabel("Quantity, piece").fill("1000");
    await page.getByRole("button", { name: "Save goods" }).click();
    await expect(page.getByText(`Goods of ${number}`)).toBeVisible();
    for (const what of ["departed", "arrived", "delivered"]) {
      await page.getByRole("button", { name: "Add milestone" }).click();
      await page.getByLabel("What happened?").selectOption(what);
      await page.getByRole("dialog").getByRole("button", { name: "Add milestone" }).click();
      await expect(page.getByRole("dialog")).toHaveCount(0);
    }
    await expect(page.getByText("Delivered", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Add cost" }).click();
    await page.getByLabel("Description").fill("Ocean freight");
    await page.getByLabel("Invoice or entry number").fill("F-1");
    await page.getByLabel("Amount").fill("3000");
    await page.getByRole("dialog").getByRole("button", { name: "Add cost" }).click();
    await expect(page.getByText("Some goods were not counted yet")).toBeVisible();
    await expect(page.getByRole("button", { name: "Submit for approval" })).toBeDisabled();
  });

  await test.step("the warehouse counts without seeing prices", async () => {
    await store.goto(orderUrl);
    await expect(store.getByRole("heading", { name: number })).toBeVisible();
    await expect(store.getByText(/KES/)).toHaveCount(0);
    await store.getByRole("button", { name: "Receive goods" }).click();
    await store.getByLabel("Shipment").selectOption({ index: 1 });
    await store.getByLabel("Into which warehouse?").selectOption({ index: 1 });
    await store.getByLabel("Arrived, piece").fill("1000");
    await store.getByLabel("Of these refused").fill("80");
    await store.getByLabel("Why were they refused?").fill("Wet cartons");
    await store.getByRole("button", { name: "Record receipt" }).click();
    await expect(store.getByText("80 pieces refused: Wet cartons")).toBeVisible();
  });

  await test.step("procurement submits and the accountant approves", async () => {
    await page.reload();
    // 23,000 over 920 good pieces
    await expect(page.getByText("KES 25", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Submit for approval" }).click();
    await page.getByLabel("What was lost, and why is it treated this way?").fill("Wet cartons, small loss");
    await page.getByRole("dialog").getByRole("button", { name: "Submit for approval" }).click();
    await expect(page.getByText("Somebody else with the right to approve")).toBeVisible();
    await books.goto(page.url());
    await books.getByRole("button", { name: "Approve landed cost" }).click();
    await expect(books.getByText("Settled", { exact: true })).toBeVisible();
    await expect(books.getByRole("button", { name: "Reopen for an adjustment" })).toBeVisible();
  });
});

test("samples and people at a supplier", async ({ page, isMobile }) => {
  test.skip(isMobile);
  await signIn(page, "procurement@savanna.example");
  await page.getByRole("link", { name: "Suppliers", exact: true }).click();
  await page.getByRole("link", { name: "Example Textiles (fictional)" }).click();
  await page.getByRole("button", { name: "Edit people" }).click();
  const person = page.getByRole("group", { name: "Person 1" });
  await person.getByLabel("Role").fill("Export desk");
  await person.getByLabel("Email").fill("export@factory.example");
  await page.getByRole("button", { name: "Save people" }).click();
  await expect(page.getByText("export@factory.example")).toBeVisible();
  await page.getByRole("button", { name: "Request sample" }).click();
  await page.getByLabel("Product").selectOption({ label: CLOTH });
  await page.getByRole("button", { name: "Record request" }).click();
  await page.getByRole("button", { name: "It arrived today" }).first().click();
  await page.getByRole("button", { name: "Record check" }).first().click();
  await page.getByLabel("Units checked").fill("10");
  await page.getByLabel(/^Weight/).fill("262");
  await page.getByLabel("Your decision").selectOption("failed");
  await page.getByLabel("What you found").fill("Lighter than agreed");
  await page.getByRole("dialog").getByRole("button", { name: "Record check" }).click();
  await expect(page.getByText(/measured 262/).first()).toBeVisible();
});

test("duties are estimated only from rates that were entered", async ({ page, isMobile }) => {
  test.skip(isMobile);
  await signIn(page, "procurement@savanna.example");
  await page.getByRole("link", { name: "Shipments", exact: true }).click();
  await page.getByRole("link", { name: /^SHP-/ }).last().click();
  await page.getByRole("button", { name: "Estimate duties" }).click();
  await expect(page.getByText(/No rate applies/)).toBeVisible();
  await page.keyboard.press("Escape");
  await page.goto("/shipments?tab=rates");
  await page.getByRole("button", { name: "Add rate" }).click();
  const name = unique("Test levy");
  await page.getByLabel("Kind").selectOption("levy");
  await page.getByLabel("Name", { exact: true }).fill(name);
  await page.getByLabel("Percent").fill("10");
  await page.getByLabel("Source").fill("Invented for this test");
  await page.getByRole("dialog").getByRole("button", { name: "Add rate" }).click();
  await expect(page.getByText(name)).toBeVisible();
  await page.goto("/shipments");
  await page.getByRole("link", { name: /^SHP-/ }).last().click();
  await page.getByRole("button", { name: "Estimate duties" }).click();
  // 95,000 of goods, 21,000 freight and 900 insurance
  await expect(page.getByText("Customs value KES 116,900")).toBeVisible();
  await page.getByRole("button", { name: `Add ${name} as an estimate` }).click();
  await expect(page.getByLabel("Amount")).toHaveValue("11690.00");
  await page.keyboard.press("Escape");
  await page.goto("/shipments?tab=rates");
  await page.getByRole("button", { name: `Withdraw ${name}` }).click();
  await page.getByLabel("Reason").fill("End of test");
  await page.getByRole("button", { name: "Withdraw rate" }).click();
  await expect(page.getByText("Rate withdrawn")).toBeVisible();
});

test("a brand and an HS code stay with the product", async ({ page, isMobile }) => {
  test.skip(isMobile);
  await signIn(page, "procurement@lakeside.example");
  await page.getByRole("link", { name: "Catalogue", exact: true }).click();
  await page.getByRole("link", { name: "Microfibre cloth" }).first().click();
  const brand = unique("Brand");
  await page.getByRole("button", { name: /^Edit / }).first().click();
  await page.getByLabel("New brand (optional)").fill(brand);
  await page.getByRole("button", { name: `Add ${brand}` }).click();
  await expect(page.getByLabel("Brand (optional)", { exact: true }).locator("option:checked")).toHaveText(brand);
  await page.getByLabel("HS code (optional)").fill("630710");
  await page.getByRole("dialog").getByRole("button", { name: "Save" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.reload();
  await page.getByRole("button", { name: /^Edit / }).first().click();
  await expect(page.getByLabel("HS code (optional)")).toHaveValue("630710");
  await expect(page.getByLabel("Brand (optional)", { exact: true }).locator("option:checked")).toHaveText(brand);
});

test("a price can be recorded in another currency", async ({ page, isMobile }) => {
  test.skip(isMobile);
  await signIn(page, "marketer@lakeside.example");
  await page.goto("/field");
  await page.getByRole("button", { name: "New survey" }).click();
  await page.getByLabel("Currency of the prices").selectOption("USD");
  await page.getByLabel("They pay (USD)").fill("60");
  await expect(page.getByText("Saved on this device.")).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("They pay (USD)")).toHaveValue("60");
  await expect(page.getByLabel("Currency of the prices")).toHaveValue("USD");
  await page.getByRole("button", { name: "Delete from this device" }).click();
  await page.getByRole("button", { name: "Yes, delete it" }).click();
});

test("the costing method cannot change once there is stock", async ({ page, isMobile }) => {
  test.skip(isMobile);
  await signIn(page, "owner@lakeside.example");
  await expect(page.getByRole("heading", { name: /Welcome/ })).toBeVisible();
  await page.goto("/settings");
  await page.getByLabel("How stock is costed").selectOption("weighted_average");
  await page.getByRole("button", { name: "Save settings" }).click();
  await expect(page.getByText(/already valued with this method/)).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("How stock is costed")).toHaveValue("fifo");
});
