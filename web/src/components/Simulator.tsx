import { useEffect, useMemo, useRef, useState } from "react";
import { getHours, type Hours, type RegionMeta, type Study } from "../lib/data";
import { num, pct, power } from "../lib/format";
import { headroom, outcome } from "../lib/headroom";

type Mode = "hindsight" | "slackwatt" | "operator";

const MODES: { id: Mode; label: string }[] = [
  { id: "slackwatt", label: "Slackwatt's forecast, a day ahead" },
  { id: "operator", label: "The grid operator's own day-ahead forecast, at face value" },
  { id: "hindsight", label: "Perfect hindsight, as most studies assume" },
];

const HOURS_A_YEAR = 8766;
const UTC_OFFSET: Record<string, number> = {
  "America/New_York": 5,
  "America/Chicago": 6,
  "America/Denver": 7,
  "America/Phoenix": 7,
  "America/Los_Angeles": 8,
};

/** Slack the load is told it may use, and the slack that was really there. */
function series(h: Hours, mode: Mode, margin: number) {
  const n = h.hour.length;
  const slack = new Float64Array(n);
  const called = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    slack[i] = h.limit[i] - h.demand[i];
    if (mode === "hindsight") called[i] = slack[i];
    else if (mode === "operator") called[i] = h.limit[i] - h.operator[i];
    else called[i] = h.limit[i] - (h.q50[i] + margin * Math.max(h.q95[i] - h.q50[i], 1));
  }
  return { slack, called };
}

/** Deepest cut on each day of one year, as a share of the load. */
function dailyCuts(h: Hours, called: Float64Array, load: number, year: number, tz: string) {
  const first = Date.UTC(year, 0, 1) / 86400000;
  const days = new Float32Array(366).fill(Number.NaN);
  for (let i = 0; i < called.length; i++) {
    const d = Math.floor((h.hour[i] - UTC_OFFSET[tz]) / 24) - first;
    if (d < 0 || d > 365) continue;
    const cut = load > 0 ? 1 - Math.min(load, Math.max(called[i], 0)) / load : 0;
    if (!(days[d] >= cut)) days[d] = cut;
  }
  return days;
}

const mix = (a: number[], b: number[], t: number) => a.map((x, i) => Math.round(x + (b[i] - x) * t));

function Year({ year, cuts }: { year: number; cuts: Float32Array }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const n = cuts.filter((c) => c > 0).length;
  useEffect(() => {
    const ctx = ref.current?.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0, 0, 366 * 3, 40);
    cuts.forEach((c, i) => {
      if (Number.isNaN(c)) return;
      const rgb = c > 0 ? mix([244, 200, 170], [150, 52, 8], Math.min(1, c)) : [226, 236, 233];
      ctx.fillStyle = `rgb(${rgb.join(",")})`;
      ctx.fillRect(i * 3, 0, 3, 40);
    });
  }, [cuts]);
  return (
    <div className="yr">
      <span>{year}</span>
      <canvas
        ref={ref}
        width={366 * 3}
        height={40}
        role="img"
        aria-label={`${year}: cut back on ${n} days`}
      />
    </div>
  );
}

export function Simulator({ regions, study }: { regions: RegionMeta[]; study: Study }) {
  const [code, setCode] = useState("MISO");
  const [mode, setMode] = useState<Mode>("slackwatt");
  const [hours, setHours] = useState<{ code: string; h: Hours }>();
  const [error, setError] = useState<string>();
  const meta = regions.find((r) => r.code === code) ?? regions[0];
  const result = study.regions.find((r) => r.ba === code) ?? study.regions[0];
  const [load, setLoad] = useState(Math.round(result.load / 50) * 50);

  useEffect(() => {
    let live = true;
    setError(undefined);
    getHours(code)
      .then((h) => live && setHours({ code, h }))
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [code]);

  const h = hours?.code === code ? hours.h : undefined;
  const run = useMemo(() => {
    if (!h) return undefined;
    const s = series(h, mode, result.margin);
    return { ...s, most: headroom(s.slack, study.rho, s.called, mode === "hindsight" ? 0 : study.v).load };
  }, [h, mode, result.margin, study]);

  const out = useMemo(() => (run ? outcome(load, run.called, run.slack) : undefined), [run, load]);
  const years = useMemo(() => {
    if (!h || !run) return [];
    const from = new Date(h.hour[24] * 3600000).getUTCFullYear();
    const to = new Date(h.hour[h.hour.length - 48] * 3600000).getUTCFullYear();
    return Array.from({ length: to - from + 1 }, (_, i) => from + i).map((y) => ({
      y,
      cuts: dailyCuts(h, run.called, load, y, meta.tz),
    }));
  }, [h, run, load, meta.tz]);

  const top = Math.max(100, Math.ceil((result.headroom.hindsight * 2) / 100) * 100);
  const step = top > 8000 ? 50 : 10;
  const over = out ? out.exceeded * HOURS_A_YEAR : 0;

  return (
    <section id="try">
      <header>
        <h2>Connect a data center and see what happens</h2>
        <p>
          Choose a grid and a size. Your browser replays every hour of {study.period[0].slice(0, 4)}–
          {study.period[1].slice(0, 4)}, using only forecasts that existed the day before.
        </p>
      </header>
      <div className="panel lab">
        <div className="controls">
          <div>
            <label htmlFor="grid">Grid</label>
            <select
              id="grid"
              value={code}
              onChange={(e) => {
                setCode(e.target.value);
                const r = study.regions.find((x) => x.ba === e.target.value);
                if (r) setLoad(Math.round(r.load / 10) * 10);
              }}
            >
              {regions.map((r) => (
                <option key={r.code} value={r.code}>
                  {r.name}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="load">Data center load</label>
            <div className="big">{num(load)} MW</div>
            <input
              id="load"
              type="range"
              min={step}
              max={top}
              step={step}
              value={load}
              aria-valuetext={`${num(load)} megawatts`}
              onChange={(e) => setLoad(Number(e.target.value))}
            />
          </div>
          <fieldset>
            <legend>It steps aside based on</legend>
            {MODES.map((m) => (
              <label key={m.id} className="choice">
                <input type="radio" name="mode" checked={mode === m.id} onChange={() => setMode(m.id)} />
                {m.label}
              </label>
            ))}
          </fieldset>
          <button
            type="button"
            className="btn quiet"
            disabled={!run}
            onClick={() => run && setLoad(Math.max(step, Math.floor(run.most / step) * step))}
          >
            Find the largest that fits
          </button>
        </div>
        <div aria-live="polite">
          {error && (
            <p className="bad">
              The hourly data could not be loaded ({error}). Pick the grid again to retry.
            </p>
          )}
          {!error && !out && <p className="soft">Loading {meta.name}…</p>}
          {out && (
            <>
              <p className="verdict">
                A <b>{power(load)}</b> data center would have kept <b>{pct(1 - out.curtailed, 2)}</b> of its
                energy. It would have cut back in <b>{num(out.hoursCalled * HOURS_A_YEAR)}</b> hours a year,
                and{" "}
                {over < 0.05 ? (
                  <b>never pushed the grid past its record.</b>
                ) : (
                  <span className="over">
                    <b>pushed the grid past its record in {num(over, over < 10 ? 1 : 0)} hours a year.</b>
                  </span>
                )}
              </p>
              <div className="cal">
                <h3>How hard it had to cut, each day</h3>
                <div className="yr">
                  <span />
                  <div className="months" aria-hidden="true">
                    {["J", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"].map((m, i) => (
                      <span key={i}>{m}</span>
                    ))}
                  </div>
                </div>
                {years.map(({ y, cuts }) => (
                  <Year key={y} year={y} cuts={cuts} />
                ))}
                <div className="legend">
                  <span>
                    <i style={{ background: "rgb(226,236,233)" }} />
                    ran in full
                  </span>
                  <span>
                    <i style={{ background: "rgb(244,200,170)" }} />
                    small cut
                  </span>
                  <span>
                    <i style={{ background: "rgb(150,52,8)" }} />
                    stopped entirely
                  </span>
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </section>
  );
}
