import { expect, test } from "@playwright/test";
import { ADMIN_STATE, TA_STATE, env, loginPassword, signIn } from "./helpers";

test.describe("signed in as admin", () => {
  test.use({ storageState: ADMIN_STATE });

  test("lands on the app with the admin navigation", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "My queue" })).toBeVisible();
    await expect(page.locator(".topbar .badge")).toHaveText("Admin");
    await expect(page.getByRole("link", { name: "Exams" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Admin", exact: true })).toBeVisible();
  });
});

test.describe("signed in as TA", () => {
  test.use({ storageState: TA_STATE });

  test("lands on the app without the Admin section", async ({ page }) => {
    await page.goto("/");
    await expect(page.getByRole("heading", { name: "My queue" })).toBeVisible();
    await expect(page.locator(".topbar .badge")).toHaveText("TA");
    await expect(page.getByRole("link", { name: "Admin", exact: true })).toHaveCount(0);
  });
});

test.describe("signed out", () => {
  test.use({ storageState: { cookies: [], origins: [] } });

  test("is redirected to the sign-in screen", async ({ page, baseURL }) => {
    await page.goto("/");
    await expect(loginPassword(page)).toBeVisible();
    expect(new URL(page.url()).origin).not.toBe(new URL(baseURL!).origin); // the login portal lives on auth.<domain>
  });

  // Uses its own login: logging out ends that Tinyauth session for good, which must not be the one the other specs reuse.
  test("log out returns to the sign-in screen", async ({ page }) => {
    await signIn(page, env("E2E_TA_USER"), env("E2E_TA_PASSWORD"));
    await page.getByRole("button", { name: "Log out" }).click();
    await expect(loginPassword(page)).toBeVisible();
    await page.goto("/");
    await expect(loginPassword(page)).toBeVisible();
  });
});
