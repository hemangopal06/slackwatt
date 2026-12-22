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
  operator_mape: number;
  cover90: number;
  hours: number;
  hours_over: number;
}

export interface Live {
  generated_at: string;
  issues: Issue[];
  scores: DayScore[];
  ledger: string[];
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
  operator_mape: number;
  dm_t: number;
  cover90: number;
  headroom: Record<string, number>;
  load: number;
  margin: number;
}

export interface Study {
  period: [string, string];
  rho: number;
  v: number;
  hours: number;
  arms: Record<string, ArmTotal>;
  gain: { gw: number; lo: number; hi: number };
  accuracy: { mape: number; operator_mape: number; better: number; worse: number; cover90: number };
  models: { name: string; mape: number; pinball: number }[];
  replication: { budget: number; ours: number; published: number }[];
  /** After steady bias is removed from both forecasts. */
  combination: { model_better: number; model_worse: number; combined_better: number };
  /** How many of the 44 seasonal records each year set. */
  records: Record<string, number>;
  years: { year: number; arm: string; gw: number; share: number }[];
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
