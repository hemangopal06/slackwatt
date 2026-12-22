import type { Issue, RegionMeta, Study } from "../lib/data";
import { example } from "../lib/example";
import { num, pct } from "../lib/format";
import { REPO } from "../lib/repo";
import { Opening } from "./Opening";
import { type Step, Steps } from "./Steps";

const HOURS_A_YEAR = 8766;

export function Method(props: { study: Study; newest: Issue; regions: RegionMeta[] }) {
  const { study, newest } = props;
  const shown = example(newest);
  const meta = props.regions.find((r) => r.code === shown?.code);
  const steps: Step[] = [
    {
      title: "Collect what is known today",
      text: "Each grid's demand through yesterday, from the US Energy Information Administration, and this morning's National Weather Service forecast for 56 airports. The history uses the weather forecasts as they were issued, never the weather that followed.",
    },
    {
      title: "Forecast every hour of tomorrow",
      text: "Two models that make different mistakes, boosted trees and a neural network, are averaged. They give a range for each hour, from a 1% low to a 99% high.",
    },
    {
      title: "Correct the range against its own record",
      text: "Each edge of the range is checked against the past year. If demand landed beyond it too often, the edge moves out. If it rarely did, the edge moves in. This is called conformal calibration.",
    },
    {
      title: "Turn it into an instruction",
      text: `The load may use whatever is left under the grid's seasonal record after a safety margin. The margin is set on past years so that the load loses at most ${pct(study.rho, 1)} of its energy and breaks the record in at most ${num(study.v * HOURS_A_YEAR)} hours a year.`,
    },
  ];
  return (
    <section id="method">
      <Opening title="How it works, and what it leaves out" />
      {shown && meta ? (
        <Steps steps={steps} call={shown.call} meta={meta} day={newest.target_day} />
      ) : (
        <ol className="limits steps">
          {steps.map((s) => (
            <li key={s.title}>
              <h3>{s.title}</h3>
              <p>{s.text}</p>
            </li>
          ))}
        </ol>
      )}
      <div className="panel" style={{ marginTop: "2.2rem" }}>
        <h3>Read these numbers with care</h3>
        <div className="limits" style={{ marginTop: "1rem" }}>
          <p>
            <b>Peak demand is one constraint of many.</b> Whether a site can connect also depends on nearby
            lines and substations, on spare generation, and on market rules. None of those are modeled.
          </p>
          <p>
            <b>The loads are hypothetical.</b> No data center follows these instructions. Each grid is given
            one load on its own, with no effect on its neighbors or on prices.
          </p>
          <p>
            <b>The limit is a stand-in.</b> It is the highest demand recorded in the same season since 2016,
            following a{" "}
            <a href="https://nicholasinstitute.duke.edu/publications/rethinking-load-growth">
              Duke University study
            </a>
            . Real operators plan to their own criteria.
          </p>
          <p>
            <b>The history has been tidied.</b> Demand figures are revised after they are first published, so
            the backtest saw slightly cleaner data than the live forecast does. The live record is the fairer
            test.
          </p>
        </div>
      </div>
      <p style={{ marginTop: "1.4rem" }}>
        The <a href={`${REPO}/blob/main/docs/methods.md`}>methods</a>,{" "}
        <a href={`${REPO}/blob/main/docs/results.md`}>full results</a> and{" "}
        <a href={`${REPO}/blob/main/docs/decisions.md`}>design decisions</a> are in the repository, with the
        prior work this builds on.
      </p>
    </section>
  );
}
