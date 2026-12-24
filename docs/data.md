# Data

| Source | What | License and access |
| --- | --- | --- |
| [EIA Form 930](https://www.eia.gov/electricity/gridmonitor/about) | Hourly demand and each operator's own day-ahead demand forecast, 2016 onwards | US government work, public domain, no key |
| The data service behind EIA's [grid monitor](https://www.eia.gov/electricity/gridmonitor/) | The same figures. Only the daily job uses it, for [hours that EIA's file lacks](#when-eias-file-has-gaps) | The same, but EIA does not document it |
| [Iowa Environmental Mesonet, MOS archive](https://mesonet.agron.iastate.edu/mos/) | National Weather Service GFS MOS station forecasts, as issued, 2018 onwards | Free; requests are made one at a time to be fair to a university service, and go to the owner's [second address](https://mesonet.agron.iastate.edu/onsite/news.phtml?id=1488) when the first fails |

`slackwatt ingest` rebuilds everything from EIA's files and the weather archive. It takes about an hour, nearly all of it the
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

## When EIA's file has gaps

EIA's file for the current half-year usually comes out around 15:45 UTC, with demand through yesterday. On 23 December 2026 it stopped a
day short in every region, and no forecast could be made for the 24th. Gaps in single regions can stay for weeks: the file of 24 December
still lacked Santee Cooper's demand from 4 to 15 December, and four days in the same month for Public Service Company of Colorado.

Since 24 December the daily job takes such hours from the data service that EIA's own grid monitor page reads. From October to 21 December
2026 the service had every hour that the file had. Of those 42,991 hours, 98.7% were the same and 99.3% within 2%. Four rules keep it a backup:

- **The file comes first.** The service never replaces a value.
- **A day counts only once it is final.** The service shows each hour soon after it ends, and operators correct it until the next morning.
  Shortly before midnight in the East, only 80% of its hours for 23 December were within 2% of the final figures. The next day at 18:25 UTC, every
  hour from 18 to 23 December was the same as in the file. So yesterday's demand is used from 11 am Eastern on.
- **The two must agree.** A region's gaps are filled only if at least 80% of the hours that both have in the past five weeks are within 2%, and
  they share at least a week. In that autumn, the true series agreed on at least 88% in every region, and a series shifted by an hour on 71% at most.
- **It is on record.** Filled hours go through the same cleaning, and the same rules decide whether a region is left out. The field `backup`
  of each forecast counts the hours of the past 28 days, by region, that came this way.

The operators' forecasts for today, which the model also uses, are filled in the same way. An operator may revise its forecast during the day.
The service then has the newest version, and the file the one from the morning.

Scores follow the same rules. They are worked out anew every day, so a value that EIA's file gets later takes over. The study and the
model's training use the files alone.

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
