# Testing

```sh
uv run pytest -n auto                          # 154 tests; no downloads needed
cd web && npm test                             # 25 unit tests of the browser code
npm run build && npm run e2e                   # 14 browser tests, each at desktop and phone size; needs `slackwatt export` first
uv run scripts/recheck.py                      # headline numbers again, from the public data only
uv run python scripts/mutate.py                # 90 deliberate bugs in the Python code and the daily job
uv run python scripts/mutate_web.py            # 37 in the website; needs what the browser tests need
uv run python scripts/benchmark.py             # needs the model bundle and the data
```

Set `SITE=https://hemangopal06.github.io/slackwatt/` to point the browser tests at the live site instead.

The first three run on every push, along with type checks, linting and a build of the container. There the browser tests also run in the
engine of Firefox, at desktop size, and in Safari's, as an iPhone.

## What each kind of test is for

| Tests | The mistake they look for |
| --- | --- |
| [Leakage](../tests/test_leakage.py) | A feature that knows the future. Every value after the cut-off is corrupted, and no feature may change |
| [Solver](../tests/test_headroom.py), property-based | Wrong math on odd inputs. Random cases check that both terms rise with load and that no forecast beats hindsight |
| [Calibration](../tests/test_calibrate.py) | Ranges that are too narrow, or that learn from days not yet known |
| [Study](../tests/test_study.py) | An unfair experiment: margins that see the year being judged, placeholder values that inflate an operator's margin |
| [Operators](../tests/test_operators.py) | An opponent made weaker than it is: a forecast left an hour off, or an error that repeats every day held against it |
| [Whole study](../tests/test_report.py) | A broken path from forecasts to published numbers. It runs on a made-up grid where the right ranking is known |
| [Daily run](../tests/test_pipeline.py) | Train, package, forecast, record, score and export, end to end. Also late data, faulty data, a source that is down and an altered model file |
| [Timer and daily job](../tests/test_schedule.py) | A start before the data are there or after the day has begun, a day that goes missing without an alarm, or a timer that stops or never pauses. The shell text of the workflows is run as it is, with a fixed clock |
| [Gaps](../tests/test_gaps.py) | A backup source that overrides EIA's file, adds hours not known yet, or is trusted when its clock or units are off. The [daily run](../tests/test_pipeline.py) also checks that with it, a file one day short gives the model the same demand as a whole one |
| [Targets](../tests/test_trial.py) | A target changed after its results began to arrive, a late forecast that counts as on time, or a figure that differs from the one worked out by hand |
| [Parity](../tests/test_parity.py) | The Python and TypeScript solvers disagreeing |
| [Documents](../tests/test_docs.py) | A finding in the README, the methods, the decisions or the model card that does not match the study, or a formula or chart that GitHub cannot draw |
| [Browser](../web/e2e/site.spec.ts) | A page that does not work, an altered ledger that passes, a missed day that is not counted, accessibility faults (axe) or sideways scrolling. Also a chart that never appears, a readout that names the wrong hour or day, and movement shown to people who asked for less of it |

## Does someone else get the same numbers?

[`recheck.py`](../scripts/recheck.py) recomputes 81 headline figures from the two published data files: the load in every arm, the loads set in
advance, forecast errors, counts of better and worse grids, the intervals, and the past winters behind the live targets. It uses nothing
from the package. The one thing it takes from the results is each margin, and it checks that no other margin would have allowed even 0.5%
more load on the earlier years. It fails if a figure cannot be reproduced.

Three Claude sessions other than the one that wrote the project did this first, each with its own code:

1. **The test years.** The first had the methods page and the test years' data, but not the project's code. It got every headline number that
   those files allowed at the time.
2. **The operators' correction,** which was made after that. The second got the same errors, the same counts and the same two operators that seem
   to file late. This was a weaker check, because it fitted the 28 days to the published values and read one definition in the code. It also
   pointed out that the operators' lead in headroom rests on three grids.
3. **Everything, blind.** The third had only the methods page, with the results taken out, and both data files. It wrote its own exact solver,
   calibration, choice of margins and bootstrap. 347 of its 352 margins were the published ones. The other five were ties, which is how
   [that issue](results.md#under-other-terms--of-hindsight-kept) was found. Of the loads with the same margin or none, 609 of 611 were within 1%.
   Its interval for the operators' lead also included zero.

The published files are rounded to whole megawatts. That moves an hour across the limit in the two loads that differ, by 1% and 4%.

The sessions also questioned the wording of findings, and the README and the website were corrected.

## Would the tests notice?

`scripts/mutate.py` plants one plausible bug at a time in a copy of the code, such as a lag shortened by a day or a margin cut
in half, and checks that the named tests fail. Of the 90, 12 are in the workflows of the daily job. All are caught. Three were not at first, and each showed which test was
missing or too weak. For example, nothing checked that the average of the two forecasts used both of them.

One browser test had the same weakness. It compared the width of the page with that of the window, to catch sideways scrolling. On a phone the
window grows with the page, so the test could not fail there, and on narrow screens an opened table of hours did push the page wider. It showed
when the fault was put back on purpose and the test still passed. It now compares with the width of the layout, at two phone sizes.

`scripts/mutate_web.py` does the same to the website, since its charts began to move. Its 37 bugs range from a calendar that never appears to
a readout one hour off. All are caught now. Four got past the tests at least once, because a test was too kind: it tapped the board but never
slid a finger over it, it looked at a drawing before the page had time to change it, its tallest window was not tall enough, or it turned the
phone at a moment when the page would have noticed anyway.

## Does the alarm work?

Nobody watches the daily job, so its bad days were rehearsed on GitHub on 22 December 2026:

| What was done | What happened |
| --- | --- |
| On a test branch, the forecast step was given less time than it needs | The run failed and opened [an issue](https://github.com/hemangopal06/slackwatt/issues/1) |
| A last-chance run was started before any of the day's weather forecasts existed | The run failed and added a comment to the open issue |
| An ordinary run was started at the same time of day | It reported that inputs were late, issued nothing and raised no alarm |
| A run was started when that day's forecast was already out | It changed nothing |

The time limit used to sit on the whole job. GitHub cancels a job that goes over its limit, and the step that raises the alarm
with it, so the limit is now on the step.

The rehearsals missed one case, and it came up the same day. The two scheduled runs did not start. A run that never starts cannot raise
an alarm, and the website would have gone on saying that no day was missed, because it counted only when the job rebuilt it. The forecast
for the 23rd was started by hand, nine hours before that day began. GitHub's 17:20 run did come in the end, at 21:57. The website now
counts the days when it is opened, and the job has [a timer of its own](operations.md#the-timer). That was rehearsed as well, with
[copies on a test branch](https://github.com/hemangopal06/slackwatt/actions?query=branch%3Atest%2Ftimer):

| What was done | What happened |
| --- | --- |
| A copy ran with a wait of one minute | Ten runs followed each other, each started by the one before, 70 to 86 seconds apart |
| The wait was removed | GitHub ended the run that was waiting. A new one said what was missing and stopped, without starting another |
| Two copies were started at once | The second stood in line, and was canceled when the first started its successor. One chain was left |
| A copy looked for a page that does not exist | It started the daily job. That found the forecast on record, changed nothing, saw that no timer was running, and started the real one |
| The timer was switched off and on with the commands in the manual | Both worked. GitHub refuses to start a workflow that is switched off |

GitHub's machines also showed a mistake that the tests on a laptop had missed. Their `date` command ignores a short name for the time zone,
so in the evening the timer would have asked for the wrong day. The tests now use the `date` of the machine they run on.

Both had their first real case within two days. On 23 December EIA's file [stopped a day short](data.md#when-eias-file-has-gaps). Ten runs found
no fresh demand, the first one after 01:30 UTC opened [an issue](https://github.com/hemangopal06/slackwatt/issues/2), and the website
counted the missed day. On 24 December the file was whole. The timer started the daily job at 18:23 UTC, and the forecast for the 25th was on
record at 18:26.

The backup source that came out of this was rehearsed with the daily job's own command, on the real data of 24 December. None of these forecasts
was published:

| What was done | What happened |
| --- | --- |
| The file was used as it was | 21 regions, as in the forecast published that day. In 19 of them, every hourly median was within 0.1% of the published one. The other two have old gaps, which the service filled. They moved by up to 2.3% and 5.6% |
| The last day was cut from the file | The same 21 regions, within 0.1% of the forecast made with the whole file. The exception was one region, by up to 1.6%, where the operator had revised its own forecast since the morning |
| The same, with the service switched off | The job reported late data and issued nothing, as on 23 December |
| The data were cut to what the file held on 23 December | 21 regions. With this source, the missed day would have had a forecast |

## Speed

Measured by `scripts/benchmark.py` on 21 December 2026 on a laptop (Intel Core Ultra 9 285H, Windows 11, Python 3.12), after
one warm-up call. The API rows call the application in the same process, so they leave out the network.

| What | Median, ms | 95th percentile, ms | Runs |
| --- | ---: | ---: | ---: |
| Headroom solver, 4 years of hours | 0.7 | 0.9 | 200 |
| `GET /v1/outlook/MISO` | 3.5 | 4.4 | 300 |
| `POST /v1/simulate` | 4.5 | 6.3 | 200 |
| One day's forecast, 22 regions, calibrated | 1,471 | 1,511 | 10 |

## Reproducibility

- Running the study four times on the same data gave identical result tables.
- The first live forecast was made twice: on a Windows laptop at 03:21 UTC and by the daily job on GitHub's Linux machine at 03:47. Every
  hourly instruction was the same. Of 4,320 quantiles, 41 differed, by at most 0.21%. Changing the features in their seventh digit
  moves scattered values just as sharply, because a tree sends a value to one side of a split or the other.
- Two runs on one computer can differ in the same way, by up to 0.6% on 24 December 2026. The weather of a region is a weighted sum over its
  stations, and the seventh digit depends on the order of the additions. With those sums held fixed, a file one day short plus the backup source
  gave the same 4,752 quantiles as the whole file.

## Security

- **Dependencies.** `pip-audit` and `npm audit`, run on 21 December 2026, reported one advisory. A crafted LightGBM model file can corrupt
  memory during SHAP prediction ([GHSA-fhjh-xqqj-cjf5](https://osv.dev/vulnerability/GHSA-fhjh-xqqj-cjf5)). No fixed version existed. This project loads only its
  own model file, checked against a pinned SHA-256, and never computes SHAP values.
- **Permissions and secrets.** See [operations.md](operations.md#security).

## Reviews

Separate Claude sessions read the project in two rounds. Before the results were known, one read the statistics and one the
website, workflows and security. Once it was live, one recomputed the results (above) and one read the code, the daily job and
the website. Every defect they found was checked against the code and fixed. The second round found the worst ones, all in the
daily job:

- On 1 January it would have stopped. For a file it has not started, EIA sends a web page with status 200, and the job read that
  page as data.
- One weather station that did not answer would have stopped the forecasts for all 22 grids.
- So would one grid coming back after most of a year without data.

Each now has a test, and `mutate.py` shows that the test fails without the fix.

None of these reviews noticed the biggest mistake, an [unfair comparison](decisions.md#an-unfair-comparison-found-late) with the grid
operators' forecasts. Following a single hour from the raw files to the published instruction did.

These were in-project AI reviews. No outside person has reviewed this work.
