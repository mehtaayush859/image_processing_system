import { expect, test } from "@playwright/test";

import { expectAccessible, newAddress, signInLink } from "./support";

test("the home page explains SightGuard and is accessible", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { level: 1, name: "Guard what your AI models see" }),
  ).toBeVisible();
  // The hero scan plays on load and its result fades in; axe must not run while it is mid-fade.
  await expect(page.getByText("Hidden instructions found")).toBeVisible();
  await page
    .getByRole("navigation", { name: "Page sections" })
    .getByRole("link", {
      name: "Security",
    })
    .click();
  await expect(page).toHaveURL(/#security$/);
  await expect(
    page.getByRole("heading", { level: 2, name: "Every image is hostile until proven clean" }),
  ).toBeInViewport();
  await expectAccessible(page);

  // The scan demo plays once scrolled into view; check its results after they have settled.
  const replay = page.getByRole("button", { name: "Scan again" });
  await replay.scrollIntoViewIfNeeded();
  await expect(replay).toBeEnabled();
  await expectAccessible(page);

  // Every developer interface panel is accessible on the dark background.
  for (const name of ["gRPC", "MCP server"]) {
    await page.getByRole("button", { name: new RegExp(`^${name}`) }).click();
    await expect(page.getByRole("region", { name })).toBeVisible();
    await expectAccessible(page);
  }

  // The model's view and every demo tab are accessible too.
  await page.getByRole("button", { name: "What the AI reads" }).click();
  for (const name of ["Search", "Ask", "Transform", "Agent"]) {
    await page.getByRole("tab", { name }).click();
    await expect(page.getByRole("tabpanel", { name })).toBeVisible();
    await expectAccessible(page);
  }
});

test("signing in from the home page opens the library", async ({ page }) => {
  const email = newAddress();
  await page.goto("/");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Email me a link" }).click();
  await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();
  await page.goto(await signInLink(email));
  await expect(page.getByRole("heading", { name: "Your images" })).toBeVisible();
});

test("the privacy and terms pages are public and accessible", async ({ page }) => {
  await page.goto("/");
  const project = page.getByRole("contentinfo");
  await project.getByRole("link", { name: "Privacy" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Privacy" })).toBeVisible();
  await expectAccessible(page);
  await page.getByRole("link", { name: "Terms" }).click();
  await expect(page.getByRole("heading", { level: 1, name: "Terms" })).toBeVisible();
  await expectAccessible(page);
});
