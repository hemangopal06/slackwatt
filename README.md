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
| The load steps aside based on | Largest load, GW | Of hindsight | Load set in advance, GW | Hours over the limit a year | Energy given up |
| --- | ---: | ---: | ---: | ---: | ---: |
| Perfect hindsight | 98.9 | 100% | 123.9 | 0.0 | 1.2% |
| Operator forecast, as filed | 47.1 | 48% | 63.7 | 32.6 | 0.3% |
| Operator forecast, corrected, with a tuned margin | 54.4 | 55% | 89.5 | 21.4 | 1.3% |
| Slackwatt median, as is | 44.7 | 45% | 58.9 | 32.2 | 0.2% |
| Slackwatt median, with a tuned margin | 49.7 | 50% | 81.0 | 19.3 | 1.2% |
| Slackwatt, with its own hourly margin | 51.4 | 52% | 82.0 | 19.2 | 1.2% |
| Both forecasts averaged, with a tuned margin | 55.1 | 56% | 87.1 | 18.9 | 1.3% |
<!-- results:end -->

The first two columns give the largest load that would have met the terms. The last three fix the load in advance, from earlier
years only. The terms allow 8.8 hours over the limit a year and 0.5% of the energy given up. PJM files its forecast
[an hour early](docs/data.md#what-operators-file), so it is moved to the right hour in every row.

- **About half survives.** Perfect hindsight allows 99 GW of flexible load on average. Acting on a day-ahead forecast leaves 51.
  Judged against the record as it stood each January, instead of the record of the whole period, 42% survives.
- **The share fell every year,** from 62% in 2023 to 24% in 2026. Part of that is built in: 2026 set 27 of the 44 seasonal
  records (two per grid), so its tightest hours sit right at the limit. Margins tuned on earlier years then cost more than they
  saved: the plain median forecast kept 41%. Four years are too few to call it a trend.
- **Grid operators forecast better than it first looks.** As filed, their forecasts have a higher error than Slackwatt's by more
  than chance on 11 grids, and a lower one on 4. But much of that error repeats at the same hour every day, so an operator can
  remove it with its own past data. Then theirs is lower on 12 grids and higher on 4. It leaves room for 3.1 GW more than Slackwatt
  does, a lead that chance could just explain (95% interval -0.2 to 6.4). Two operators [seem to file late](docs/methods.md#limits), which I
  noticed only afterwards. Without them, the lead is 1.3 GW and could be chance (-1.9 to 4.4). My first version of this comparison was
  [unfair to the operators](docs/decisions.md#an-unfair-comparison-found-late).
- **Averaging both forecasts is the most accurate.** The average has a lower error than the operators' corrected forecasts by more than
  chance on 15 of 22 grids, and a higher one on 5. The 0.7 GW it adds could be chance (95% interval -1.8 to 1.8), and
  [how ties are broken](docs/results.md#under-other-terms--of-hindsight-kept) alone moves it between -0.4 and 1.0.
- **Fitting a model still pays.** [Chronos-2](https://huggingface.co/amazon/chronos-2), a general pretrained model given the same
  history and weather, had 3.8% average error. Slackwatt had 3.0% on the same days.
- **Past years flatter the next one.** On the average grid, a load sized on earlier years went over the limit in 19 hours a year
  and gave up 1.2% of its energy. That is over twice what the terms allow. The live loads are sized the same way.

[results.md](docs/results.md) has every year, grid and variation, including the ones where operators do better.

You can try it on the site: pick a grid, size a data center until it breaks the record, then switch to perfect hindsight.

![A tour of the site: the day sweeps over the board and lights up tight hours, one grid opens into its forecast, a data center grows until it breaks the record, and the method is drawn step by step](docs/img/tour.gif)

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
4. **A public record.** A daily job commits each forecast to the
   [`record`](https://github.com/hemangopal06/slackwatt/tree/record) branch before the day begins. Each entry holds the hash of the one before, and the
   site re-checks that chain in your browser. The branch refuses force pushes.

The website has no server. The solver runs in the browser, on a TypeScript port that is tested against the Python
original, and so does the [SQL console](https://hemangopal06.github.io/slackwatt/#record) over the whole backtest.

## Run it

```sh
git clone https://github.com/hemangopal06/slackwatt && cd slackwatt
uv sync --all-extras
uv run pytest -n auto                 # 138 tests, no downloads needed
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
- **End to end.** A made-up grid runs the whole study and the whole daily job. Browser tests run in the engines of Chrome, Firefox and
  Safari. They cover phones, accessibility, reduced motion, a tampered ledger and missed days.
- **By breaking it.** Two scripts plant 117 plausible bugs, one at a time: 68 in the Python code, 12 in the daily job's workflows, 37 in the website. Each one makes a test fail.
- **For honest numbers.** A test fails if the findings above do not match the output of the study.
- **From outside.** [`recheck.py`](scripts/recheck.py) recomputes 81 headline figures from the published data, without using any of the
  project's code.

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
connect, and none are modeled here. The loads are hypothetical, and a total adds up 22 separate answers, not one load
connected everywhere at once. No grid operator is involved, and nothing here is operational advice. [methods.md](docs/methods.md#limits) lists the rest.

## What comes next

The first 100 live days have [five targets](docs/decisions.md#targets-for-the-first-100-live-days), set before any day was scored. Going by
past winters, I expect to miss two of them.

The test years are used up, so each of these ideas will also be judged on the live record.

- **Observed holidays.** The [two worst days](docs/results.md#its-worst-days) since 2021 were Mondays that stood in for a
  Sunday holiday. The calendar knows only the holiday's own date.
- **Loads sized on recent years.** Each test year was tighter than the one before, so a load sized on all earlier years
  comes out too large.
- **The operators' forecasts in the average.** That is where the accuracy is, if they are public early enough each day. When I
  [checked once](docs/methods.md#limits), they were not.
- **A pretrained model in the average.** Adding Chronos-2 cut the error from 2.95% to 2.87% on
  [every fifth day of 2022](docs/decisions.md#model-choices-from-the-design-years).
- **Updates during the day,** as new demand and weather arrive.
- **More weather stations in large regions.** Six stand for all of MISO, from Minnesota to Louisiana.

## Layout

| Path | What is there |
| --- | --- |
| `src/slackwatt/` | Pipeline, models, study, API and command line |
| `web/` | The website (React, TypeScript, DuckDB-WASM) |
| `tests/`, `scripts/` | Tests, mutation checks, benchmarks |
| `docs/`, `results/` | Methods, decisions and every published number |
| `.github/workflows/` | CI, the daily forecast, deployment |

## How it was made

I built this with [Claude Code](https://claude.com/claude-code), Anthropic's coding agent (Claude Opus 5.6). It wrote most of the
code and text and ran the experiments under rules fixed before the results were known, with
[one exception](docs/decisions.md#an-unfair-comparison-found-late). Separate Claude sessions reviewed it and
[recomputed the results](docs/testing.md#does-someone-else-get-the-same-numbers). No outside expert has.

Demand data: US Energy Information Administration. Weather forecasts: National Weather Service, archived by the
[Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu/). Code: [MIT](LICENSE).
