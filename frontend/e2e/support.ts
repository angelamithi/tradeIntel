import { readFileSync, readdirSync } from "node:fs";
import { type Page, test as base, expect } from "@playwright/test";
import { Secret, TOTP } from "otpauth";

const env = (name: string) => {
  const value = process.env[name];
  if (!value) throw new Error(`Set ${name}. See docs/runbooks/local-development.md`);
  return value;
};
export const PASSWORD = env("TI_SEED_PASSWORD");
const MAIL_DIR = env("E2E_MAIL_DIR");

/** Fails a test on any script error or blocked resource, which includes content security policy violations. */
export const test = base.extend<{ problems: string[] }>({
  problems: [
    async ({ context }, use) => {
      const problems: string[] = [];
      context.on("page", (page) => {
        page.on("pageerror", (e) => problems.push(`error: ${e.message}`));
        page.on("console", (m) => {
          // Browsers log every 4xx. Those are expected answers here, and the tests check them on screen.
          if (m.type() === "error" && !m.text().startsWith("Failed to load resource")) problems.push(m.text());
        });
      });
      await use(problems);
      expect(problems).toEqual([]);
    },
    { auto: true },
  ],
});
export { expect };

const lastStep = new Map<string, number>();

/** Each code works once, so wait for the next one when this account just used the current one. */
export async function totp(account: string, secret = env("TI_SEED_TOTP_SECRET")): Promise<string> {
  const step = () => Math.floor(Date.now() / 30_000);
  while (lastStep.get(account) === step()) await new Promise((r) => setTimeout(r, 500));
  lastStep.set(account, step());
  return new TOTP({ secret: Secret.fromBase32(secret) }).generate();
}

export async function signIn(page: Page, email: string, options: { password?: string; secret?: string } = {}) {
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(options.password ?? PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  const code = page.getByLabel("Authenticator code");
  await expect(code.or(page.locator("#content")).or(page.getByText("Choose an organisation"))).toBeVisible();
  if (await code.isVisible()) {
    await code.fill(await totp(email, options.secret));
    await page.getByRole("button", { name: "Verify" }).click();
    const wrong = page.getByText("The code is incorrect");
    await expect(code.or(wrong)).toBeHidden({ timeout: 3000 }).catch(async () => {
      // A previous run used this code. Take the next one.
      await code.fill(await totp(email, options.secret));
      await page.getByRole("button", { name: "Verify" }).click();
      await expect(code).toBeHidden();
    });
  }
}

/** Waits for the newest message to an address and returns the link in it. */
export async function linkFrom(address: string): Promise<string> {
  let link = "";
  await expect
    .poll(
      () => {
        for (const name of readdirSync(MAIL_DIR).filter((f) => f.endsWith(".eml")).sort().reverse()) {
          const text = readFileSync(`${MAIL_DIR}/${name}`, "utf8").replaceAll("=\n", "").replaceAll("=3D", "=");
          if (text.includes(`To: ${address}`)) {
            link = /https?:\/\/\S+#token=\S+/.exec(text)?.[0] ?? "";
            return link;
          }
        }
        return "";
      },
      { timeout: 20_000 },
    )
    .not.toBe("");
  return new URL(link).pathname + new URL(link).hash;
}

export const unique = (prefix: string) => `${prefix}-${Date.now().toString(36)}`;
