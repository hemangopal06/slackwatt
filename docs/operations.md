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
uv run scripts/zero_shot.py 2022,2023,2024,2025,2026  # optional, half an hour: the pretrained yardstick
uv run slackwatt design                               # 2021-2022 only: results/design*.csv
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
| `ci.yml` | Every push and pull request | Lint, types, tests, website build, browser tests in three engines, container |
| `timer.yml` | Every two hours; each run starts the next | Starts `daily.yml` if tomorrow's forecast is due and not on the website |
| `daily.yml` | When the timer starts it, and five times a day on GitHub's schedule as a backup | Issues a forecast, scores past ones, deploys |
| `site.yml` | Changes to `web/` or to how live days are scored, or by hand | Rebuilds and deploys the website |

To release a new model: `slackwatt train`, `tar -czf bundle.tar.gz bundle`, attach it to a new release tagged
`model-YYYY-MM`, then change `BUNDLE_TAG` and `BUNDLE_SHA256` in `daily.yml`. Every ledger entry records the bundle's id, so the
switch is visible in the record.

## The timer

GitHub starts scheduled workflows hours late, or drops them. On 22 December 2026 the 17:20 start of the daily job came at 21:57, and
[others report the same](https://github.com/orgs/community/discussions/207346) since August. So the daily job has a timer of its own.
Each run of `timer.yml` waits two hours, starts the daily job if tomorrow's forecast is due and not on the website, and then starts
the next run. No machine runs during the wait.

The length of the wait is a setting on GitHub, not a line in the file. A copy of this repository needs it once:

```sh
gh api -X PUT repos/{owner}/{repo}/environments/timer -F wait_timer=120
gh workflow run timer.yml
```

Without it the runs would start each other without end. The timer therefore stops with an error if the wait is shorter than an hour.
Changing the setting ends the run that is waiting, so start the timer again afterwards.

| To | Do |
| --- | --- |
| See it | Open *Timer* on the Actions page. One run is always waiting |
| Stop it | `gh workflow disable timer.yml`, then cancel the run that is waiting |
| Start it again | `gh workflow enable timer.yml`, then `gh workflow run timer.yml` |

If the timer stops by itself, for example because GitHub was down for more than three hours, the next daily run starts it again. That is
one use of the five scheduled starts, at 17:20, 18:50, 21:20, 23:50 and 02:20 UTC. The other is to make the forecast if the timer has not.

## When something goes wrong

Once tomorrow's forecast is on record and on the website, another start changes nothing. Until then the timer tries again every two
hours. What a run does depends on the time at which it begins, not on the time it was planned for:

| From (UTC) | If data are late | If there is still no forecast |
| --- | --- | --- |
| 17:20 | Waits for them | Stops quietly. A later run tries again |
| 18:50 | Goes ahead with at least 18 regions and leaves the late ones out | The same |
| 01:30 | The same | Opens an issue titled "Daily forecast failed", with a link to the run |

A run started by hand with *last_chance* ticked follows the last row at any hour. Any other fault, such as a model file that does not
match, opens that issue at once.

The timer starts nothing between 04:00 and 17:20 UTC. The day being forecast begins at midnight in the East, which is 05:00 UTC in
winter and 04:00 in summer. That is earlier than in the regions farther west, and nothing is written after it. A run that begins too late
only checks that the day was not missed. Every run uses the same hours of demand and the same weather forecast, so a later one has no
advantage.

A job that never starts cannot open an issue. The website therefore counts the missed days itself, by the date on which it is opened.

Weather requests go to one of the archive's two addresses. After a failure the job switches to the other.

The forecast step is stopped after 20 minutes; a normal run takes three. The limit is on the step, not only on the job, because
GitHub cancels a job that runs over, and a canceled job skips the step that opens the issue.

Hours that EIA's file lacks are taken from [another service of EIA's](data.md#when-eias-file-has-gaps). Each entry in the record counts them by
region, in the field `backup`. It also names the regions it left out and says why:

| Reason | Rule |
| --- | --- |
| `late` | More than three hours of its own yesterday have not arrived from either source, or fewer than half of its weather stations, by weight, have this morning's run |
| `faulty` | More than a tenth of the past week's readings are missing or were rejected by the cleaning rules. Nobody waits for these. On 2021 to 2026 the rule would have dropped 0.57% of region-days, whose error averaged 8.0% against 3.0% for the rest |
| `uncalibrated` | Fewer than 60 usable days in the past year, after a very long gap. It returns with the next model bundle |

Three missing hours are tolerated because they cost little. In a trial on nine days of 2026, they raised the average error from
3.10% to 3.16%, and eleven raised it to 3.54%.

| Message | Meaning | What to do |
| --- | --- | --- |
| `StaleInputsError: late` | Demand or weather has not arrived for the regions named | Nothing. If it lasts days, check EIA's [grid monitor](https://www.eia.gov/electricity/gridmonitor/) or the [weather archive](https://mesonet.agron.iastate.edu/mos/) |
| `StaleInputsError: too few regions` | More than four regions would be left out | The same |
| `EIA has not started 2027_Jan_Jun yet` | It is early January or July. EIA's other service fills in the new days for up to five weeks | Nothing |
| `no backup for EIA's file today` | EIA's other service is down or has changed. The job uses the file alone, which is enough on most days | Nothing for a day or two. If it lasts, see what the [grid monitor](https://www.eia.gov/electricity/gridmonitor/) page reads now, and change `SERVICE` in `eia930.py` |
| `EIA's two sources disagree` | In the regions named, too few hours are the same in both, so gaps stay open there | Compare a day in the file with the grid monitor. The units, the time stamps or a region's code may have changed |
| The `site` job fails | Usually EIA could not be reached a second time | The next start tries again if the website lacks the newest forecast. To hurry, or after the last one, run `site.yml` by hand. Until then the website keeps its last version, and the forecast is safe in the record |
| `needs a wait timer of 60 minutes or more` | The setting behind [the timer](#the-timer) is missing | Set it, then start the timer |
| `Too early for` a day | GitHub started last night's run after midnight | Nothing. If the next line is `There is no forecast for` a day, that day was missed |
| `has begun in the East` | The run went on past midnight | Nothing. That day was missed |
| `bundle.tar.gz: FAILED` | The release file is not the one `daily.yml` names | Do not bypass. Rebuild and re-release |
| `will not write` a day | That day already has a forecast | Nothing. The ledger refuses second versions by design |
| `does not follow the entry before it` | The ledger was edited | Restore the file from git history |

GitHub switches off scheduled workflows in a public repository after 60 days without activity, and does not say whether the
job's own commits count. The timer cannot start a workflow that is switched off. If forecasts stop with no failed run, choose *Enable
workflow* on the Actions page, or run `gh workflow enable daily.yml`. If a day has no forecast yet, start the job by hand with
*last_chance* ticked, any time before midnight Eastern.

A missed day stays missing. Never back-fill the ledger: its value is that every entry was made before the fact.

## Security

- The API reads files and holds no secrets. Its container runs without root, with a read-only file system and no
  Linux capabilities.
- Neural weights load with `weights_only=True`, so a tampered file cannot run code. The bundle must match the
  SHA-256 written in `daily.yml`.
- Workflows ask for the least permission each job needs. The forecast job can push and open issues; the site job can
  deploy Pages; the timer can start and cancel runs, and uses no code but its own and GitHub's; the rest only read. Third-party actions are pinned to commits.
- The `record` branch refuses force pushes and deletion. The hash chain shows a change to any entry that has another after
  it. It does not show a change to the newest entry, or that the newest was removed. The git history does, and the daily job
  checks it. This prints nothing if no commit ever changed or removed a forecast:

  ```sh
  git log --diff-filter=DMRT --name-status origin/record -- '2*'
  ```

  An owner could still lift the protection and rewrite the whole branch, and neither check would show it. Anyone relying on the
  record should keep a copy of a recent hash.
- SQL typed on the website runs in the visitor's own browser, on public data.
