import { useState } from "react";
import { getJson, type Live } from "../lib/data";
import { num, shortDate } from "../lib/format";
import { type Entry, firstBroken } from "../lib/ledger";
import { REPO } from "../lib/repo";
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

export function TrackRecord({ live }: { live: Live }) {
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
      <div className="two">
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
        <div className="panel">
          <h3>Scored so far</h3>
          {s.length > 0 && (
            <p className="soft" style={{ marginBlock: "0.3rem 0.6rem" }}>
              Error on the median grid, and how often demand fell inside the 5–95% range. The target is 90%.
              The operators' forecasts have their steady error at each hour of the day removed.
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
                  {s.slice(0, 7).map((d) => (
                    <tr key={d.day}>
                      <td>{shortDate(d.day).split(",")[0]}</td>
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
