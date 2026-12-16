"""The impact loader against real Postgres: right rows in, settings respected (PRD §5b, §9)."""

from datetime import date
from decimal import Decimal

import pytest

from app.enums import Severity
from app.impact import Delivery, Demand, OpenLine, PartPosition
from app.impact.load import CMManagedPartError, get_build_impact, load_part_position
from app.models import (
    BomLine,
    Build,
    ContractManufacturer,
    Inventory,
    Part,
    POLine,
    Product,
    PurchaseOrder,
    Settings,
    Supplier,
)


def d(month: int, day: int) -> date:
    return date(2027, month, day)


@pytest.fixture
def demo(db):
    """The PRD §5 demo company slice, plus rows the loader must ignore.

    Everything for the demo sits at CM "Meridian". A second CM ("Harbor") holds stock, a PO and
    a build for the same part; none of it may count, because netting is per build site.
    """
    supplier = Supplier(name="Acme Plastics", region="APAC")
    meridian = ContractManufacturer(name="Meridian Assembly", region="NA")
    harbor = ContractManufacturer(name="Harbor Electronics", region="APAC")
    part = Part(part_number="4410-B", description="Housing", single_source=False)
    other = Part(part_number="9000-X", description="Unrelated part")
    robot = Product(sku="R1", name="Robot")
    arm = Product(sku="A1", name="Arm kit")
    db.add_all([supplier, meridian, harbor, part, other, robot, arm])
    db.flush()

    po = PurchaseOrder(po_number="10233", supplier_id=supplier.id, ship_to_cm_id=meridian.id)
    harbor_po = PurchaseOrder(po_number="20001", supplier_id=supplier.id, ship_to_cm_id=harbor.id)
    db.add_all([po, harbor_po])
    db.flush()
    line = dict(po_id=po.id, unit_price=Decimal("1.25"))
    open_line = POLine(
        **line, line_no=2, part_id=part.id, qty=500, qty_received=200, promised_date=d(2, 21)
    )
    db.add_all(
        [
            open_line,
            # Fully received: not open, contributes nothing.
            POLine(
                **line,
                line_no=1,
                part_id=part.id,
                qty=100,
                qty_received=100,
                promised_date=d(1, 15),
            ),
            # Another part's line.
            POLine(**line, line_no=3, part_id=other.id, qty=999, promised_date=d(2, 21)),
            POLine(
                po_id=harbor_po.id,
                line_no=1,
                part_id=part.id,
                qty=777,
                unit_price=Decimal("1.25"),
                promised_date=d(2, 20),
            ),
            Inventory(part_id=part.id, cm_id=meridian.id, on_hand=300, allocated=20, as_of=d(2, 9)),
            Inventory(part_id=part.id, cm_id=harbor.id, on_hand=999, allocated=0, as_of=d(2, 9)),
            BomLine(product_id=robot.id, part_id=part.id, qty_per=10),
            BomLine(product_id=arm.id, part_id=part.id, qty_per=3),
            Settings(id=1, sim_date=d(2, 10), dock_to_build_days=5),
        ]
    )
    builds = {
        status: Build(
            product_id=robot.id, cm_id=meridian.id, qty=40, start_date=d(3, 9), status=status
        )
        for status in ("planned", "released", "in_progress", "completed", "cancelled")
    }
    arm_build = Build(product_id=arm.id, cm_id=meridian.id, qty=5, start_date=d(4, 6))
    harbor_build = Build(product_id=robot.id, cm_id=harbor.id, qty=1, start_date=d(3, 1))
    db.add_all([*builds.values(), arm_build, harbor_build])
    db.flush()
    return {
        "part": part,
        "cm": meridian,
        "line": open_line,
        "builds": builds,
        "arm_build": arm_build,
    }


def test_loads_open_lines_and_still_to_be_supplied_builds_for_the_part(db, demo):
    pos = load_part_position(db, demo["part"].id, demo["cm"].id)
    b = demo["builds"]
    assert pos == PartPosition(
        single_source=False,
        on_hand=300,
        allocated=20,
        open_lines=(OpenLine(demo["line"].id, 500, 200, d(2, 21)),),
        demands=(
            Demand(b["planned"].id, d(3, 9), 40, 10),
            Demand(b["released"].id, d(3, 9), 40, 10),
            Demand(demo["arm_build"].id, d(4, 6), 5, 3),
        ),
    )


def test_part_without_inventory_row_has_no_stock(db):
    part = Part(part_number="NEW-1")
    cm = ContractManufacturer(name="Meridian Assembly")
    db.add_all([part, cm])
    db.flush()
    pos = load_part_position(db, part.id, cm.id)
    assert (pos.on_hand, pos.allocated, pos.open_lines, pos.demands) == (0, 0, (), ())


def test_prd_demo_end_to_end(db, demo):
    # Keep one robot build so this matches the PRD example exactly.
    db.delete(demo["builds"]["released"])
    db.flush()
    r = get_build_impact(
        db, demo["part"].id, demo["cm"].id, {demo["line"].id: [Delivery(d(3, 14), 300)]}
    )
    assert r.severity == Severity.HIGH
    assert r.shortfall_start == d(3, 2)
    # Robot build: 12 units at risk. Arm build (15 parts by 3/30) is covered by the 3/14 lot.
    assert [(x.build_id, x.units_at_risk) for x in r.builds] == [
        (demo["builds"]["planned"].id, 12),
        (demo["arm_build"].id, 0),
    ]


def test_uses_dock_to_build_days_from_settings(db, demo):
    db.delete(demo["builds"]["released"])
    db.get(Settings, 1).dock_to_build_days = 0
    db.flush()
    r = get_build_impact(
        db, demo["part"].id, demo["cm"].id, {demo["line"].id: [Delivery(d(3, 14), 300)]}
    )
    assert r.shortfall_start == d(3, 9)  # parts now needed on the start date itself


def test_missing_settings_row_is_an_error(db):
    part = Part(part_number="NEW-2")
    cm = ContractManufacturer(name="Meridian Assembly")
    db.add_all([part, cm])
    db.flush()
    with pytest.raises(LookupError, match="settings"):
        get_build_impact(db, part.id, cm.id)


def test_turnkey_part_is_refused_because_the_cm_buys_it(db, demo):
    """We hold no POs for CM-bought parts, so any impact we computed would be fiction."""
    demo["part"].buy_responsibility = "cm"
    db.flush()
    with pytest.raises(CMManagedPartError):
        get_build_impact(db, demo["part"].id, demo["cm"].id)
