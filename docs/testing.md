# Testing

```sh
uv run pytest -n auto                          # 84 tests; no downloads needed
cd web && npm test                             # 14 unit tests of the browser code
npm run build && npm run e2e                   # 6 browser tests, each at desktop and phone size; needs `slackwatt export` first
uv run python scripts/mutate.py                # 27 deliberate bugs
uv run python scripts/benchmark.py             # needs the model bundle and the data
```

The first three run on every push, along with type checks, linting and a build of the container.

## What each kind of test is for

| Tests | The mistake they look for |
| --- | --- |
| [Leakage](../tests/test_leakage.py) | A feature that knows the future. Every value after the cut-off is corrupted, and no feature may change |
| [Solver](../tests/test_headroom.py), property-based | Wrong math on odd inputs. Random cases check that both terms rise with load and that no forecast beats hindsight |
| [Calibration](../tests/test_calibrate.py) | Ranges that are too narrow, or that learn from days not yet known |
| [Study](../tests/test_study.py) | An unfair experiment: margins that see the year being judged, placeholder values that inflate an operator's margin |
| [Whole study](../tests/test_report.py) | A broken path from forecasts to published numbers. It runs on a made-up grid where the right ranking is known |
| [Daily run](../tests/test_pipeline.py) | Train, package, forecast, record, score and export, end to end. Also late data, faulty data and an altered model file |
| [Parity](../tests/test_parity.py) | The Python and TypeScript solvers disagreeing |
| [Documents](../tests/test_docs.py) | A figure in the README that the study did not produce |
| [Browser](../web/e2e/site.spec.ts) | A page that does not work, an altered ledger that passes, accessibility faults (axe) or sideways scrolling |

## Would the tests notice?

`scripts/mutate.py` plants one plausible bug at a time in a copy of the code, such as a lag shortened by a day or a margin cut
in half, and checks that the named tests fail. All 27 are caught. An earlier round caught 25 of 26: no test checked that the
average of the two forecasts used both of them. One does now.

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

- Running the study three times on the same data gave byte-identical result tables.
- The first live forecast was made twice: on a Windows laptop at 03:21 UTC and by the daily job on GitHub's Linux machine at 03:47. Every
  hourly instruction was the same. Of 4,320 quantiles, 41 differed, by at most 0.21%. Changing the features in their seventh digit
  moves scattered values just as sharply, because a tree sends a value to one side of a split or the other.

## Security

- **Dependencies.** `pip-audit` and `npm audit`, run on 21 December 2026, reported one advisory. A crafted LightGBM model file can corrupt
  memory during SHAP prediction ([GHSA-fhjh-xqqj-cjf5](https://osv.dev/vulnerability/GHSA-fhjh-xqqj-cjf5)). No fixed version existed. This project loads only its
  own model file, checked against a pinned SHA-256, and never computes SHAP values.
- **Permissions and secrets.** See [operations.md](operations.md#security).

## Reviews

Two separate Claude sessions read the project before the results were known: one the statistics, one the website, workflows and
security. Their findings were fixed. These were in-project AI reviews. No outside person has reviewed this work.
