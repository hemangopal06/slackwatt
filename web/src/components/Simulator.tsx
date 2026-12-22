import { useEffect, useMemo, useState } from "react";
import { yearlyCuts } from "../lib/cuts";
import { getHours, type Hours, type RegionMeta, type Study } from "../lib/data";
import { article, localDays, num, pct, power } from "../lib/format";
import { headroom, outcome } from "../lib/headroom";
import { Calendar } from "./Calendar";
import { Opening } from "./Opening";

type Mode = "hindsight" | "slackwatt" | "operator";

const MODES: { id: Mode; label: string }[] = [
  { id: "slackwatt", label: "Slackwatt's forecast, a day ahead" },
  { id: "operator", label: "The grid operator's own day-ahead forecast, as filed" },
  { id: "hindsight", label: "Perfect hindsight, as most studies assume" },
];

const HOURS_A_YEAR = 8766;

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

export function Simulator({ regions, study }: { regions: RegionMeta[]; study: Study }) {
  const [code, setCode] = useState("MISO");
  const [mode, setMode] = useState<Mode>("slackwatt");
  const [hours, setHours] = useState<{ code: string; h: Hours }>();
  const [error, setError] = useState<string>();
  const meta = regions.find((r) => r.code === code) ?? regions[0];
  const result = study.regions.find((r) => r.ba === code) ?? study.regions[0];
  const top = Math.max(100, Math.ceil((result.headroom.hindsight * 2) / 100) * 100);
  const step = top > 8000 ? 50 : 10;
  const [asked, setLoad] = useState<number>();
  // Until the visitor picks a size, start from the one that would have been offered beforehand.
  const snap = (x: number) => Math.min(top, Math.max(step, Math.floor(x / step) * step));
  const load = snap(asked ?? result.load);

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

  const h = hours?.code === code && hours.h.hour.length > 0 ? hours.h : undefined;
  const run = useMemo(() => {
    if (!h) return undefined;
    const s = series(h, mode, result.margin);
    return { ...s, most: headroom(s.slack, study.rho, s.called, mode === "hindsight" ? 0 : study.v).load };
  }, [h, mode, result.margin, study]);

  const out = useMemo(() => (run ? outcome(load, run.called, run.slack) : undefined), [run, load]);
  const day = useMemo(() => (h ? localDays(h.hour, meta.tz) : []), [h, meta.tz]);
  const years = useMemo(() => (run ? yearlyCuts(day, run.called, load) : []), [day, run, load]);

  const over = out ? out.exceeded * HOURS_A_YEAR : 0;

  return (
    <section id="try">
      <Opening title="Connect a data center and see what happens">
        Choose a grid and a size. Your browser replays every hour of {study.period[0].slice(0, 4)}–
        {study.period[1].slice(0, 4)}, using only forecasts that existed the day before.
      </Opening>
      <div className="panel lab">
        <div className="controls">
          <div>
            <label htmlFor="grid">Grid</label>
            <select
              id="grid"
              value={code}
              onChange={(e) => {
                setCode(e.target.value);
                setLoad(undefined);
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
            onClick={() => run && setLoad(run.most)}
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
                {article(power(load))} <b>{power(load)}</b> data center would have kept{" "}
                <b>{pct(1 - out.curtailed, 2)}</b> of its energy. It would have cut back in{" "}
                <b>{num(out.hoursCalled * HOURS_A_YEAR)}</b> hours a year, and{" "}
                {over < 0.05 ? (
                  <b>never pushed the grid past its record.</b>
                ) : (
                  <span className="over">
                    <b>pushed the grid past its record in {num(over, over < 10 ? 1 : 0)} hours a year.</b>
                  </span>
                )}
              </p>
              <Calendar years={years} />
            </>
          )}
        </div>
      </div>
    </section>
  );
}
