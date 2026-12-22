# Slackwatt

**How much power could a flexible data center draw tomorrow without raising the grid's record peak?** Slackwatt
answers that for 22 US grids, hour by hour. It publishes each forecast before the day starts and scores it in
the open once the day is over.

[![CI](https://github.com/hemangopal06/slackwatt/actions/workflows/ci.yml/badge.svg)](https://github.com/hemangopal06/slackwatt/actions/workflows/ci.yml)
[![Daily forecast](https://github.com/hemangopal06/slackwatt/actions/workflows/daily.yml/badge.svg)](https://github.com/hemangopal06/slackwatt/actions/workflows/daily.yml)

**[Open the live site](https://hemangopal06.github.io/slackwatt/)** · [Results](docs/results.md) ·
[Methods](docs/methods.md) · [Decisions](docs/decisions.md) · [Model card](docs/model-card.md) · [API](docs/api.md)

![The live board: one row per grid, one cell per hour, colored where a flexible load would have to cut back](docs/img/board.png)

## The problem

Data centers wait years for a grid connection, because planners must be able to serve them in the single tightest
hour. Most hours have room to spare. A [2025 Duke University study](https://nicholasinstitute.duke.edu/publications/rethinking-load-growth)
estimated that 22 US grids could take 98 GW of new load if that load gave up 0.5% of its energy at the right moments.

The study let the load know those moments in advance. In practice it must decide today how much to draw
tomorrow, from a forecast that will be wrong. This project measures what the forecast costs, and whether a model
built only from public data does better than the forecasts grid operators already publish.

## What I found

<!-- results:start -->
| The load steps aside based on | Largest load, GW | Of hindsight | Load set in advance, GW | Hours over the limit a year |
| --- | ---: | ---: | ---: | ---: |
| Perfect hindsight | 98.9 | 100% | 123.9 | 0.0 |
| Operator forecast, as is | 46.1 | 47% | 63.7 | 32.7 |
| Operator forecast, with a tuned margin | 49.2 | 50% | 85.7 | 28.0 |
| Slackwatt median, as is | 44.7 | 45% | 58.9 | 32.2 |
| Slackwatt median, with the same tuned margin | 49.7 | 50% | 81.0 | 19.3 |
| Slackwatt, with its own hourly margin | 51.4 | 52% | 82.0 | 19.2 |
| Operator and Slackwatt averaged, with a tuned margin | 50.7 | 51% | 84.8 | 21.9 |
<!-- results:end -->

- **About half survives.** Perfect hindsight allows 99 GW of flexible load on average. Acting on a day-ahead forecast leaves 51.
- **It is getting harder.** The share kept fell from 62% in 2023 to 24% in 2026. That year set 27 of the 44 seasonal records
  (two per grid), so its tightest hours sit right at the limit.
- **A more accurate forecast bought little extra room.** Slackwatt's error is lower than the operators' published forecasts on
  11 grids and higher on 4. Correct the operators' steady bias, which they could do themselves, and it is lower on 8 and higher
  on 6. The 2.1 GW it gained could be chance (95% interval -1.7 to 4.6).
- **The two forecasts are better together.** After removing steady bias from both, their average beats the operator's own on 18
  of 22 grids. It is worse on 3.
- **Fitting a model still pays.** [Chronos-2](https://huggingface.co/amazon/chronos-2), a general pretrained model given the same
  history and weather, had 3.8% average error. Slackwatt had 3.0% on the same days.
- **Past years flatter the next one.** A load sized on earlier years broke the record in 19 hours a year. The terms allowed 9. The
  live loads are sized the same way, so expect the same of them.

[results.md](docs/results.md) has every year, grid and variation, including the ones where operators do better.

## How it works

```mermaid
flowchart LR
  D[Hourly demand<br/>EIA Form 930] --> F[Features known<br/>at issue time]
  W[Weather forecasts<br/>as issued] --> F
  F --> M[Boosted trees +<br/>neural network]
  M --> C[Conformal<br/>calibration]
  C --> P[Safety margin]
  P --> I[Hourly instruction]
  I --> L[(Hash-chained<br/>public ledger)]
  L --> S[Score against<br/>real demand]
```

1. **Only what was known.** The backtest uses weather forecasts as they were issued, not the weather that followed.
   A [test](tests/test_leakage.py) corrupts everything after the cut-off and fails if any feature moves.
2. **Ranges that are checked.** Each forecast is nine quantiles, corrected every day against the model's own
   last 365 days.
3. **A margin that is priced.** The load may use what is left under a cautious demand estimate. How cautious is chosen
   on past years, to allow the most load for the risk accepted.
4. **A record nobody can quietly edit.** A scheduled job commits each forecast to the
   [`record`](https://github.com/hemangopal06/slackwatt/tree/record) branch before the day begins. Each entry holds the hash of the one before, and the
   site re-checks the chain in your browser.

The website has no server. The solver runs in the browser, on a TypeScript port that is tested against the Python
original, and so does the [SQL console](https://hemangopal06.github.io/slackwatt/#record) over the whole backtest.

## Run it

```sh
git clone https://github.com/hemangopal06/slackwatt && cd slackwatt
uv sync --all-extras
uv run pytest -n auto                 # 84 tests, no downloads needed
uv run slackwatt --help               # every stage, in order
```

The API and its documentation at `localhost:8000/docs`:

```sh
git worktree add record record && cp -r record web/public/data/ledger
docker compose up --build
curl 'localhost:8000/v1/outlook/MISO?site_mw=200'
```

Rebuilding the study from raw data takes about an hour of polite downloading and two hours of
training on a laptop. [operations.md](docs/operations.md) has the steps.

## How it is tested

- **For leaks.** Every value after the information cut-off is corrupted, and no feature may change.
- **For wrong math.** Property-based tests run the solver on random grids. The same cases must agree in Python and TypeScript.
- **End to end.** A made-up grid runs the whole study and the whole daily job. Browser tests cover desktop, phone, accessibility
  and a tampered ledger.
- **By breaking it.** A script plants 27 plausible bugs, one at a time. Each one makes a test fail.
- **For honest numbers.** A test fails if a figure in this README is not the one the study produced.

[testing.md](docs/testing.md) has the commands, benchmarks and security checks.

## Earlier work

- **Norris, Profeta, Patino-Echeverri and Cowie-Haskell (2025)**,
  [Rethinking Load Growth](https://nicholasinstitute.duke.edu/publications/rethinking-load-growth), defined the headroom measure and the 22 regions used here. This
  project's hindsight totals land within 2% of theirs.
- **Zhang (2026)**, [Curtailment-enabled headroom without hindsight](https://zenodo.org/records/24801946), introduced
  the version without hindsight for Australia and checked it on 14 US regions with operators' published forecasts. It found
  that 33% to 41% of the hindsight figure survives.
- Slackwatt adds a weather-driven forecaster, compares it with the operators' own forecasts on all 22 regions, and
  runs live. I have not searched the literature exhaustively, so I make no claim to be first.

## Limits

Peak demand is one constraint of many. Local lines, spare generation, reserves and market rules also decide what can
connect, and none are modeled here. The loads are hypothetical. No grid operator is involved, and nothing here
is operational advice. [methods.md](docs/methods.md#limits) lists the rest.

## Layout

| Path | What is there |
| --- | --- |
| `src/slackwatt/` | Pipeline, models, study, API and command line |
| `web/` | The website (React, TypeScript, DuckDB-WASM) |
| `tests/`, `scripts/` | Tests, mutation check, benchmarks |
| `docs/`, `results/` | Methods, decisions and every published number |
| `.github/workflows/` | CI, the daily forecast, deployment |

## How it was made

I built this with [Claude Code](https://claude.com/claude-code), Anthropic's coding agent (Claude Opus 5.6). It wrote most of the
code and text and ran the experiments under rules fixed before the results were known. Separate Claude sessions
reviewed the statistics and the deployment. No outside expert has reviewed it.

Demand data: US Energy Information Administration. Weather forecasts: National Weather Service, archived by the
[Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu/). Code: [MIT](LICENSE).
