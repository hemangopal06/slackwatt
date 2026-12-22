import { useRef } from "react";
import type { RegionMeta, RegionResult, Study } from "../lib/data";
import { num, pct } from "../lib/format";
import { REPO } from "../lib/repo";
import { useWidth } from "../lib/useWidth";
import { Scroll } from "./Scroll";

const HOURS_A_YEAR = 8766;

/** The study in four sentences. Every number comes from study.json. */
function Claims({ study, names }: { study: Study; names: Map<string, string> }) {
  const { arms, gain, timely, accuracy, records } = study;
  const kept = study.years.filter((y) => y.arm === "model_margin");
  const [first, last] = [kept[0], kept[kept.length - 1]];
  const plain = study.years.find((y) => y.arm === "model_point" && y.year === last.year);
  const all = Object.values(records).reduce((a, b) => a + b, 0);
  return (
    <div className="limits claims">
      <div>
        <h3>About half survives</h3>
        <p>
          With perfect hindsight, flexible load could have averaged {num(arms.hindsight.gw)} GW. Acting on
          Slackwatt's day-ahead forecast, {num(arms.model_margin.gw)} GW is left.
        </p>
      </div>
      <div>
        <h3>The share fell every year</h3>
        <p>
          It was {pct(first.share)} in {first.year} and {pct(last.share)} in {last.year}. That year set{" "}
          {records[last.year] ?? 0} of the {all} seasonal records, so its tightest hours sit right at the
          limit. The safety margin, tuned on earlier years, backfired: without it, the forecast kept{" "}
          {pct(plain?.share ?? 0)}.
        </p>
      </div>
      <div>
        <h3>Operators forecast better than it first looks</h3>
        <p>
          As filed, their forecasts lose to Slackwatt's on {accuracy.filed_better} grids and win on{" "}
          {accuracy.filed_worse}. But much of their error repeats at the same hour every day. Without it, they
          win {accuracy.unbiased_worse} to {accuracy.unbiased_better} and fit {num(-gain.model.gw, 1)} GW
          more. When the weeks are redrawn at random, that lead holds {pct(1 - gain.model.ahead)} of the time.{" "}
          {timely.left_out.map((c) => names.get(c)).join(" and ")} seem to file late, which I noticed
          afterwards. Without them it is {num(-timely.gain.model.gw, 1)} GW and holds{" "}
          {pct(1 - timely.gain.model.ahead)} of the time, so it could be chance. Averaging both forecasts
          beats theirs on {accuracy.average_better} grids and loses on {accuracy.average_worse}.
        </p>
      </div>
      <div>
        <h3>Past years flatter the next one</h3>
        <p>
          On the average grid, a load sized on earlier years broke the record in{" "}
          {num(arms.model_margin.commit_hours_over)} hours a year and gave up{" "}
          {pct(arms.model_margin.commit_curtailed, 1)} of its energy. The terms allow{" "}
          {num(study.v * HOURS_A_YEAR)} hours and {pct(study.rho, 1)}. The loads on the board above are sized
          the same way.
        </p>
      </div>
    </div>
  );
}

const ARMS: { id: string; label: string; tone: string }[] = [
  { id: "hindsight", label: "Perfect hindsight, as most studies assume", tone: "" },
  { id: "model_margin", label: "Slackwatt's forecast, with a safety margin", tone: "ours" },
  { id: "operator_margin", label: "Grid operators' forecasts, corrected, with a safety margin", tone: "op" },
  { id: "combined_margin", label: "Both forecasts averaged, with a safety margin", tone: "both" },
  { id: "operator_point", label: "Grid operators' forecasts, taken as filed", tone: "op" },
];

function Arms({ study }: { study: Study }) {
  const top = study.arms.hindsight.gw;
  return (
    <div className="panel">
      <h3>Flexible load that fits under past seasonal records</h3>
      <div className="bars">
        {ARMS.map(({ id, label, tone }) => {
          const a = study.arms[id];
          return (
            <div className="bar" key={id}>
              <span>{label}</span>
              <div className="track">
                <div className={`fill ${tone}`} style={{ width: `${(100 * a.gw) / top}%` }} />
                <span>
                  <strong>{num(a.gw, 1)}</strong> GW
                </span>
              </div>
            </div>
          );
        })}
      </div>
      <p className="soft" style={{ marginTop: "1.2rem" }}>
        Total for 22 grids, averaged over {study.period[0].slice(0, 4)}–{study.period[1].slice(0, 4)}. The
        load gives up at most {pct(study.rho, 1)} of its energy, and breaks the record in at most{" "}
        {pct(study.v, 1)} of hours.
      </p>
      <h3 style={{ marginTop: "1.6rem" }}>Share of hindsight kept, by year</h3>
      <Years years={study.years} />
    </div>
  );
}

const SERIES = [
  { arm: "operator_margin", name: "Operators, corrected", color: "var(--copper)" },
  { arm: "model_margin", name: "Slackwatt", color: "var(--teal)" },
];

/** The same comparison year by year, as a share of what perfect hindsight allows. */
function Years({ years }: { years: Study["years"] }) {
  const frame = useRef<HTMLDivElement>(null);
  const W = useWidth(frame, 520);
  const H = 190;
  const all = [...new Set(years.map((y) => y.year))];
  const lines = SERIES.map((s) => ({ ...s, rows: years.filter((y) => y.arm === s.arm) }));
  const top = Math.ceil(Math.max(...lines.flatMap((s) => s.rows.map((r) => r.share))) * 5) / 5;
  const x = (year: number) => 60 + ((year - all[0]) / Math.max(all.length - 1, 1)) * (W - 60 - 24);
  const y = (v: number) => H - 28 - (v / top) * (H - 44);
  const marks = Array.from({ length: Math.round(top / 0.2) + 1 }, (_, i) => i * 0.2);
  return (
    <>
      <div className="legend">
        <span>
          <i style={{ background: "var(--teal)" }} />
          Slackwatt
        </span>
        <span>
          <i className="ring" />
          Operators, corrected
        </span>
      </div>
      <div className="chart" ref={frame}>
        <svg
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          aria-label={`Share of hindsight headroom kept. ${lines
            .map((s) => `${s.name}: ${s.rows.map((r) => `${r.year} ${pct(r.share)}`).join(", ")}`)
            .join(". ")}.`}
        >
          {marks.map((m) => (
            <g key={m}>
              <line x1={44} x2={W} y1={y(m)} y2={y(m)} stroke="var(--line)" />
              <text x={36} y={y(m) + 4} textAnchor="end">
                {pct(m)}
              </text>
            </g>
          ))}
          {all.map((v) => (
            <text key={v} x={x(v)} y={H - 8} textAnchor="middle">
              {v}
            </text>
          ))}
          {lines.map((s) => (
            <path
              key={s.arm}
              d={s.rows.map((r, i) => `${i ? "L" : "M"}${x(r.year)},${y(r.share)}`).join("")}
              fill="none"
              stroke={s.color}
              strokeWidth="2"
            />
          ))}
          {lines.flatMap((s, i) =>
            s.rows.map((r) => (
              <Mark key={s.arm + r.year} ring={i === 0} cx={x(r.year)} cy={y(r.share)}>
                {`${s.name}, ${r.year}: ${pct(r.share)} of hindsight, ${num(r.gw, 1)} GW`}
              </Mark>
            )),
          )}
        </svg>
      </div>
    </>
  );
}

/** A copper ring for operators, a teal dot for Slackwatt. Both stay visible when they coincide. */
function Mark({ ring, cx, cy, children }: { ring: boolean; cx: number; cy: number; children?: string }) {
  return (
    <circle
      cx={cx}
      cy={cy}
      r={ring ? 6.5 : 4}
      fill={ring ? "#fff" : "var(--teal)"}
      stroke={ring ? "var(--copper)" : "none"}
      strokeWidth="2.5"
    >
      {children && <title>{children}</title>}
    </circle>
  );
}

const LEFT = 58;
const ROW = 27;

/** One row per grid: our error, its operator's, and how far off the operator's was as filed. */
function Errors({ rows, names }: { rows: RegionResult[]; names: Map<string, string> }) {
  const frame = useRef<HTMLDivElement>(null);
  const W = useWidth(frame, 520);
  const cap = 12;
  const x = (v: number) => LEFT + (Math.min(v, cap) / cap) * (W - LEFT - 46);
  const height = rows.length * ROW + 30;
  return (
    <div className="panel">
      <h3>Average error of the day-ahead forecast</h3>
      <div className="legend">
        <span>
          <i style={{ background: "var(--teal)" }} />
          Slackwatt
        </span>
        <span>
          <i className="ring" />
          The grid's own operator, steady error removed
        </span>
        <span>
          <i className="tick" />
          As the operator filed it
        </span>
      </div>
      <div className="chart" ref={frame}>
        <svg
          viewBox={`0 0 ${W} ${height}`}
          role="img"
          aria-label="Forecast error by grid. The same numbers are in the table below."
        >
          {[0, 3, 6, 9, 12].map((t) => (
            <g key={t}>
              <line x1={x(t)} x2={x(t)} y1={4} y2={height - 24} stroke="var(--line)" />
              <text x={x(t)} y={height - 6} textAnchor="middle">
                {t}%
              </text>
            </g>
          ))}
          {rows.map((r, i) => {
            const y = 16 + i * ROW;
            const off = r.operator_mape > cap;
            return (
              <g key={r.ba}>
                <title>{`${names.get(r.ba)}: Slackwatt ${num(r.mape, 1)}%, operator ${num(r.unbiased_mape, 1)}%, or ${num(r.operator_mape, 1)}% as filed`}</title>
                <rect x={0} y={y - ROW / 2} width={W} height={ROW} fill="transparent" />
                <text x={0} y={y + 4} className="strong">
                  {r.ba}
                </text>
                <g stroke="var(--copper-mid)" strokeWidth="2">
                  <line x1={x(r.unbiased_mape)} x2={x(r.operator_mape)} y1={y} y2={y} />
                  <line x1={x(r.operator_mape)} x2={x(r.operator_mape)} y1={y - 5} y2={y + 5} />
                </g>
                <Mark ring cx={x(r.unbiased_mape)} cy={y} />
                <Mark ring={false} cx={x(r.mape)} cy={y} />
                {off && (
                  <text x={x(cap) + 9} y={y + 4}>
                    {num(r.operator_mape, 0)}%
                  </text>
                )}
              </g>
            );
          })}
        </svg>
      </div>
      <p className="soft" style={{ marginTop: "0.8rem" }}>
        PJM files its forecast an hour early. This site moves it to the right hour.
      </p>
    </div>
  );
}

export function Findings({ study, regions }: { study: Study; regions: RegionMeta[] }) {
  const names = new Map(regions.map((r) => [r.code, r.name]));
  const rows = [...study.regions].sort((a, b) => a.mape - b.mape);
  return (
    <section id="found">
      <header>
        <h2>What I found</h2>
        <p>
          Studies of flexible load usually let it see the future. This one replays{" "}
          {study.period[0].slice(0, 4)} to {study.period[1].slice(0, 4)} on 22 grids, using only forecasts
          that existed the day before.
        </p>
      </header>
      <Claims study={study} names={names} />
      <div className="two">
        <Arms study={study} />
        <Errors rows={rows} names={names} />
      </div>
      <details style={{ marginTop: "1rem" }}>
        <summary>Table of results by grid</summary>
        <Scroll label="Results by grid">
          <table className="data">
            <thead>
              <tr>
                <th>Grid</th>
                <th>Slackwatt error</th>
                <th>Operator error, corrected</th>
                <th>Operator error, as filed</th>
                <th>In 90% range</th>
                <th>Hindsight, MW</th>
                <th>Slackwatt, MW</th>
                <th>Operator, corrected, with margin, MW</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.ba}>
                  <td>{names.get(r.ba)}</td>
                  <td>{num(r.mape, 1)}%</td>
                  <td>{num(r.unbiased_mape, 1)}%</td>
                  <td>{num(r.operator_mape, 1)}%</td>
                  <td>{num(r.cover90)}%</td>
                  <td>{num(r.headroom.hindsight)}</td>
                  <td>{num(r.headroom.model_margin)}</td>
                  <td>{num(r.headroom.operator_margin)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Scroll>
      </details>
      <p>
        <a href={`${REPO}/blob/main/docs/results.md`}>Every result, by year and under other terms</a>
      </p>
    </section>
  );
}
