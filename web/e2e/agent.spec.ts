import { readFile } from "node:fs/promises";

import { expect, expectAccessible, expectStatus, test, textImage, upload } from "./support";

// The stack's scripted model searches for the task's last word, asks to thumbnail the first
// match when the task says "thumbnail", then answers citing it (scripts/e2e_model.py).
const RECEIPT = ["Hardware receipt", "Total: 99 EUR"];

test("the agent asks before making a thumbnail, then delivers it", async ({ page }) => {
  const id = await upload(page, "receipt.png", await textImage(page, RECEIPT));
  await expectStatus(page, id, "Ready");

  await page.getByRole("link", { name: "Agent" }).click();
  await page.getByLabel("Task").fill("Make a thumbnail of my receipt");
  await page.getByRole("button", { name: "Start" }).click();

  const card = page.getByRole("region", { name: "Approval needed" });
  await expect(card).toBeVisible({ timeout: 20_000 });
  await expect(card.getByText("Make a thumbnail")).toBeVisible();
  await expect(card.getByText(id)).toBeVisible(); // the exact arguments that will run
  await expect(page.getByRole("button", { name: "Start" })).toBeDisabled();
  await expectAccessible(page);

  await card.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText(`Done. The image is [${id}].`)).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole("region", { name: "Steps" }).getByRole("listitem")).toHaveText([
    "Search your images: ok",
    `Make a thumbnail ${id.slice(-6)}: ok`,
  ]);
  await expect(
    page.getByRole("region", { name: "Answer" }).getByRole("link", { name: id.slice(-6) }),
  ).toHaveAttribute("href", `/assets/${id}`);
  await expectAccessible(page);

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download image 1" }).click();
  const file = await download;
  expect(file.suggestedFilename()).toBe("agent-output-1.png");
  const bytes = await readFile(await file.path());
  expect([...bytes.subarray(0, 4)]).toEqual([0x89, 0x50, 0x4e, 0x47]); // a PNG
});

test("a denied action never runs", async ({ page }) => {
  const id = await upload(page, "receipt.png", await textImage(page, RECEIPT));
  await expectStatus(page, id, "Ready");
  await page.goto("/agent");
  await page.getByLabel("Task").fill("thumbnail the receipt");
  await page.getByRole("button", { name: "Start" }).click();
  const card = page.getByRole("region", { name: "Approval needed" });
  await card.getByRole("button", { name: "Deny" }).click({ timeout: 20_000 });
  await expect(page.getByText(`Understood: I made nothing. The image is [${id}].`)).toBeVisible({
    timeout: 20_000,
  });
  await expect(page.getByRole("region", { name: "Images made" })).toHaveCount(0);
  await expect(page.getByText(`Make a thumbnail ${id.slice(-6)}: declined`)).toBeVisible();
});
