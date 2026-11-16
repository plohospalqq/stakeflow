"""Start-up plans in the quarterly nowcast: production that is announced but not in the data.

A decline model sees only what a field has produced. The largest nowcast misses came from what
it had not produced yet: Johan Castberg and the Balder redevelopment in 2025 (Var Energi's
quarters were 11% and 21% low). What operators say in public about such start-ups (expected
start, plateau rate, ramp-up time) is kept by hand in the seed `field_startup_plans`, one row
per announcement with its date and source; a nowcast uses the newest row announced on or
before its freeze date, so a backtest only knows what was public at the time.

A plan needs a plateau rate to be forecast with. Without one it is only shown on the watchlist.

    new field    month m = the larger of the model's forecast and plateau x ramp(m)
    increment    month m = the model's forecast + plateau x (ramp(m) - ramp(last data month))

where ramp goes linearly from 0 in the start month to 1 after `ramp_months` (4 if not stated).
A new field's plan is trusted over its data until three months after the planned ramp-up; after
that the data speak (the field model holds it at its best recent month, then fits a decline).
An increment adds only the part of the ramp-up the data cannot show yet, so it fades out by
itself.

Uncertainty per draw: a plateau that is 20% off (log-normal), and, while the start has not been
confirmed, a start 0-2 months later than announced. Starts slip: Castberg went from the fourth
quarter of 2024 to "January-February" to 31 March, and `expected_start` is already the last
month of the announced window. These are assumptions, not estimates: two start-ups do not make
a distribution. What they did in the backtest is in docs/phase-2-forecasting.md.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

import numpy as np

from stakeflow_pipeline.forecast.arps import FloatArray
from stakeflow_pipeline.forecast.field_model import FieldForecast, FieldSeries, Status
from stakeflow_pipeline.forecast.periods import days_in_month

Kind = Literal["new_field", "increment"]

DEFAULT_RAMP_MONTHS = 4
MAX_SLIP_MONTHS = 2
PLATEAU_SIGMA = 0.2
# How long after the planned ramp-up a new field's plan still outranks its own data
GRACE_MONTHS = 3
SM3_PER_KBOE = 1000 / 6.2898
SEED = 20261116


@dataclass(frozen=True)
class StartupPlan:
    """One row of the seed `field_startup_plans`, with the field resolved to its id."""

    field_id: int
    kind: Kind
    announced_on: date
    expected_start: date
    started: bool
    plateau_kboe_d: float | None
    ramp_months: int | None

    @property
    def ramp(self) -> int:
        return self.ramp_months or DEFAULT_RAMP_MONTHS

    def manifest(self) -> dict[str, object]:
        """What a prediction's input hash commits to."""
        return {
            "field_id": self.field_id,
            "kind": self.kind,
            "announced_on": self.announced_on.isoformat(),
            "expected_start": self.expected_start.isoformat(),
            "started": self.started,
            "plateau_kboe_d": self.plateau_kboe_d,
            "ramp_months": self.ramp_months,
        }


def plans_known(plans: Iterable[StartupPlan], as_of: date) -> dict[int, StartupPlan]:
    """Per field, the newest plan with a plateau rate that was public on `as_of`."""
    known: dict[int, StartupPlan] = {}
    for plan in sorted(plans, key=lambda p: p.announced_on):
        if plan.announced_on <= as_of and plan.plateau_kboe_d:
            known[plan.field_id] = plan
    return known


def _months_since(start: date, month: date) -> int:
    return (month.year - start.year) * 12 + month.month - start.month


def planned_rates(
    plan: StartupPlan,
    first_production: date | None,
    data_through: date,
    months: list[date],
    draws: int,
) -> tuple[FloatArray, FloatArray]:
    """Per draw: the planned rate in each of `months`, and in the last data month (Sm³/day).

    Shapes (draws, months) and (draws,). The start is the month the data show production from,
    else the month the operator confirmed, else the announced month plus a slip of 0-2 months.
    """
    rng = np.random.default_rng([SEED, plan.field_id, data_through.toordinal()])
    plateau = (plan.plateau_kboe_d or 0.0) * SM3_PER_KBOE
    level = plateau * np.exp(rng.normal(0.0, PLATEAU_SIGMA, size=draws))
    slip = rng.integers(0, MAX_SLIP_MONTHS + 1, size=draws)
    if plan.kind == "new_field" and first_production is not None:
        start, slip = first_production, np.zeros(draws, dtype=int)
    elif plan.started:
        start, slip = plan.expected_start, np.zeros(draws, dtype=int)
    else:
        start = plan.expected_start

    def rate(month: date) -> FloatArray:
        ramp = np.clip((_months_since(start, month) - slip) / plan.ramp, 0.0, 1.0)
        return level * ramp

    return np.column_stack([rate(m) for m in months]), rate(data_through)


def _expired(plan: StartupPlan, first_production: date | None, data_through: date) -> bool:
    """A new field that has been producing long enough for its own data to take over."""
    if plan.kind != "new_field" or first_production is None:
        return False
    return _months_since(first_production, data_through) >= plan.ramp + GRACE_MONTHS


def apply_plans(
    plans: Mapping[int, StartupPlan],
    forecasts: Mapping[int, FieldForecast],
    series: Mapping[int, FieldSeries],
    data_through: date,
    months: list[date],
    draws: int,
) -> dict[int, FieldForecast]:
    """`forecasts` with the plans worked in: for the nowcast only, never the published field
    forecast. A field that has no forecast because it has not produced gets one from its plan.
    """
    result = dict(forecasts)
    for field_id, plan in plans.items():
        history = series.get(field_id)
        first_production = history.months[0] if history else None
        if _expired(plan, first_production, data_through):
            continue
        forecast = result.get(field_id)
        horizon = forecast.months if forecast else months
        if not horizon:
            continue
        planned, at_data = planned_rates(plan, first_production, data_through, horizon, draws)
        days = np.array([days_in_month(m) for m in horizon], dtype=float)
        if plan.kind == "increment":
            if forecast is None:
                continue
            added = np.clip(planned - at_data[:, None], 0.0, None) * days
            result[field_id] = replace(forecast, draws=forecast.draws + added)
        elif forecast is None:
            result[field_id] = FieldForecast(field_id, Status.TOO_SHORT, horizon, planned * days)
        else:
            result[field_id] = replace(forecast, draws=np.maximum(forecast.draws, planned * days))
    return result
