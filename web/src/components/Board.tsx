import { Fragment, memo, type PointerEvent, useCallback, useRef, useState } from "react";
import type { Call, Issue, Live, RegionMeta } from "../lib/data";
import { clock, counted, localHour, longDate, num, pct, power, vars } from "../lib/format";
import { useEntrance } from "../lib/motion";
import { easternDate } from "../lib/trial";
import { DayChart } from "./DayChart";
import { Fold } from "./Fold";
import { Tip } from "./Tip";

const GROUPS = ["RTO/ISO", "Southeast", "West"];
const GROUP_NAMES: Record<string, string> = {
  "RTO/ISO": "Organized markets",
  Southeast: "Southeast utilities",
  West: "Western utilities",
};

/** 0 when the load runs untouched, then quarters of the load given up. */
const cut = (draw: number, load: number) =>
  load <= 0 || draw >= load ? 0 : Math.max(1, Math.ceil(4 * (1 - draw / load)));

/** Each cell sits at its own clock hour, so rows stay in line on days when only some clocks change. */
const at = (epoch: number, tz: string) => vars({ "--h": localHour(epoch, tz) });

const calls = (c: Call) => c.draw.filter((d) => d < c.load).length;

function Say({ call, tz }: { call: Call; tz: string }) {
  if (calls(call) === 0) return <span className="say">runs all day</span>;
  const low = Math.min(...call.draw);
  return (
    <span className="say">
      <b>{pct(low / call.load)}</b> at {clock(call.hours[call.draw.indexOf(low)], tz)}
    </span>
  );
}

interface RowProps {
  meta: RegionMeta;
  call: Call;
  open: boolean;
  toggle: (code: string) => void;
}

/** Kept as it is while the pointer moves over the board, because its hours are slow to format. */
const Row = memo(({ meta, call, open, toggle }: RowProps) => {
  const n = calls(call);
  return (
    <button
      type="button"
      className="row"
      data-code={meta.code}
      aria-expanded={open}
      onClick={() => toggle(meta.code)}
    >
      <span className="name" title={meta.name}>
        <span className="long">{meta.name}</span>
      </span>
      <span className="cells" aria-hidden="true">
        {call.draw.map((d, i) => (
          <i key={call.hours[i]} style={at(call.hours[i], meta.tz)} data-cut={cut(d, call.load)} />
        ))}
      </span>
      <Say call={call} tz={meta.tz} />
      <span className="sr">
        {n === 0 ? "No cuts." : `${counted(n, "hour")} with cuts.`} Show the forecast.
      </span>
      <svg className="chevron" viewBox="0 0 12 12" aria-hidden="true">
        <path d="M2 4l4 4 4-4" />
      </svg>
    </button>
  );
});

const Clock = memo(({ call, tz }: { call: Call; tz: string }) => (
  <div className="row ticks" aria-hidden="true">
    <span>Local hour</span>
    <span className="cells">
      {call.hours.map((h) => (
        <span key={h} style={at(h, tz)}>
          {localHour(h, tz) % 6 === 0 ? clock(h, tz) : ""}
        </span>
      ))}
    </span>
    <span>Deepest cut leaves</span>
  </div>
));

/** One hour of one grid, and how far down the board to speak about it. */
interface Spot {
  code: string;
  hour: number;
  top: number;
  above: boolean;
}

function Readout({ call, meta, hour }: { call: Call; meta: RegionMeta; hour: number }) {
  const i = call.hours.findIndex((h) => localHour(h, meta.tz) === hour);
  if (i < 0) return null; // an hour the clocks skip
  return (
    <>
      <strong>
        {meta.name}, {clock(call.hours[i], meta.tz)}
      </strong>
      <br />
      The load may draw {num(call.draw[i])} of {num(call.load)} MW
      <br />
      Forecast demand {num(call.q50[i])} MW, seasonal record {num(call.limit)} MW
    </>
  );
}

/** One row per grid. The day sweeps across once, then the same beam marks the hour being pointed at. */
function Instructions({ issue, shown }: { issue: Issue; shown: RegionMeta[] }) {
  const board = useRef<HTMLElement>(null);
  useEntrance(board, 0.95);
  // Several can be open at once: closing one above would pull the row just pressed off the screen.
  const [open, setOpen] = useState<string[]>([]);
  const toggle = useCallback(
    (code: string) => setOpen((was) => (was.includes(code) ? was.filter((c) => c !== code) : [...was, code])),
    [],
  );
  const [spot, setSpot] = useState<Spot>();
  const [lit, setLit] = useState(false);
  const [y, m, d] = issue.target_day.split("-");
  const pointed = lit && spot && shown.find((r) => r.code === spot.code);

  const swept = () => {
    if (board.current?.dataset.enter === "go") board.current.dataset.enter = "done";
  };
  const point = (e: PointerEvent<HTMLElement>) => {
    // Between two rows the last hour stays. A finger opens the row instead.
    if (e.pointerType === "touch" || e.target === e.currentTarget) return;
    const row = (e.target as Element).closest<HTMLElement>("button.row");
    const cells = row?.querySelector(".cells")?.getBoundingClientRect();
    const hour = cells ? Math.floor((24 * (e.clientX - cells.left)) / cells.width) : -1;
    if (!row || hour < 0 || hour > 23) return setLit(false);
    swept();
    setLit(true);
    const code = row.dataset.code ?? "";
    const base = e.currentTarget.getBoundingClientRect().top;
    const { top, bottom } = row.getBoundingClientRect();
    const above = top > 110;
    const next = { code, hour, above, top: above ? top - base - 5 : bottom - base + 5 };
    setSpot((was) => (was?.code === code && was.hour === hour ? was : next));
  };

  return (
    <section
      ref={board}
      className="board"
      aria-label={`Instructions for ${y}-${m}-${d}, by region and local hour`}
      onPointerMove={point}
      onPointerLeave={() => setLit(false)}
    >
      <Clock call={issue.regions[shown[0].code]} tz={shown[0].tz} />
      {GROUPS.map((g) => (
        <Fragment key={g}>
          <div className="group">{GROUP_NAMES[g]}</div>
          {shown
            .filter((r) => r.group === g)
            .map((r) => {
              const call = issue.regions[r.code];
              return (
                <Fragment key={r.code}>
                  <Row meta={r} call={call} open={open.includes(r.code)} toggle={toggle} />
                  <Fold open={open.includes(r.code)}>
                    <div className="detail">
                      <header>
                        <h2>{r.name}</h2>
                        <span className="soft">
                          {num(call.load)} MW of flexible load, under a seasonal limit of {num(call.limit)} MW
                        </span>
                      </header>
                      <DayChart call={call} meta={r} />
                    </div>
                  </Fold>
                </Fragment>
              );
            })}
        </Fragment>
      ))}
      <div className="overlay" aria-hidden="true">
        <i className="beam" data-lit={lit} style={vars({ "--h": spot?.hour ?? 0 })} onAnimationEnd={swept} />
        {pointed && spot && (
          <Tip x={(spot.hour + 0.5) / 24} top={spot.top} above={spot.above}>
            <Readout call={issue.regions[spot.code]} meta={pointed} hour={spot.hour} />
          </Tip>
        )}
      </div>
    </section>
  );
}

/** Which grids have no row today, and why. */
function LeftOut({ codes, names }: { codes: Record<string, string>; names: Map<string, string> }) {
  const list = (why: string) =>
    Object.keys(codes)
      .filter((c) => codes[c] === why)
      .map((c) => names.get(c) ?? c)
      .join(", ");
  const [faulty, late, short] = [list("faulty"), list("late"), list("uncalibrated")];
  if (!faulty && !late && !short) return null;
  return (
    <p className="leftout">
      {faulty && `No forecast for ${faulty}: too much of the past week's demand data is missing or faulty. `}
      {late && `No forecast for ${late}: its demand or weather data had not arrived. `}
      {short && `No forecast for ${short}: its data came back too recently to calibrate one.`}
    </p>
  );
}

const COUNTS = ["none", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"];
const count = (n: number) => COUNTS[n] ?? String(n);

function Headline({ day, regions, tight }: { day: string; regions: number; tight: number }) {
  if (tight === 0) {
    return (
      <h1>
        On {longDate(day)}, <em>every grid has room.</em>
      </h1>
    );
  }
  return (
    <h1>
      On {longDate(day)},{" "}
      <em>
        {count(tight)} of {regions} US grids
      </em>{" "}
      would ask a flexible data center to back off.
    </h1>
  );
}

export function Board({ live, regions }: { live: Live; regions: RegionMeta[] }) {
  const [pick, setPick] = useState(0);
  const issue = live.issues[pick];
  const shown = regions.filter((r) => issue.regions[r.code]);
  const tight = shown.filter((r) => calls(issue.regions[r.code]) > 0).length;
  const total = shown.reduce((s, r) => s + issue.regions[r.code].load, 0);
  const newest = live.issues[0].target_day;
  const today = easternDate(Date.now());

  return (
    <>
      <div className="hero">
        <div>
          <Headline day={issue.target_day} regions={shown.length} tight={tight} />
          {newest < today && (
            <p className="stale">
              No forecast was made for {longDate(today)}. The latest is for {longDate(newest)}.
            </p>
          )}
        </div>
        <div className="lede">
          <p>
            AI data centers are queuing for years to connect, yet the grid is only full in its few tightest
            hours. If a data center stepped aside in just those hours, more could plug in now.
          </p>
          <p>
            Slackwatt forecasts those hours a day ahead for 22 US grids, tells {power(total)} of hypothetical
            flexible load when to step aside, and keeps score in public.
          </p>
        </div>
      </div>

      <div className="boardhead">
        <div className="tabs" role="group" aria-label="Forecast day">
          {live.issues.slice(0, 5).map((it, i) => (
            <button type="button" key={it.target_day} aria-pressed={i === pick} onClick={() => setPick(i)}>
              {Number(it.target_day.slice(5, 7))}/{Number(it.target_day.slice(8))}
            </button>
          ))}
        </div>
        <div className="key">
          <span>
            <i style={{ background: "var(--cell)" }} /> runs in full
          </span>
          <span>
            <i style={{ background: "var(--cut-1)" }} />
            <i style={{ background: "var(--cut-2)" }} />
            <i style={{ background: "var(--cut-3)" }} />
            <i style={{ background: "var(--cut-4)" }} /> cut by up to 25, 50, 75, 100%
          </span>
        </div>
      </div>

      <Instructions issue={issue} shown={shown} />
      <LeftOut codes={issue.left_out} names={new Map(regions.map((r) => [r.code, r.name]))} />
    </>
  );
}
