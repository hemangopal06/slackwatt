import type { CSSProperties } from "react";

export const num = (x: number, digits = 0) =>
  x.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });

export const pct = (x: number, digits = 0) => `${num(100 * x, digits)}%`;

/** "1 day", "2 days". */
export const counted = (n: number, thing: string) => `${num(n)} ${thing}${n === 1 ? "" : "s"}`;

/** Megawatts, switching to gigawatts once four digits stop being readable. */
export const power = (mw: number) => (mw >= 10000 ? `${num(mw / 1000, 1)} GW` : `${num(mw)} MW`);

/** "A" or "An", by how the number that follows is said: an 800, an 8.5, an 11,000, an 18.2, but a 1,100. */
export const article = (number: string) => (/^(8|1[18](?!\d))/.test(number) ? "An" : "A");

/** "6 pm" in the region's own time. */
export const clock = (epoch: number, tz: string) =>
  new Intl.DateTimeFormat("en-US", { hour: "numeric", timeZone: tz })
    .format(epoch * 1000)
    .toLowerCase()
    .replace(/\s/, " ");

const hourIn = (tz: string) =>
  new Intl.DateTimeFormat("en-US", { hour: "numeric", hourCycle: "h23", timeZone: tz });

/** Hour of the day, 0 to 23, in the region's own time. */
export const localHour = (epoch: number, tz: string) => Number(hourIn(tz).format(epoch * 1000));

/** Local calendar day of each hour, counted from 1970. */
export function localDays(hours: ArrayLike<number>, tz: string): Int32Array {
  const format = hourIn(tz);
  const offset = (h: number) => ((Number(format.format(h * 3600000)) - (h % 24) + 36) % 24) - 12;
  let day = Number.NaN;
  let first = 0;
  let last = 0;
  return Int32Array.from(hours, (h) => {
    // One lookup serves a whole UTC day, except on the two days a year when the clocks change.
    if (Math.floor(h / 24) !== day) {
      day = Math.floor(h / 24);
      first = offset(day * 24);
      last = offset(day * 24 + 23);
    }
    return Math.floor((h + (first === last ? first : offset(h))) / 24);
  });
}

/** Calendar dates arrive as YYYY-MM-DD and must not shift with the visitor's time zone. */
export const longDate = (day: string) =>
  new Intl.DateTimeFormat("en-US", {
    weekday: "long",
    month: "long",
    day: "numeric",
    timeZone: "UTC",
  }).format(new Date(`${day}T12:00:00Z`));

export const shortDate = (day: string) =>
  new Intl.DateTimeFormat("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(`${day}T12:00:00Z`));

export const cx = (...names: (string | false | undefined)[]) => names.filter(Boolean).join(" ");

/** Custom properties for the stylesheet, which React's own type does not know. */
export const vars = (values: Record<`--${string}`, string | number>) => values as CSSProperties;
