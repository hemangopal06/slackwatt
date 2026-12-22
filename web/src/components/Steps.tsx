import { useRef, useState } from "react";
import type { RegionMeta } from "../lib/data";
import { correction, type Explained, instruction } from "../lib/example";
import { clock, cx, longDate, num, vars } from "../lib/format";
import { useMedia, useReading, useTween } from "../lib/motion";
import { useWidth } from "../lib/useWidth";
import { ticks } from "./DayChart";

export interface Step {
  title: string;
  text: string;
}

const M = { left: 50, right: 6, top: 10, bottom: 24 };

/** One real forecast, as far as the method has got by the step being read. */
function Picture(props: { call: Explained; meta: RegionMeta; day: string; step: number }) {
  const { call, meta, step } = props;
  const frame = useRef<HTMLDivElement>(null);
  const W = useWidth(frame, 560);
  const H = W < 440 ? 200 : 320;
  const corrected = useTween(step >= 2 ? 1 : 0, 900);
  const n = call.hours.length;
  const slot = (W - M.left - M.right) / n;
  const low = Math.min(...call.q05, ...call.before.q05);
  const high = Math.max(call.limit, ...call.q95, ...call.before.q95, ...call.q50.map((v) => v + call.load));
  const pad = (high - low) * 0.04;
  const [lo, hi] = [low - pad, high + pad];
  const x = (i: number) => M.left + (i + 0.5) * slot;
  const y = (v: number) => H - M.bottom - ((v - lo) / (hi - lo)) * (H - M.top - M.bottom);
  const now = (q: "q05" | "q50" | "q95") =>
    call[q].map((v, i) => call.before[q][i] + (v - call.before[q][i]) * corrected);
  const line = (v: number[]) => v.map((d, i) => `${i ? "L" : "M"}${x(i)},${y(d)}`).join("");
  const band = (lower: number[], upper: number[]) =>
    `${line(upper)}${lower.map((_, i) => `L${x(n - 1 - i)},${y(lower[n - 1 - i])}`).join("")}Z`;
  const middle = now("q50");
  const view = `0 0 ${W} ${H}`;
  const captions = [
    `The day is still blank. The record to stay under is ${num(call.limit)} MW.`,
    "The models' answer: a middle line, and a range meant to hold 9 times in 10.",
    correction(call),
    instruction(call),
  ];
  const keys = [
    { id: "limit", text: "seasonal record", from: 0, to: 3 },
    { id: "band", text: "demand, 5–95% range", from: 1, to: 3 },
    { id: "was", text: "before the correction", from: 2, to: 2 },
    { id: "may", text: "the load may draw", from: 3, to: 3 },
    { id: "want", text: "it gives up", from: 3, to: 3 },
  ].filter(({ from, to }) => step >= from && step <= to);
  return (
    <figure className="panel picture" data-step={step}>
      <h3>
        {meta.name}, {longDate(props.day)}
      </h3>
      <div className="legend" aria-hidden="true">
        {keys.map(({ id, text }) => (
          <span key={id}>
            <i className={`key-${id}`} />
            {text}
          </span>
        ))}
      </div>
      <div className="chart" ref={frame}>
        <svg
          viewBox={view}
          role="img"
          aria-label={`The forecast for ${meta.name}, built up in the four steps described here. ${captions[2]} ${captions[3]}`}
        >
          {ticks(lo, hi).map((t) => (
            <g key={t}>
              <line x1={M.left} x2={W - M.right} y1={y(t)} y2={y(t)} stroke="var(--line)" />
              <text x={M.left - 7} y={y(t) + 4} textAnchor="end">
                {num(t)}
              </text>
            </g>
          ))}
          {call.hours.map((h, i) =>
            i % 6 === 0 ? (
              <text key={h} x={x(i)} y={H - 5} textAnchor="middle">
                {clock(h, meta.tz)}
              </text>
            ) : null,
          )}
        </svg>
        <svg viewBox={view} aria-hidden="true" className="forecast">
          <path d={band(now("q05"), now("q95"))} fill="var(--teal)" opacity="0.2" />
          <path className="was" d={band(call.before.q05, call.before.q95)} />
        </svg>
        <svg viewBox={view} aria-hidden="true">
          {call.hours.map((h, i) => {
            const top = y(middle[i] + call.load);
            const box = { x: x(i) - slot * 0.42, y: top, width: slot * 0.84, height: y(middle[i]) - top };
            return (
              <g key={h} style={vars({ "--i": i })}>
                <rect className="want" {...box} />
                <rect className="may" {...box} style={vars({ "--share": call.draw[i] / call.load })} />
              </g>
            );
          })}
          <line className="limit" x1={M.left} x2={W - M.right} y1={y(call.limit)} y2={y(call.limit)} />
        </svg>
        <svg viewBox={view} aria-hidden="true" className="forecast">
          <path d={line(middle)} fill="none" stroke="var(--teal)" strokeWidth="2" strokeLinejoin="round" />
        </svg>
      </div>
      <figcaption>{captions[step]}</figcaption>
    </figure>
  );
}

/** In a window this low the picture cannot stay next to the steps, so it shows the finished forecast. */
const LOW = "(max-height: 560px)";
/** From this width on the picture stands beside the steps. Below it, they pass under it. */
const BESIDE = "(min-width: 940px)";

/** The method step by step. The picture keeps up with the reader, and a step can also be picked. */
export function Steps(props: { steps: Step[]; call: Explained; meta: RegionMeta; day: string }) {
  const [step, setStep] = useState(0);
  const list = useRef<HTMLOListElement>(null);
  const last = props.steps.length - 1;
  const low = useMedia(LOW);
  const line = useMedia(BESIDE) ? 0.4 : 0.66;
  // Another height starts the count afresh, so turning a phone sideways and back shows at once.
  useReading(list, low ? 0 : line, (n) => setStep(low ? last : Math.max(0, n - 1)));
  return (
    <div className="how">
      <Picture call={props.call} meta={props.meta} day={props.day} step={step} />
      <ol className="steps" ref={list}>
        {props.steps.map((s, i) => (
          <li key={s.title} className={cx(i === step && "now")}>
            <h3>
              <button type="button" aria-current={i === step ? "step" : undefined} onClick={() => setStep(i)}>
                {s.title}
              </button>
            </h3>
            <p>{s.text}</p>
          </li>
        ))}
      </ol>
    </div>
  );
}
