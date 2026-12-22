import { useState } from "react";
import { getJson, type Live, type Trial, type Winter } from "../lib/data";
import { cx, num, shortDate } from "../lib/format";
import { type Entry, firstBroken } from "../lib/ledger";
import { REPO } from "../lib/repo";
import { standing } from "../lib/trial";
import { Console } from "./Console";
import { Scroll } from "./Scroll";

type Check = { state: "idle" | "busy" } | { state: "good" | "bad"; text: string };

function Verify({ paths }: { paths: string[] }) {
  const [check, setCheck] = useState<Check>({ state: "idle" });
  const run = async () => {
    setCheck({ state: "busy" });
    try {
      const book = await Promise.all(paths.map((p) => getJson<Entry>(`ledger/${p}`)));
      const bad = await firstBroken(book);
      setCheck(
        bad < 0
          ? { state: "good", text: `Checked ${book.length}: every forecast matches its hash, in order.` }
          : { state: "bad", text: `The forecast for ${book[bad].target_day} does not match the record.` },
      );
    } catch (e) {
      setCheck({ state: "bad", text: `Could not check the record: ${(e as Error).message}.` });
    }
  };
  return (
    <div>
      <button type="button" className="btn" onClick={run} disabled={check.state === "busy"}>
        {check.state === "busy" ? "Checking…" : "Check the record in this browser"}
      </button>
      <p role="status" style={{ marginTop: "0.6rem" }} className={check.state === "bad" ? "bad" : "good"}>
        {"text" in check ? check.text : ""}
      </p>
    </div>
  );
}

const GOALS = [
  ["cover90", "Hours with demand inside the 90% range", 1],
  ["mape", "Error on the median grid", 2],
  ["over", "Hours in which a load took its grid over the limit", 2],
  ["energy", "Energy the loads gave up", 2],
] as const;

const dayMonth = (day: string) => shortDate(day).split(",")[0];

const missing = (days: string[]) =>
  days.length > 7
    ? `${days.length} days, the last on ${dayMonth(days[days.length - 1])}`
    : days.map(dayMonth).join(", ");

function Targets({ trial, winters }: { trial: Trial; winters: Winter[] }) {
  const { over, energy } = trial.targets;
  const { begun, missed, allowed } = standing(trial, Date.now());
  const failed = winters.filter((w) => w.over > over.high || w.energy > energy.high).length;
  const verdict = (ok: boolean | null, text: string) => (
    <span className={cx(ok === true && "good", ok === false && "bad")}>
      {text}
      {ok === null ? "" : ok ? ", on\u00a0target" : ", off\u00a0target"}
    </span>
  );
  return (
    <div className="panel goals">
      <h3>Targets for the first 100 days</h3>
      <p className="soft">
        Set on {shortDate(trial.start)}, before any day was scored, and fixed until {shortDate(trial.end)}.{" "}
        {begun} of the 100 days {begun === 1 ? "has" : "have"} begun and {trial.scored || "none"}{" "}
        {trial.scored > 1 ? "have" : "has"} been scored. The last two targets are the terms the loads were
        sized for. The backtest missed at least one of them in {failed} of the last {winters.length} winters,
        so expect that here too.{" "}
        <a href={`${REPO}/blob/main/docs/decisions.md#targets-for-the-first-100-live-days`}>Why these five</a>
      </p>
      <Scroll label="Targets for the first 100 days">
        <table className="data">
          <thead>
            <tr>
              <th>Measure</th>
              <th>Target</th>
              <th>So far</th>
              <th className="wide">Same days, past winters</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>
                Forecasts on record before their day began
                {missed.length > 0 && (
                  <span className="missed">
                    Missed: {missing(missed)} ({allowed} allowed)
                  </span>
                )}
              </td>
              <td>≥ {trial.needed} of 100</td>
              <td>{verdict(missed.length <= allowed, `${begun - missed.length} of ${begun}`)}</td>
              <td className="wide">–</td>
            </tr>
            {GOALS.map(([key, name, digits]) => {
              const { low, high, now, ok } = trial.targets[key];
              const past = winters.map((w) => w[key]);
              return (
                <tr key={key}>
                  <td>{name}</td>
                  <td>{low > 0 ? `${low}–${high}%` : `≤ ${num(high, 1)}%`}</td>
                  <td>{now === null ? "–" : verdict(ok, `${num(now, digits)}%`)}</td>
                  <td className="wide">
                    {num(Math.min(...past), digits)}–{num(Math.max(...past), digits)}%
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Scroll>
    </div>
  );
}

export function TrackRecord({ live, winters }: { live: Live; winters: Winter[] }) {
  const last = live.issues[0];
  const s = live.scores;
  const hours = s.reduce((a, d) => a + d.hours, 0);
  const mean = (f: (d: Live["scores"][number]) => number) =>
    s.reduce((a, d) => a + f(d) * d.hours, 0) / hours;
  return (
    <section id="record">
      <header>
        <h2>The public track record</h2>
        <p>
          Every forecast is committed to GitHub before the day it describes. Each one carries the fingerprint
          of the one before, so changing an older one breaks the chain. A change to the newest shows in{" "}
          <a href={`${REPO}/commits/record`}>GitHub's history</a>.
        </p>
      </header>
      <div className="two record">
        <div className="stack">
          <div className="panel">
            <h3>
              {live.ledger.length} {live.ledger.length === 1 ? "forecast" : "forecasts"} on record
            </h3>
            <p className="soft" style={{ marginBlock: "0.4rem 1rem" }}>
              Latest: {shortDate(last.target_day)}, issued {last.issued_at.replace("T", " at ").slice(0, 19)}{" "}
              UTC.
            </p>
            <Verify paths={live.ledger} />
          </div>
          <Targets trial={live.trial} winters={winters} />
        </div>
        <div className="panel">
          <h3>Scored so far</h3>
          {s.length > 0 && (
            <p className="soft" style={{ marginBlock: "0.3rem 0.6rem" }}>
              Error on the median grid, and how often demand fell inside the 5–95% range. The target is 90%.
              The operators' forecasts have their steady error at each hour of the day removed, and hours
              without one are left out.
            </p>
          )}
          {s.length === 0 ? (
            <p className="soft" style={{ marginTop: "0.4rem" }}>
              Nothing yet. The first live forecast is scored once its day is over and the demand data is
              published, about two days after it was issued.
            </p>
          ) : (
            <Scroll label="Scores by day">
              <table className="data">
                <thead>
                  <tr>
                    <th>Day</th>
                    <th className="wide">Grids</th>
                    <th>Ours</th>
                    <th>Operators'</th>
                    <th className="wide">As filed</th>
                    <th>In range</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>
                      <b>All days</b>
                    </td>
                    <td className="wide" />
                    <td>
                      <b>
                        {num(
                          mean((d) => d.mape),
                          1,
                        )}
                        %
                      </b>
                    </td>
                    <td>
                      <b>
                        {num(
                          mean((d) => d.operator_unbiased_mape),
                          1,
                        )}
                        %
                      </b>
                    </td>
                    <td className="wide">
                      <b>
                        {num(
                          mean((d) => d.operator_mape),
                          1,
                        )}
                        %
                      </b>
                    </td>
                    <td>
                      <b>{num(mean((d) => d.cover90))}%</b>
                    </td>
                  </tr>
                  {s.slice(0, 10).map((d) => (
                    <tr key={d.day}>
                      <td>{dayMonth(d.day)}</td>
                      <td className="wide">{d.regions}</td>
                      <td>{num(d.mape, 1)}%</td>
                      <td>{num(d.operator_unbiased_mape, 1)}%</td>
                      <td className="wide">{num(d.operator_mape, 1)}%</td>
                      <td>{num(d.cover90)}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Scroll>
          )}
        </div>
      </div>
      <Console />
    </section>
  );
}
