# Architecture

Two paths share the same code: a **study**, run by hand when something changes, and a **daily run** on GitHub.

```mermaid
flowchart LR
  EIA[EIA Form 930<br/>hourly demand] --> CL[Clean]
  IEM[IEM archive of<br/>NWS forecasts] --> F
  CL --> F[Point-in-time features]
  F --> M[Trees + network]
  M --> C[Rolling conformal<br/>calibration]
  C --> P[Safety margin<br/>and instruction]

  subgraph Study
    P --> B[Backtest, tests,<br/>headroom study]
    B --> R[docs/results.md<br/>study.json<br/>backtest.parquet]
  end
  subgraph Daily
    P --> L[(Ledger<br/>record branch)]
    L --> X[Score against<br/>published demand]
    X --> J[live.json]
  end
  R --> S[Static website]
  J --> S
  R --> A[HTTP API<br/>container]
  L --> A
```

## The daily run

```mermaid
sequenceDiagram
  participant T as Timer
  participant G as Daily job
  participant S as EIA and IEM
  participant R as Release (model bundle)
  participant L as record branch
  participant P as GitHub Pages
  Note over T: every two hours from 17:20 UTC
  T->>P: is tomorrow's forecast there?
  T->>G: if not, start
  G->>R: download the bundle, check every hash
  G->>S: demand since last year, 12Z weather run
  alt before 18:50 UTC and a region's inputs are late
    G-->>G: stop and leave it to the next start
  else
    G->>G: leave out late and faulty regions
    G->>G: features, forecast, calibrate, instruct
    G->>L: append one JSON file, linked to the last by hash
  end
  Note over G: from 01:30 UTC on, no forecast opens an issue
  G->>S: demand published since
  G->>P: score past days, rebuild and deploy the site
```

## What is known when

For a target day $T$ in US Eastern time:

```mermaid
gantt
  dateFormat YYYY-MM-DD HH:mm
  axisFormat %a %H:%M
  todayMarker off
  section Known
  Published demand        :done, 2026-12-20 00:00, 2026-12-22 00:00
  12Z weather run arrives :milestone, 2026-12-22 11:30, 0h
  section Issue
  Forecast committed      :crit, milestone, 2026-12-22 12:20, 0h
  section Target
  Day T is forecast       :active, 2026-12-23 00:00, 2026-12-24 00:00
  section Score
  Demand for T published  :milestone, 2026-12-24 10:45, 0h
```

## Modules

| Module | Job |
| --- | --- |
| `ingest/eia930.py`, `ingest/mos.py` | Download and parse the two sources |
| `clean.py` | Flag and repair reporting errors in demand |
| `features.py`, `calendar.py` | Features, each tied to when it became known |
| `models.py`, `neural.py` | The forecasters |
| `backtest.py` | Yearly rolling-origin folds |
| `calibrate.py` | Conformal calibration |
| `headroom.py`, `policy.py` | The headroom solver and the choice of margin |
| `operators.py` | Lines up the operators' own forecasts and removes their steady errors, for a fair comparison |
| `evaluate.py`, `study.py`, `report.py` | Scores, the experiment, and every published number |
| `live.py`, `bundle.py`, `ledger.py` | The daily run, the packaged model, the public record |
| `trial.py` | The targets for the first 100 live days, and where they stand |
| `export.py`, `api.py`, `cli.py` | Website files, HTTP API, command line |
| `web/` | The website, including a TypeScript port of the solver |

The solver exists twice, in Python and TypeScript, because the website simulates any load without a server.
`tests/make_parity.py` writes cases from the Python version, and both test suites check them.

The website's charts draw themselves once, when they scroll into view. A script (`web/src/lib/motion.ts`) only marks them as reached, and the
stylesheet does the moving. A chart that is not marked shows its finished state. That is also what people who have asked for less motion see,
and what is printed.

## Where things live

| What | Where | Why |
| --- | --- | --- |
| Code, results, backtest table | `main` | Reviewed and versioned together |
| Issued forecasts | `record` branch | The daily job can write here without touching code |
| Trained model | GitHub Release, pinned by SHA-256 | 19 MB of binaries per release do not belong in git history |
| Website | GitHub Pages | Free, static, nothing to keep running |
