import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  const problems: string[] = [];
  page.on("pageerror", (e) => problems.push(e.message));
  page.on("console", (m) => m.type() === "error" && problems.push(m.text()));
  await page.goto("/");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/On \w+day/);
  expect(problems).toEqual([]);
});

test("the board opens into an hourly forecast", async ({ page }) => {
  const row = page.getByRole("button", { name: /Midcontinent ISO/ });
  await row.click();
  await expect(row).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByRole("img", { name: /demand forecast for Midcontinent/ })).toBeVisible();
  await page.getByText("Table of hours").click();
  await expect(page.locator(".detail tbody tr")).toHaveCount(24);
});

test("a bigger data center gives up more energy", async ({ page }) => {
  const lab = page.locator("#try");
  const kept = async () => Number((await lab.locator(".verdict b").nth(1).textContent())?.replace("%", ""));
  await expect(lab.locator(".verdict")).toBeVisible();
  const slider = lab.getByRole("slider");
  await slider.press("Home");
  const small = await kept();
  await slider.press("End");
  await expect.poll(kept).toBeLessThan(small);
  await lab.getByLabel(/Perfect hindsight/).check();
  await expect(lab.locator(".verdict")).toContainText("never pushed the grid past its record");
  await lab.getByRole("combobox").selectOption("ERCO");
  await expect(lab.locator(".verdict")).toBeVisible();
});

test("the ledger verifies, and a tampered one does not", async ({ page }) => {
  await page.getByRole("button", { name: /Check the record/ }).click();
  await expect(page.getByText(/every forecast matches its hash, in order/)).toBeVisible();

  await page.route("**/data/ledger/**", async (route) => {
    const r = await route.fetch();
    const body = await r.json();
    const first = Object.keys(body.regions)[0];
    body.regions[first].q50[0] += 1;
    await route.fulfill({ json: body });
  });
  await page.getByRole("button", { name: /Check the record/ }).click();
  await expect(page.getByText(/does not match the record/)).toBeVisible();
});

test("SQL runs in the page and reports mistakes", async ({ page }) => {
  test.slow();
  await page.getByRole("button", { name: "Is the 90% range honest?" }).click();
  await expect(page.locator("#record table").last()).toContainText("2024", { timeout: 60_000 });
  await page.getByLabel("SQL query").fill("select nope from backtest");
  await page.getByRole("button", { name: "Run query" }).click();
  await expect(page.getByText(/The query failed:.*nope/)).toBeVisible();
});

test("no accessibility violations and no sideways scroll", async ({ page }) => {
  await page.getByRole("button", { name: /ERCOT/ }).click();
  await expect(page.locator("#try .verdict")).toBeVisible();
  const { violations } = await new AxeBuilder({ page }).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes[0].target}`)).toEqual([]);
  const wide = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  expect(wide).toBeLessThanOrEqual(0);
});

test("a missing forecast is explained", async ({ page }) => {
  await page.route("**/data/live.json", (r) => r.fulfill({ status: 503 }));
  await page.reload();
  await expect(page.getByRole("status").first()).toContainText("could not be loaded");
});
