# Running it

## Set up

You need [uv](https://docs.astral.sh/uv/) and, for the website, Node 24.

```sh
uv sync --all-extras
uv run slackwatt --help        # commands, in the order they run
uv run pytest -n auto          # no network, no data needed
```

Data go to `./data` unless `SLACKWATT_DATA` says otherwise.

## Rebuild the study

```sh
uv run slackwatt ingest                               # about 45 minutes, 1.1 GB
uv run slackwatt features 2026-12-20                  # seconds
uv run slackwatt backtest boosted 2020,2021,2022,2023,2024,2025,2026
uv run slackwatt backtest neural  2020,2021,2022,2023,2024,2025,2026
uv run slackwatt backtest vanilla 2020,2021,2022,2023,2024,2025,2026      # and no_weather
uv run slackwatt backtest no_operator 2020,2021,2022
uv run slackwatt design                               # 2021-2022 only: results/design.csv
uv run slackwatt study                                # results/, docs/results.md, website data
uv run slackwatt train                                # bundle/
```

EIA revises history, so a rebuild on a later day will differ slightly in the last digits.

## The website

```sh
git worktree add record record                        # the ledger
uv run slackwatt export                               # add --no-outcomes to work offline
cd web && npm ci && npm run dev
npm run check && npm test && npm run build && npm run e2e
```

## The API

```sh
cp -r record web/public/data/ledger
docker compose up --build                             # http://localhost:8000/docs
```

[api.md](api.md) lists the endpoints.

## Deployment

Everything runs on GitHub, with no servers and no secrets beyond the token Actions provides.

| Workflow | When | Does |
| --- | --- | --- |
| `ci.yml` | Every push and pull request | Lint, types, tests, website build, browser tests, container |
| `daily.yml` | 17:20 UTC, and 18:50 as a second try | Issues a forecast, scores past ones, deploys |
| `site.yml` | Changes to `web/`, or by hand | Rebuilds and deploys the website |

To release a new model: `slackwatt train`, `tar -czf bundle.tar.gz bundle`, attach it to a new release tagged
`model-YYYY-MM`, then change `BUNDLE_TAG` in `daily.yml`. Every ledger entry records the bundle's id, so the
switch is visible in the record.

## When something goes wrong

The daily job opens an issue titled "Daily forecast failed" with a link to the run.

| Message | Meaning | What to do |
| --- | --- | --- |
| `StaleInputsError: 12Z weather run` | The archive has not received this morning's run | Nothing. The 18:50 run tries again |
| `StaleInputsError: demand` | EIA has not published yesterday | Nothing. If it lasts days, check EIA's [status page](https://www.eia.gov/electricity/gridmonitor/) |
| `does not match its manifest` | The bundle changed after release | Do not bypass. Rebuild and re-release |
| `will not write` a day | That day already has a forecast | Nothing. The ledger refuses second versions by design |
| `does not follow the entry before it` | The ledger was edited | Restore the file from git history |

A missed day stays missing. Never back-fill the ledger: its value is that every entry was made before the fact.

## Security

- The API reads files and holds no secrets. Its container runs without root, with a read-only file system and no
  Linux capabilities.
- Neural weights load with `weights_only=True`, so a tampered file cannot run code, and every file in the bundle is
  checked against its SHA-256 first.
- Workflows ask for the least permission each job needs. Only the forecast job can write, and only to push the record
  and open issues.
- SQL typed on the website runs in the visitor's own browser, on public data.
