import { Fragment, useRef, useState } from "react";
import type { RegionMeta, RegionResult, Study } from "../lib/data";
import { num, pct, vars } from "../lib/format";
import { useEntrance } from "../lib/motion";
import { REPO } from "../lib/repo";
import { useProbe } from "../lib/useProbe";
import { useWidth } from "../lib/useWidth";
import { Opening } from "./Opening";
import { Scroll } from "./Scroll";
import { Tip } from "./Tip";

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
  const ref = useRef<HTMLDivElement>(null);
  useEntrance(ref, 0.75);
  const [on, setOn] = useState<string>();
  const top = study.arms.hindsight.gw;
  const share = (id: string) => study.arms[id].gw / top;
  return (
    <div className="panel">
      <h3>Flexible load that fits under past seasonal records</h3>
      <div className="bars" ref={ref} onPointerLeave={() => setOn(undefined)}>
        {ARMS.map(({ id, label, tone }, i) => (
          <div className="bar" key={id} onPointerEnter={() => setOn(id)}>
            <span>{label}</span>
            <div className="track">
              <div className="lane">
                <div className={`fill ${tone}`} style={{ width: pct(share(id), 2), ...vars({ "--i": i }) }} />
                <span className="sr">{pct(share(id))} of perfect hindsight</span>
                {on === id && share(id) < 1 && (
                  <span className="kept" aria-hidden="true">
                    {pct(share(id))} kept
                  </span>
                )}
                {on && <i className="ruler" style={{ left: pct(share(on), 2) }} />}
              </div>
              <span>
                <strong>{num(study.arms[id].gw, 1)}</strong> GW
              </span>
            </div>
          </div>
        ))}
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
  useEntrance(frame, 0.8);
  const W = useWidth(frame, 520);
  const H = 190;
  const all = [...new Set(years.map((y) => y.year))];
  const lines = SERIES.map((s) => ({ ...s, rows: years.filter((y) => y.arm === s.arm) }));
  const top = Math.ceil(Math.max(...lines.flatMap((s) => s.rows.map((r) => r.share))) * 5) / 5;
  const x = (year: number) => 60 + ((year - all[0]) / Math.max(all.length - 1, 1)) * (W - 60 - 24);
  const y = (v: number) => H - 28 - (v / top) * (H - 44);
  const marks = Array.from({ length: Math.round(top / 0.2) + 1 }, (_, i) => i * 0.2);
  const [at, probe] = useProbe((px) =>
    all.reduce((a, b) => (Math.abs(x(b) - px) < Math.abs(x(a) - px) ? b : a)),
  );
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
      <div className="chart years" ref={frame}>
        <svg
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          aria-label={`Share of hindsight headroom kept. ${lines
            .map((s) => `${s.name}: ${s.rows.map((r) => `${r.year} ${pct(r.share)}`).join(", ")}`)
            .join(". ")}.`}
          {...probe}
        >
          {marks.map((m) => (
            <g key={m}>
              <line x1={44} x2={W} y1={y(m)} y2={y(m)} stroke="var(--line)" />
              <text x={36} y={y(m) + 4} textAnchor="end">
                {pct(m)}
              </text>
            </g>
          ))}
          {at && <line x1={x(at)} x2={x(at)} y1={8} y2={H - 28} stroke="var(--soft)" />}
          {all.map((v) => (
            <text key={v} x={x(v)} y={H - 8} textAnchor="middle">
              {v}
            </text>
          ))}
          {lines.map((s) => (
            <path
              key={s.arm}
              className="draw"
              pathLength={1}
              d={s.rows.map((r, i) => `${i ? "L" : "M"}${x(r.year)},${y(r.share)}`).join("")}
              fill="none"
              stroke={s.color}
              strokeWidth="2"
            />
          ))}
          {lines.flatMap((s, i) =>
            s.rows.map((r) => (
              <g key={s.arm + r.year} className="appear" style={vars({ "--i": all.indexOf(r.year) })}>
                <Mark ring={i === 0} cx={x(r.year)} cy={y(r.share)} />
              </g>
            )),
          )}
        </svg>
        {at && (
          <Tip x={x(at) / W} top={2} above>
            <strong>{at}</strong>
            {[...lines].reverse().map((s) => {
              const r = s.rows.find((v) => v.year === at);
              return (
                r && (
                  <Fragment key={s.arm}>
                    <br />
                    {s.name} {pct(r.share)}, {num(r.gw, 1)} GW
                  </Fragment>
                )
              );
            })}
          </Tip>
        )}
      </div>
    </>
  );
}

/** A copper ring for operators, a teal dot for Slackwatt. Both stay visible when they coincide. */
function Mark({ ring, cx, cy }: { ring: boolean; cx: number; cy: number }) {
  return (
    <circle
      cx={cx}
      cy={cy}
      r={ring ? 6.5 : 4}
      fill={ring ? "#fff" : "var(--teal)"}
      stroke={ring ? "var(--copper)" : "none"}
      strokeWidth="2.5"
    />
  );
}

const LEFT = 58;
const ROW = 27;

/**
 * One row per grid: our error, its operator's, and how far off the operator's was as filed. The
 * rings start out there and slide to where taking out the steady error puts them.
 */
function Errors({ rows, names }: { rows: RegionResult[]; names: Map<string, string> }) {
  const frame = useRef<HTMLDivElement>(null);
  useEntrance(frame, 0.6);
  const W = useWidth(frame, 520);
  const cap = 12;
  const x = (v: number) => LEFT + (Math.min(v, cap) / cap) * (W - LEFT - 46);
  const height = rows.length * ROW + 30;
  const middle = (i: number) => 16 + i * ROW;
  const [at, probe] = useProbe((_, y) => {
    const i = Math.round((y - middle(0)) / ROW);
    return rows[i] && i;
  });
  const seen = at === undefined ? undefined : rows[at];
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
          {...probe}
        >
          {at !== undefined && (
            <rect x={-8} y={middle(at) - ROW / 2} width={W + 16} height={ROW} rx="5" fill="var(--paper)" />
          )}
          {[0, 3, 6, 9, 12].map((t) => (
            <g key={t}>
              <line x1={x(t)} x2={x(t)} y1={4} y2={height - 24} stroke="var(--line)" />
              <text x={x(t)} y={height - 6} textAnchor="middle">
                {t}%
              </text>
            </g>
          ))}
          {rows.map((r, i) => {
            const y = middle(i);
            const [fair, filed] = [x(r.unbiased_mape), x(r.operator_mape)];
            return (
              <g key={r.ba} style={vars({ "--i": i })}>
                <rect x={-8} y={y - ROW / 2} width={W + 16} height={ROW} fill="transparent" />
                <text x={0} y={y + 4} className="strong">
                  {r.ba}
                </text>
                <g stroke="var(--copper-mid)" strokeWidth="2">
                  <line
                    className="trail"
                    x1={fair}
                    x2={filed}
                    y1={y}
                    y2={y}
                    style={{ transformOrigin: `${filed}px ${y}px` }}
                  />
                  <line x1={filed} x2={filed} y1={y - 5} y2={y + 5} />
                </g>
                <g className="slide" style={vars({ "--from": `${filed - fair}px` })}>
                  <Mark ring cx={fair} cy={y} />
                </g>
                <Mark ring={false} cx={x(r.mape)} cy={y} />
                {r.operator_mape > cap && (
                  <text x={x(cap) + 9} y={y + 4}>
                    {num(r.operator_mape, 0)}%
                  </text>
                )}
              </g>
            );
          })}
        </svg>
        {seen && at !== undefined && (
          <Tip
            x={x((seen.mape + seen.unbiased_mape) / 2) / W}
            top={middle(at) + (at > 3 ? -ROW : ROW) / 2}
            above={at > 3}
          >
            <strong>{names.get(seen.ba)}</strong>
            <br />
            Slackwatt {num(seen.mape, 1)}%
            <br />
            Operator {num(seen.unbiased_mape, 1)}%, as filed {num(seen.operator_mape, 1)}%
          </Tip>
        )}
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
      <Opening title="What I found">
        Studies of flexible load usually let it see the future. This one replays {study.period[0].slice(0, 4)}{" "}
        to {study.period[1].slice(0, 4)} on 22 grids, using only forecasts that existed the day before.
      </Opening>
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
