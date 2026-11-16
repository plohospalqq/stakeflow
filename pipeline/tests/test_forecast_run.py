"""The forecast run without a database: replayed quarters, calibration and the manifest."""

from datetime import UTC, date, datetime

import numpy as np
import pytest

from stakeflow_pipeline.forecast import calibration, field_model, run
from stakeflow_pipeline.forecast.nowcast import OPEN_END, OwnershipPeriod
from stakeflow_pipeline.forecast.periods import Quarter, add_months, days_in_month, months_between
from stakeflow_pipeline.forecast.store import Inputs

FIRST = date(2021, 1, 1)
LATEST = date(2025, 6, 1)
GROUP = "aker-bp"


def make_inputs(noise: float = 0.04) -> Inputs:
    """Two steady fields held 50% by one group, with the group's observed volumes."""
    rng = np.random.default_rng(7)
    months = months_between(FIRST, LATEST)
    field_volumes: dict[int, dict[date, float]] = {}
    for field_id, rate in ((1, 20_000.0), (2, 8_000.0)):
        field_volumes[field_id] = {
            m: rate * days_in_month(m) * float(np.exp(rng.normal(0, noise))) for m in months
        }
    group = {m: 0.5 * sum(v[m] for v in field_volumes.values()) for m in months}
    return Inputs(
        latest_month=LATEST,
        field_volumes=field_volumes,
        group_volumes={GROUP: group},
        ownership=[OwnershipPeriod(f, GROUP, FIRST, OPEN_END, 50.0) for f in (1, 2)],
        focus_groups=[GROUP],
        ingestion_run_ids={"profiles": "run-1"},
    )


@pytest.fixture(scope="module")
def inputs() -> Inputs:
    return make_inputs()


@pytest.fixture(scope="module")
def calibrator(inputs: Inputs) -> run.RangeCalibrator:
    return run.RangeCalibrator(inputs, first=Quarter.parse("2023Q1"))


def test_a_backtest_only_sees_months_published_by_the_quarter_end(inputs, calibrator):
    quarter = Quarter.parse("2024Q1")
    raw = calibrator.backtest(quarter)
    # 69 days of lag: at the end of March the newest month surely out is December
    assert raw.data_through == date(2023, 12, 1)
    assert max(raw.series[1].months) == raw.data_through
    result = raw.results[GROUP]
    assert result.months_in_data == 0
    assert result.value_kboe_d == pytest.approx(
        run.attributed_kboe_d(inputs, GROUP, quarter), rel=0.1
    )
    assert calibrator.backtest(quarter) is raw  # replayed once, reused


def test_calibration_never_uses_a_quarter_whose_actual_was_not_known(calibrator):
    # Frozen with data through Dec 2023: 2023Q1-Q4 are known, 2024Q1 is not
    assert len(calibrator.scores(date(2023, 12, 1))) == 4
    assert len(calibrator.scores(date(2024, 2, 1))) == 4
    assert len(calibrator.scores(date(2024, 3, 1))) == 5
    assert calibrator.scores(add_months(date(2023, 3, 1), -1)) == []


def test_the_published_range_is_the_simulated_one_widened_and_says_by_how_much(inputs, calibrator):
    quarter = Quarter.parse("2025Q1")
    raw = calibrator.backtest(quarter)
    simulated = raw.results[GROUP]
    scores = [0.5] * 9 + [1.5, 2.0, 2.5]
    widen_by = calibration.factor(scores)
    assert widen_by > 1

    (prediction,) = run.predict_quarter(
        inputs,
        raw,
        scores,
        kind="backtest",
        as_of=quarter.end,
        predicted_at=datetime(2026, 11, 16, tzinfo=UTC),
    )
    assert prediction.value_kboe_d == simulated.value_kboe_d
    assert prediction.lo < simulated.lo < simulated.hi < prediction.hi
    lo, hi = calibration.widen(simulated.lo, simulated.value_kboe_d, simulated.hi, widen_by)
    assert (prediction.lo, prediction.hi) == (round(lo, 1), round(hi, 1))
    assert prediction.inputs["range_calibration"] == {"factor": round(widen_by, 4), "scores": 12}

    # Too little history to learn from: the range stays as simulated, and the row says so
    (plain,) = run.predict_quarter(
        inputs,
        raw,
        [],
        kind="backtest",
        as_of=quarter.end,
        predicted_at=datetime(2026, 11, 16, tzinfo=UTC),
    )
    assert (plain.lo, plain.hi) == (simulated.lo, simulated.hi)
    assert plain.inputs["range_calibration"] == {"factor": 1.0, "scores": 0}
    assert plain.input_hash != prediction.input_hash


def test_field_ranges_are_widened_by_a_factor_learned_one_holdout_earlier(inputs):
    series = run.field_series(inputs, inputs.latest_month)
    simulated = [bt for s in series.values() if (bt := field_model.backtest(s))]
    for_forecast, for_backtest = run.field_range_factors(inputs, simulated)
    assert for_forecast >= 1 and for_backtest >= 1

    # The forecast's factor is the 80th percentile of the newest holdout's own scores ...
    scores = [s for bt in simulated for s in bt.scores()]
    assert len(scores) == 24
    assert for_forecast == calibration.factor(scores)
    # ... so widening by it puts 80% of those months inside, give or take one month of 24
    inside = sum(s <= for_forecast for s in scores) / len(scores)
    assert inside == pytest.approx(0.8, abs=0.05)

    forecast = field_model.forecast(series[1], horizon=6)
    plain = run.forecast_rows("run", forecast)
    wide = run.forecast_rows("run", forecast, widen_by=1.5)
    for a, b in zip(plain, wide, strict=True):
        assert b["p50_oe_sm3"] == a["p50_oe_sm3"]
        assert (
            b["p10_oe_sm3"] < a["p10_oe_sm3"] < a["p50_oe_sm3"] < a["p90_oe_sm3"] < b["p90_oe_sm3"]
        )


def test_a_widened_backtest_keeps_its_centre_and_can_only_cover_more(inputs):
    series = run.field_series(inputs, inputs.latest_month)
    bt = field_model.backtest(series[1])
    assert bt is not None
    wide = bt.widened(1.6)
    assert np.array_equal(wide.p50, bt.p50) and np.array_equal(wide.actual, bt.actual)
    assert np.all(wide.p10 <= bt.p10) and np.all(wide.p90 >= bt.p90)
    assert wide.coverage_pct() >= bt.coverage_pct()
    assert bt.widened(1.0).coverage_pct() == bt.coverage_pct()


def test_stored_replays_are_reused_until_the_numbers_change(inputs, calibrator, monkeypatch):
    through = date(2024, 3, 1)
    scores = calibrator.scores(through)
    assert calibrator.fresh and calibrator.reused == 0

    def refit(*args, **kwargs):
        raise AssertionError("a stored replay must not be refitted")

    monkeypatch.setattr(run, "simulate_quarter", refit)
    again = run.RangeCalibrator(inputs, first=Quarter.parse("2023Q1"), stored=calibrator.fresh)
    assert again.scores(through) == scores
    assert again.reused == 5 and not again.fresh
    monkeypatch.undo()

    # A revised month changes the digest of every quarter that used it: those are refitted
    revised = make_inputs(noise=0.05)
    changed = run.RangeCalibrator(revised, first=Quarter.parse("2023Q1"), stored=calibrator.fresh)
    changed.backtest(Quarter.parse("2023Q1"))
    assert changed.reused == 0 and len(changed.fresh) == 1
