export const num = (x: number, digits = 0) =>
  x.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });

export const pct = (x: number, digits = 0) => `${num(100 * x, digits)}%`;

/** Megawatts, switching to gigawatts once four digits stop being readable. */
export const power = (mw: number) => (mw >= 10000 ? `${num(mw / 1000, 1)} GW` : `${num(mw)} MW`);

/** "6 pm" in the region's own time. */
export const clock = (epoch: number, tz: string) =>
  new Intl.DateTimeFormat("en-US", { hour: "numeric", timeZone: tz })
    .format(epoch * 1000)
    .toLowerCase()
    .replace(/\s/, " ");

/** Hour of the day, 0 to 23, in the region's own time. */
export const localHour = (epoch: number, tz: string) =>
  Number(
    new Intl.DateTimeFormat("en-US", { hour: "numeric", hourCycle: "h23", timeZone: tz }).format(
      epoch * 1000,
    ),
  );

/** Local calendar day of each hour, counted from 1970. Offsets are looked up once per UTC day. */
export function localDays(hours: ArrayLike<number>, tz: string): Int32Array {
  const offsets = new Map<number, number>();
  return Int32Array.from(hours, (h) => {
    const day = Math.floor(h / 24);
    let offset = offsets.get(day);
    if (offset === undefined) {
      offset = localHour((day * 24 + 18) * 3600, tz) - 18;
      offsets.set(day, offset);
    }
    return Math.floor((h + offset) / 24);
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
