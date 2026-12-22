import { Fragment, useState } from "react";
import type { Call, Live, RegionMeta } from "../lib/data";
import { clock, localHour, longDate, num, pct, power } from "../lib/format";
import { easternDate } from "../lib/trial";
import { DayChart } from "./DayChart";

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
const at = (epoch: number, tz: string) => ({ gridColumn: localHour(epoch, tz) + 1, gridRow: 1 });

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

function Row(props: { meta: RegionMeta; call: Call; open: boolean; toggle: () => void }) {
  const { meta, call, open } = props;
  const n = calls(call);
  return (
    <button type="button" className="row" aria-expanded={open} onClick={props.toggle}>
      <span className="name" title={meta.name}>
        <span className="long">{meta.name}</span>
      </span>
      <span className="cells" aria-hidden="true">
        {call.draw.map((d, i) => (
          <i
            key={call.hours[i]}
            style={at(call.hours[i], meta.tz)}
            data-cut={cut(d, call.load)}
            title={`${clock(call.hours[i], meta.tz)}: ${pct(call.load ? d / call.load : 0)} of the load may run`}
          />
        ))}
      </span>
      <Say call={call} tz={meta.tz} />
      <span className="sr">{n === 0 ? "No cuts." : `${n} hours with cuts.`} Show the forecast.</span>
    </button>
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
  const [open, setOpen] = useState<string>();
  const issue = live.issues[pick];
  const shown = regions.filter((r) => issue.regions[r.code]);
  const tight = shown.filter((r) => calls(issue.regions[r.code]) > 0).length;
  const total = shown.reduce((s, r) => s + issue.regions[r.code].load, 0);
  const [y, m, d] = issue.target_day.split("-");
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

      <section
        className="board"
        style={{ padding: 0 }}
        aria-label={`Instructions for ${y}-${m}-${d}, by region and local hour`}
      >
        <div className="row ticks" aria-hidden="true">
          <span>Local hour</span>
          <span className="cells">
            {issue.regions[shown[0].code].hours.map((h) => (
              <span key={h} style={at(h, shown[0].tz)}>
                {localHour(h, shown[0].tz) % 6 === 0 ? clock(h, shown[0].tz) : ""}
              </span>
            ))}
          </span>
          <span>Deepest cut leaves</span>
        </div>
        {GROUPS.map((g) => (
          <Fragment key={g}>
            <div className="group">{GROUP_NAMES[g]}</div>
            {shown
              .filter((r) => r.group === g)
              .map((r) => {
                const call = issue.regions[r.code];
                const isOpen = open === r.code;
                return (
                  <Fragment key={r.code}>
                    <Row
                      meta={r}
                      call={call}
                      open={isOpen}
                      toggle={() => setOpen(isOpen ? undefined : r.code)}
                    />
                    {isOpen && (
                      <div className="detail">
                        <header>
                          <h2>{r.name}</h2>
                          <span className="soft">
                            {num(call.load)} MW of flexible load, under a seasonal limit of {num(call.limit)}{" "}
                            MW
                          </span>
                        </header>
                        <DayChart call={call} meta={r} />
                      </div>
                    )}
                  </Fragment>
                );
              })}
          </Fragment>
        ))}
      </section>
      <LeftOut codes={issue.left_out} names={new Map(regions.map((r) => [r.code, r.name]))} />
    </>
  );
}
