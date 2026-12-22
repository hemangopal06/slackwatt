import { expect, it } from "vitest";
import type { Trial } from "../lib/data";
import { easternDate, standing } from "../lib/trial";

const at = (iso: string) => Date.parse(iso);
const trial = (...days: string[]): Trial => ({
  start: "2026-12-22",
  end: "2027-03-31",
  needed: 95,
  days,
  scored: 0,
  targets: {} as Trial["targets"],
});

it("changes the date at midnight in the East, in winter and summer", () => {
  expect(easternDate(at("2026-12-24T04:59:59Z"))).toBe("2026-12-23");
  expect(easternDate(at("2026-12-24T05:00:00Z"))).toBe("2026-12-24");
  expect(easternDate(at("2027-07-01T03:59:59Z"))).toBe("2027-06-30");
  expect(easternDate(at("2027-07-01T04:00:00Z"))).toBe("2027-07-01");
});

it("counts a day as missed once it has begun without a forecast, not before", () => {
  const t = trial("2026-12-22", "2026-12-24");
  expect(standing(t, at("2026-12-23T04:59:00Z"))).toEqual({ begun: 1, missed: [], allowed: 5 });
  // On the 23rd, tomorrow's forecast is on record but does not count yet.
  expect(standing(t, at("2026-12-23T05:00:00Z"))).toMatchObject({ begun: 2, missed: ["2026-12-23"] });
  expect(standing(t, at("2026-12-26T12:00:00Z"))).toMatchObject({
    begun: 5,
    missed: ["2026-12-23", "2026-12-25", "2026-12-26"],
  });
});

it("counts 100 days, none before the first and none after the last", () => {
  expect(standing(trial(), at("2026-12-19T12:00:00Z"))).toMatchObject({ begun: 0, missed: [] });
  const after = standing(trial("2026-12-22", "2027-03-31"), at("2027-06-01T12:00:00Z"));
  expect([after.begun, after.missed.length]).toEqual([100, 98]);
  expect([after.missed[0], after.missed[97]]).toEqual(["2026-12-23", "2027-03-30"]);
});
