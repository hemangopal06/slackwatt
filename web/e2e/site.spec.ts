import AxeBuilder from "@axe-core/playwright";
import { test as base, expect, type Page } from "@playwright/test";

const test = base.extend<{ crashes: string[] }>({
  crashes: [
    async ({ page }, use) => {
      const crashes: string[] = [];
      page.on("pageerror", (e) => crashes.push(e.message));
      await use(crashes);
      expect(crashes).toEqual([]);
    },
    { auto: true },
  ],
});

test.beforeEach(async ({ page }) => {
  const problems: string[] = [];
  page.on("console", (m) => m.type() === "error" && problems.push(m.text()));
  await page.goto("./");
  await expect(page.getByRole("heading", { level: 1 })).toContainText(/On \w+day/);
  expect(problems).toEqual([]);
});

test("the board opens into hourly forecasts, and folds them away again", async ({ page }) => {
  const row = page.getByRole("button", { name: /Midcontinent ISO/ });
  const charts = page.getByRole("img", { name: /demand forecast for/ });
  await row.click();
  await expect(row).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByRole("img", { name: /demand forecast for Midcontinent/ })).toBeVisible();
  await page.getByText("Table of hours").click();
  await expect(page.locator(".detail tbody tr")).toHaveCount(24);
  await page.getByRole("button", { name: /PJM/ }).click();
  await expect(charts).toHaveCount(2);
  await row.click();
  await expect(row).toHaveAttribute("aria-expanded", "false");
  await expect(charts).toHaveCount(1);
});

const whole = (n: number) => Math.round(n).toLocaleString("en-US");

test("pointing at an hour explains it, and a tap opens the grid instead", async ({ page, hasTouch }) => {
  const live = await (await page.request.get("data/live.json")).json();
  const [code, call] = Object.entries<Record<string, number[]> & { load: number }>(live.issues[0].regions)[0];
  const row = page.locator(`button[data-code="${code}"]`);
  const hour = row.locator(".cells i").nth(9);
  const readout = page.locator(".board .tip");
  if (hasTouch) {
    await hour.tap();
    await expect(row).toHaveAttribute("aria-expanded", "true");
    const cell = await hour.boundingBox();
    const slide = { pointerType: "touch", clientX: cell?.x, clientY: cell?.y };
    await hour.dispatchEvent("pointermove", slide); // a finger on its way down the page
    await expect(readout).toHaveCount(0);
  }
  await hour.hover();
  await expect(readout).toContainText(`The load may draw ${whole(call.draw[9])} of ${whole(call.load)} MW`);
  await expect(readout).toContainText(`Forecast demand ${whole(call.q50[9])} MW`);
  await page.getByRole("heading", { level: 1 }).hover();
  await expect(readout).toHaveCount(0);
});

test("on the day the clocks go forward, the board leaves out the hour that does not exist", async ({
  page,
}) => {
  await page.route("**/data/live.json", async (route) => {
    const live = await (await route.fetch()).json();
    const midnight = Date.parse("2027-03-14T05:00Z") / 1000; // in New York
    live.issues[0].target_day = "2027-03-14";
    for (const call of Object.values<Record<string, number[]>>(live.issues[0].regions)) {
      call.hours = call.hours.slice(1).map((_, i) => midnight + 3600 * i);
      for (const name of ["draw", "q05", "q50", "q95"]) call[name].pop();
    }
    await route.fulfill({ json: live });
  });
  await page.reload();
  const cells = page.locator('button[data-code="PJM"] .cells');
  await expect(cells.locator("i")).toHaveCount(23);
  await cells.scrollIntoViewIfNeeded();
  const box = await cells.boundingBox();
  if (!box) throw new Error("the row is not shown");
  const point = (hour: number) =>
    page.mouse.move(box.x + (box.width * (hour + 0.5)) / 24, box.y + box.height / 2);
  const readout = page.locator(".board .tip");
  await point(3);
  await expect(readout).toContainText("PJM Interconnection, 3 am");
  await point(2);
  await expect(readout).toBeHidden();
  await point(1);
  await expect(readout).toContainText("PJM Interconnection, 1 am");
});

test("charts name what is pointed at", async ({ page }) => {
  const found = page.locator("#found");
  await found.getByText("Slackwatt's forecast, with a safety margin").hover();
  await expect(found.locator(".kept")).toHaveText(/^\d\d% kept$/);
  await expect(found.locator(".ruler")).toHaveCount(5);
  await found.locator(".years text", { hasText: "2025" }).hover();
  await expect(found.locator(".tip")).toContainText(/^2025Slackwatt \d+%/);
  await found.locator(".chart .strong", { hasText: "PJM" }).hover();
  await expect(found.locator(".tip")).toContainText(/^PJM InterconnectionSlackwatt \d/);

  // The table of days and the strips must agree on where a day is.
  await page.setViewportSize({ width: 1280, height: 800 }); // at least a pixel for every day
  const calendar = page.locator("#try .cal");
  await calendar.getByText("Table of the hardest days").click();
  const [day, cut] = await calendar.locator("tbody tr").first().locator("td").allTextContents();
  const strip = calendar.locator(".yr", { hasText: day.slice(-4) }).locator(".strip");
  await strip.scrollIntoViewIfNeeded();
  const box = await strip.boundingBox();
  const nth = (Date.parse(`${day} UTC`) - Date.parse(`${day.slice(-4)}-01-01`)) / 86400000;
  if (!box) throw new Error("the strip is not shown");
  await page.mouse.move(Math.ceil(box.x + (nth / 366) * box.width), box.y + box.height / 2);
  await expect(calendar.locator(".tip")).toHaveText(`${day}: ${cut}`);
});

/** For every title and chart mark with an entrance: is it where it belongs, and visible? */
const inPlace = (page: Page) =>
  page.evaluate(() => {
    const marks =
      ".opening h2, .opening p, .strip canvas, .bars .fill, .years .draw, .years .appear, .chart .slide, .chart .trail";
    return [...document.querySelectorAll(marks)].map((e) => {
      const { opacity, transform, clipPath, strokeDashoffset } = getComputedStyle(e);
      const shown =
        opacity === "1" && !clipPath.includes("100%") && Number.parseFloat(strokeDashoffset) === 0;
      return shown && transform === "none";
    });
  });

test("titles and charts make an entrance, also when a jump has skipped them", async ({ page }) => {
  await expect(page.locator("#try .verdict")).toBeVisible();
  expect(await inPlace(page)).toContain(false);
  await page.evaluate(() => scrollTo({ top: document.body.scrollHeight, behavior: "instant" }));
  await expect.poll(() => inPlace(page)).not.toContain(false);
  await page.evaluate(() => scrollTo({ top: 0, behavior: "instant" }));
  await page.waitForTimeout(300); // they do not leave again
  expect(await inPlace(page)).not.toContain(false);
});

test("with reduced motion, or on paper, everything is in place and nothing moves", async ({ page }) => {
  await page.emulateMedia({ media: "print" });
  await page.reload();
  await expect(page.locator("#try .verdict")).toBeVisible();
  expect(await inPlace(page)).not.toContain(false);

  await page.emulateMedia({ media: null, reducedMotion: "reduce" });
  await page.addInitScript(() => {
    const moved = new Set<string>();
    Object.assign(window, { moved });
    addEventListener("transitionrun", (e) => moved.add(e.propertyName), true);
    addEventListener("animationstart", (e) => moved.add(e.animationName), true);
  });
  await page.reload();
  await expect(page.locator("#try .verdict")).toBeVisible();
  expect(await inPlace(page)).not.toContain(false);
  await page.getByRole("button", { name: /PJM/ }).click();
  await page.locator(".board .cells i").nth(30).hover();
  const pick = (step: number) =>
    page.evaluate((n) => document.querySelectorAll<HTMLElement>(".how li button")[n].click(), step);
  await pick(1);
  await pick(2);
  const range = page.locator(".picture .forecast path").first();
  await page.waitForTimeout(100); // more than a frame, far less than the 900 ms it takes to glide
  const corrected = await range.getAttribute("d");
  await page.waitForTimeout(300);
  expect(await range.getAttribute("d")).toBe(corrected);
  await pick(3);
  await expect(page.locator(".picture figcaption")).toContainText("It may");
  const moved = await page.evaluate(() => [...(window as unknown as { moved: Set<string> }).moved]);
  expect(moved).toContain("opacity"); // so the listener works
  expect(moved.filter((name) => !/opacity|color/.test(name))).toEqual([]);
});

test("the picture keeps up with the method as it is read", async ({ page, isMobile }) => {
  const picture = page.locator(".picture");
  const steps = page.locator(".how li");
  const read = (i: number) =>
    steps.nth(i).evaluate(
      (e, height) => {
        const top = e.getBoundingClientRect().top + scrollY - innerHeight * height;
        scrollTo({ top, behavior: "instant" });
      },
      isMobile ? 0.6 : 0.35,
    );
  for (const i of [0, 1, 3, 2]) {
    await read(i);
    await expect(picture).toHaveAttribute("data-step", String(i));
    await expect(steps.nth(i).getByRole("button")).toHaveAttribute("aria-current", "step");
  }
  await expect(picture).toBeInViewport({ ratio: 1 });
  await expect(picture.locator("figcaption")).toContainText("the corrected range");
  await steps.nth(3).getByRole("button").click();
  await expect(picture).toHaveAttribute("data-step", "3");

  // On a phone held sideways it cannot stay next to the steps, so it shows the end, even before the reader gets there.
  const upright = page.viewportSize() ?? { width: 0, height: 0 };
  await page.evaluate(() => scrollTo({ top: 0, behavior: "instant" }));
  await expect(picture).toHaveAttribute("data-step", "0");
  await page.setViewportSize({ width: 800, height: 390 });
  await expect(picture).toHaveAttribute("data-step", "3");
  await read(0);
  await page.waitForTimeout(200); // time enough to go back to the first step
  expect(await picture.getAttribute("data-step")).toBe("3");
  await page.setViewportSize(upright);
  await read(0);
  await expect(picture).toHaveAttribute("data-step", "0");

  // In a tall window the page ends before the last two steps get far.
  await page.setViewportSize({ width: 1100, height: 3000 });
  await read(0);
  await expect(picture).toHaveAttribute("data-step", "0");
  await page.evaluate(() => scrollTo({ top: document.body.scrollHeight, behavior: "instant" }));
  await expect(picture).toHaveAttribute("data-step", "3");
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
  await page.evaluate(() => scrollTo({ top: document.body.scrollHeight, behavior: "instant" }));
  await expect.poll(() => inPlace(page)).not.toContain(false); // what is hidden is not checked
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
