import { useEffect, useMemo, useRef, useState } from "react";
import { type CutYear, dayOf, hardest } from "../lib/cuts";
import { counted, pct, shortDate, vars } from "../lib/format";
import { useEntrance } from "../lib/motion";
import { useProbe } from "../lib/useProbe";
import { Scroll } from "./Scroll";
import { Tip } from "./Tip";

const SLOTS = 366;
const LISTED = 20;

const mix = (a: number[], b: number[], t: number) => a.map((x, i) => Math.round(x + (b[i] - x) * t));

/** A cut of 99.6% is not a stop, so it must not be rounded up to one. */
const say = (cut: number) =>
  cut <= 0
    ? "ran in full"
    : cut >= 1
      ? "stopped entirely"
      : `cut by ${pct(Math.min(Math.max(cut, 0.01), 0.99))}`;

function Year({ year, cuts, order }: CutYear & { order: number }) {
  const ref = useRef<HTMLCanvasElement>(null);
  const n = cuts.filter((c) => c > 0).length;
  const [at, probe] = useProbe((x, _, box) => {
    const d = Math.floor((x / box.width) * SLOTS);
    return cuts[d] >= 0 ? d : undefined;
  });
  useEffect(() => {
    const ctx = ref.current?.getContext("2d");
    if (!ctx) return;
    ctx.clearRect(0, 0, SLOTS * 3, 40);
    cuts.forEach((c, i) => {
      if (Number.isNaN(c)) return;
      const rgb = c > 0 ? mix([244, 200, 170], [150, 52, 8], Math.min(1, c)) : [226, 236, 233];
      ctx.fillStyle = `rgb(${rgb.join(",")})`;
      ctx.fillRect(i * 3, 0, 3, 40);
    });
  }, [cuts]);
  const middle = at === undefined ? 0 : (at + 0.5) / SLOTS;
  return (
    <div className="yr">
      <span>{year}</span>
      <div className="strip" {...probe}>
        <canvas
          ref={ref}
          width={SLOTS * 3}
          height={40}
          role="img"
          aria-label={`${year}: cut back on ${counted(n, "day")}`}
          style={vars({ "--i": order })}
        />
        {at !== undefined && (
          <>
            <i className="needle" style={{ left: `${100 * middle}%` }} />
            <Tip x={middle} top={-7} above>
              <strong>{shortDate(dayOf(year, at))}</strong>: {say(cuts[at])}
            </Tip>
          </>
        )}
      </div>
    </div>
  );
}

/** One strip per year, one mark per day. The strips unroll once, as if the years went by. */
export function Calendar({ years }: { years: CutYear[] }) {
  const ref = useRef<HTMLDivElement>(null);
  useEntrance(ref, 0.8);
  const [listed, setListed] = useState(false);
  const days = useMemo(() => (listed ? hardest(years) : []), [listed, years]);
  return (
    <div className="cal" ref={ref}>
      <h3>How hard it had to cut, each day</h3>
      <div className="yr">
        <span />
        <div className="months" aria-hidden="true">
          {["J", "F", "M", "A", "M", "J", "J", "A", "S", "O", "N", "D"].map((m, i) => (
            <span key={i}>{m}</span>
          ))}
        </div>
      </div>
      {years.map((y, i) => (
        <Year key={y.year} {...y} order={i} />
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
      <details onToggle={(e) => setListed(e.currentTarget.open)}>
        <summary>Table of the hardest days</summary>
        <Scroll label="Days with the deepest cuts">
          <table className="data">
            <thead>
              <tr>
                <th>Day</th>
                <th>In its tightest hour</th>
              </tr>
            </thead>
            <tbody>
              {days.slice(0, LISTED).map(({ day, cut }) => (
                <tr key={day}>
                  <td>{shortDate(day)}</td>
                  <td>{say(cut)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Scroll>
        <p className="soft">
          {days.length > LISTED
            ? `The hardest ${LISTED} of ${counted(days.length, "day")} with a cut.`
            : days.length > 0
              ? `${counted(days.length, "day")} with a cut.`
              : "No days with a cut."}
        </p>
      </details>
    </div>
  );
}
