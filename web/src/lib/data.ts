/** Shapes of the files written by `slackwatt export`, and how to load them. */

export interface RegionMeta {
  code: string;
  name: string;
  tz: string;
  group: string;
}

export interface Call {
  hours: number[];
  q05: number[];
  q50: number[];
  q95: number[];
  limit: number;
  load: number;
  draw: number[];
  /** The newest forecast as it was before calibration. */
  before?: { q05: number[]; q50: number[]; q95: number[] };
  /** Present once the day has happened. */
  demand?: (number | null)[];
}

export interface Issue {
  target_day: string;
  issued_at: string;
  hash: string;
  regions: Record<string, Call>;
  /** Grids with no forecast that day, and why. */
  left_out: Record<string, "late" | "faulty" | "uncalibrated">;
}

export interface DayScore {
  day: string;
  regions: number;
  mape: number;
  /** As filed, and without the steady error at each hour of the day. */
  operator_mape: number;
  operator_unbiased_mape: number;
  cover90: number;
  hours: number;
  hours_over: number;
}

export interface Goal {
  low: number;
  high: number;
  /** Null until a day has been scored. */
  now: number | null;
  ok: boolean | null;
}

/** Targets for the first 100 live days, set before any of them was scored. */
export interface Trial {
  start: string;
  end: string;
  /** The first target: so many of the 100 days need a forecast from before they began. */
  needed: number;
  /** Those that have one. */
  days: string[];
  /** How many days have a score. */
  scored: number;
  targets: Record<"cover90" | "mape" | "over" | "energy", Goal>;
}

export interface Live {
  generated_at: string;
  issues: Issue[];
  scores: DayScore[];
  trial: Trial;
  ledger: string[];
}

/** The backtest on the same days of a past winter, with loads set before that year. */
export interface Winter {
  winter: number;
  days: number;
  cover90: number;
  mape: number;
  over: number;
  energy: number;
}

export interface ArmTotal {
  gw: number;
  share: number;
  commit_gw: number;
  commit_hours_over: number;
  commit_curtailed: number;
}

export interface RegionResult {
  ba: string;
  mape: number;
  /** As filed, and without the steady error at each hour of the day. */
  operator_mape: number;
  unbiased_mape: number;
  cover90: number;
  headroom: Record<string, number>;
  load: number;
  margin: number;
}

type Gain = Record<"model" | "combined", { gw: number; lo: number; hi: number; ahead: number }>;

export interface Study {
  period: [string, string];
  rho: number;
  v: number;
  hours: number;
  arms: Record<string, ArmTotal>;
  /** What each adds to the operators' own corrected forecasts, with a 95% interval, and the share
   * of resampled histories in which it adds something. */
  gain: Gain;
  /** The same without the operators whose forecasts do not look like the day before's. */
  timely: { left_out: string[]; gain: Gain };
  accuracy: {
    mape: number;
    operator_mape: number;
    unbiased_mape: number;
    average_mape: number;
    cover90: number;
    /** Grids where Slackwatt is better or worse by more than chance: as filed, then corrected. */
    filed_better: number;
    filed_worse: number;
    unbiased_better: number;
    unbiased_worse: number;
    /** The same for the average of both forecasts against the corrected one. */
    average_better: number;
    average_worse: number;
  };
  models: { name: string; mape: number; pinball: number }[];
  replication: { budget: number; ours: number; published: number }[];
  /** How many of the 44 seasonal records each year set. */
  records: Record<string, number>;
  years: { year: number; arm: string; gw: number; share: number }[];
  winters: Winter[];
  regions: RegionResult[];
}

/** Hourly backtest for one region: parallel columns of the same length. */
export interface Hours {
  hour: Int32Array;
  demand: Int32Array;
  q50: Int32Array;
  q95: Int32Array;
  operator: Int32Array;
  limit: Int32Array;
}

const base = `${import.meta.env.BASE_URL}data/`;

export async function getJson<T>(path: string): Promise<T> {
  const r = await fetch(base + path);
  if (!r.ok) throw new Error(`${path}: HTTP ${r.status}`);
  return (await r.json()) as T;
}

/** Column-major little-endian int32: hours since 1970, demand, q50, q95, operator, limit. */
export async function getHours(code: string): Promise<Hours> {
  const r = await fetch(`${base}hours/${code}.bin`);
  if (!r.ok) throw new Error(`${code} hours: HTTP ${r.status}`);
  const all = new Int32Array(await r.arrayBuffer());
  const n = all.length / 6;
  const col = (i: number) => all.subarray(i * n, (i + 1) * n);
  const [hour, demand, q50, q95, operator, limit] = [0, 1, 2, 3, 4, 5].map(col);
  return { hour, demand, q50, q95, operator, limit };
}

export const dataUrl = (path: string) => new URL(base + path, document.baseURI).href;
