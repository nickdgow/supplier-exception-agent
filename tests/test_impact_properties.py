"""Properties of the impact logic (PRD §5b) that must hold for any supply position.

The hand-calculated cases in test_impact.py check answers we worked out; these check rules, on
hundreds of generated positions, so they find cases nobody thought to write down. Inputs come
from a generator, not from whoever wrote the code, so they don't share its blind spots.

Monotonicity is stated in parts short, not units: a later delivery can move a shortage from a
build that uses 1 part per unit to one that uses 10, so units at risk can fall while parts short
rise. Severity and the shortfall both follow parts.
"""

import math
import os
from datetime import date, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from app.enums import Severity
from app.impact.netting import (
    Delivery,
    Demand,
    OpenLine,
    PartPosition,
    assess_impact,
)

SIM = date(2027, 2, 10)
HORIZON = 84

# Deterministic in CI (same examples every run, so a failure is never a fluke); exploratory locally.
settings.register_profile("ci", derandomize=True, max_examples=300, deadline=None)
settings.register_profile("dev", max_examples=300, deadline=None)
settings.load_profile("ci" if os.environ.get("CI") else "dev")


@st.composite
def positions(draw, min_lines: int = 0) -> PartPosition:
    on_hand = draw(st.integers(0, 500))
    lines = []
    for i in range(draw(st.integers(min_lines, 4))):
        qty = draw(st.integers(1, 600))
        lines.append(
            OpenLine(
                po_line_id=i + 1,
                qty=qty,
                qty_received=draw(st.integers(0, qty - 1)),
                promised_date=SIM + timedelta(days=draw(st.integers(-20, 100))),
            )
        )
    demands = [
        Demand(
            build_id=j + 1,
            start_date=SIM + timedelta(days=draw(st.integers(0, 100))),
            build_qty=draw(st.integers(1, 50)),
            qty_per=draw(st.integers(1, 10)),
        )
        for j in range(draw(st.integers(0, 5)))
    ]
    return PartPosition(
        single_source=draw(st.booleans()),
        on_hand=on_hand,
        allocated=draw(st.integers(0, on_hand)),
        open_lines=tuple(lines),
        demands=tuple(demands),
    )


def impact(position: PartPosition, changes=None):
    return assess_impact(position, sim_date=SIM, changes=changes)


def parts_short(result) -> int:
    return sum(b.parts_short for b in result.builds)


def remaining(line: OpenLine) -> int:
    return line.qty - line.qty_received


# --- Every result is internally consistent ---------------------------------------------------


@given(positions())
def test_each_builds_shortage_is_bounded_and_counted_in_whole_units(position):
    qty_per = {dm.build_id: dm.qty_per for dm in position.demands}
    build_qty = {dm.build_id: dm.build_qty for dm in position.demands}

    for b in impact(position).builds:
        assert 0 <= b.parts_short <= b.parts_required
        assert b.units_at_risk == math.ceil(b.parts_short / qty_per[b.build_id])
        assert b.units_at_risk <= build_qty[b.build_id]


@given(positions())
def test_severity_is_high_exactly_when_some_build_is_short(position):
    result = impact(position)

    assert (result.severity == Severity.HIGH) == any(b.parts_short for b in result.builds)


@given(positions())
def test_severity_is_none_exactly_when_no_build_falls_in_the_horizon(position):
    in_horizon = [
        dm for dm in position.demands if SIM <= dm.start_date <= SIM + timedelta(days=HORIZON)
    ]

    assert (impact(position).severity == Severity.NONE) == (not in_horizon)


@given(positions())
def test_parts_short_equals_the_worst_cumulative_gap(position):
    # Earliest-build-first allocation is optimal: nothing short could have been covered by
    # assigning supply differently, so the total short is the largest gap between cumulative
    # demand and cumulative supply on any need-by date.
    result = impact(position)
    worst_gap = max((gap for _, gap in result.shortfall_by_date), default=0)

    assert parts_short(result) == worst_gap
    assert (result.shortfall_start is None) == (parts_short(result) == 0)


# --- More supply never hurts; less supply never helps ----------------------------------------


@given(positions(), st.integers(1, 300))
def test_more_stock_never_increases_the_shortage(position, extra):
    more = PartPosition(
        position.single_source,
        position.on_hand + extra,
        position.allocated,
        position.open_lines,
        position.demands,
    )

    assert parts_short(impact(more)) <= parts_short(impact(position))


@given(positions(), st.data())
def test_stock_allocated_elsewhere_is_not_available(position, data):
    more_allocated = data.draw(st.integers(position.allocated, position.on_hand))
    tighter = PartPosition(
        position.single_source,
        position.on_hand,
        more_allocated,
        position.open_lines,
        position.demands,
    )
    freed = PartPosition(
        position.single_source,
        position.on_hand - position.allocated,
        0,
        position.open_lines,
        position.demands,
    )

    assert parts_short(impact(tighter)) >= parts_short(impact(position))
    assert impact(freed) == impact(position)  # only on_hand minus allocated counts


@given(positions(min_lines=1), st.data())
def test_a_later_delivery_never_reduces_the_shortage(position, data):
    line = data.draw(st.sampled_from(position.open_lines))
    later = line.promised_date + timedelta(days=data.draw(st.integers(1, 60)))

    slipped = impact(position, {line.po_line_id: [Delivery(later, remaining(line))]})

    assert parts_short(slipped) >= parts_short(impact(position))


@given(positions(min_lines=1), st.data())
def test_a_cancelled_delivery_never_reduces_the_shortage(position, data):
    line = data.draw(st.sampled_from(position.open_lines))

    assert parts_short(impact(position, {line.po_line_id: []})) >= parts_short(impact(position))


# --- Restating the same supply changes nothing -----------------------------------------------


@given(positions(min_lines=1), st.data())
def test_restating_the_original_promise_changes_nothing(position, data):
    line = data.draw(st.sampled_from(position.open_lines))
    same = {line.po_line_id: [Delivery(line.promised_date, remaining(line))]}

    assert impact(position, same) == impact(position)


@given(positions(min_lines=1), st.data())
def test_splitting_a_delivery_on_the_same_day_changes_nothing(position, data):
    line = data.draw(st.sampled_from(position.open_lines))
    qty = remaining(line)
    first = data.draw(st.integers(0, qty))
    split = [Delivery(line.promised_date, first), Delivery(line.promised_date, qty - first)]

    assert impact(position, {line.po_line_id: split}) == impact(position)


@given(positions(), st.integers(1, 50), st.integers(1, 10), st.integers(HORIZON + 1, 200))
def test_a_build_beyond_the_horizon_changes_nothing(position, qty, qty_per, days_out):
    beyond = Demand(99, SIM + timedelta(days=days_out), qty, qty_per)
    extended = PartPosition(
        position.single_source,
        position.on_hand,
        position.allocated,
        position.open_lines,
        (*position.demands, beyond),
    )

    assert impact(extended) == impact(position)
