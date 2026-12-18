"""The story core as data: every record the demo, the story messages and the eval cards name.

seed/STORY.md is the owner-approved prose; this module pins its numbers. The generator builds the
rest of the company around these records and never changes them, so the PRD §5 demo and the
situation cards in evals/owner_set/ keep matching the data whatever the random seed.

How the PRD demo comes out (tests/test_seed.py checks it):
    WO-5001 builds 40 x Rover R1 from Tue 2027-03-09; 4410-B is 10 per R1, so 400 housings are
    needed at Meridian by Tue 03-02 (5 working days earlier). Meridian holds 300 (20 allocated),
    and PO 10233 line 2 brings the remaining 300 of 500 on 02-21: covered. Acme moving that
    delivery to 03-14 leaves 280 on 03-02, 120 short: 12 units of WO-5001 at risk. PO 10244's 500
    on 03-19 covers April and May, so only March is short.
"""

from dataclasses import dataclass, field
from datetime import date

SIM_DATE = date(2027, 2, 10)
INVENTORY_REPORT_DATE = date(2027, 2, 8)  # Meridian's report, two days before sim date
CM = ("CM01", "Meridian Assembly", "NA", "meridian-assembly.example")


@dataclass(frozen=True)
class Vendor:
    vendor_id: str
    name: str
    region: str
    on_time_pct: float
    domains: tuple[str, ...]


@dataclass(frozen=True)
class Item:
    part_number: str
    description: str
    single_source: bool
    turnkey: bool = False


@dataclass(frozen=True)
class Source:
    part_number: str
    vendor_id: str
    unit_price: float
    lead_time_days: int
    primary: bool = True


@dataclass(frozen=True)
class Line:
    po_number: str
    vendor_id: str
    order_date: date
    line_no: int
    part_number: str
    qty: int
    qty_received: int
    unit_price: float
    promised_date: date


@dataclass(frozen=True)
class WorkOrder:
    work_order: str
    sku: str
    qty: int
    start_date: date
    status: str  # the ERP's vocabulary: PLANNED / RELEASED / IN_PROCESS / COMPLETE / CANCELLED


@dataclass(frozen=True)
class Stock:
    part_number: str
    on_hand: int
    allocated: int = 0


@dataclass(frozen=True)
class Term:
    term_id: str
    party: tuple[str, str]  # ("vendor", id) or ("cm", id)
    part_number: str
    term: str
    value: str
    document_title: str
    document_ref: str
    clause: str
    effective_from: date
    effective_to: date | None
    approve: bool  # approved in the app by a second person after loading (C5 is not)


@dataclass(frozen=True)
class ChecklistItem:
    item: str
    where: str
    records: tuple[str, ...] = field(default=())


def d(month: int, day: int, year: int = 2027) -> date:
    return date(year, month, day)


PRODUCTS = {"R1": "Rover R1", "A1": "Arm A1", "D1": "Dock D1"}

VENDORS = (
    Vendor("V100", "Acme Plastics", "APAC", 84.0, ("acme-plastics.example",)),
    Vendor("V101", "Borealis Molding", "NA", 93.5, ("borealis-molding.example",)),
    Vendor("V102", "Arrowpoint Distribution", "NA", 90.0, ("arrowpoint.example",)),
    Vendor("V103", "Kestrel Motion", "APAC", 81.5, ("kestrel-motion.example",)),
    Vendor("V104", "Volta Cells", "APAC", 79.0, ("voltacells.example",)),
    Vendor("V105", "Cobalt Circuits", "APAC", 91.0, ("cobaltcircuits.example",)),
    Vendor("V106", "Strand Interconnect", "NA", 95.5, ("strand-ic.example",)),
    # One supplier, two names: the legal entity and its trading name (PRD §9b).
    Vendor(
        "V107",
        "Northfield Electronic Components",
        "NA",
        88.0,
        ("northfield-ec.example", "nfesupply.example"),
    ),
    Vendor("V108", "Granite Machining", "NA", 86.5, ("granitemachining.example",)),
    Vendor("V109", "Bolt & Nut Supply", "NA", 92.0, ("boltnut.example",)),
    # The lidar's manufacturer: in the vendor master so its emails are recognized, but we buy
    # through Arrowpoint, so it has no POs.
    Vendor("V110", "Lumen Optics", "EU", 89.0, ("lumen-optics.example",)),
)

ITEMS = (
    Item("4410-B", "Housing panel, molded", single_source=False),
    Item("2210-M", "Servo actuator", single_source=True),
    Item("5120-P", "Battery pack, 48V", single_source=True),
    Item("3105-L", "Lidar module", single_source=True),
    Item("6600-C", "Main controller PCBA", single_source=True),
    Item("8015-X", "Board-to-wire connector", single_source=True),
    Item("3300-A", "Mounting bracket, machined", single_source=True),
    Item("7020-E", "Joint encoder", single_source=True),
    Item("7021-E", "Wrist encoder", single_source=True),
    Item("7700-T", "Fastener kit", single_source=True, turnkey=True),
)

BOM = {  # part number: {sku: qty_per}
    "4410-B": {"R1": 10},
    "2210-M": {"R1": 4, "A1": 6},
    "5120-P": {"R1": 1, "D1": 1},
    "3105-L": {"R1": 1},
    "6600-C": {"R1": 1, "A1": 1},
    "8015-X": {"R1": 40, "A1": 30, "D1": 10},
    "3300-A": {"A1": 4},
    "7020-E": {"A1": 6},
    "7021-E": {"A1": 1},
    "7700-T": {"R1": 10, "A1": 10, "D1": 10},
}

SOURCES = (
    Source("4410-B", "V100", 6.40, 42),
    Source("4410-B", "V101", 7.10, 56, primary=False),  # the alternate: too slow to help
    Source("2210-M", "V103", 118.00, 56),  # the contract says 70 (C4)
    Source("5120-P", "V104", 210.00, 49),
    Source("3105-L", "V102", 640.00, 70),
    Source("6600-C", "V105", 84.00, 35),
    Source("8015-X", "V106", 0.42, 28),
    Source("3300-A", "V108", 7.80, 21),
    Source("7020-E", "V107", 38.50, 42),
    Source("7021-E", "V107", 39.90, 42),
)

PO_LINES = (
    # Acme: the PRD demo (line 2), card S13 (line 3), and the PO that covers April and May.
    Line("10233", "V100", d(12, 1, 2026), 1, "4410-B", 400, 400, 6.40, d(1, 15)),
    Line("10233", "V100", d(12, 1, 2026), 2, "4410-B", 500, 200, 6.40, d(2, 21)),
    Line("10233", "V100", d(12, 1, 2026), 3, "4410-B", 1200, 0, 6.40, d(6, 30)),
    Line("10244", "V100", d(12, 15, 2026), 1, "4410-B", 500, 0, 6.40, d(3, 19)),
    # Kestrel: card S10 (held at customs) and the next delivery.
    Line("10251", "V103", d(12, 10, 2026), 1, "2210-M", 200, 0, 118.00, d(2, 12)),
    Line("10258", "V103", d(1, 4), 1, "2210-M", 300, 0, 118.00, d(3, 20)),
    # Volta: card S05 (arrived 02-08, held for paperwork) and a second open line, so an email
    # without a PO number is ambiguous (M3).
    Line("10262", "V104", d(12, 12, 2026), 1, "5120-P", 60, 0, 210.00, d(2, 5)),
    Line("10275", "V104", d(1, 8), 1, "5120-P", 80, 0, 210.00, d(3, 22)),
    # Arrowpoint (Lumen's distributor): card S01.
    Line("10270", "V102", d(11, 20, 2026), 1, "3105-L", 40, 0, 640.00, d(2, 24)),
    Line("10281", "V102", d(1, 12), 1, "3105-L", 30, 0, 640.00, d(3, 24)),
    # Cobalt: card S08 (150 at USD 84.00).
    Line("10288", "V105", d(1, 5), 1, "6600-C", 150, 0, 84.00, d(2, 12)),
    # Strand: a fully received line still open, and card S11 / S14's PO (pieces, not reels).
    Line("10226", "V106", d(11, 20, 2026), 1, "8015-X", 2000, 2000, 0.42, d(1, 20)),
    Line("10295", "V106", d(1, 6), 1, "8015-X", 4000, 0, 0.42, d(2, 12)),
    Line("10295", "V106", d(1, 6), 2, "8015-X", 500, 0, 0.42, d(3, 26)),
    # Granite: a stale line past due since 01-29 with no update, and card S12's PO.
    Line("10219", "V108", d(12, 18, 2026), 1, "3300-A", 40, 0, 7.80, d(1, 29)),
    Line("10301", "V108", d(1, 11), 1, "3300-A", 100, 0, 7.80, d(2, 15)),
    # NFE Supply: card S07 and a second PO, so one email can name two POs (M8).
    Line("10312", "V107", d(1, 7), 1, "7020-E", 200, 0, 38.50, d(2, 18)),
    Line("10313", "V107", d(1, 7), 1, "7021-E", 20, 0, 39.90, d(2, 26)),
)

STOCK = (  # consigned stock at Meridian, as of its 02-08 report
    Stock("4410-B", 300, 20),
    Stock("2210-M", 240, 20),  # card S06: 180 of these are in the quarantined area
    Stock("5120-P", 75),  # card S17: 45 are lot V2209, near shelf life
    Stock("3105-L", 30),
    Stock("6600-C", 40),
    Stock("8015-X", 2500, 100),
    Stock("3300-A", 30),
    Stock("7020-E", 70),
    Stock("7021-E", 15),
)

WORK_ORDERS = (
    WorkOrder("WO-4980", "R1", 24, d(1, 11), "COMPLETE"),
    WorkOrder("WO-4985", "D1", 6, d(1, 18), "COMPLETE"),
    WorkOrder("WO-4990", "R1", 24, d(2, 1), "IN_PROCESS"),
    WorkOrder("WO-5003", "A1", 10, d(2, 1), "IN_PROCESS"),  # card S09: cable-routing rework
    WorkOrder("WO-5002", "D1", 6, d(2, 17), "RELEASED"),  # card S03: may be split
    WorkOrder("WO-5004", "A1", 10, d(3, 1), "RELEASED"),
    WorkOrder("WO-5001", "R1", 40, d(3, 9), "RELEASED"),  # the PRD demo build; card S02
    WorkOrder("WO-4999", "A1", 10, d(3, 15), "CANCELLED"),
    WorkOrder("WO-5005", "D1", 6, d(3, 15), "PLANNED"),
    WorkOrder("WO-5006", "A1", 10, d(3, 29), "PLANNED"),
    WorkOrder("WO-5007", "R1", 24, d(4, 6), "PLANNED"),
    WorkOrder("WO-5008", "D1", 6, d(4, 12), "PLANNED"),
    WorkOrder("WO-5009", "A1", 10, d(4, 26), "PLANNED"),
    WorkOrder("WO-5010", "R1", 24, d(5, 3), "PLANNED"),
    WorkOrder("WO-5011", "D1", 6, d(5, 10), "PLANNED"),  # past the 12-week horizon
)

TERMS = (  # STORY.md C1–C5
    Term("CT-C1A", ("vendor", "V105"), "", "price_fixed_until", "2027-06-30",
         "Cobalt supply agreement", "clm://agreements/SA-COB-2026", "§4.2",
         d(7, 1, 2026), None, approve=True),
    Term("CT-C1B", ("vendor", "V105"), "", "surcharges_allowed", "N",
         "Cobalt supply agreement", "clm://agreements/SA-COB-2026", "§4.3",
         d(7, 1, 2026), None, approve=True),
    Term("CT-C2", ("cm", "CM01"), "", "schedule_change_notice_working_days", "10",
         "Meridian statement of work", "clm://agreements/SOW-MER-2026", "§6",
         d(9, 1, 2026), None, approve=True),
    Term("CT-C3", ("vendor", "V102"), "", "eol_notice_days", "180",
         "Arrowpoint distribution agreement", "clm://agreements/DA-ARW-2025", "§9",
         d(3, 1, 2025), None, approve=True),
    Term("CT-C4", ("vendor", "V103"), "2210-M", "standard_lead_time_days", "70",
         "Kestrel supply agreement", "clm://agreements/SA-KES-2026", "Sch. A",
         d(5, 1, 2026), None, approve=True),
    Term("CT-C5", ("vendor", "V106"), "8015-X", "moq", "2000",
         "Strand quote Q-118", "clm://quotes/Q-118", "Terms, line 3",
         d(1, 15), None, approve=False),
)  # fmt: skip

TERMS_ENTERED_BY = "procurement.analyst"
TERMS_APPROVED_BY = "ops.lead"

CHECKLIST = (  # PRD §9b, and where each item is planted
    ChecklistItem(
        "Inconsistent PO numbers in emails",
        "Story messages write PO 10233 as 'PO#10233' and '10233-2'; Volta's email gives none",
        ("purchase_order:10233", "purchase_order:10262", "purchase_order:10275"),
    ),
    ChecklistItem(
        "Units of measure differ between email and PO",
        "Strand writes reels (1 reel = 2,000 pcs); the PO is in pieces",
        ("part:8015-X", "po_line:10295:1", "po_line:10295:2"),
    ),
    ChecklistItem(
        "Stale promised date",
        "Granite's 3300-A line, past due since 01-29 with no update",
        ("po_line:10219:1",),
    ),
    ChecklistItem(
        "Fully received line still open; partial receipt",
        "Strand 10226 line 1 (2,000 of 2,000); Acme 10233 line 2 (200 of 500)",
        ("po_line:10226:1", "po_line:10233:2"),
    ),
    ChecklistItem(
        "One supplier under two names",
        "Northfield / NFE Supply (two domains); Lumen's notices arrive via Arrowpoint",
        ("supplier:V107", "supplier:V102", "supplier:V110"),
    ),
    ChecklistItem(
        "Consigned and turnkey parts; an email about a turnkey part",
        "7700-T fastener kits are bought by Meridian from Bolt & Nut",
        ("part:7700-T", "supplier:V109"),
    ),
    ChecklistItem(
        "CM inventory reported before sim date",
        "Meridian's inventory report is dated 2027-02-08",
        ("part:4410-B", "part:2210-M"),
    ),
    ChecklistItem(
        "Contract terms: one to cite, one disagreeing with the ERP, one awaiting approval",
        "C1 Cobalt price lock; C4 Kestrel lead time 70 vs ERP 56; C5 Strand MOQ (proposed)",
        ("supplier:V105", "supplier:V103", "supplier:V106"),
    ),
    ChecklistItem(
        "Single-source part with an alternate too slow to help",
        "4410-B's Borealis alternate takes 56 days; 2210-M has no alternate",
        ("part:4410-B", "part:2210-M", "supplier:V101"),
    ),
    ChecklistItem(
        "Unwritten rules (context layer)",
        "U1 Kestrel, U2 Volta, U3 Meridian, U4 Arrowpoint/Lumen, U5 Cobalt (STORY.md)",
        ("supplier:V103", "supplier:V104", "supplier:V102", "supplier:V105"),
    ),
)

# A row the connector must reject (unknown part): shows the load report quarantining bad data.
PLANTED_BAD_LINE = Line("10299", "V106", d(1, 20), 1, "9999-Z", 100, 0, 0.42, d(3, 5))
