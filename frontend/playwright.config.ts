import { defineConfig, devices } from "@playwright/test";

/**
 * Runs against a stack that is already up and seeded: Nginx, API, worker, PostgreSQL and Redis.
 * See docs/runbooks/local-development.md. Tests share seeded users, so they run one at a time.
 */
export default defineConfig({
  testDir: "e2e",
  workers: 1,
  timeout: 90_000,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:5173",
    timezoneId: "Africa/Nairobi",
    locale: "en-KE",
    trace: "retain-on-failure",
    launchOptions: process.env.E2E_CHROMIUM ? { executablePath: process.env.E2E_CHROMIUM } : {},
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"] } },
    { name: "mobile", use: { ...devices["Pixel 7"] }, testMatch: /accessibility|mobile|field/ },
  ],
});
