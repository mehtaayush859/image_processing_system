import { expect as baseExpect, test as signedOut } from "@playwright/test";

import { expect, expectAccessible, newAddress, requestLink, test } from "./support";

signedOut("signed-out visitors are sent to an accessible sign-in page", async ({ page }) => {
  await page.goto("/library");
  await baseExpect(page).toHaveURL(/\/sign-in/);
  await expectAccessible(page);
});

signedOut("a sign-in link works once", async ({ page, browser }) => {
  const link = await requestLink(page, newAddress());
  await page.goto(link);
  await baseExpect(page.getByRole("heading", { name: "Your images" })).toBeVisible();
  const other = await browser.newPage(); // someone who later finds the same link
  await other.goto(link);
  await baseExpect(other.getByRole("heading", { name: "This link doesn't work" })).toBeVisible();
  await other.close();
});

test("API keys are created, shown once, and revoked", async ({ page }) => {
  await page.getByRole("link", { name: "API keys" }).click();
  await expect(page.getByRole("heading", { name: "API keys" })).toBeVisible();
  await expectAccessible(page);

  await page.getByLabel("Name").fill("e2e script");
  await page.getByRole("checkbox", { name: "Search" }).check();
  await page.getByRole("button", { name: "Create key" }).click();
  const dialog = page.getByRole("dialog", { name: "Copy your new key" });
  await expect(dialog).toContainText(/sg_[A-Za-z0-9]+_/);
  await expectAccessible(page);
  await dialog.getByRole("button", { name: "Done" }).click();

  await page.getByRole("button", { name: "Revoke" }).click();
  await page.getByRole("button", { name: "Revoke key" }).click();
  await expect(page.getByText("Revoked", { exact: true })).toBeVisible();
});

test("Ask says when nothing in the library answers", async ({ page }) => {
  await page.getByRole("link", { name: "Ask" }).click();
  await page.getByLabel("Your question").fill("What is the invoice total?");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByText("Nothing in your images answered this question.")).toBeVisible();
  await expectAccessible(page);
});

test("signing out ends the session", async ({ page, email }) => {
  await page.getByRole("link", { name: "Account" }).click();
  await expect(page.getByText(email)).toBeVisible();
  await expectAccessible(page);
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/\/sign-in/);
  await page.goto("/library");
  await expect(page).toHaveURL(/\/sign-in/); // the old cookie no longer works
});

test("deleting the account erases it and signs out", async ({ page, email }) => {
  await page.getByRole("link", { name: "Account" }).click();
  const remove = page.getByRole("button", { name: "Delete my account" });
  await expect(remove).toBeDisabled();
  await page.getByLabel("Type your email to confirm").fill(email);
  await expectAccessible(page);
  await remove.click();
  await expect(page).toHaveURL(/\/sign-in/);
  await page.goto("/library");
  await expect(page).toHaveURL(/\/sign-in/); // every session ended with the account
});
