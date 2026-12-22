import { useState } from "react";
import { dataUrl } from "../lib/data";
import { num } from "../lib/format";
import { query, type Table } from "../lib/sql";
import { Scroll } from "./Scroll";

const EXAMPLES = [
  {
    name: "Error by grid",
    sql: `select ba,
       round(100 * avg(abs(q50 - demand) / demand), 2)               as our_error_pct,
       round(100 * avg(abs(operator_unbiased - demand) / demand), 2) as operator_error_pct,
       round(100 * avg(abs(operator - demand) / demand), 2)          as operator_as_filed_pct,
       count(*) as hours
from backtest
where compared
group by ba
order by our_error_pct`,
  },
  {
    name: "Is the 90% range honest?",
    sql: `select year(day) as year,
       round(100 * avg((demand between q05 and q95)::int), 1) as inside_pct,
       round(100 * avg((demand > q95)::int), 1)               as above_pct
from backtest
group by 1
order by 1`,
  },
  {
    name: "Worst misses",
    sql: `select ba, day, hour, demand, q50, q95,
       round(100.0 * (demand - q50) / demand, 1) as miss_pct
from backtest
order by abs(demand - q50) / demand desc
limit 10`,
  },
];

export function Console() {
  const [sql, setSql] = useState(EXAMPLES[0].sql);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const [table, setTable] = useState<Table>();

  const run = async (text = sql) => {
    setBusy(true);
    setError(undefined);
    try {
      setTable(await query(text, dataUrl("backtest.parquet")));
    } catch (e) {
      setTable(undefined);
      setError((e as Error).message);
    }
    setBusy(false);
  };

  return (
    <div className="panel" style={{ marginTop: "1.4rem" }}>
      <h3>Don't take my word for it: query the backtest</h3>
      <p className="soft" style={{ marginBlock: "0.4rem 1rem" }}>
        A real SQL database runs in this page. The table <code>backtest</code> holds every hourly forecast
        from the test years next to what happened. The first query downloads the database and its data, about
        21 MB.
      </p>
      <div className="btns" style={{ marginBottom: "0.7rem" }}>
        {EXAMPLES.map((x) => (
          <button
            type="button"
            className="btn quiet"
            key={x.name}
            disabled={busy}
            onClick={() => {
              setSql(x.sql);
              run(x.sql);
            }}
          >
            {x.name}
          </button>
        ))}
      </div>
      <label className="sr" htmlFor="sql">
        SQL query
      </label>
      <textarea
        id="sql"
        className="sql"
        spellCheck={false}
        rows={Math.min(14, sql.split("\n").length)}
        value={sql}
        onChange={(e) => setSql(e.target.value)}
      />
      <div className="btns" style={{ marginBlock: "0.7rem" }}>
        <button type="button" className="btn" onClick={() => run()} disabled={busy}>
          {busy ? "Running…" : "Run query"}
        </button>
      </div>
      <div aria-live="polite">
        {error && <p className="bad">The query failed: {error}</p>}
        {table && (
          <Scroll label="Query result">
            <table className="data">
              <thead>
                <tr>
                  {table.columns.map((c) => (
                    <th key={c}>{c}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {table.rows.map((r) => (
                  <tr key={r.join("|")}>
                    {r.map((v, j) => (
                      <td key={table.columns[j]}>{v}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
            {table.total > table.rows.length && (
              <p className="soft">
                First {num(table.rows.length)} of {num(table.total)} rows.
              </p>
            )}
          </Scroll>
        )}
      </div>
    </div>
  );
}
