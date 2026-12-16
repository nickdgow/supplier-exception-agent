"""Build-impact netting (PRD §5b). Pure functions: no database, no model, no wall clock.

Method: supply lots (available stock, then PO deliveries by date) are handed to builds in
need-by order, earliest build first. A build can only use lots that arrive by its need-by
date. This gives the same total shortfall as walking cumulative supply vs. cumulative demand
(the PRD's wording), and also says which builds are short when a part's qty_per differs
between products.

Decisions not spelled out in the PRD:
- Need-by and buffer are counted in working days (Mon-Fri, no holidays yet).
- Horizon: builds starting from sim_date through sim_date + 84 days. A build that started
  before sim_date already has its parts allocated, so it is not demand here.
- A build whose need-by date has passed can still use stock on hand, but nothing arriving
  later than sim_date.
- Buffer is measured from the latest PO delivery a build draws on. A build covered entirely
  from stock has no buffer to worry about.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from app.enums import Severity


@dataclass(frozen=True)
class Demand:
    """One scheduled build that uses the part."""

    build_id: int
    start_date: date
    build_qty: int
    qty_per: int


@dataclass(frozen=True)
class OpenLine:
    """An open PO line for the part, as stored."""

    po_line_id: int
    qty: int
    qty_received: int
    promised_date: date


@dataclass(frozen=True)
class Delivery:
    date: date
    qty: int


@dataclass(frozen=True)
class PartPosition:
    """Everything the netting needs about one part, as loaded from the database."""

    single_source: bool
    on_hand: int
    allocated: int
    open_lines: tuple[OpenLine, ...]
    demands: tuple[Demand, ...]


@dataclass(frozen=True)
class BuildImpact:
    build_id: int
    start_date: date
    need_by: date
    parts_required: int
    parts_short: int
    units_at_risk: int
    buffer_working_days: int | None  # None: short, or covered entirely from stock


@dataclass(frozen=True)
class ImpactResult:
    severity: Severity
    shortfall_start: date | None
    shortfall_by_date: tuple[tuple[date, int], ...]
    builds: tuple[BuildImpact, ...]

    @property
    def units_at_risk(self) -> int:
        return sum(b.units_at_risk for b in self.builds)


def assess_impact(
    position: PartPosition,
    *,
    sim_date: date,
    changes: Mapping[int, Sequence[Delivery]] | None = None,
    dock_to_build_days: int = 5,
    horizon_days: int = 84,
) -> ImpactResult:
    """Which builds a part's supply position puts at risk, with `changes` applied.

    `changes` maps a po_line_id to the deliveries the supplier now promises for that line's
    remaining quantity (one delivery for a plain delay, several for a split, none if cancelled).
    """
    changes = changes or {}
    open_ids = {line.po_line_id for line in position.open_lines}
    unknown = sorted(set(changes) - open_ids)
    if unknown:
        raise ValueError(f"changes refer to PO lines not open for this part: {unknown}")

    horizon_end = sim_date + timedelta(days=horizon_days)
    demands = sorted(
        (dm for dm in position.demands if sim_date <= dm.start_date <= horizon_end),
        key=lambda dm: (dm.start_date, dm.build_id),
    )
    if not demands:
        return ImpactResult(Severity.NONE, None, (), ())

    lots = _supply_lots(position, sim_date, changes)
    remaining = [lot.qty for lot in lots]

    builds: list[BuildImpact] = []
    for dm in demands:
        need_by = subtract_working_days(dm.start_date, dock_to_build_days)
        cutoff = max(need_by, sim_date)
        required = dm.build_qty * dm.qty_per
        got = 0
        last_po_date: date | None = None
        for i, lot in enumerate(lots):
            if got == required or lot.date > cutoff:
                break
            take = min(remaining[i], required - got)
            if take:
                got += take
                remaining[i] -= take
                if not lot.from_stock:
                    last_po_date = lot.date
        short = required - got
        if short or last_po_date is None:
            buffer = None
        else:
            buffer = working_days_between(last_po_date, need_by)
        builds.append(
            BuildImpact(
                build_id=dm.build_id,
                start_date=dm.start_date,
                need_by=need_by,
                parts_required=required,
                parts_short=short,
                units_at_risk=math.ceil(short / dm.qty_per),
                buffer_working_days=buffer,
            )
        )

    shortfall_by_date = _net_shortfall_by_date(builds, lots, sim_date)
    return ImpactResult(
        severity=_severity(builds, position.single_source),
        shortfall_start=shortfall_by_date[0][0] if shortfall_by_date else None,
        shortfall_by_date=shortfall_by_date,
        builds=tuple(builds),
    )


MIN_BUFFER_WORKING_DAYS = 5  # PRD §5b: under this, a covered build is still Medium


@dataclass(frozen=True)
class _Lot:
    date: date
    qty: int
    from_stock: bool


def _supply_lots(
    position: PartPosition, sim_date: date, changes: Mapping[int, Sequence[Delivery]]
) -> list[_Lot]:
    """Available stock first, then PO deliveries in date order."""
    lots: list[_Lot] = []
    for line in position.open_lines:
        deliveries = changes.get(line.po_line_id)
        if deliveries is None:
            deliveries = [Delivery(line.promised_date, line.qty - line.qty_received)]
        lots.extend(_Lot(dv.date, dv.qty, from_stock=False) for dv in deliveries if dv.qty > 0)
    lots.sort(key=lambda lot: lot.date)
    available = position.on_hand - position.allocated
    if available > 0:
        lots.insert(0, _Lot(sim_date, available, from_stock=True))
    return lots


def _net_shortfall_by_date(
    builds: Sequence[BuildImpact], lots: Sequence[_Lot], sim_date: date
) -> tuple[tuple[date, int], ...]:
    """Cumulative demand minus cumulative supply at each need-by date, where positive."""
    out: list[tuple[date, int]] = []
    for day in sorted({max(b.need_by, sim_date) for b in builds}):
        demand = sum(b.parts_required for b in builds if max(b.need_by, sim_date) <= day)
        supply = sum(lot.qty for lot in lots if lot.date <= day)
        if demand > supply:
            out.append((day, demand - supply))
    return tuple(out)


def _severity(builds: Sequence[BuildImpact], single_source: bool) -> Severity:
    if any(b.parts_short for b in builds):
        return Severity.HIGH
    tight = any(
        b.buffer_working_days is not None and b.buffer_working_days < MIN_BUFFER_WORKING_DAYS
        for b in builds
    )
    if single_source or tight:
        return Severity.MEDIUM
    return Severity.LOW


def subtract_working_days(day: date, n: int) -> date:
    """The date n working days (Mon-Fri) before `day`."""
    while n > 0:
        day -= timedelta(days=1)
        if day.weekday() < 5:
            n -= 1
    return day


def working_days_between(start: date, end: date) -> int:
    """Working days after `start`, up to and including `end` (0 if end <= start)."""
    count = 0
    day = start
    while day < end:
        day += timedelta(days=1)
        if day.weekday() < 5:
            count += 1
    return count
