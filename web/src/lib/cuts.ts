/** Which days a load had to give way on, and how much, for the simulator's calendar. */

const DAY = 86400000;

export interface CutYear {
  year: number;
  /** Deepest cut on each day of the year, as a share of the load. NaN on days without data. */
  cuts: Float32Array;
}

/** `day` holds the local calendar day of each hour, counted from 1970, in order. */
export function yearlyCuts(day: ArrayLike<number>, called: ArrayLike<number>, load: number): CutYear[] {
  const years: CutYear[] = [];
  let first = 0;
  let end = 0;
  let cuts = new Float32Array();
  for (let i = 0; i < called.length; i++) {
    if (day[i] >= end) {
      const year = new Date(day[i] * DAY).getUTCFullYear();
      first = Date.UTC(year, 0, 1) / DAY;
      end = Date.UTC(year + 1, 0, 1) / DAY;
      cuts = new Float32Array(end - first).fill(Number.NaN);
      years.push({ year, cuts });
    }
    const d = day[i] - first;
    const cut = load > 0 ? 1 - Math.min(load, Math.max(called[i], 0)) / load : 0;
    if (!(cuts[d] >= cut)) cuts[d] = cut;
  }
  return years;
}

/** Day `d` of a year, counted from zero, as YYYY-MM-DD. */
export const dayOf = (year: number, d: number) =>
  new Date(Date.UTC(year, 0, 1 + d)).toISOString().slice(0, 10);

/** Every day with a cut, the deepest first and the newest first among equals. */
export function hardest(years: CutYear[]): { day: string; cut: number }[] {
  return years
    .flatMap(({ year, cuts }) => Array.from(cuts, (cut, d) => ({ day: dayOf(year, d), cut })))
    .filter((x) => x.cut > 0)
    .sort((a, b) => b.cut - a.cut || b.day.localeCompare(a.day));
}
