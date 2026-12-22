# Data

| Source | What | License and access |
| --- | --- | --- |
| [EIA Form 930](https://www.eia.gov/electricity/gridmonitor/about) | Hourly demand and each operator's own day-ahead demand forecast, 2016 onwards | US government work, public domain, no key |
| [Iowa Environmental Mesonet, MOS archive](https://mesonet.agron.iastate.edu/mos/) | National Weather Service GFS MOS station forecasts, as issued, 2018 onwards | Free; requests are made one at a time to be fair to a university service, and go to the owner's [second address](https://mesonet.agron.iastate.edu/onsite/news.phtml?id=1488) when the first fails |

`slackwatt ingest` rebuilds everything from these two sources. It takes about an hour, nearly all of it the
weather archive.

## Regions

The 22 balancing authorities studied by Norris et al. (2025): seven organized markets, eight utilities in the
Southeast and seven in the West. Each has a time zone and between one and seven weather stations with rough population
weights, in [`regions.py`](../src/slackwatt/regions.py). The weights were set by hand before any model was fitted and
never tuned.

Hours are stamped by their **start**, in UTC. EIA stamps them by their end. "Local day" means the region's own
clock, so a day has 23 or 25 hours when the clocks change.

## Cleaning

A headroom estimate is set by the highest few hours, which is exactly where a reporting error does the most damage. One
faulty PJM reading of 224,345 MW would raise that region's limit by more than a third. Each hour gets one flag:

| Flag | Rule |
| --- | --- |
| `missing`, `nonpositive` | No value, or not above zero |
| `level` | Outside 0.5 to 2 times the same hour's median over the surrounding 10 days each way |
| `spike` | More than 20% from the median of the surrounding five hours |
| `burst` | Up to 12 hours that jump more than 15% away from the usual daily shape and jump back |
| `stuck` | Six or more identical readings in a row |

Gaps of up to three hours are interpolated. Longer ones stay empty and are never scored. All 46 rejected readings near
or above a regional record were checked by eye and look like errors. Texas in February 2021, a genuine extreme, passes
untouched.

**Check against published work.** With this cleaning, hindsight headroom for 2016-2024 comes within 2% of the
totals in Norris et al. (2025). The table is at the end of [results.md](results.md). The burst rule was added on its own
merits. It moved the totals from slightly above the published ones to slightly below.

## What operators file

The forecasts that operators file with EIA carry errors that say little about how well they forecast. Leaving them in would make
any other forecast look better than it is, so [`operators.py`](../src/slackwatt/operators.py) removes them before a comparison:

- **PJM files an hour early.** In every year since 2019, its forecast fits its demand best when moved one hour later. On
  2023-2026 that cuts its error from 3.5% to 2.4%. The demand is the column to trust: on the ten peak days PJM lists for
  [2023](https://pjm.com/-/media/planning/res-adeq/load-forecast/summer-2023-peaks-and-5cps.ashx) and
  [2024](https://pjm.com/-/media/planning/res-adeq/load-forecast/summer-2024-peaks-and-5cps.ashx), EIA's demand is highest in the
  very hour PJM names.
- **Some errors repeat every day.** In 2026 the forecast filed for California was typically 26% below demand between 10 am and 3 pm,
  but only 3% below between midnight and 5 am. In 2020 it was within 1% at both times. The 2026 forecasts of Arizona Public Service,
  Public Service Company of Colorado and PacifiCorp East also drift by more than 10 points over a typical day. I found no published
  explanation.
- **Placeholders.** Values outside 0.3 to 3 times recent demand are not forecasts, and those hours are dropped.

The model's own inputs use the filings as they are. It learns from an operator's past errors, whatever caused them.

## The feature table

One row per region and hour of the target day, 1.7 million rows. The inputs are the calendar; temperature, dew
point, wind, cloud and degree hours, with recent averages; demand from two to 28 days earlier at the same local hour, and the operator's past forecasts and errors.
[methods.md](methods.md) gives the exact cut-off for each.
