import { expect, it } from "vitest";
import { localDays, localHour } from "../lib/format";

const hour = (iso: string) => Date.parse(iso) / 3600000;
const day = (iso: string) => Date.parse(iso) / 86400000;

it("puts hours on the region's own calendar day, in summer and winter", () => {
  const h = ["2025-01-10T04:00Z", "2025-01-10T05:00Z", "2025-07-10T03:00Z", "2025-07-10T04:00Z"].map(hour);
  expect([...localDays(h, "America/New_York")]).toEqual(
    ["2025-01-09", "2025-01-10", "2025-07-09", "2025-07-10"].map(day),
  );
  // Arizona keeps standard time all year.
  expect([...localDays([hour("2025-07-10T06:00Z"), hour("2025-07-10T07:00Z")], "America/Phoenix")]).toEqual([
    day("2025-07-09"),
    day("2025-07-10"),
  ]);
});

it("reads the local hour across a clock change", () => {
  const at = (iso: string) => localHour(Date.parse(iso) / 1000, "America/New_York");
  expect([at("2025-11-02T04:00Z"), at("2025-11-02T05:00Z"), at("2025-11-02T06:00Z")]).toEqual([0, 1, 1]);
});
