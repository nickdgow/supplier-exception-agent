"""Load a part's supply/demand position from Postgres and run the netting (PRD §5b, §10).

Netting is per contract manufacturer: stock and POs headed to one CM can't cover a build at
another without a transfer, which v1 doesn't model.
"""

from collections.abc import Mapping, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import DEMAND_BUILD_STATUSES, BuyResponsibility
from app.impact.netting import (
    Delivery,
    Demand,
    ImpactResult,
    OpenLine,
    PartPosition,
    assess_impact,
)
from app.models import BomLine, Build, Inventory, Part, POLine, PurchaseOrder, Settings


class CMManagedPartError(Exception):
    """The CM buys this part (turnkey), so we hold no POs for it and can't compute impact.

    Turnkey shortage risk arrives through the CM's clear-to-build report instead (v2 input).
    """


def load_part_position(session: Session, part_id: int, cm_id: int) -> PartPosition:
    """Stock, open PO lines and still-to-be-supplied builds for the part at one CM."""
    part = session.get(Part, part_id)
    if part is None:
        raise LookupError(f"part {part_id} not found")
    inventory = session.get(Inventory, (part_id, cm_id))

    lines = session.execute(
        select(POLine.id, POLine.qty, POLine.qty_received, POLine.promised_date)
        .join(PurchaseOrder, PurchaseOrder.id == POLine.po_id)
        .where(
            POLine.part_id == part_id,
            POLine.qty_received < POLine.qty,
            PurchaseOrder.ship_to_cm_id == cm_id,
        )
        .order_by(POLine.promised_date, POLine.id)
    ).all()
    demands = session.execute(
        select(Build.id, Build.start_date, Build.qty, BomLine.qty_per)
        .join(BomLine, BomLine.product_id == Build.product_id)
        .where(
            BomLine.part_id == part_id,
            Build.cm_id == cm_id,
            Build.status.in_([s.value for s in DEMAND_BUILD_STATUSES]),
        )
        .order_by(Build.start_date, Build.id)
    ).all()

    return PartPosition(
        single_source=part.single_source,
        on_hand=inventory.on_hand if inventory else 0,
        allocated=inventory.allocated if inventory else 0,
        open_lines=tuple(OpenLine(*row) for row in lines),
        demands=tuple(Demand(*row) for row in demands),
    )


def get_build_impact(
    session: Session,
    part_id: int,
    cm_id: int,
    changes: Mapping[int, Sequence[Delivery]] | None = None,
) -> ImpactResult:
    """Impact of `changes` on the part at one CM, using the stored sim clock and dock time."""
    settings = session.get(Settings, 1)
    if settings is None:
        raise LookupError("settings row (id=1) is missing; seed sim_date first")
    part = session.get(Part, part_id)
    if part is not None and part.buy_responsibility == BuyResponsibility.CM:
        raise CMManagedPartError(f"part {part.part_number} is bought by the CM (turnkey)")
    return assess_impact(
        load_part_position(session, part_id, cm_id),
        sim_date=settings.sim_date,
        changes=changes,
        dock_to_build_days=settings.dock_to_build_days,
    )
