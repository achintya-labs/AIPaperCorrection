import { defineConfig, devices } from "@playwright/test";

// End-to-end tests against a RUNNING stack (see docs/development.md, "End-to-end tests"). Not part of `npm test` or CI.
const baseURL = process.env.E2E_BASE_URL;
if (!baseURL) {
  throw new Error(
    "E2E_BASE_URL is not set. Point it at the running stack's gateway, e.g. E2E_BASE_URL=https://grader.lan.internal:5904 " +
      "(see docs/development.md, \"End-to-end tests\").",
  );
}

export default defineConfig({
  testDir: "e2e",
  outputDir: "e2e/.results",
  // Specs share one stack and one database; each makes its own uniquely named exam, but run them one at a time to keep the single worker unhurried.
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [["list"], ["html", { outputFolder: "e2e/.report", open: "never" }]],
  use: {
    baseURL,
    // The stack's certificates are self-signed unless you installed real ones (gateway/tls/).
    ignoreHTTPSErrors: true,
    trace: "on-first-retry",
  },
  projects: [
    { name: "setup", testMatch: /.*\.setup\.ts/ },
    { name: "chromium", testIgnore: /.*\.setup\.ts/, use: { ...devices["Desktop Chrome"] }, dependencies: ["setup"] },
  ],
});
