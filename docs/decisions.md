# Decisions

What was chosen, what else was considered, and the evidence. Model choices were made on 2021 and 2022 only and written
down before any forecast from 2023 onward was scored. The commit history shows the order. One choice outside the model came later:
[how to correct the operators' forecasts](#an-unfair-comparison-found-late).

## Model choices, from the design years

Errors are averaged over 22 regions for 2021 and 2022. The last three columns are the share of hindsight headroom kept in
2022, for three ways of using the same forecast. [`design.csv`](../results/design.csv) has the rest.

| Forecast | Calibration window, days | Mean error, % | Pinball loss, % | Inside 90% range, % | As it is, % | Flat margin, % | Hourly margin, % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Hong's vanilla regression | 365 | 4.88 | 1.177 | 89.6 | 37 | 25 | 23 |
| Boosted trees, weather removed | 365 | 4.92 | 1.206 | 90.6 | 32 | 23 | 23 |
| Boosted trees, operator history removed | 365 | 3.29 | 0.804 | 90.8 | 35 | 36 | 36 |
| Boosted trees | 365 | 3.07 | 0.749 | 90.9 | 38 | 40 | 37 |
| Neural network | 365 | 3.08 | 0.742 | 90.0 | 38 | 44 | 42 |
| Trees and network averaged (deployed) | 182 | 2.97 | 0.720 | 89.8 | 38 | 42 | 41 |
| Trees and network averaged (deployed) | 365 | 2.97 | 0.718 | 90.4 | 38 | 42 | 39 |
| Trees and network averaged (deployed) | 730 | 2.97 | 0.718 | 90.9 | 38 | 41 | 42 |

For comparison, the operators' own forecasts had a mean error of 4.00% as filed and 2.54% once [corrected](#an-unfair-comparison-found-late).
Corrected and with a tuned margin, they kept 49%. Their average with the deployed forecast kept 47%.

**Average the trees and the network.** Together they have the lowest pinball loss. Neither wins everywhere, and equal weights
leave nothing to tune.

**Calibrate on the last 365 days.** Half a year and two years were no better. A full year always contains the season being
forecast.

**Keep the weather and the operator's track record as inputs.** Without weather, the mean error of the trees rises from 3.07% to
4.92%. Without the operator's past forecasts and their errors, it rises to 3.29%.

**Scale the margin by the model's hourly uncertainty.** The evidence is weak. A flat margin kept slightly more
headroom in most rows. The gaps are small, and a single year is noisy: about 40% of its breaches fell in the five days of one
storm (Elliott, 22 to 26 December 2022). The hourly margin was kept because it is the 95% line a user sees on the chart. The
test years score both.

**Add an arm that averages the operator's forecast with ours.** On 2022 the average had a lower error than the operator's
corrected forecast in 16 of 22 regions, 13 of them by more than chance, and a higher one in 5 by more than chance. The arm was
added before the test years were scored.

**Look back by local days, not hours.** With fixed 24-hour steps, "a week ago" is off by an hour for a
week after each clock change. Counting local days fixes that. It made no measurable difference to accuracy: the mean error of either
model moved by about 0.01 points in either year. It stays because it is correct and removed a special case.

**Hand-set hyper-parameters.** They follow common defaults and were not searched. There is probably some accuracy left there.

**A pretrained model as a yardstick, not a member.** On every fifth day of 2022, [Chronos-2](https://huggingface.co/amazon/chronos-2) with
weather had 3.62% error, against 2.95% for our average. Averaging all three gave 2.87%
([`design_zero_shot.csv`](../results/design_zero_shot.csv)). That is a small gain, and it has costs. Its training data may include the test
years, which would spoil the held-out test, and it would add half a gigabyte to the daily job. It is worth trying next, judged on the
live record. A first trial on seven days had put the gain at 0.14 points. The longer sample came later and puts it at 0.09.

## An unfair comparison, found late

The first published version of this study said that Slackwatt beats the operators' own forecasts. That was mostly the way they are
filed. The mistake came to light soon after the site went live, while one hour in California was being traced by hand: the operator's
forecast was 19,093 MW and demand was 26,538 MW. Two things were wrong, and neither says much about how well operators forecast:

- PJM files its forecast an hour early.
- Much of the operators' error repeats at the same hour every day. Removing that part cuts the error of 16 of the 22 by more than a fifth. The
  other six hardly change. [data.md](data.md#what-operators-file) has examples.

The first version did remove an operator's average bias, but only one figure for all hours. An operator can remove the rest with
nothing but its own past data, so a fair comparison has to. These corrections were tried on 2021 and 2022, with PJM's hour already put right:

| Correction | Days | Operators' mean error, % | Slackwatt's, % | Average of both, % |
| --- | ---: | ---: | ---: | ---: |
| None, as filed |  | 4.00 | 2.96 | 2.98 |
| One for all hours | 28 | 2.75 | 2.98 | 2.48 |
| One for all hours | 365 | 2.82 | 2.96 | 2.50 |
| One per clock hour (chosen) | 28 | 2.54 | 3.01 | 2.40 |
| One per clock hour | 91 | 2.61 | 2.99 | 2.43 |
| One per clock hour | 365 | 2.69 | 2.96 | 2.45 |

[`design_operators.csv`](../results/design_operators.csv) has all eleven. The operators get the one that helps them most. It does not help
Slackwatt, so Slackwatt goes without.

The test years had already been scored when this was done, so it was not a blind choice. It counts against Slackwatt:

| On 2023 to 2026 | First version | Now |
| --- | ---: | ---: |
| Regions where Slackwatt's forecast is better, then worse, than the operator's by more than chance | 8 and 6 | 4 and 12 |
| Load that fits with the operators' forecasts, GW | 49.2 | 54.4 |
| Load that fits with Slackwatt's, GW | 51.4 | 51.4 |
| Load that fits with the average of both, GW | 50.7 | 55.1 |

Three cautions came up after the results were in, so none of them is a planned test:

- **The operators' new lead of 3.1 GW rests on a few grids.** PJM alone makes up 2.4 of it. Two others seem to [file late](methods.md#limits), and
  without those two it is 1.3 GW, which could be chance.
- **Chance could just explain the whole lead.** Its 95% interval is -0.2 to 6.4 GW. An earlier version of these pages gave 0.0 to 6.2 and
  called that beyond chance. It came from 1,000 random draws, too few for a call this close, so there are now 20,000.
- **What the average adds depends on ties.** On the earlier years, several margins often allow the same load. Always taking the smallest of
  them would put the average 1.0 GW ahead of the operators, and always the largest 0.4 GW behind, instead of 0.7 ahead. The rule was left as
  it was ([results.md](results.md#under-other-terms--of-hindsight-kept)).

## The experiment

**Weather as it was forecast.** Backtests often use weather observations, which assumes a perfect weather forecast. This one
uses the archive of National Weather Service station forecasts as issued. It limits the choice to station forecasts,
and 56 stations is few for regions as large as MISO.

**The strongest fair version of the operator's forecast.** Its steady error is removed hour by hour and it gets its own tuned
margin. Comparing a tuned model with a raw forecast would flatter the model, as [the first version did](#an-unfair-comparison-found-late).
Placeholder values are dropped first, so they neither count against the operator nor inflate its margin.

**The whole-period record as the limit.** This follows the published study, so the totals can be compared. Nobody knew that
record at the time, so [results.md](results.md) repeats the experiment with the record as it stood each January.

**Two ways to count headroom.** The largest load that would have met the terms is a generous measure, because it is picked
after the fact. The second measure fixes the load on earlier years and counts what happened next.

## Targets for the first 100 live days

Before the test years were scored, the project had [two questions](https://github.com/hemangopal06/slackwatt/blob/89ad398/README.md#the-problem) on record. What does it cost to act on a
forecast? About half of the headroom. Does Slackwatt do better than the forecasts operators already publish? Not once their steady errors are
removed. There were no pass marks, so nothing on this page claims to have met one.

The live record has five. I set them on 22 December 2026, with one forecast on record and no day scored. They stay as they are until the last
day, 31 March 2027, and [the site](https://hemangopal06.github.io/slackwatt/#record) shows where they stand.

| Target | Same days of the last four winters | I expect it to be |
| --- | --- | --- |
| 95 of 100 forecasts on record before their day begins | Nothing ran live | Met |
| 88 to 92% of hours with demand inside the 90% range | 90.2, 88.7, 88.6, 88.3% | Close |
| 3.0% error or less on the median grid | 2.6, 2.7, 2.7, 2.8% | Met |
| Loads over the limit in 0.1% of hours or less | 0.12, 0.28, 0.41, 0.44% | Missed |
| 0.5% or less of the loads' energy given up | 0.3, 0.6, 1.2, 2.1% | Missed |

The last two are the terms that the loads were sized for, so they belong here even though I expect to miss them. Each winter was tighter than
the one before. The live loads are smaller than those in the table (61 GW in total, against 73 to 89), but on the winters they were chosen
from, they would still have missed both in 2025 and 2026. [results.md](results.md#the-same-100-days-in-past-winters) has both sets.

Beating the operators is not on the list. Their corrected forecasts were closer in the test years, and the model has not changed since. The
site shows the two errors side by side.

## A second source for demand, added on 24 December 2026

The first missed day came early. On 23 December EIA's daily file stopped a day short, ten runs found no fresh demand, and there is no
forecast for the 24th. It counts as missed, and it will stay that way.

EIA's own grid monitor page shows the same figures from another service, which had the missing day. Since 24 December the daily job uses it for
hours that the file lacks, under [four rules](data.md#when-eias-file-has-gaps). I decided this before any live day was scored, and it went live
shortly after the first two scores came in. The model, the loads and the five targets are the same as before. What can change is which regions
get a forecast: one with old gaps in the file may come back sooner.

EIA does not document this service, and its documented one needs an account and a key. If the service changes or goes away, the job works
as it did before, without a backup.

## The system

| Decision | Why | Given up |
| --- | --- | --- |
| Polars and Parquet, no database server | 1.7 million rows fit in memory, and a rebuild takes seconds | Concurrent writes, which nothing here needs |
| A git branch as the ledger | Public, free, timestamped by a third party, and anyone can clone it | An owner can still rewrite it. The hash chain and the git history make that visible to anyone who kept a copy, not impossible |
| Model bundle as a release asset, pinned by SHA-256 | Large binaries stay out of git, and a swapped file is refused | A manual step to release a new model |
| Static site, solver in the browser | No server to run, secure or pay for, and the simulator answers instantly | The solver exists twice. Shared test cases keep the two equal |
| GitHub Actions runs the daily job, and [a timer](operations.md#the-timer) starts it | No account, server or secret beyond the repository. GitHub's own schedule cannot be relied on: on 22 December 2026 its 17:20 start came at 21:57, two hours after the forecast had been started by hand | The timer is a chain, in which each run starts the next. If it breaks, GitHub's five scheduled starts mend it, but hours late. An outside service would be simpler, and would need an account and a key to this repository |
| Stop when inputs are stale, and leave out a region whose feed is faulty | A gap in the record is honest. A forecast from old or broken data is not. The rule was added after a rehearsal, when EIA's December 2026 figures for Salt River Project swung between 1,000 and 4,900 MW | Some days and regions may be missing |
| An API in a container as well | Other programs can ask for an instruction for their own size of load | It is not hosted. You run it |
