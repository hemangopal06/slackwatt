import { expect, it } from "vitest";
import { article, counted, localDays, localHour } from "../lib/format";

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

it("gives the days when clocks change 23 and 25 hours", () => {
  const count = (from: string, to: string) => {
    const hours = Array.from({ length: hour(to) - hour(from) }, (_, i) => hour(from) + i);
    const n = new Map<number, number>();
    for (const d of localDays(hours, "America/New_York")) n.set(d, (n.get(d) ?? 0) + 1);
    return [...n.values()];
  };
  expect(count("2026-03-07T05:00Z", "2026-03-10T04:00Z")).toEqual([24, 23, 24]);
  expect(count("2026-10-31T04:00Z", "2026-11-03T05:00Z")).toEqual([24, 25, 24]);
});

it("reads the local hour across a clock change", () => {
  const at = (iso: string) => localHour(Date.parse(iso) / 1000, "America/New_York");
  expect([at("2025-11-02T04:00Z"), at("2025-11-02T05:00Z"), at("2025-11-02T06:00Z")]).toEqual([0, 1, 1]);
});

it("counts one day, but several days", () => {
  expect([0, 1, 2, 1461].map((n) => counted(n, "day"))).toEqual(["0 days", "1 day", "2 days", "1,461 days"]);
});

it("chooses the article by how a number is said", () => {
  expect(["8 MW", "80 MW", "800 MW", "8,500 MW", "11 GW", "11.5 GW", "18.2 GW"].map(article)).toEqual(
    Array(7).fill("An"),
  );
  expect(["1 MW", "50 MW", "110 MW", "180 MW", "1,100 MW", "1,800 MW", "10.8 GW"].map(article)).toEqual(
    Array(7).fill("A"),
  );
});
