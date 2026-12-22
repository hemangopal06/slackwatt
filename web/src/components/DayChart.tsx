import { useRef, useState } from "react";
import type { Call, RegionMeta } from "../lib/data";
import { clock, num } from "../lib/format";
import { useWidth } from "../lib/useWidth";
import { Scroll } from "./Scroll";

const H = 270;
const M = { left: 58, right: 12, top: 16, bottom: 26 };

/** Round axis steps: 1, 2 or 5 times a power of ten. */
export function ticks(lo: number, hi: number, n = 4): number[] {
  const raw = (hi - lo) / n;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((k) => k * mag).find((s) => s >= raw) ?? raw;
  const out = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) out.push(t);
  return out;
}

export function DayChart({ call, meta }: { call: Call; meta: RegionMeta }) {
  const [at, setAt] = useState<number>();
  const frame = useRef<HTMLDivElement>(null);
  const W = useWidth(frame, 900);
  const box = useRef<SVGSVGElement>(null);
  const n = call.hours.length;
  const actual = call.demand?.some((d) => d !== null) ? call.demand : undefined;
  const all = [...call.q05, ...call.q95, call.limit, ...(actual ?? []).filter((d) => d !== null)];
  const pad = (Math.max(...all) - Math.min(...all)) * 0.08;
  const [lo, hi] = [Math.min(...all) - pad, Math.max(...all) + pad];
  const x = (i: number) => M.left + (i / (n - 1)) * (W - M.left - M.right);
  const y = (v: number) => H - M.bottom - ((v - lo) / (hi - lo)) * (H - M.top - M.bottom);
  const line = (v: number[]) => v.map((d, i) => `${i ? "L" : "M"}${x(i)},${y(d)}`).join("");
  const band = `${line(call.q95)}${[...call.q05]
    .map((_, i) => `L${x(n - 1 - i)},${y(call.q05[n - 1 - i])}`)
    .join("")}Z`;

  const move = (clientX: number) => {
    const r = box.current?.getBoundingClientRect();
    if (!r) return;
    const px = ((clientX - r.left) / r.width) * W;
    const i = Math.round(((px - M.left) / (W - M.left - M.right)) * (n - 1));
    setAt(Math.max(0, Math.min(n - 1, i)));
  };

  return (
    <>
      <div className="legend">
        <span>
          <i style={{ background: "var(--teal)" }} />
          Forecast demand, with 5–95% range
        </span>
        {actual && (
          <span>
            <i style={{ background: "var(--ink)" }} />
            What happened
          </span>
        )}
      </div>
      <div className="chart" ref={frame}>
        <svg
          ref={box}
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          aria-label={`Hourly demand forecast for ${meta.name}. The same numbers are in the table below.`}
          onPointerMove={(e) => move(e.clientX)}
          onPointerDown={(e) => move(e.clientX)}
          onPointerLeave={() => setAt(undefined)}
        >
          {ticks(lo, hi).map((t) => (
            <g key={t}>
              <line x1={M.left} x2={W - M.right} y1={y(t)} y2={y(t)} stroke="var(--line)" />
              <text x={M.left - 8} y={y(t) + 4} textAnchor="end">
                {num(t)}
              </text>
            </g>
          ))}
          {call.hours.map((h, i) =>
            i % 6 === 0 ? (
              <text key={h} x={x(i)} y={H - 6} textAnchor="middle">
                {clock(h, meta.tz)}
              </text>
            ) : null,
          )}
          <line
            x1={M.left}
            x2={W - M.right}
            y1={y(call.limit)}
            y2={y(call.limit)}
            stroke="var(--soft)"
            strokeWidth="1.5"
            strokeDasharray="6 4"
          />
          <text x={W - M.right} y={y(call.limit) - 7} textAnchor="end" className="over">
            seasonal record {num(call.limit)} MW
          </text>
          <path d={band} fill="var(--teal)" opacity="0.14" />
          <path d={line(call.q50)} fill="none" stroke="var(--teal)" strokeWidth="2" strokeLinejoin="round" />
          {actual && (
            <path
              d={actual
                .map((d, i) =>
                  d === null ? "" : `${i && actual[i - 1] !== null ? "L" : "M"}${x(i)},${y(d)}`,
                )
                .join("")}
              fill="none"
              stroke="var(--ink)"
              strokeWidth="2"
              strokeLinejoin="round"
            />
          )}
          {at !== undefined && (
            <g>
              <line x1={x(at)} x2={x(at)} y1={M.top} y2={H - M.bottom} stroke="var(--soft)" />
              <circle
                cx={x(at)}
                cy={y(call.q50[at])}
                r="5"
                fill="var(--teal)"
                stroke="#fff"
                strokeWidth="2"
              />
            </g>
          )}
        </svg>
        {at !== undefined && (
          <div
            className="tip"
            style={{
              left: `${(x(at) / W) * 100}%`,
              top: 0,
              transform: `translateX(${at > n / 2 ? "calc(-100% - 12px)" : "12px"})`,
            }}
          >
            <strong>{clock(call.hours[at], meta.tz)}</strong>
            <br />
            Forecast {num(call.q50[at])} MW ({num(call.q05[at])}–{num(call.q95[at])})
            <br />
            {typeof actual?.[at] === "number" && (
              <>
                Actual {num(actual[at] as number)} MW
                <br />
              </>
            )}
            Load may draw {num(call.draw[at])} of {num(call.load)} MW
          </div>
        )}
      </div>
      <details>
        <summary>Table of hours</summary>
        <Scroll label="Hourly forecast">
          <table className="data">
            <thead>
              <tr>
                <th>Hour</th>
                <th>5%</th>
                <th>Median</th>
                <th>95%</th>
                {actual && <th>Actual</th>}
                <th>Load may draw</th>
              </tr>
            </thead>
            <tbody>
              {call.hours.map((h, i) => (
                <tr key={h}>
                  <td>{clock(h, meta.tz)}</td>
                  <td>{num(call.q05[i])}</td>
                  <td>{num(call.q50[i])}</td>
                  <td>{num(call.q95[i])}</td>
                  {actual && <td>{typeof actual[i] === "number" ? num(actual[i] as number) : "not yet"}</td>}
                  <td>{num(call.draw[i])}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Scroll>
      </details>
    </>
  );
}
