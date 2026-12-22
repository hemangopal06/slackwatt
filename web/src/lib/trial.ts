import type { Trial } from "./data";
import { localDays } from "./format";

const DAY = 86_400_000;
const count = (date: string) => Date.parse(date) / DAY;
const date = (days: number) => new Date(days * DAY).toISOString().slice(0, 10);

/** Today in the East, where the first of the 22 grids reaches midnight. */
export const easternDate = (now: number) =>
  date(localDays([Math.floor(now / 3_600_000)], "America/New_York")[0]);

/**
 * How many days of the trial have begun, and which of them had no forecast by then. The page works
 * this out when it is opened. Its data come from the daily job, and a job that did not run cannot
 * say so.
 */
export function standing(trial: Trial, now: number) {
  const first = count(trial.start);
  const all = count(trial.end) - first + 1;
  const begun = Math.min(Math.max(count(easternDate(now)) - first + 1, 0), all);
  const missed = Array.from({ length: begun }, (_, i) => date(first + i)).filter(
    (d) => !trial.days.includes(d),
  );
  return { begun, missed, allowed: all - trial.needed };
}
