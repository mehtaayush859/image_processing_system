import { defineConfig, devices } from "@playwright/test";

/**
 * Browser tests against the real stack: scripts/e2e_stack.py runs the API (serving the built
 * web app) and the worker on a scratch database, with sign-in mail going to Mailpit.
 * Needs SIGHTGUARD_TEST_ADMIN_DATABASE_URL, Mailpit on :1025/:8025 and a fresh `npm run build`.
 */
const PORT = Number(process.env["SIGHTGUARD_E2E_PORT"] ?? "8130");
const CI = Boolean(process.env["CI"]);

export default defineConfig({
  testDir: "./e2e",
  outputDir: "./test-results",
  timeout: 60_000,
  expect: { timeout: 15_000 },
  forbidOnly: CI,
  retries: 0, // a flaky browser test is a bug to fix, not to retry
  workers: 2, // each test signs in its own user; the one worker scans uploads in turn
  // In CI, failures also become annotations on the PR's checks, readable without the job log.
  reporter: CI ? [["list"], ["github"]] : "list",
  use: {
    baseURL: `http://127.0.0.1:${String(PORT)}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: {
    command: `.venv/bin/python scripts/e2e_stack.py --port ${String(PORT)}`,
    cwd: "..",
    url: `http://127.0.0.1:${String(PORT)}/healthz`,
    reuseExistingServer: false,
    timeout: 120_000,
    // SIGTERM (not the default SIGKILL) so the stack drops its database and roles.
    gracefulShutdown: { signal: "SIGTERM", timeout: 20_000 },
    stdout: "ignore",
    stderr: "pipe",
  },
});
