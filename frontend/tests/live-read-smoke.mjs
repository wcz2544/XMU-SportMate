import assert from "node:assert/strict";
import { resolve } from "node:path";
import { mkdir } from "node:fs/promises";
import { chromium } from "playwright";

const base = process.env.SPORTMATE_URL || "http://127.0.0.1:8769";
const evidence = resolve(process.env.SPORTMATE_UI_EVIDENCE || "ui-evidence");
await mkdir(evidence, { recursive: true });
const browser = await chromium.launch({
  headless: true,
  executablePath:
    process.env.SPORTMATE_CHROME ||
    "C:/Program Files/Google/Chrome/Application/chrome.exe",
});
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
const errors = [];
page.on("pageerror", (error) => errors.push(error.message));
try {
  // This read-only smoke expects a user-authorized live server session. Block writes.
  await page.route("**/api/**", (route) =>
    route.request().method() === "GET" ? route.continue() : route.abort(),
  );
  await page.goto(base + "/");
  await page
    .getByRole("button", { name: "翔安校区乒乓球室", exact: false })
    .waitFor();
  await page.getByLabel("校区", { exact: true }).selectOption("翔安");
  await page.getByLabel("运动类型", { exact: true }).selectOption("2");
  await page
    .getByRole("button", { name: "翔安校区乒乓球室", exact: false })
    .click();
  await page.locator(".table-row").first().waitFor();
  await page.getByLabel("仅有余量").check();
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.screenshot({ path: resolve(evidence, "real-dashboard.png") });
  assert.deepEqual(errors, []);
  console.log("Real browser read-only smoke passed.");
} finally {
  await browser.close();
}
