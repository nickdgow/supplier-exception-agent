"""Hand-calculated build-impact cases (PRD §5b). Expected values are worked out by hand.

Calendar used below (2027): sim_date Wed 2/10. Mondays: 2/1 2/8 2/15 2/22 3/1 3/8 3/15
3/22 3/29 4/5 4/12. Need-by = build start - 5 working days (Mon-Fri). Buffer = working days
after the covering delivery, up to and including need-by. Horizon: 84 days -> Wed 5/5.
"""

from datetime import date

import pytest

from app.enums import Severity
from app.impact import (
    BuildImpact,
    Delivery,
    Demand,
    OpenLine,
    PartPosition,
    assess_impact,
)

SIM = date(2027, 2, 10)


def d(month: int, day: int) -> date:
    return date(2027, month, day)


def position(*, on_hand=0, allocated=0, lines=(), demands=(), single_source=False):
    return PartPosition(
        single_source=single_source,
        on_hand=on_hand,
        allocated=allocated,
        open_lines=tuple(lines),
        demands=tuple(demands),
    )


def test_no_build_uses_part_is_none_even_if_single_source():
    pos = position(
        on_hand=100, lines=[OpenLine(1, 50, 0, d(2, 22))], demands=[], single_source=True
    )
    r = assess_impact(pos, sim_date=SIM)
    assert r.severity == Severity.NONE
    assert r.shortfall_start is None
    assert r.builds == ()
    assert r.units_at_risk == 0


def test_covered_from_stock_is_low():
    # available = 500 - 100 = 400 >= 40 x 2 = 80. Start Mon 3/15 -> need-by Mon 3/8.
    pos = position(on_hand=500, allocated=100, demands=[Demand(1, d(3, 15), 40, 2)])
    r = assess_impact(pos, sim_date=SIM)
    assert r.severity == Severity.LOW
    assert r.builds == (BuildImpact(1, d(3, 15), d(3, 8), 80, 0, 0, None),)


# The PRD §5 demo: 300 pcs of PN 4410-B on PO 10233 line 2 slip from 2/21 to 3/14.
# Stock 300 - 20 allocated = 280. March build starts Tue 3/9: 40 units x 10 = 400 parts,
# needed by Tue 3/2 (5 working days back, across a weekend).
DEMO = position(
    on_hand=300,
    allocated=20,
    lines=[OpenLine(2, 500, 200, d(2, 21))],  # 300 remaining
    demands=[Demand(7, d(3, 9), 40, 10)],
)


def test_prd_demo_delay_puts_12_units_at_risk_from_3_2():
    # By 3/2 only the 280 in stock has arrived: short 120 parts = 12 units.
    r = assess_impact(DEMO, sim_date=SIM, changes={2: [Delivery(d(3, 14), 300)]})
    assert r.severity == Severity.HIGH
    assert r.shortfall_start == d(3, 2)
    assert r.shortfall_by_date == ((d(3, 2), 120),)
    assert r.units_at_risk == 12
    assert r.builds == (BuildImpact(7, d(3, 9), d(3, 2), 400, 120, 12, None),)


def test_prd_demo_before_the_delay_is_low():
    # 280 stock + 120 of the Sun 2/21 delivery. Buffer: Mon 2/22..Fri 2/26 (5) + 3/1, 3/2 = 7.
    r = assess_impact(DEMO, sim_date=SIM)
    assert r.severity == Severity.LOW
    assert r.builds[0].buffer_working_days == 7


def test_prd_demo_partial_expedite_of_120_by_2_26_leaves_build_covered_but_tight():
    # The proposed action: 120 by Fri 2/26, balance 3/14. 280 + 120 = 400 by 3/2.
    # Buffer: Mon 3/1, Tue 3/2 = 2 working days -> Medium.
    changes = {2: [Delivery(d(2, 26), 120), Delivery(d(3, 14), 180)]}
    r = assess_impact(DEMO, sim_date=SIM, changes=changes)
    assert r.severity == Severity.MEDIUM
    assert r.units_at_risk == 0
    assert r.builds[0].buffer_working_days == 2


def test_two_pos_for_one_part_second_po_absorbs_the_slip():
    # PO line 1 (100) slips Mon 2/22 -> Fri 3/26; PO line 2 (100) still arrives Wed 2/24.
    # Build 1 (start Mon 3/8, need-by Mon 3/1) takes line 2: buffer Thu, Fri, Mon = 3.
    # Build 2 (start Mon 4/5, need-by Mon 3/29) takes line 1: buffer Mon 3/29 = 1.
    pos = position(
        lines=[OpenLine(1, 100, 0, d(2, 22)), OpenLine(2, 100, 0, d(2, 24))],
        demands=[Demand(1, d(3, 8), 100, 1), Demand(2, d(4, 5), 100, 1)],
    )
    r = assess_impact(pos, sim_date=SIM, changes={1: [Delivery(d(3, 26), 100)]})
    assert r.severity == Severity.MEDIUM
    assert r.units_at_risk == 0
    assert [b.buffer_working_days for b in r.builds] == [3, 1]


def test_part_used_in_two_products_with_different_qty_per():
    # Stock 75 - 5 = 70. The only PO (50, due 3/1) slips to 4/12, after both need-by dates.
    # Product X build: 10 x 4 = 40 by Mon 3/8 -> covered from stock (30 left).
    # Product Y build: 20 x 3 = 60 by Mon 3/15 -> gets 30, short 30 parts = 10 units.
    pos = position(
        on_hand=75,
        allocated=5,
        lines=[OpenLine(1, 50, 0, d(3, 1))],
        demands=[Demand(1, d(3, 15), 10, 4), Demand(2, d(3, 22), 20, 3)],
    )
    r = assess_impact(pos, sim_date=SIM, changes={1: [Delivery(d(4, 12), 50)]})
    assert r.severity == Severity.HIGH
    assert r.shortfall_start == d(3, 15)
    assert r.shortfall_by_date == ((d(3, 15), 30),)
    assert [(b.build_id, b.parts_short, b.units_at_risk) for b in r.builds] == [
        (1, 0, 0),
        (2, 30, 10),
    ]


def test_units_at_risk_round_up():
    # 10 units x 4 = 40 parts, 33 in stock: short 7 parts -> ceil(7 / 4) = 2 units.
    pos = position(on_hand=33, demands=[Demand(1, d(3, 22), 10, 4)])
    r = assess_impact(pos, sim_date=SIM)
    assert r.severity == Severity.HIGH
    assert r.units_at_risk == 2


def test_partial_receipt_only_remaining_qty_is_supply():
    # Line ordered 500, 350 already received (and since consumed): only 150 still coming.
    # Build needs 40 x 5 = 200 by Mon 3/8 -> short 50 parts = 10 units.
    pos = position(lines=[OpenLine(1, 500, 350, d(3, 1))], demands=[Demand(1, d(3, 15), 40, 5)])
    r = assess_impact(pos, sim_date=SIM)
    assert r.severity == Severity.HIGH
    assert r.builds[0].parts_short == 50
    assert r.units_at_risk == 10


def test_single_source_part_covered_with_buffer_is_medium():
    pos = position(on_hand=500, demands=[Demand(1, d(3, 15), 40, 2)], single_source=True)
    assert assess_impact(pos, sim_date=SIM).severity == Severity.MEDIUM


def test_only_builds_starting_within_the_12_week_horizon_count():
    # Stock covers one build of 10. Horizon ends Wed 5/5 (inclusive). A build that started
    # before sim_date has its parts allocated already; one starting 5/6 is out of horizon.
    pos = position(
        on_hand=10,
        demands=[
            Demand(3, d(2, 9), 10, 1),
            Demand(1, d(5, 5), 10, 1),
            Demand(2, d(5, 6), 10, 1),
        ],
    )
    r = assess_impact(pos, sim_date=SIM)
    assert r.severity == Severity.LOW
    assert [b.build_id for b in r.builds] == [1]


@pytest.mark.parametrize(
    ("promised", "buffer", "severity"),
    [
        (d(3, 1), 5, Severity.LOW),  # Mon 3/1 -> Mon 3/8: Tue..Fri + Mon = 5, not < 5
        (d(3, 2), 4, Severity.MEDIUM),  # Tue 3/2 -> Mon 3/8: 4
    ],
)
def test_buffer_under_5_working_days_is_medium(promised, buffer, severity):
    pos = position(lines=[OpenLine(1, 10, 0, promised)], demands=[Demand(1, d(3, 15), 10, 1)])
    r = assess_impact(pos, sim_date=SIM)
    assert r.builds[0].buffer_working_days == buffer
    assert r.severity == severity


@pytest.mark.parametrize(
    ("promised", "severity", "units_at_risk"),
    [
        (d(3, 2), Severity.MEDIUM, 0),  # arrives on need-by day: covered, zero buffer
        (d(3, 3), Severity.HIGH, 10),  # one day late. (Calendar-day need-by would be Thu 3/4.)
    ],
)
def test_need_by_is_counted_in_working_days_across_weekend(promised, severity, units_at_risk):
    pos = position(lines=[OpenLine(1, 10, 0, promised)], demands=[Demand(1, d(3, 9), 10, 1)])
    r = assess_impact(pos, sim_date=SIM)
    assert r.builds[0].need_by == d(3, 2)
    assert r.severity == severity
    assert r.units_at_risk == units_at_risk


def test_build_inside_dock_window_can_use_stock():
    # Starts Fri 2/12, so need-by (Fri 2/5) is already past. Stock on hand still counts.
    pos = position(on_hand=10, demands=[Demand(1, d(2, 12), 10, 1)])
    assert assess_impact(pos, sim_date=SIM).severity == Severity.LOW


def test_build_inside_dock_window_cannot_wait_for_a_po():
    pos = position(lines=[OpenLine(1, 10, 0, d(2, 15))], demands=[Demand(1, d(2, 12), 10, 1)])
    r = assess_impact(pos, sim_date=SIM)
    assert r.severity == Severity.HIGH
    assert r.units_at_risk == 10


def test_earliest_build_is_short_first_and_late_supply_goes_to_the_next_build():
    # 100 arrive Mon 3/15. Build 1 needs 100 by Mon 3/1 -> all 100 at risk.
    # Build 2 needs 100 by Mon 3/29 -> covered, buffer 3/16..3/29 = 10 working days.
    # Net position: 3/1 = 100 - 0; 3/29 = 200 - 100.
    pos = position(
        lines=[OpenLine(1, 100, 0, d(3, 15))],
        demands=[Demand(1, d(3, 8), 100, 1), Demand(2, d(4, 5), 100, 1)],
    )
    r = assess_impact(pos, sim_date=SIM)
    assert r.severity == Severity.HIGH
    assert r.shortfall_start == d(3, 1)
    assert r.shortfall_by_date == ((d(3, 1), 100), (d(3, 29), 100))
    assert [(b.units_at_risk, b.buffer_working_days) for b in r.builds] == [(100, None), (0, 10)]


def test_change_for_a_line_not_on_this_part_is_refused():
    with pytest.raises(ValueError, match="99"):
        assess_impact(DEMO, sim_date=SIM, changes={99: [Delivery(d(3, 14), 300)]})
