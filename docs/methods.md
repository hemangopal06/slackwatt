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

- **Energy budget.** It gives up at most a share $\rho$ of its energy: $\operatorname{mean}(L - x_t)/L \le \rho$.
- **Exceedance standard.** It breaks the limit in at most a share $v$ of hours:
  $\operatorname{mean}(\mathbb 1[x_t > \max(S_t, 0)]) \le v$.

Headroom is the largest $L$ that meets both. Each left-hand side can only rise with $L$, so bisection
finds it ([`headroom.py`](../src/slackwatt/headroom.py)); the tests check that property on random inputs. Each region and year is
solved by itself. Published totals add the loads over the 22 regions and average them over the years. The
defaults are $\rho = 0.5\%$ and $v = 0.1\%$, about 9 hours a year. With hindsight, $m_t = S_t$ and the
second term is met automatically.

$C_t$ is the highest demand from 2016 to 2026 in the same half of the year: April to October, or November to
March. Like the study it follows, this uses a record nobody knew at the time. It is the same for every arm.
[results.md](results.md) repeats the experiment with each year judged against the record as it stood that January.

## What the forecaster may know

The forecast for local day $T$ is issued on day $T-1$ at about 17:20 UTC.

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
median and the 95% quantile. Operators publish a single number, so theirs is run through the same rolling
calibration first. That corrects any steady bias and learns a 95% quantile from past misses. The arms then differ in
one thing at a time:

| Arm | Forecast | Margin scaled by |
| --- | --- | --- |
| `operator_margin` | The operator's | Its error record over the past year |
| `model_flat` | Slackwatt's median | Its error record over the past year |
| `model_margin` | Slackwatt's median | How unsure the model is about that hour |
| `combined_margin` | The average of the two | Its error record over the past year |

The first two show what a better forecast is worth. The second and third show what an hourly uncertainty estimate is worth.
The first and last show what an operator would gain by adding this forecast to its own.

$\lambda$ is chosen on earlier years as the value that gives the most headroom while meeting both terms, with the
finite-sample correction from conformal risk control, $(n R + 1)/(n+1) \le v$
([`policy.py`](../src/slackwatt/policy.py)). That theory assumes independent hours. Real breaches come in clusters, so
the correction is too small to be a guarantee. The breach rate that followed is reported next to the rate promised.

## Evaluation

- **Rolling origin.** Year $Y$ is forecast by models trained on days up to 29 December of $Y-1$. Training data start in
  January 2018. The first forecast year is 2020, which only supplies calibration history.
- **Design years and test years.** Choices were made on 2021 and 2022 and recorded in [decisions.md](decisions.md).
  2023 to 2026 were then scored. The cleaning rules are an exception: they were written while looking for reporting
  errors in the whole record, test years included, though never at a forecast's score.
- **Two measures of headroom.** *Headroom* is the largest load that would have met the terms in the test year, with
  $\lambda$ already fixed. *Commitment* also fixes the load beforehand, then reports how often the limit was broken and how
  much energy was given up. The second is what a real contract would feel like. For each test year, both $\lambda$ and the committed
  load come from all earlier years. The live forecast uses every year so far, so its terms differ from any row in the results.
- **Uncertainty.** The gain over operators is resampled by whole weeks, the same weeks in every region, because
  weather is shared. Forecast errors are compared region by region with a Diebold-Mariano test on daily mean absolute errors
  in MW, with Newey-West variance over seven lags. "Better" and "worse" counts are regions where that test exceeds 1.96. With
  squared errors, which weigh the largest misses more, the count against the published forecasts is 11 to 7 instead of 11 to 4.
- **Fair comparison.** Every arm is scored on the same hours. Hours where the operator's forecast is missing or a
  placeholder (outside 0.3 to 3 times recent demand) are dropped for all arms.

## Limits

- Peak demand is one constraint. Local lines and substations, spare generation, reserves, ramps and market rules also
  decide what can connect. None are modeled.
- Loads are hypothetical and added to one region at a time. A total in GW adds up 22 separate answers. It is not a load that
  could be connected everywhere at once.
- The historical demand has been revised since it was first published. The live forecast sees the first version.
- The operator forecasts are those filed with EIA. Operators may hold better ones. Theirs are issued at times we do
  not know, so they may have seen later information than ours.
- The operators' forecasts may not be public in time to use. EIA's bulk file, checked once at 01:36 UTC on 22 December 2026,
  held them only through the end of 21 December, eight hours after our forecast for the 22nd was due. EIA's other feeds were
  not checked. Read the arms that use them as what an operator could do.
- Station weights are rough, hand-set population shares.
- The test set contains one realization of four years of weather. A 1-in-20-year cold snap may not be in it.
