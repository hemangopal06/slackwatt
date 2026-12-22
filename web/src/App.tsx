import { useEffect, useState } from "react";
import { Board } from "./components/Board";
import { Findings } from "./components/Findings";
import { Method } from "./components/Method";
import { Simulator } from "./components/Simulator";
import { TrackRecord } from "./components/TrackRecord";
import { getJson, type Live, type RegionMeta, type Study } from "./lib/data";

import { REPO } from "./lib/repo";

export function App() {
  const [data, setData] = useState<{ live: Live; regions: RegionMeta[]; study: Study }>();
  const [error, setError] = useState<string>();

  useEffect(() => {
    Promise.all([
      getJson<Live>("live.json"),
      getJson<RegionMeta[]>("regions.json"),
      getJson<Study>("study.json"),
    ])
      .then(([live, regions, study]) => setData({ live, regions, study }))
      .catch((e: Error) => setError(e.message));
  }, []);

  return (
    <>
      <div className="field">
        <nav className="wrap nav" aria-label="Main">
          <a className="mark" href="#top">
            <svg viewBox="0 0 32 32" aria-hidden="true">
              <path
                d="M4 10c7 12 17 12 24 0"
                fill="none"
                stroke="#8fdccd"
                strokeWidth="3.4"
                strokeLinecap="round"
              />
              <path d="M4 25h24" stroke="#ffb27d" strokeWidth="3.4" strokeLinecap="round" />
            </svg>
            Slackwatt
          </a>
          <a href="#try">Try a load</a>
          <a href="#found">What I found</a>
          <a href="#record">Track record</a>
          <a href="#method">How it works</a>
          <a href={REPO}>Code</a>
        </nav>
        <main id="top" className="wrap">
          {data ? (
            <Board live={data.live} regions={data.regions} />
          ) : (
            <p className="loading" role="status">
              {error
                ? `The forecast could not be loaded (${error}). Reload the page to try again.`
                : "Loading tomorrow's forecast…"}
            </p>
          )}
        </main>
      </div>
      {data && (
        <div className="wrap">
          <Simulator regions={data.regions} study={data.study} />
          <Findings study={data.study} regions={data.regions} />
          <TrackRecord live={data.live} />
          <Method study={data.study} />
        </div>
      )}
      <footer>
        <div className="wrap">
          <p>
            Built by Heman Naidu. Demand data: US Energy Information Administration, Form 930. Weather
            forecasts: National Weather Service, archived by the Iowa Environmental Mesonet. Not affiliated
            with any grid operator, and not operational advice. <a href={REPO}>Source code</a>
          </p>
        </div>
      </footer>
    </>
  );
}
