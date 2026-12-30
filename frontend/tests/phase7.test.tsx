import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { describeAction } from "@/features/audit/describe";
import { preview } from "@/features/finance/Bank";
import { periods } from "@/features/finance/Reports";
import { DECISION, PROBLEMS, TYPES } from "@/features/finance/labels";

const backend = (path: string) => readFileSync(`../backend/app/domains/${path}`, "utf8");
const words = (text: string) => [...text.matchAll(/["'](\w+)["']/g)].map((m) => m[1] as string).sort();

describe("words for what the server reports", () => {
  it("names every event of the books and connections in the activity log", () => {
    const code = ["accounting/service.py", "accounting/bank.py", "accounting/routes.py", "connections/fiscal.py", "connections/payments.py"]
      .map(backend)
      .join("\n");
    const found = code.matchAll(
      /"((?:accounting|account|month|journal|expense|disbursement|customer_refund|bank|fiscal_connection|fiscal_code|payment_connection|payment_notice)\.\w+)"/g,
    );
    const names = [...new Set([...found].map((m) => m[1] as string))];
    for (const kind of ["journal", "expense", "customer_refund"]) names.push(`${kind}.approved`, `${kind}.rejected`);
    names.push("fiscal_submission.accepted", "fiscal_submission.failed");
    expect(names.length).toBeGreaterThan(20);
    expect(names.filter((n) => describeAction(n) === n)).toEqual([]);
  });

  it("covers every state and kind of account", () => {
    const states = [...backend("accounting/models.py").matchAll(/status IN \(([^)]*)\)/g)].map((m) => words(m[1] as string));
    for (const s of new Set(states.flat().filter((x) => !["closed", "open"].includes(x)))) expect(DECISION).toHaveProperty(s);
    expect(Object.keys(TYPES).sort()).toEqual(words(/^TYPES = \(([^)]*)\)/m.exec(backend("accounting/models.py"))?.[1] as string));
  });

  it("explains why a payment or document waits", () => {
    const code = backend("connections/payments.py") + backend("connections/fiscal.py") + backend("accounting/posting.py");
    const own = [...code.matchAll(/"(exchange_rate_missing|unknown_reference|other_currency|codes_missing|invoice_not_accepted)"/g)];
    expect(new Set(own.map((m) => m[1])).size).toBe(5);
    for (const m of own) expect(PROBLEMS[m[1] as string]).toBeTruthy();
  });
});

describe("periods of reports", () => {
  it("ends the past ones on their last day", () => {
    const p = periods("2028-03-15");
    expect(p["This month"]).toEqual(["2028-03-01", "2028-03-15"]);
    expect(p["Last month"]).toEqual(["2028-02-01", "2028-02-29"]);
    expect(p["Last quarter"]).toEqual(["2027-10-01", "2027-12-31"]);
    expect(p["Last calendar year"]).toEqual(["2027-01-01", "2027-12-31"]);
  });
  it("crosses the year", () => expect(periods("2027-01-05")["Last month"]).toEqual(["2026-12-01", "2026-12-31"]));
});

describe("preview of a statement", () => {
  it("finds the separator and keeps quoted commas together", () => {
    expect(preview('Date,Details,Amount\n1/2/26,"Shop, Nakuru","1,000.00"')).toEqual({
      delimiter: ",",
      rows: [["Date", "Details", "Amount"], ["1/2/26", "Shop, Nakuru", "1,000.00"]],
    });
    expect(preview("Date;In;Out\n1/2/26;5,00;").delimiter).toBe(";");
  });
});
