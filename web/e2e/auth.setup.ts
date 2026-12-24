import { test as setup } from "@playwright/test";
import { ADMIN_STATE, TA_STATE, env, signIn } from "./helpers";

// Signs in once per role through the gateway's Tinyauth login form and saves the session cookies for the specs.
// Opening the app while signed out makes Caddy redirect to https://auth.<domain>/login; after a good login Tinyauth redirects back.
setup("sign in as admin", async ({ page }) => {
  await signIn(page, env("E2E_ADMIN_USER"), env("E2E_ADMIN_PASSWORD"), ADMIN_STATE);
});

setup("sign in as TA", async ({ page }) => {
  await signIn(page, env("E2E_TA_USER"), env("E2E_TA_PASSWORD"), TA_STATE);
});
