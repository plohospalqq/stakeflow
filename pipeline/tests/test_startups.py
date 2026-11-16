"""Start-up plans: what was public when, the planned ramp-up, and how it enters a forecast."""

from dataclasses import replace
from datetime import date

import numpy as np
import pytest

from stakeflow_pipeline.forecast import run, startups
from stakeflow_pipeline.forecast.field_model import FieldForecast, FieldSeries, Status
from stakeflow_pipeline.forecast.nowcast import OPEN_END, OwnershipPeriod
from stakeflow_pipeline.forecast.periods import Quarter, add_months, days_in_month, months_between
from stakeflow_pipeline.forecast.startups import SM3_PER_KBOE, StartupPlan
from stakeflow_pipeline.forecast.store import Inputs

DRAWS = 400
PLATEAU = 200.0 * SM3_PER_KBOE  # Sm³ o.e. per day


def plan(**over) -> StartupPlan:
    base = {
        "field_id": 7,
        "kind": "new_field",
        "announced_on": date(2024, 12, 10),
        "expected_start": date(2025, 2, 1),
        "started": False,
        "plateau_kboe_d": 200.0,
        "ramp_months": 4,
    }
    return StartupPlan(**(base | over))


def months_from(first: date, count: int) -> list[date]:
    return [add_months(first, k) for k in range(count)]


def flat_forecast(months: list[date], rate: float) -> FieldForecast:
    days = np.array([days_in_month(m) for m in months], dtype=float)
    return FieldForecast(7, Status.PLATEAU, months, np.full((DRAWS, len(months)), rate) * days)


def test_a_forecast_only_knows_plans_announced_by_its_freeze_date():
    first = plan()
    revised = plan(announced_on=date(2025, 3, 31), expected_start=date(2025, 3, 1), started=True)
    unrated = plan(field_id=8, plateau_kboe_d=None)
    rows = [revised, first, unrated]
    assert startups.plans_known(rows, date(2024, 12, 9)) == {}
    assert startups.plans_known(rows, date(2025, 3, 30)) == {7: first}
    assert startups.plans_known(rows, date(2025, 3, 31)) == {7: revised}
    # No plateau rate published: nothing to forecast with, whatever the date
    assert 8 not in startups.plans_known(rows, date(2026, 1, 1))


def test_a_confirmed_start_ramps_linearly_to_the_plateau():
    months = months_from(date(2025, 3, 1), 7)
    rates, at_data = startups.planned_rates(
        plan(expected_start=date(2025, 3, 1), started=True),
        None,
        date(2025, 3, 1),
        months,
        DRAWS,
    )
    middle = np.median(rates, axis=0)
    assert middle / PLATEAU == pytest.approx([0, 0.25, 0.5, 0.75, 1, 1, 1], abs=0.05)
    assert np.all(at_data == 0)
    # The plateau itself is uncertain: draws differ by about 20%
    assert np.std(np.log(rates[:, -1])) == pytest.approx(startups.PLATEAU_SIGMA, abs=0.03)


def test_an_unconfirmed_start_may_slip_but_production_in_the_data_settles_it():
    months = months_from(date(2025, 2, 1), 4)
    announced, _ = startups.planned_rates(plan(), None, date(2025, 1, 1), months, DRAWS)
    # Announced for February: some draws start then, some one or two months later
    started_by_march = (announced[:, 1] > 0).mean()
    assert 0.2 < started_by_march < 0.5
    assert (announced[:, 3] > 0).all()

    seen, _ = startups.planned_rates(plan(), date(2025, 2, 1), date(2025, 2, 1), months, DRAWS)
    assert (seen[:, 1] > 0).all()


def test_a_field_with_no_production_gets_its_forecast_from_the_plan():
    months = months_from(date(2025, 3, 1), 3)
    out = startups.apply_plans({7: plan(started=True)}, {}, {}, date(2025, 2, 1), months, DRAWS)
    assert out[7].months == months
    assert np.median(out[7].draws[:, -1]) == pytest.approx(PLATEAU * 0.75 * 31, rel=0.05)


def test_a_new_field_is_held_at_its_plan_until_its_data_take_over():
    first = date(2025, 3, 1)
    history = FieldSeries(7, months_from(first, 2), np.array([10.0, 3000.0]))
    months = months_from(date(2025, 5, 1), 3)
    low = flat_forecast(months, 0.1 * PLATEAU)
    out = startups.apply_plans({7: plan()}, {7: low}, {7: history}, date(2025, 4, 1), months, DRAWS)
    # May, June, July are months 2-4 of a 4-month ramp-up that the data date to March
    assert np.median(out[7].draws, axis=0) / np.median(low.draws, axis=0) == pytest.approx(
        [5.0, 7.5, 10.0], rel=0.05
    )
    assert np.all(out[7].draws >= low.draws)
    assert low.draws.max() < 0.11 * PLATEAU * 31  # the field's own forecast is not touched

    # Seven months in (ramp-up of 4 + 3 of grace) the plan steps aside
    old = replace(history, months=months_from(first, 8), oe_sm3=np.full(8, 3000.0))
    later = months_from(date(2025, 11, 1), 3)
    held = flat_forecast(later, 0.1 * PLATEAU)
    assert (
        startups.apply_plans({7: plan()}, {7: held}, {7: old}, date(2025, 10, 1), later, DRAWS)[7]
        is held
    )


def test_an_increment_adds_only_the_ramp_up_the_data_cannot_show_yet():
    balder = plan(kind="increment", expected_start=date(2025, 6, 1), started=True)
    months = months_from(date(2025, 9, 1), 3)
    base = flat_forecast(months, PLATEAU)
    # Data through August: half of the 4-month ramp-up is already in the field's own level
    out = startups.apply_plans({7: balder}, {7: base}, {}, date(2025, 8, 1), months, DRAWS)
    added = np.median(out[7].draws - base.draws, axis=0) / np.array([30, 31, 30])
    assert added / PLATEAU == pytest.approx([0.25, 0.5, 0.5], abs=0.05)
    # Once the data cover the whole ramp-up there is nothing left to add
    done = startups.apply_plans({7: balder}, {7: base}, {}, date(2025, 10, 1), months, DRAWS)
    assert np.allclose(done[7].draws, base.draws)


def test_the_nowcast_counts_a_planned_start_only_once_it_was_announced():
    months = months_between(date(2021, 1, 1), date(2025, 3, 1))
    volumes = {1: {m: 20_000.0 * days_in_month(m) for m in months}}
    group = "var-energi"
    inputs = Inputs(
        latest_month=months[-1],
        field_volumes=volumes,
        group_volumes={group: {m: 0.5 * v for m, v in volumes[1].items()}},
        ownership=[
            OwnershipPeriod(1, group, months[0], OPEN_END, 50.0),
            OwnershipPeriod(7, group, months[0], OPEN_END, 30.0),
        ],
        focus_groups=[group],
        ingestion_run_ids={},
        startups=[plan(announced_on=date(2025, 3, 31), started=True)],
    )
    quarter = Quarter.parse("2025Q2")
    before = run.simulate_quarter(inputs, quarter, months[-1], as_of=date(2025, 3, 30))
    after = run.simulate_quarter(inputs, quarter, months[-1], as_of=date(2025, 6, 30))
    gained = after.results[group].value_kboe_d - before.results[group].value_kboe_d
    # Started in February, 4 months to 200 kboe/d: April-June average 0.75 of it, 30% owned
    assert gained == pytest.approx(0.3 * 200.0 * 0.75, rel=0.08)

    manifest = run.input_manifest(
        "backtest",
        group,
        quarter,
        months[-1],
        inputs,
        after.series,
        after.shares[group],
        after.as_of,
    )
    bare = run.input_manifest(
        "backtest",
        group,
        quarter,
        months[-1],
        inputs,
        before.series,
        before.shares[group],
        before.as_of,
    )
    assert manifest["data_sha256"] != bare["data_sha256"]
