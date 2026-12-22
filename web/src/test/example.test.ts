import { expect, it } from "vitest";
import type { Call, Issue } from "../lib/data";
import { correction, example, instruction } from "../lib/example";

/** Two hours of a grid whose range reached from 90 to 110 before calibration. */
const call = (q95: number, draw: number[], before = true): Call => ({
  hours: [0, 3600],
  q05: [90, 90],
  q50: [100, 100],
  q95: [q95, q95],
  draw,
  load: 10,
  limit: 120,
  ...(before && { before: { q05: [90, 90], q50: [100, 100], q95: [110, 110] } }),
});
const pick = (regions: Record<string, Call>) => example({ regions } as Issue)?.code;

it("explains the method with the partly held grid that calibration moved most", () => {
  const some = { A: call(112, [10, 4]), B: call(104, [10, 0]), C: call(130, [10, 10]), D: call(130, [0, 4]) };
  expect(pick(some)).toBe("B"); // moved by 6 against 2. C and D moved more, but are free or held all day
  expect(pick({ ...some, E: call(150, [10, 4], false) })).toBe("B"); // nothing to compare with
  expect(pick({ A: call(112, [10, 10]), C: call(130, [10, 10]) })).toBe("C"); // a day without cuts
  expect(pick({ E: call(150, [10, 4], false) })).toBeUndefined();
});

it("says what calibration did to the range", () => {
  const before = { q05: [90, 90], q50: [100, 100], q95: [110, 110] };
  const said = (q05: number[], q95: number[]) => correction({ q05, q95, before });
  expect(said([85, 90], [115, 110])).toBe("Here the corrected range is 25% wider over the day.");
  expect(said([92, 90], [108, 110])).toBe("Here the corrected range is 10% narrower over the day.");
  expect(said([90, 90], [110, 110.1])).toBe("Here the corrected range is about as wide as before.");
});

it("puts a day of instructions into words", () => {
  const said = (...draw: number[]) => instruction({ draw, load: 10 });
  expect(said(10, 10, 5, 0)).toBe("It may run in full for 2 hours, in part for 1 and not at all for 1.");
  expect(said(10, 0, 0)).toBe("It may run in full for 1 hour and not at all for 2.");
  expect(said(9.9, 0.1)).toBe("It may run in part all day.");
  expect(said(10, 10)).toBe("It may run in full all day.");
  expect(said(0, 0)).toBe("It may not run all day.");
});
