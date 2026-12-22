import type { Call, Issue } from "./data";
import { counted } from "./format";

export type Explained = Call & Required<Pick<Call, "before">>;

const isExplained = (c: Call): c is Explained => !!c.before;

/** How far calibration moved the top of the range, as a share of everything the picture has to show. */
function moved(c: Explained): number {
  const most = Math.max(...c.q95.map((v, i) => Math.abs(v - c.before.q95[i])));
  return most / (Math.max(...c.q50) + c.load - Math.min(...c.q05));
}

/**
 * The grid whose newest forecast shows the method best: one whose load is held back for only part of
 * the day, if there is one, and among those the one whose range calibration changed the most.
 */
export function example(issue: Issue): { code: string; call: Explained } | undefined {
  const all = Object.entries(issue.regions).flatMap(([code, call]) =>
    isExplained(call) ? [{ code, call }] : [],
  );
  const partly = all.filter(
    ({ call }) => call.draw.some((d) => d < call.load) && call.draw.some((d) => d >= call.load),
  );
  const pool = partly.length > 0 ? partly : all;
  return pool.length > 0
    ? pool.reduce((best, next) => (moved(next.call) > moved(best.call) ? next : best))
    : undefined;
}

/** What calibration did to the width of the range, over the whole day. */
export function correction({ q05, q95, before }: Pick<Explained, "q05" | "q95" | "before">): string {
  const width = (lo: number[], hi: number[]) => hi.reduce((sum, v, i) => sum + v - lo[i], 0);
  const by = Math.round(100 * (width(q05, q95) / width(before.q05, before.q95) - 1));
  if (by === 0) return "Here the corrected range is about as wide as before.";
  return `Here the corrected range is ${Math.abs(by)}% ${by > 0 ? "wider" : "narrower"} over the day.`;
}

/** The forecast's draws in words: "It may run in full for 8 hours, in part for 9 and not at all for 7." */
export function instruction({ draw, load }: Pick<Explained, "draw" | "load">): string {
  const off = draw.filter((d) => d === 0).length;
  const full = draw.filter((d) => d >= load).length;
  const said = (
    [
      ["in full", full],
      ["in part", draw.length - off - full],
      ["not at all", off],
    ] as const
  ).filter(([, n]) => n > 0);
  if (said.length === 1) return `It may ${full ? "run in full" : off ? "not run" : "run in part"} all day.`;
  const each = said.map(([how, n], i) => `${how} for ${i ? n : counted(n, "hour")}`);
  return `It may run ${each.slice(0, -1).join(", ")} and ${each.at(-1)}.`;
}
