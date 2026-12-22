import { useRef } from "react";
import type { RegionMeta, RegionResult, Study } from "../lib/data";
import { num, pct } from "../lib/format";
import { REPO } from "../lib/repo";
import { useWidth } from "../lib/useWidth";
import { Scroll } from "./Scroll";

const ARMS: { id: string; label: string; tone: string }[] = [
  { id: "hindsight", label: "Perfect hindsight, as most studies assume", tone: "" },
  { id: "model_margin", label: "Slackwatt's forecast, with a safety margin", tone: "ours" },
  { id: "operator_margin", label: "Grid operators' own forecasts, with a safety margin", tone: "op" },
  { id: "operator_point", label: "Grid operators' own forecasts, taken at face value", tone: "op" },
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
    </div>
  );
}

const LEFT = 58;
const ROW = 21;

/** One row per grid: its operator's error and ours, joined by a line. */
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
          <i style={{ background: "var(--copper)" }} />
          The grid's own operator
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
                <title>{`${names.get(r.ba)}: Slackwatt ${num(r.mape, 1)}%, operator ${num(r.operator_mape, 1)}%`}</title>
                <rect x={0} y={y - ROW / 2} width={W} height={ROW} fill="transparent" />
                <text x={0} y={y + 4} className="strong">
                  {r.ba}
                </text>
                <line x1={x(r.mape)} x2={x(r.operator_mape)} y1={y} y2={y} stroke="#a9bdb9" strokeWidth="2" />
                <circle
                  cx={x(r.operator_mape)}
                  cy={y}
                  r="5.5"
                  fill="var(--copper)"
                  stroke="#fff"
                  strokeWidth="1.5"
                />
                <circle cx={x(r.mape)} cy={y} r="5.5" fill="var(--teal)" stroke="#fff" strokeWidth="1.5" />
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
        <p>TEXT</p>
      </header>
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
                <th>Operator error</th>
                <th>In 90% range</th>
                <th>Hindsight, MW</th>
                <th>Slackwatt, MW</th>
                <th>Operator with margin, MW</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.ba}>
                  <td>{names.get(r.ba)}</td>
                  <td>{num(r.mape, 1)}%</td>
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
