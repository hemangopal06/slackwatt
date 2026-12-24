# Methods

## The question

A constant new load of $L$ megawatts joins a grid whose demand $D_t$ must stay under a limit $C_t$. The
slack in hour $t$ is $S_t = C_t - D_t$. If the load can step aside, how large can $L$ be?

[Norris et al. (2025)](https://nicholasinstitute.duke.edu/publications/rethinking-load-growth) answered
this for 22 US balancing authorities with hindsight: the load knows $S_t$ exactly. In life it must decide the
day before. [Zhang (2026)](https://zenodo.org/records/24801946) formalized the version without hindsight, studied
it on Australian data, and ran a short US check on 14 regions using the forecasts that grid operators
publish. This project asks the next question for the US: **how much of the hindsight figure can a
forecaster built only from public data recover, and does it beat the forecasts operators already publish?**

## Headroom

The day before, the load is told it may draw up to $m_t$, so it draws $x_t = \min(L, \max(m_t, 0))$.
Two terms bind it:

- **Energy budget.** It gives up at most a share $\rho$ of its energy: $\mathrm{mean}(L - x_t)/L \le \rho$.
- **Exceedance standard.** It breaks the limit in at most a share $v$ of hours:
  $\mathrm{mean}(\mathbb 1[x_t > \max(S_t, 0)]) \le v$.

Headroom is the largest $L$ that meets both. Each left-hand side can only rise with $L$, so bisection
finds it ([`headroom.py`](../src/slackwatt/headroom.py)); the tests check that property on random inputs. Each region and year is
solved by itself. Published totals add the loads over the 22 regions and average them over the years. The
defaults are $\rho = 0.5\%$ and $v = 0.1\%$, about 9 hours a year. With hindsight, $m_t = S_t$ and the
second term is met automatically.

$C_t$ is the highest demand from 2016 to 2026 in the same half of the year: April to October, or November to
March. Like the study it follows, this uses a record nobody knew at the time. It is the same for every arm.
[results.md](results.md) repeats the experiment with each year judged against the record as it stood that January.

## What the forecaster may know

The forecast for local day $T$ is issued on day $T-1$, usually between 17:20 and 19:30 UTC. If it comes later that day, it still uses the
same hours of demand and the same weather run.

| Input | Latest value used |
| --- | --- |
| Demand | the hour before $T-1$, 00:00 local |
| National Weather Service station forecasts | the 12:00 UTC run on $T-1$ |
| The operator's own day-ahead forecast | hours before $T$, 00:00 local, so never the day being forecast |

[`test_leakage.py`](../tests/test_leakage.py) corrupts every value after these cut-offs and checks that no
feature changes. Features that look back count local days, not hours: "two days ago" is the same clock hour on $T-2$. That
keeps them before the cut-off on 25-hour days and in step with people's routines when the clocks change. Weather comes from
an archive of forecasts *as issued*. A backtest that uses observed weather is assuming a perfect weather forecast.

One leak remains and is small. Cleaning uses medians centered on each hour, so the backtest's idea of which
readings were faulty draws on a few later days. Repeating the cleaning with data cut off at the issue time, for 60
random days, gave a different answer for 0.044% of the hours in the week before: a reading kept in one case and dropped
in the other, or changed by more than 1%.

## Forecasters

All models learn demand divided by its mean over the last 28 known days, so that one model serves regions fifty
times apart in size. Each predicts nine quantiles from 1% to 99%.

- **Boosted trees** (LightGBM), one ensemble per quantile, shared across regions.
- **Neural network**: a residual network with learned region and hour embeddings. It outputs the median and
  positive gaps, so its quantiles cannot cross.
- **Deployed forecast**: the average of the two, quantile by quantile.
- **Reference**: Tao Hong's "vanilla" regression from the load-forecasting competitions, a cubic in temperature
  that varies by hour and month.

Both main models minimize the pinball loss, $\max(q\,e, (q-1)\,e)$ with $e = y - \hat y_q$, whose minimizer is the
$q$-th quantile.

## Calibration

A 95% quantile is a claim. For every quantile $q$ we score the last 365 known days by
$r_i = (y_i - \hat y_{q,i})/w_i$, where $w_i$ is the width of the 5-95% range for that hour. We then shift tomorrow's
quantile by $w_t$ times the $\lceil (n+1)q \rceil$-th smallest score. This is split conformal prediction with a
moving window ([`calibrate.py`](../src/slackwatt/calibrate.py)). The textbook guarantee needs exchangeable data,
which demand is not, so coverage is measured and reported, not assumed.

## From forecast to instruction

The load is told $m_t = C_t - (\hat y_{50,t} + \lambda\, s_t)$. $s_t$ is the gap between the
median and the 95% quantile.

Operators publish a single number, and many are off by about the same share at the same hour every day. So theirs is
prepared in two steps ([`operators.py`](../src/slackwatt/operators.py)):

1. **Remove the steady error.** The forecast for day $T$ is multiplied by the median of demand divided by forecast at the
   same clock hour, over 28 calendar days. Ratios outside 1/3 to 3 are ignored. The 28 days end with the latest day up to $T-2$ that has
   a ratio itself and at least 14 in its window. PJM's forecast is first moved one hour later, because it is
   [filed an hour early](data.md#what-operators-file).
2. **Give it a range.** The same rolling calibration as ours learns a median and a 95% quantile from its past misses.

The arms then differ in one thing at a time:

| Arm | Forecast | Margin scaled by |
| --- | --- | --- |
| `operator_margin` | The operator's, corrected | Its error record over the past year |
| `model_flat` | Slackwatt's median | Its error record over the past year |
| `model_margin` | Slackwatt's median | How unsure the model is about that hour |
| `combined_margin` | The average of the two | Its error record over the past year |

The first two show whose forecast is worth more. The second and third show what an hourly uncertainty estimate is worth.
The first and last show what an operator would gain by adding this forecast to its own. Two more arms, `operator_point` and
`model_point`, act on each forecast as published, with no correction or margin.

$\lambda$ is chosen on earlier years as the value that gives the most headroom while meeting both terms, with the
finite-sample correction from conformal risk control, $(n R + 1)/(n+1) \le v$
([`policy.py`](../src/slackwatt/policy.py)). That theory assumes independent hours. Real breaches come in clusters, so
the correction is too small to be a guarantee. The breach rate that followed is reported next to the rate promised.

### Details, for rebuilding the numbers

Two files are enough to compute every arm from scratch. The [website's file](../web/public/data/backtest.parquet) has the test
years, and [`backtest_2020_2022.parquet`](../results/backtest_2020_2022.parquet) has the years before, with the same columns.

- **Columns.** `q05`, `q50` and `q95` are Slackwatt's calibrated forecast. `operator` is the operator's, with PJM's already moved by
  its hour, and `operator_unbiased` is that after step 1. `limit` is $C_t$. `day` and `hour` are local. The files hold whole megawatts.
  The study itself rounds nothing.
- **Hours.** Only rows where `compared` is true and `operator_unbiased` exists take part, in every step below. 2020 only supplies history.
- **Step 2.** Take the relative errors, demand divided by forecast minus 1, of all hours in the 365 days up to $T-2$. There must be at least
  1,440 of them. The median for day $T$ is the forecast times 1 plus the $\lceil (n+1)/2 \rceil$-th smallest, and the 95% quantile
  is the forecast times 1 plus the $\lceil 0.95(n+1) \rceil$-th smallest.
- **Who goes through step 2.** `operator_margin` starts from `operator_unbiased` and `model_flat` from `q50`. `combined_margin` starts from the
  average of the two medians that come out, and goes through the step once more, with that average's own errors. `model_margin` skips it,
  because `q50` and `q95` are calibrated already.
- **Scale.** $s_t$ is at least 1 MW.
- **Choice of $\lambda$.** For each region and test year $Y$, the values 0, 0.1, ... 3 and then 3.25, 3.5, ... 8 are tried on all hours from 2021
  to $Y-1$ together. The load set in advance is the headroom on those same hours at the chosen value. The finite-sample correction applies only
  here. A test year is judged by $v$ itself.
- **Ties.** Often several values allow the same load on the earlier years, because one and the same hour limits them all. The search is precise
  to 1 MW and lets smaller differences decide between them, so a rebuild may pick another one.
  [results.md](results.md#under-other-terms--of-hindsight-kept) shows what changes if the smallest or the largest is always taken.
- **Arms without a margin.** Their load set in advance is the headroom on the same earlier hours, by $v$ itself.

## Evaluation

- **Rolling origin.** Year $Y$ is forecast by models trained on days up to 29 December of $Y-1$. Training data start in
  January 2018. The first forecast year is 2020, which only supplies calibration history.
- **Design years and test years.** Choices were made on 2021 and 2022 and recorded in [decisions.md](decisions.md).
  2023 to 2026 were then scored. The cleaning rules are an exception: they were written while looking for reporting
  errors in the whole record, test years included, though never at a forecast's score. The correction of the operators'
  forecasts is another. It was chosen on 2021 and 2022, but only after the test years had been scored.
  [decisions.md](decisions.md#an-unfair-comparison-found-late) shows the results before and after it.
- **Two measures of headroom.** *Headroom* is the largest load that would have met the terms in the test year, with
  $\lambda$ already fixed. *Commitment* also fixes the load beforehand, then reports how often the limit was broken and how
  much energy was given up. The second is what a real contract would feel like. For each test year, both $\lambda$ and the committed
  load come from all earlier years. The live forecast uses every year so far, so its terms differ from any row in the results.
- **Uncertainty.** The difference in headroom from the operators is resampled by whole weeks, the same weeks in every region,
  because weather is shared. In each of 20,000 draws, every year is put together from 53 picks among its 53 weeks, with replacement and
  separately for each year. A week is the day of the year (1 January is day 1) divided by 7, rounded down. A pick without data adds nothing.
  $\lambda$ stays fixed. The interval runs from the 2.5th to the 97.5th percentile of the
  total. Forecast errors are compared region by region with a Diebold-Mariano test on daily mean absolute
  errors in MW, with Newey-West variance over seven lags. "Better" and "worse" counts are regions where that test exceeds 1.96.
  With squared errors, which weigh the largest misses more, Slackwatt is better on 4 regions and worse on 9 against the
  corrected forecasts, instead of 4 and 12.
- **Fair comparison.** Every arm is scored on the same hours. Hours where the operator's forecast is missing or a
  placeholder (outside 0.3 to 3 times recent demand) are dropped for all arms. Slackwatt goes without the hourly correction,
  because on the design years it did not help.

## Limits

- Peak demand is one constraint. Local lines and substations, spare generation, reserves, ramps and market rules also
  decide what can connect. None are modeled.
- Loads are hypothetical and added to one region at a time. A total in GW adds up 22 separate answers. It is not a load that
  could be connected everywhere at once.
- The historical demand has been revised since it was first published. The live forecast sees the first version.
- The operator forecasts are those filed with EIA. Operators may hold better ones. We do not know when they are issued, so
  they may have seen later information than ours. Two look as if they had. If both forecasts were made the day before, the same
  weather would surprise both. So take the tenth of days when Slackwatt's average error over the day was largest. 20 operators were off in
  the same direction, by at least a quarter as much. Southern Company was off by a tenth as much, and ISO New England not at all. This
  was noticed, and the line drawn between the two groups, after the results were in.
  Without those two, the count against the corrected forecasts is 4 to 10, and the operators' lead in headroom is small enough
  to be chance ([results.md](results.md#headroom-by-arm)).
- The operators' forecasts may not be public in time to use. EIA's bulk file, checked once at 01:36 UTC on 22 December 2026,
  held them only through the end of 21 December, eight hours after our forecast for the 22nd was due. EIA's
  [other service](data.md#when-eias-file-has-gaps), checked once at 05:08 UTC on 24 December, held them through the end of the 23rd, when the 24th had
  already begun in the East. Read the arms that use them as what an operator could do.
- Station weights are rough, hand-set population shares.
- The test set contains one realization of four years of weather. A 1-in-20-year cold snap may not be in it.
