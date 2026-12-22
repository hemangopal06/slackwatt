# Model card

| | |
| --- | --- |
| Name | Slackwatt day-ahead demand ensemble, release `model-2026-12` |
| Task | Hourly electricity demand for the next local day in 22 US balancing authorities, as nine quantiles from 1% to 99% |
| Method | Average of LightGBM quantile regression (nine boosters, 500 rounds each) and a residual neural network with region and hour embeddings, then rolling conformal calibration |
| Training data | EIA Form 930 demand and archived National Weather Service station forecasts, January 2018 to December 2026, 1.7 million region-hours |
| Size | 19 MB to download, 35 MB unpacked, including a year of its own past forecasts for calibration |
| License | MIT |

## Use it for

- Research and teaching on load forecasting, calibration and flexible demand.
- Seeing which US grids look tight tomorrow, and how sure a public-data forecast can be about it.

## Do not use it for

- Operating a grid, or deciding whether a site may connect. It knows one constraint of many.
- Trading. The forecast is public and is made from public inputs.
- Regions, horizons or hours it was not trained on.

## How well it does

On 2023 to 2026, forecast by models trained only on earlier years:

| | Slackwatt | Operators, as filed | Operators, corrected | Average of Slackwatt and corrected |
| --- | ---: | ---: | ---: | ---: |
| Mean absolute percentage error, median region | 2.76% | 3.40% | 2.79% | 2.51% |
| Same, mean over regions | 3.06% | 4.88% | 2.78% | 2.58% |
| Regions where Slackwatt is better by more than chance | | 11 of 22 | 4 of 22 | |
| Regions where Slackwatt is worse by more than chance | | 4 of 22 | 12 of 22 | |
| Outcomes inside the 90% range (target 90%) | 89.8% | not published | not published | |

"Corrected" means without the error that repeats at the same hour every day. [methods.md](methods.md#from-forecast-to-instruction)
explains how. PJM's forecast, filed an hour early, is moved to the right hour in both columns. If you can get your operator's own forecast
in time, use it, or the average of both. [results.md](results.md) has every region and year.

## Where it goes wrong

- **Extreme peaks.** The highest hours of a year are usually under-forecast. Hours picked because demand turned out high will
  always look that way to some degree, but the calibration tables show how much.
- **Rare storms.** In Winter Storm Elliott, on 24 December 2022, half the regions had an hour forecast more than 10% too low. The
  operators' corrected forecasts missed by that much in four. A storm is when a forecast matters most.
- **Holidays observed on another day.** The calendar knows only a holiday's own date. The two worst days since 2021 were 5 July 2021
  and 26 December 2022, both Mondays standing in for a Sunday holiday. [results.md](results.md#its-worst-days) lists the worst ten.
- **Large regions.** Six weather stations stand for all of MISO, from Minnesota to Louisiana, and four for SPP.
- **Changed or faulty reporting.** If an operator changes what it counts as demand, the forecast is wrong until the last 28
  days reflect it. A region whose recent readings are largely missing or rejected gets no forecast.

## Keeping it current

The daily run recalibrates the ranges against the last 365 days. It does not retrain the models. Retrain at least once a
year, or sooner if the live error stays above the backtest's for a month. The steps are in [operations.md](operations.md).
