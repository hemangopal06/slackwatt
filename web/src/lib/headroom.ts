/** Browser port of src/slackwatt/headroom.py. Parity is tested against Python's own output. */

export interface Outcome {
  /** Connected load, MW. */
  load: number;
  /** Share of the load's energy curtailed. */
  curtailed: number;
  /** Share of hours in which the limit was exceeded because of the load. */
  exceeded: number;
  /** Share of hours with any curtailment. */
  hoursCalled: number;
}

type Series = ArrayLike<number>;

/** Share of the load's energy curtailed when it may use `slack` in each hour. */
export function curtailmentRate(load: number, slack: Series): number {
  if (load <= 0) return 0;
  let cut = 0;
  for (let i = 0; i < slack.length; i++) cut += Math.max(load - Math.max(slack[i], 0), 0);
  return cut / slack.length / load;
}

/** Share of hours in which a load told `called` draws more than the real slack. */
export function exceedanceRate(load: number, called: Series, slack: Series): number {
  let n = 0;
  for (let i = 0; i < slack.length; i++) {
    const drawn = Math.min(load, Math.max(called[i], 0));
    if (drawn > Math.max(slack[i], 0) + 1e-9) n++;
  }
  return n / slack.length;
}

export function outcome(load: number, called: Series, slack: Series): Outcome {
  let calls = 0;
  for (let i = 0; i < called.length; i++) if (called[i] < load) calls++;
  return {
    load,
    curtailed: curtailmentRate(load, called),
    exceeded: exceedanceRate(load, called, slack),
    hoursCalled: load > 0 ? calls / called.length : 0,
  };
}

/** Largest load within the energy budget `rho` and the exceedance standard `v`. */
export function headroom(
  slack: Series,
  rho: number,
  called: Series = slack,
  v = 0,
  tol = 0.5,
): Outcome {
  if (slack.length === 0 || slack.length !== called.length) {
    throw new Error("slack and called must be non-empty and the same length");
  }
  const ok = (load: number) =>
    curtailmentRate(load, called) <= rho && exceedanceRate(load, called, slack) <= v;
  let top = 1;
  for (let i = 0; i < called.length; i++) top = Math.max(top, called[i]);
  let lo = 0;
  let hi = top * 2;
  if (ok(hi)) return outcome(hi, called, slack);
  while (hi - lo > tol) {
    const mid = (lo + hi) / 2;
    if (ok(mid)) lo = mid;
    else hi = mid;
  }
  return outcome(lo, called, slack);
}
