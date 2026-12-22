/** DuckDB in the browser, loaded only when someone runs a query. */

import type { AsyncDuckDBConnection } from "@duckdb/duckdb-wasm";

export interface Table {
  columns: string[];
  rows: string[][];
  total: number;
}

let connection: Promise<AsyncDuckDBConnection> | undefined;

async function open(file: string): Promise<AsyncDuckDBConnection> {
  const [duckdb, worker, wasm] = await Promise.all([
    import("@duckdb/duckdb-wasm"),
    import("@duckdb/duckdb-wasm/dist/duckdb-browser-eh.worker.js?url"),
    import("@duckdb/duckdb-wasm/dist/duckdb-eh.wasm?url"),
  ]);
  const db = new duckdb.AsyncDuckDB(new duckdb.VoidLogger(), new Worker(worker.default));
  await db.instantiate(wasm.default);
  // Fetched whole: range requests through a CDN that compresses are not dependable.
  const r = await fetch(file);
  if (!r.ok) throw new Error(`backtest.parquet: HTTP ${r.status}`);
  await db.registerFileBuffer("backtest.parquet", new Uint8Array(await r.arrayBuffer()));
  const c = await db.connect();
  await c.query("create view backtest as select * from 'backtest.parquet'");
  return c;
}

const show = (v: unknown): string => {
  if (v === null || v === undefined) return "";
  if (v instanceof Date) return v.toISOString().slice(0, 10);
  return String(v);
};

export async function query(sql: string, file: string, max = 200): Promise<Table> {
  connection ??= open(file);
  let c: AsyncDuckDBConnection;
  try {
    c = await connection;
  } catch (e) {
    connection = undefined; // let the next click try again
    throw e;
  }
  const t = await c.query(sql);
  const dates = new Set(t.schema.fields.filter((f) => String(f.type).startsWith("Date")).map((f) => f.name));
  const columns = t.schema.fields.map((f) => f.name);
  const rows = t
    .slice(0, max)
    .toArray()
    .map((r) => columns.map((k) => show(dates.has(k) && r[k] !== null ? new Date(Number(r[k])) : r[k])));
  return { columns, rows, total: t.numRows };
}
