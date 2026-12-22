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
uv run slackwatt ingest                               # about an hour, 1.1 GB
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
| `daily.yml` | 17:20 UTC, and 18:50 as a last chance | Issues a forecast, scores past ones, deploys |
| `site.yml` | Changes to `web/`, or by hand | Rebuilds and deploys the website |

To release a new model: `slackwatt train`, `tar -czf bundle.tar.gz bundle`, attach it to a new release tagged
`model-YYYY-MM`, then change `BUNDLE_TAG` and `BUNDLE_SHA256` in `daily.yml`. Every ledger entry records the bundle's id, so the
switch is visible in the record.

## When something goes wrong

At 17:20 the job waits for all 22 regions. If any input is late it stops quietly and leaves it to the 18:50 run, which
goes ahead with at least 18 regions and leaves the late ones out. If that also fails, an issue titled "Daily forecast
failed" is opened with a link to the run.

A region is also left out, without waiting, when more than a tenth of its readings over the past week are missing or were
rejected by the cleaning rules. On 2021 to 2026 that would have dropped 0.55% of region-days, whose error averaged 7.1%
against 3.0% for the rest. Each entry in the record names the regions it left out and says why.

| Message | Meaning | What to do |
| --- | --- | --- |
| `StaleInputsError: 12Z weather run` | The archive has not received this morning's run | Nothing. If it repeats, check the [archive](https://mesonet.agron.iastate.edu/mos/) |
| `StaleInputsError: demand` | EIA's data are late, or faulty, for more than four regions | Nothing. If it lasts days, check EIA's [grid monitor](https://www.eia.gov/electricity/gridmonitor/) |
| `bundle.tar.gz: FAILED` | The release file is not the one `daily.yml` names | Do not bypass. Rebuild and re-release |
| `will not write` a day | That day already has a forecast | Nothing. The ledger refuses second versions by design |
| `does not follow the entry before it` | The ledger was edited | Restore the file from git history |

GitHub switches off scheduled workflows in a public repository after 60 days without activity, and does not say whether the
job's own commits count. If forecasts stop with no failed run, choose *Enable workflow* on the Actions page, or run
`gh workflow enable daily.yml`. Scheduled runs can also start late or be dropped when GitHub is busy, which is one more reason
for the second run.

A missed day stays missing. Never back-fill the ledger: its value is that every entry was made before the fact.

## Security

- The API reads files and holds no secrets. Its container runs without root, with a read-only file system and no
  Linux capabilities.
- Neural weights load with `weights_only=True`, so a tampered file cannot run code. The bundle must match the
  SHA-256 written in `daily.yml`.
- Workflows ask for the least permission each job needs. The forecast job can push and open issues; the site job can
  deploy Pages; the rest only read. Third-party actions are pinned to commits.
- The `record` branch refuses force pushes and deletion. The hash chain shows that an entry was changed. It cannot stop
  an owner from rebuilding the whole chain, so anyone relying on it should keep a copy of a recent hash.
- SQL typed on the website runs in the visitor's own browser, on public data.
