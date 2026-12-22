import AxeBuilder from "@axe-core/playwright";
import { expect, type Page, test } from "@playwright/test";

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

/** Opens the page at another time, with forecasts for December 22 and 23, 2026 only. */
async function openAt(page: Page, time: string, targets: Record<string, object> = {}) {
  await page.clock.setFixedTime(new Date(time));
  await page.route("**/data/live.json", async (route) => {
    const live = await (await route.fetch()).json();
    live.issues[0].target_day = "2026-12-23";
    Object.assign(live.trial, { days: ["2026-12-22", "2026-12-23"], scored: 10 });
    for (const [name, goal] of Object.entries(targets)) Object.assign(live.trial.targets[name], goal);
    await route.fulfill({ json: live });
  });
  await page.reload();
}

test("a day without a forecast is counted, even if the daily job has stopped", async ({ page }) => {
  const row = page.getByRole("row", { name: /on record before their day began/ });
  const note = page.getByText(/No forecast was made for/);
  await openAt(page, "2026-12-24T04:59:00Z"); // still the 23rd in the East
  await expect(row).toContainText("2 of 2, on target");
  await expect(note).toHaveCount(0);
  await openAt(page, "2026-12-25T05:00:00Z");
  await expect(row).toContainText("2 of 4, on target");
  await expect(row).toContainText("Missed: Dec 24, Dec 25 (5 allowed)");
  await expect(note).toContainText("Friday, December 25. The latest is for Wednesday, December 23.");
  await openAt(page, "2026-12-28T12:00:00Z");
  await expect(row).toContainText("2 of 7, on target");
  await openAt(page, "2026-12-29T12:00:00Z");
  await expect(row).toContainText("2 of 8, off target");
  await openAt(page, "2027-01-02T12:00:00Z");
  await expect(row).toContainText("Missed: 10 days, the last on Jan 2");
});

test("targets show what is met, missed or not known yet", async ({ page }) => {
  await openAt(page, "2027-01-02T12:00:00Z", {
    cover90: { now: 91.24, ok: true },
    over: { now: 0.3, ok: false },
    mape: { now: null, ok: null },
  });
  const goals = page.getByRole("region", { name: "Targets for the first 100 days" });
  const soFar = (name: RegExp) => goals.getByRole("row", { name }).getByRole("cell").nth(2);
  await expect(soFar(/inside the 90% range/)).toHaveText("91.2%, on target");
  await expect(soFar(/over the limit/)).toHaveText("0.30%, off target");
  await expect(soFar(/median grid/)).toHaveText("–");
  await expect(page.getByText(/12 of the 100 days have begun and 10 have been scored/)).toBeVisible();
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
  await openAt(page, "2026-12-25T12:00:00Z"); // the page says the most when days are missing
  await page.getByRole("button", { name: /PJM/ }).click(); // the largest numbers, so the widest table
  for (const closed of await page.locator("summary").all()) await closed.click();
  await expect(page.locator("#try .verdict")).toBeVisible();
  const { violations } = await new AxeBuilder({ page }).analyze();
  expect(violations.map((v) => `${v.id}: ${v.nodes[0].target}`)).toEqual([]);
  // Not innerWidth: on a phone it grows with a page that is too wide, and hides the fault.
  const extra = () => page.locator("html").evaluate((e) => e.scrollWidth - e.clientWidth);
  await expect.poll(extra).toBeLessThanOrEqual(0);
  await page.setViewportSize({ width: 360, height: 800 });
  await expect.poll(extra).toBeLessThanOrEqual(0);
});

test("a missing forecast is explained", async ({ page }) => {
  await page.route("**/data/live.json", (r) => r.fulfill({ status: 503 }));
  await page.reload();
  await expect(page.getByRole("status").first()).toContainText("could not be loaded");
});
