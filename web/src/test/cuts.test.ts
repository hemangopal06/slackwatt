import { expect, it } from "vitest";
import { dayOf, hardest, yearlyCuts } from "../lib/cuts";

const day = (iso: string) => Date.parse(iso) / 86400000;

it("keeps the deepest cut of every day, a year at a time", () => {
  const days = ["2024-12-30", "2024-12-30", "2024-12-30", "2024-12-31", "2025-03-01"].map(day);
  const [leap, plain] = yearlyCuts(days, [80, 25, 100, 100, -5], 100);
  expect([leap.year, leap.cuts.length, plain.year, plain.cuts.length]).toEqual([2024, 366, 2025, 365]);
  expect([...leap.cuts.slice(363)]).toEqual([Number.NaN, 0.75, 0]);
  expect(plain.cuts[59]).toBe(1); // less than nothing is still a full stop
  expect(plain.cuts[0]).toBeNaN(); // no data, which is not the same as no cut
});

it("lists only days with a cut, the deepest first", () => {
  const days = ["2024-02-28", "2024-02-29", "2024-03-01", "2025-07-04"].map(day);
  expect(hardest(yearlyCuts(days, [50, 0, 100, 0], 100))).toEqual([
    { day: "2025-07-04", cut: 1 },
    { day: "2024-02-29", cut: 1 },
    { day: "2024-02-28", cut: 0.5 },
  ]);
  expect(dayOf(2025, 59)).toBe("2025-03-01");
});
