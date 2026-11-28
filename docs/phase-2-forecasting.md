# Phase 2: field forecasts, quarterly nowcasts, the prediction log

Status: built 2026-11-09, revised 2026-11-16 (model `arps-1.2.1`, nowcast `nowcast-1.2.1`:
calibrated ranges for quarters and fields, fields in their first year held at their best recent
month, announced start-ups in the nowcast, the start-up watchlist). Scope follows
[`nowcast-feasibility.md`](nowcast-feasibility.md): companies publish quarterly production
12-14 days after quarter end, Sodir field data lands 40-69 days after month end, so a quarterly
prediction is **frozen at quarter end and scored against the company's trading update**.

## What runs

```
raw (Sodir) ─► dbt marts ─► forecast run (Python, ml.*) ─► dbt ml models (marts.fct_*) ─► API
                                   │
                                   └─► predictions/<YYYY>Q<n>/<company>.json (quarter end, CI)
```

| Step | Command | Writes |
|---|---|---|
| Marts | `dbt build --exclude tag:ml` | `marts.*` (as before) |
| Forecast run | `stakeflow-forecast [--quarter 2026Q4] [--backfill-from 2023Q1 \| --no-backfill]` | `ml.model_runs`, `ml.field_forecast`, `ml.field_model_card`, `ml.predictions` |
| API-facing models | `dbt build --select tag:ml` | `marts.fct_field_forecast`, `fct_field_model_card`, `fct_prediction_scores`, `fct_prediction_accuracy` |
| Public proof | `stakeflow-export-predictions --quarter 2026Q4 --out ../predictions` | canonical JSON per company |

In Dagster all of it is one job (`sodir_refresh`): the forecast run is the multi-asset
`ml/*` between the two dbt selections. Every run replays the quarters since 2020 to learn how
wide the range must be (see the nowcast below), and the backtests it stores come out of that
same replay. On the full Sodir history that is about 4 minutes the first time and about 30
seconds afterwards: each replay is stored in `ml.nowcast_replays` under a digest of the exact
numbers it used, and refitted only when those numbers or a model version change (a Sodir
revision of an old month refits the quarters that used it). `--calibrate-from 2025Q1` shortens
the replay on a fresh database where the numbers do not matter (CI).

All `ml` tables are **append-only, enforced by the database**: a trigger rejects UPDATE,
DELETE and TRUNCATE. `ml.field_forecast_latest` and `ml.field_model_card_latest` are views on
the newest run.

## Field model (`stakeflow_pipeline/forecast/field_model.py`)

Every field that produced in the last 24 months gets a forecast, because the company nowcast
needs all of them; only fields in an established decline get an Arps curve.

| Status | When | Forecast |
|---|---|---|
| `arps` | ≥ 12 months since the plateau ended | hyperbolic Arps from the plateau end |
| `plateau` | still within 10% of its 10-year peak | flat at the last 3 months |
| `ramp_up` | not declining yet, last 6 months > 1.1 × the 6 before | flat at the last 3 months |
| `too_short` | under 12 months of production | flat at the best of the last 3 months |
| `shut_down` | nothing produced in the last 3 months | zero, no points |

- **Decline start:** smoothed rate (5-month rolling median, so a single turnaround month
  vanishes), the highest point of the last 10 years, then the last month still within 10% of
  it. Ten years rather than the whole life, so a redevelopment (Sverdrup phase 2) restarts the
  decline instead of being fitted as noise on an old curve. 60- and 36-month look-backs were
  tested and were worse.
- **Arps fit** (`arps.py`): `q(t) = qi / (1 + b·Di·t)^(1/b)`, b in [0, 1.5] (exponential at
  b = 0, computed with `log1p` and the exact limit), fitted on log(rate) with a soft-L1 loss so
  outage months do not drag the curve down; three starting values of b, best one kept.
- **Seasonal factors:** one multiplicative factor per calendar month from the last 5 years
  (summer turnarounds, winter gas offtake), removed before fitting and re-applied after.
- **Level anchor:** the curve gives the shape, the median of the last 6 months the level.
- **80% range:** residual block bootstrap with refit (200 draws, 6-month blocks) plus a random
  level drift sized from the field's own history. Why bootstrap and not the Jacobian's
  parameter covariance: b and Di trade off strongly and often sit on a bound, where a Gaussian
  proposes negative b; refitting respects bounds and non-linearity, blocks keep the
  autocorrelation of monthly residuals. Seeded per field and data cut-off: same inputs, same
  numbers. p10 is the low case (statistical convention, not the reserves one).
- **Fields in their first year** are held at the best of their last 3 months, not the mean: a
  field that young is still ramping up, and the average of a climb is below where it stands.
  On the 78 NCS fields that started since 2000, forecasting the quarter ahead at months 1-11 of
  their life, the mean was 21% too low (volume-weighted error 31%), the best month 6% too low
  (27%). A typical ramp-up profile learned from the other start-ups was tried and did no
  better (27%). Their month-to-month noise is measured around a 3-month rolling median: around
  the plain median the "noise" was the ramp-up itself, and replaying it sent the forecast back
  down the ramp.
- **Calibrated range (`arps-1.2.0`, unchanged in 1.2.1):** on real fields the simulated range held 60-68% of
  held-out months, so the published p10 and p90 are widened the same way as the quarterly
  range below: every field-month of a 12-month holdout is scored in half-widths of its own
  range, and the range is scaled by the 80th percentile of the scores. The forecast uses the
  factor of the newest holdout (1.42 on data through Aug 2026); that holdout itself is judged
  with the factor of the holdout before it (1.48), which is what the model cards and the table
  below report. Tested that way on three consecutive holdouts (ending Aug 2024, 2025, 2026)
  the widened range held 76%, 84% and 81% of field-months. One factor for all fields and
  horizons: per horizon or per status did no better. The simulated draws, which the company
  nowcast sums, are not touched.
- **A field's first months (`arps-1.2.1`):** its first month is left out of the noise (it is
  almost always partial: the field starts mid-month), and below 4 full months there is no
  resampled noise at all, only the level drift. Before that, Ørn (7 Sm³ a day in August 2026,
  3,000 in September) had its start-up read as noise and was forecast at 80 times its rate,
  which lifted Aker BP's live Q4 2026 estimate from about 370 to 546 kboe/d on the public demo.
  A dbt test now stops any live estimate more than 35% from the company's latest complete
  quarter before it is published or frozen (`assert_live_nowcast_plausible`).
- **Backtest:** refit without the last 12 months, compare with what happened, next to the
  naive baseline (last 3 months held flat). Stored per field (model card) and overall
  (`ml.model_runs`).

What was tried and measured (five 12-month holdouts ending Dec 2024 to Aug 2026, ~95 fields
each; WAPE = volume-weighted absolute error):

| Variant | WAPE months 1-3 | WAPE months 1-12 | 80% range hit rate |
|---|---:|---:|---:|
| Naive: last 3 months flat | 12.9% | 15.5% | - |
| Arps, 10-year look-back, anchored | 13.2% | 15.7% | 56% |
| + seasonal factors | 12.1% | 15.1% | 54% |
| + estimator bootstrap and level drift (shipped) | 12.7% | 15.6% | 68-70% |

On synthetic fields that follow the model's assumptions the shipped range covers ~79% of
held-out months (test: `tests/test_field_model.py`). On real fields it covers ~70%: new wells,
tie-backs and restarts are not in any decline curve. Arps beats the naive baseline in the
months that matter for a quarterly nowcast (1-3) and ties it over 12 months; its bias is
negative (about -2%), because NCS fields decline more slowly than their own curves while
operators keep drilling.

## Quarterly nowcast (`nowcast.py`)

For a company group and quarter:

```
volume  = Σ observed months (Sodir, day-weighted shares, from the marts)
        + Σ forecast months Σ fields  field draw × group share that month
kboe/d  = volume × 6.2898 / days in quarter / 1000      (same as fct_quarterly_reconciliation)
```

- Shares for forecast months are day-weighted from the ownership rows **known at the freeze
  date**: a row that started later is ignored, a row that ended later is treated as open.
- Range as simulated: field draws summed draw by draw, i.e. **field errors assumed
  independent**. They are not (a gas plant outage, a start-up no decline curve can see), so
  this range is too narrow: on the 45 backtest quarters it held the published figure 73% of
  the time (62% before the first-year change above). Perfectly correlated draws would give a
  range almost four times as wide that holds nearly everything.
- **Announced start-ups** (`startups.py`, seed `field_startup_plans`): production that is
  announced but not in the data. Operators say in public when a field will start, at what
  plateau rate and how fast it ramps up; the seed keeps each such statement with its date and
  source, and a nowcast uses the newest one announced on or before its freeze date, so a
  backtest only knows what was public then. A new field is forecast at the larger of the model
  and `plateau x ramp`, until three months after the planned ramp-up, when its own data take
  over; a redevelopment of a producing field (kind `increment`: Balder X) adds only the part of
  the ramp-up the data cannot show yet. The ramp is linear from the start month over
  `ramp_months` (4 if not stated). Per draw the plateau is 20% uncertain and an unconfirmed
  start slips 0-2 months: assumptions, not estimates, because two start-ups do not make a
  distribution. A plan without a published plateau rate is only shown on the watchlist.
- **Calibrated range** (`calibration.py`): instead of tuning a correlation on a few dozen
  points, the simulated range is widened by what earlier quarters showed. Every quarter since
  2020Q1 is replayed as a backtest and scored in half-widths of its own range (log scale: 1.0
  = the actual landed on the bound). The factor is the 80th percentile of the scores of the
  quarters whose actuals were already in the data at the freeze date, never below 1, and both
  sides are scaled by it around an unchanged centre: `bound' = centre x (bound / centre)^factor`.
  A quarter with two months observed stays narrow, one that is all forecast gets wide, by the
  same factor. No look-ahead: a 2023Q1 backtest learns from 2020Q1-2022Q4 only (36 scores,
  factor 1.47); today's live quarter from 78 scores (factor 1.02: the largest misses were
  start-ups, and since `nowcast-1.2.0` the replays know the announced ones, see below). The factor and the number of scores are in every prediction's `inputs`, so the
  committed file says how its range was made. Fewer than 12 scores: the range stays as
  simulated.
- Not done, on purpose: moving the centre by the past median error. The model is about 3% low
  on average, but shifting by an expanding-window median left the error unchanged (4.6% against
  4.7% in the test replay), so the centre stays what the fields add up to.

## Prediction log (`ml.predictions`)

| Column | Meaning |
|---|---|
| `id` | uuid |
| `group_id`, `quarter_start` | which company and quarter |
| `predicted_at` | when it was computed (UTC, to the second, real clock: cannot be backdated) |
| `as_of` | the freeze date: run date for `live`, quarter end for `backtest` |
| `data_through` | newest Sodir month the model used |
| `months_in_data` | quarter months already in Sodir data (0-3) |
| `value_kboe_d`, `lo`, `hi` | prediction and 80% range, kboe/d |
| `model_version`, `kind` | `nowcast-1.0.0`; `live` or `backtest` |
| `input_hash` | sha256 of the canonical JSON in `inputs` |
| `prediction_hash` | sha256 of the canonical JSON of the row without `prediction_hash` and `inputs` |
| `inputs` | model versions, quarter, `data_through`, raw ingestion run ids, sha256 of the exact numbers used, `range_calibration` (factor, number of scored quarters behind it) |

Canonical JSON = sorted keys, no whitespace, UTF-8, values rounded before hashing. A revision
is a new row, and so is the replay of a past quarter by a new model version; scoring uses the
newest row per (company, quarter, kind). Older rows stay in the log (`/predictions?latest=false`).

### Live and backtest

- **live:** made with the data we had at that moment. Only for a quarter that has not ended
  (7 days' grace for a late scheduled run); `predicted_at` always comes from the real clock.
- **backtest:** replayed from today's data truncated to what would have been published at the
  quarter end. Months count as published only if they ended at least **69 days** before the
  quarter end (the longest field-level lag we measured), so backtests never see more than a
  real freeze could have.

**Limitation: one data vintage.** We keep raw snapshots only from November 2026 on, so
backtests use today's version of history. Sodir revises old months, and ownership records can
be corrected retroactively; both leak into backtests. They are labelled `backtest`, scored
separately and never mixed with `live` rows. As snapshots accumulate, `inputs.ingestion_run_ids`
lets later backtests run on the vintage that really existed.

### Scoring (`fct_prediction_scores`, `fct_prediction_accuracy`)

- **vs reported:** the company's trading update (`reported_quarterly_production` seed): error %,
  in range, and the naive baseline = the company's reported figure for the previous quarter.
- **vs Sodir-attributed:** once all three months are in Sodir's data. More quarters, and it
  separates forecasting skill from the ~1% equity-vs-entitlement gap between Sodir-attributed
  and reported volumes. Baseline = the previous quarter's attributed figure (known at the
  freeze date).

## Results (run of 2026-11-16, Sodir data through Aug 2026)

**Fields.** 103 fields produced in the last two years: 78 on an Arps curve, 9 on plateau,
3 ramping up and 6 too young (held flat), 7 shut down. 12-month backtest (Sep 2025 - Aug 2026
held out, 91 fields):

| | Model | Naive (last 3 months flat) |
|---|---:|---:|
| Volume-weighted error (WAPE) | **15.9%** | 17.7% |
| Bias (volume-weighted) | -4.0% | -3.2% |
| Median field MAPE | 31.4% | 29.3% |
| Fields where it wins | 45 of 91 | |
| Months inside the 80% range | **80.5%** (67.9% as simulated) | |

The mean field MAPE (71% for both) is not a useful headline: tiny fields such as Tune, where a
few hundred Sm³ either way is a 1,000% error, dominate it.

**Quarters, backtest** (frozen at each quarter end 2023Q1 - 2026Q3, data through the previous
quarter, 45 predictions; the reported figures are the 45 sourced quarters in the seed):

| Scored against | n | Model MAPE | Baseline MAPE | Bias | In 80% range |
|---|---:|---:|---:|---:|---:|
| Company-reported, all | 45 | **3.85%** | 5.44% | -2.1% | 89% (40 of 45) |
| Aker BP | 15 | 3.55% | 3.50% | -1.6% | 87% |
| Equinor (E&P Norway) | 15 | **2.82%** | 4.67% | -1.0% | 93% |
| Vår Energi | 15 | **5.18%** | 8.13% | -3.6% | 87% |
| Sodir-attributed, all | 42 | **3.26%** | 5.23% | -0.8% | 95% (40 of 42) |
| Aker BP | 14 | 3.69% | 3.54% | -1.1% | 100% |
| Equinor (NCS only) | 14 | **2.93%** | 4.69% | -1.2% | 93% |
| Vår Energi | 14 | **3.16%** | 7.44% | 0.0% | 93% |

Baseline = the figure for the quarter before (reported, or attributed), which exists for 14 of
each company's 15 quarters; on those the model's error against the reported figure is 2.78%
(Aker BP), 2.70% (Equinor) and 5.17% (Vår Energi), the numbers in the README.

What each change did, on the same 45 quarters:

| | Error vs reported | In range vs reported | Error vs attributed | In range vs attributed | Range width |
|---|---:|---:|---:|---:|---:|
| `nowcast-1.0.0` | 5.30% | 62% | 4.68% | 67% | 12.5% |
| + first-year fields at their best recent month | 4.60% | 73% | 3.94% | 76% | 12.2% |
| + calibrated range (`nowcast-1.1.0`) | 4.60% | 82% | 3.94% | 90% | 17.1% |
| + announced start-ups (`nowcast-1.2.0`) | 3.85% | 89% | 3.26% | 95% | 16.2% |
| + young-field fix (`nowcast-1.2.1`, shipped; Sodir data through Sep 2026) | **3.76%** | **89%** | **3.14%** | **93%** | 16.6% |

The start-up plans change four quarters, all of 2025: the ones where Johan Castberg and the
Balder redevelopment came on. Vår Energi, which holds 30% and 90% of them:

| Vår Energi | Reported | Without plans | With plans |
|---|---:|---:|---:|
| 2025Q2 | 288 | 256.7 (-10.9%) | 302.9 (+5.2%) |
| 2025Q3 | 370 | 293.5 (-20.7%) | 363.8 (-1.7%) |
| 2025Q4 | 397 | 363.4 (-8.5%) | 381.6 (-3.9%) |

Read this with care. Each row of the seed is what was public on its date, so no backtest sees
the future; but the seed has rows for these two start-ups because they were the known misses,
and no row for the smaller start-ups of 2020-2024. Two cases show the mechanism works, not how
well it will do on the next one: Castberg's real ramp-up was slower than announced (the plan
overshot 2025Q2), Balder's was faster. The range is now a little wide (89% against reported,
95% against Sodir-attributed), because the factor of the early backtests was learned on
quarters without plans; today's factor is 1.02. That number is only honest while the seed is
kept up: a start-up nobody entered is a miss the range no longer expects.

Aker BP gains nothing yet (no plan of its own had a published rate, and its error stays at the
level of "same as last quarter"); its start-ups are next year's, see the watchlist.

**Q3 2026, the latest quarter with trading updates in the seed:**

| | Frozen 30 Sep (data to Jun) | Reported | Error | Naive (Q2 reported) |
|---|---:|---:|---:|---:|
| Aker BP | 383.7 [359.0 - 404.8] | 374.3 | +2.5% | 383.6 (+2.5%) |
| Equinor (E&P Norway) | 1428.1 [1372.3 - 1482.9] | 1421 | +0.5% | 1415 (-0.4%) |
| Vår Energi | 364.2 [341.1 - 384.9] | 369 | -1.3% | 376 (+1.9%) |

Aker BP's Q3 estimate was closer under the old first-year rule (377.2, +0.8%): Symra had just
started, and holding it at its best month overshot this once. The rule is kept for what it does
across 78 start-ups, not for one quarter.

**Live, the open quarter (Q4 2026, made 2026-11-28, data through Sep 2026, 0 of 3 months in):**
Aker BP 376.1 [353.7 - 398.8], Vår Energi 366.1 [344.6 - 387.9], Equinor (NCS only)
1444.9 [1386.3 - 1487.3] kboe/d; with 81 scored quarters the range needs no widening any more
(factor 1.00). No plan with a published rate starts in this quarter. The quarter-end workflow
freezes the official one on 31 Dec; it was run once on a throwaway branch on 2026-11-16
(7 minutes, same numbers as the local run, hashes verify).

## Start-up watchlist (`marts.fct_field_startups`, `GET /startups`)

The fields behind the largest misses are known in advance, just not to a decline curve. Sodir's
field table says which fields are approved for production, and its status history says since
when; production says which ones have under a year behind them.

| Stage | Rule | In the nowcast |
|---|---|---|
| `approved` | status "Approved for production" and nothing produced in the last 12 months | not at all, until it produces |
| `ramping` | under 12 months of production (field model status `too_short`) | held at its best recent month |

"Nothing produced in the last 12 months" rather than "never produced", so old fields being
redeveloped count too (Vest Ekofisk, Albuskjell and Tommeliten Gamma, approved in May 2026).
On data through Aug 2026 the list has 11 approved fields (Fenris, and Hugin, Munin and Fulla
of the Yggdrasil area, all approved in June 2023, Aker BP holding 48-78% of each; Irpa;
Berling; Bestla) and 6 ramping ones (Verdande, Symra, Eirin, Alve Nord, Idun Nord, Ørn). The
API returns each with its current owners, and the company page lists the ones a company holds
next to its nowcast.

Sodir's tables carry no expected start date or volume; those are in press releases and PDO
documents. Where one has been found, the newest announcement from the seed
`field_startup_plans` is attached (`expectedStart`, with its date and source link): on
2026-11-16 Irpa (Q4 2026), Bestla (early 2027), and Fenris, Hugin, Munin and Fulla ("next
summer", Aker BP's Q3 2026 report). None of these has a published plateau rate in the sources
found, so they are listed but not forecast with. A redevelopment that restarts an existing,
producing field (Balder X on Balder) has no separate field in Sodir and cannot be listed; it can
still be in the seed, as an `increment`.

## Public proof

`.github/workflows/freeze-predictions.yml` runs at 23:00 Oslo time on the last day of each
quarter (and on demand): PostGIS service, live Sodir ingest, dbt, `stakeflow-forecast --quarter
<Q> --no-backfill`, dbt tests on the ml models, export, commit `predictions/<YYYY>Q<n>/*.json`.
The commit time is the public timestamp; the trading update comes 12-14 days later. A
re-run never silently replaces a committed prediction (`--force` / workflow input `force`).

Verify a file:

```bash
python -c "import hashlib, json, sys; d = json.load(open(sys.argv[1])); \
inputs = d.pop('inputs'); h = d.pop('prediction_hash'); \
c = lambda o: json.dumps(o, sort_keys=True, separators=(',', ':'), ensure_ascii=False); \
print(hashlib.sha256(c(inputs).encode()).hexdigest() == d['input_hash'], \
hashlib.sha256(c(d).encode()).hexdigest() == h)" predictions/2026Q4/aker-bp.json
```

## API

| Endpoint | Returns |
|---|---|
| `GET /fields/{id}/forecast` | `{fieldId, points[{month, p10, p50, p90, isActual}], model{…}, events[]}`; first point = last actual month; 404 if the field has no model card |
| `GET /nowcasts` | newest live prediction per focus company: value, lo, hi (kboe/d), madeAt, dataThrough, monthsInData, hash, inputHash, status, expectedReportOn, reportKind |
| `GET /predictions?company=&kind=&latest=` | the log with actual, errorPct, inRange, baseline, attributed actual and errors, hashes, kind |
| `GET /startups?company=` | the watchlist: `{fieldId, fieldName, stage, approvedOn, firstProductionMonth, monthsProducing, latestBoePerDay, factpageUrl, owners[{companyId, companyName, sharePct}]}`, approved fields first |

All read `marts` only, are read-only like the rest of the API, and answer 503 (not 500) before
the first forecast run.

## Known limitations and next steps

- The start-up seed is kept by hand and is as good as its upkeep. It needs a plateau rate for
  the 2027 start-ups (Fenris and the Yggdrasil fields, 48-88% Aker BP) before they can be in an
  estimate, and a new row whenever an operator moves a date. A plan nobody entered is a miss
  the calibrated range no longer expects.
- The ramp-up shape (linear), the slip (0-2 months) and the plateau uncertainty (20%) are
  assumptions; with more start-ups in the seed they could be measured.
- The range factor is one number for all three companies.
- One data vintage for backtests (see above).
