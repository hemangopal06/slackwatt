# The record

Forecasts issued by [Slackwatt](https://github.com/hemangopal06/slackwatt), one file per day, each committed before the
day it describes. A scheduled job writes here. Nobody edits it by hand.

Each file holds the hash of the file before it. To check the whole chain:

```sh
git clone https://github.com/hemangopal06/slackwatt && cd slackwatt
git worktree add record record
uv run slackwatt verify
```

| Field | Meaning |
| --- | --- |
| `target_day` | The local day being forecast, in each region's own time zone |
| `issued_at` | When the forecast was made, UTC |
| `model` | The model bundle that made it |
| `regions.*.q05, q50, q95` | Demand forecast for each hour, MW |
| `regions.*.limit` | Record demand for the season, MW |
| `regions.*.load`, `draw` | The hypothetical flexible load, and how much of it may run each hour, MW |
| `regions.*.raw` | All nine quantiles before calibration, kept so later calibration can learn from them |
| `left_out` | Regions with no forecast that day, because their demand data was late or faulty |
| `prev`, `hash` | The links of the chain |
