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
