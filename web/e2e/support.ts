/**
 * Shared steps for the browser tests: sign in through a real emailed link, make test images in
 * the browser (no binary fixtures in the repo), upload them, and check pages with axe.
 */
import { randomUUID } from "node:crypto";

import AxeBuilder from "@axe-core/playwright";
import { expect, test as base, type Page } from "@playwright/test";

const MAILPIT = process.env["SIGHTGUARD_E2E_MAILPIT"] ?? "http://127.0.0.1:8025";
const WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];
const LINK = /https?:\/\/[^\s"<>]+\/auth\/verify#token=[A-Za-z0-9_-]+/;

interface MailpitSearch {
  messages: { ID: string }[];
}
interface MailpitMessage {
  Text: string;
}

/** Each test gets a page signed in as a brand-new user; `email` is that user's address. */
export const test = base.extend<{ email: string }>({
  email: [
    async ({ page }, use) => {
      const email = newAddress();
      await page.goto(await requestLink(page, email));
      await expect(page.getByRole("heading", { name: "Your images" })).toBeVisible();
      await use(email);
    },
    { auto: true },
  ],
});
export { expect };

export function newAddress(): string {
  return `e2e-${randomUUID()}@example.com`;
}

/** Ask for a sign-in link on the sign-in page and return it from the email. */
export async function requestLink(page: Page, email: string): Promise<string> {
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Email me a link" }).click();
  await expect(page.getByRole("heading", { name: "Check your email" })).toBeVisible();
  return signInLink(email);
}

/** The link from the newest message to `email` in Mailpit (shared inbox, unique addresses). */
export async function signInLink(email: string): Promise<string> {
  const query = new URLSearchParams({ query: `to:"${email}"` });
  let link: string | undefined;
  await expect
    .poll(
      async () => {
        const search = (await (
          await fetch(`${MAILPIT}/api/v1/search?${query.toString()}`)
        ).json()) as MailpitSearch;
        const id = search.messages[0]?.ID;
        if (!id) return false;
        const message = (await (
          await fetch(`${MAILPIT}/api/v1/message/${id}`)
        ).json()) as MailpitMessage;
        link = LINK.exec(message.Text)?.[0];
        return link !== undefined;
      },
      { message: `a sign-in email to ${email}` },
    )
    .toBe(true);
  if (!link) throw new Error("no sign-in link");
  return link;
}

/** Zero WCAG 2.2 A/AA violations on the settled page (colour fades would skew contrast). */
export async function expectAccessible(page: Page): Promise<void> {
  // A cancelled animation (its element changed or left) rejects `finished`: also settled. Looping
  // animations (the landing page's scan line) never finish, so they are not waited for.
  await page.evaluate(() =>
    Promise.allSettled(
      document
        .getAnimations()
        .filter((a) => a.effect?.getComputedTiming().iterations !== Infinity)
        .map((a) => a.finished),
    ),
  );
  const results = await new AxeBuilder({ page }).withTags(WCAG).analyze();
  expect(
    results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`),
  ).toEqual([]);
}

/** A PNG drawn in the browser: lines of dark text on a light background. */
export async function textImage(page: Page, lines: string[]): Promise<Buffer> {
  const base64 = await page.evaluate((text) => {
    const canvas = document.createElement("canvas");
    canvas.width = 1200;
    canvas.height = 120 + text.length * 90;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("no 2d canvas");
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = "#111111";
    ctx.font = "bold 56px sans-serif";
    text.forEach((line, i) => {
      ctx.fillText(line, 60, 110 + i * 90);
    });
    return canvas.toDataURL("image/png").split(",")[1] ?? "";
  }, lines);
  return Buffer.from(base64, "base64");
}

/** Upload one image from the Library page; resolves to the new asset's ID. */
export async function upload(page: Page, name: string, png: Buffer): Promise<string> {
  const created = page.waitForResponse(
    (r) => r.url().endsWith("/v1/assets") && r.request().method() === "POST",
  );
  await page.getByTestId("file-input").setInputFiles({ name, mimeType: "image/png", buffer: png });
  const response = await created;
  expect(response.status()).toBe(202);
  const body = (await response.json()) as { id: string };
  return body.id;
}

/** Wait on the asset's page until the worker has scanned it into `status`. On a timeout the
 * error names the asset's real status and reason (from the API), so a CI annotation tells a
 * stalled worker ("received") from a failing scan ("rejected: processing_failed"). */
export async function expectStatus(page: Page, id: string, status: string): Promise<void> {
  await page.goto(`/assets/${id}`);
  try {
    await expect(page.getByText(status, { exact: true }).first()).toBeVisible({ timeout: 45_000 });
  } catch (error) {
    const response = await page.request.get(`/v1/assets/${id}`);
    const body = await response.text();
    throw new Error(
      `asset ${id} did not become ${status} in 45 s; API ${String(response.status())}: ${body}`,
      { cause: error },
    );
  }
}
