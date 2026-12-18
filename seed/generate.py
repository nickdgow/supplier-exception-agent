"""Generate the synthetic company's source-system exports (PRD §9b, seed/README.md).

The story core (seed/story.py) is written out unchanged; around it a fixed random seed adds the
rest of a ~150-part company: background suppliers, parts, BOM lines, approved sources, stock and
POs. Background supply is sized so that nothing is short before any supplier writes, so every
exception in the demo comes from a message, not from the seed.

Same seed, same bytes: the exports in seed/exports/ are committed, and a test checks they match
what this module writes.
"""

import csv
import io
import json
import random
from dataclasses import dataclass
from datetime import date, timedelta
from math import ceil
from pathlib import Path

from app.impact.netting import subtract_working_days
from seed import story
from seed.story import CM, SIM_DATE, Item, Line, Source, Stock, Vendor, d

SEED = 2027
HORIZON_DAYS = 84  # PRD §5b: demand counts builds starting within 12 weeks of sim date
DOCK_TO_BUILD_DAYS = 5
DEMAND_STATUSES = {"PLANNED", "RELEASED"}

# Invented names; none is meant to be a real company.
BACKGROUND_VENDORS = (
    "Brindlecove Precision",
    "Tessaro Cable Works",
    "Oakhollow Motion",
    "Fenwrick Sensors",
    "Quillmark Electronics",
    "Ardentvale Bearings",
    "Calderwick Plastics",
    "Marrowfield Metals",
    "Sablepoint Optics",
    "Thistledown Packaging",
    "Wrenhaven Fabrication",
    "Pellucid Thermal",
    "Corvane Electromech",
    "Halbrook Finch Machining",
)

CONSIGNED_KINDS = (
    ("C", "Cable assembly", ("150 mm", "300 mm", "450 mm", "600 mm", "900 mm")),
    ("H", "Wiring harness", ("drive", "sensor", "power", "lighting", "e-stop")),
    ("B", "Bearing", ("6201", "6202", "6204", "6805", "608")),
    ("G", "Gear motor", ("12V", "24V", "48V")),
    ("S", "Sensor", ("ultrasonic", "bumper", "hall effect", "IMU", "temperature", "current")),
    ("W", "Wheel", ("100 mm", "150 mm", "caster")),
    ("K", "Heat sink", ("small", "medium", "large")),
    ("F", "Fan", ("40 mm", "60 mm", "80 mm")),
    ("P", "PCBA", ("power distribution", "LED status", "charging", "motor driver", "I/O")),
    ("M", "Sheet metal cover", ("top", "side", "rear", "base", "access")),
    ("X", "Aluminum extrusion", ("200 mm", "400 mm", "600 mm")),
    ("R", "Timing pulley", ("20T", "36T", "60T")),
    ("T", "Belt", ("GT2 300", "GT2 600", "HTD 5M")),
    ("N", "Enclosure gasket", ("top", "door", "port")),
    ("Q", "Camera module", ("front", "rear", "wrist")),
    ("U", "Shaft coupling", ("5-8 mm", "8-10 mm", "10-12 mm")),
    ("E", "Charging contact", ("positive", "negative")),
    ("Z", "Foam insert", ("upper", "lower")),
    ("J", "Emergency stop switch", ("panel", "remote")),
    ("Y", "Label set", ("regulatory", "warning", "serial")),
)
TURNKEY_KINDS = (
    ("T", "Cable tie", ("100 mm", "200 mm", "300 mm")),
    ("A", "Thermal pad", ("1 mm", "2 mm")),
    ("V", "Heat-shrink sleeve", ("3 mm", "6 mm", "9 mm")),
    ("D", "Washer", ("M3", "M4", "M5")),
    ("N", "Hex nut", ("M3", "M4", "M5")),
    ("L", "Adhesive", ("threadlocker", "epoxy")),
    ("S", "Screw", ("M3x6", "M3x10", "M4x8", "M4x12", "M5x10")),
    ("O", "O-ring", ("10 mm", "20 mm")),
)
CONSIGNED_COUNT, TURNKEY_COUNT = 115, 25


@dataclass
class World:
    exports: dict[str, str]
    manifest: dict


def build_world(seed: int = SEED) -> World:
    rng = random.Random(seed)
    vendors = list(story.VENDORS) + _background_vendors(rng)
    items, bom, sources = list(story.ITEMS), dict(story.BOM), list(story.SOURCES)
    stock, lines = list(story.STOCK), list(story.PO_LINES)

    background_ids = [v.vendor_id for v in vendors if v.vendor_id not in _story_vendor_ids()]
    new_items = _background_items(rng)
    for item in new_items:
        items.append(item)
        bom[item.part_number] = _bom_entry(rng, item)
    for item in new_items:
        if item.turnkey:
            continue
        primary = rng.choice(background_ids)
        price = round(rng.uniform(0.8, 180.0), 2)
        lead = rng.choice((14, 21, 28, 35, 42, 56))
        sources.append(Source(item.part_number, primary, price, lead))
        if not item.single_source:
            other = rng.choice([v for v in background_ids if v != primary])
            sources.append(
                Source(item.part_number, other, round(price * 1.08, 2), lead + 14, False)
            )
        stock_row, part_lines = _calm_supply(rng, item.part_number, bom[item.part_number], price)
        stock.append(stock_row)
        lines.extend((item.part_number, primary, *line) for line in part_lines)

    po_lines = _number_background_pos(rng, lines)
    po_rows = sorted(po_lines + [story.PLANTED_BAD_LINE], key=lambda r: (r.po_number, r.line_no))
    bad_row = po_rows.index(story.PLANTED_BAD_LINE) + 2  # +1 for the header, +1 to count from 1

    exports = {
        "erp/contract_manufacturers.csv": _csv(["cm_id", "name", "region", "email_domains"], [CM]),
        "erp/vendors.csv": _csv(
            ["vendor_id", "vendor_name", "region", "on_time_pct", "email_domains"],
            [(v.vendor_id, v.name, v.region, f"{v.on_time_pct:.1f}", ";".join(v.domains))
             for v in vendors],
        ),
        "erp/items.csv": _csv(
            ["part_number", "description", "single_source", "buy_responsibility"],
            [(i.part_number, i.description, _yn(i.single_source),
              "turnkey" if i.turnkey else "consigned") for i in items],
        ),
        "erp/approved_sources.csv": _csv(
            ["part_number", "vendor_id", "unit_price", "lead_time_days", "primary"],
            [(s.part_number, s.vendor_id, f"{s.unit_price:.2f}", s.lead_time_days, _yn(s.primary))
             for s in sources],
        ),
        "erp/po_lines.csv": _csv(
            ["po_number", "vendor_id", "ship_to_cm", "order_date", "line_no", "part_number",
             "qty_ordered", "qty_received", "unit_price", "promised_date"],
            [(r.po_number, r.vendor_id, CM[0], _us(r.order_date), r.line_no, r.part_number,
              _qty(r.qty), _qty(r.qty_received), f"{r.unit_price:.2f}", _us(r.promised_date))
             for r in po_rows],
        ),
        "erp/build_schedule.csv": _csv(
            ["work_order", "product_sku", "cm_id", "qty", "start_date", "status"],
            [(w.work_order, w.sku, CM[0], w.qty, _us(w.start_date), w.status)
             for w in story.WORK_ORDERS],
        ),
        "plm/bom.csv": _csv(
            ["product_sku", "product_name", "part_number", "qty_per"],
            [(sku, story.PRODUCTS[sku], pn, qty)
             for sku in story.PRODUCTS for pn, uses in bom.items() if (qty := uses.get(sku))],
        ),
        "cm/inventory_report.csv": _csv(
            ["report_date", "cm_id", "part_number", "on_hand", "allocated"],
            [(story.INVENTORY_REPORT_DATE.isoformat(), CM[0], s.part_number, s.on_hand,
              s.allocated) for s in stock],
        ),
        "contracts/contract_terms.csv": _csv(
            ["term_id", "vendor_id", "cm_id", "part_number", "term", "value", "document_title",
             "document_ref", "clause", "effective_from", "effective_to", "entered_by"],
            [(t.term_id, t.party[1] if t.party[0] == "vendor" else "",
              t.party[1] if t.party[0] == "cm" else "", t.part_number, t.term, t.value,
              t.document_title, t.document_ref, t.clause, t.effective_from.isoformat(),
              t.effective_to.isoformat() if t.effective_to else "", story.TERMS_ENTERED_BY)
             for t in story.TERMS],
        ),
    }  # fmt: skip
    manifest = {
        "seed": seed,
        "sim_date": SIM_DATE.isoformat(),
        "checklist": [
            {"item": c.item, "where": c.where, "records": list(c.records)} for c in story.CHECKLIST
        ],
        "planted_rejections": [
            {"file": "erp/po_lines.csv", "row": bad_row, "why": "unknown part 9999-Z"}
        ],
        "approve_terms": [t.term_id for t in story.TERMS if t.approve],
        "terms_approved_by": story.TERMS_APPROVED_BY,
    }
    return World(exports=exports, manifest=manifest)


def write_world(world: World, root: Path) -> Path:
    for rel, content in world.exports.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    (root / "inbox").mkdir(parents=True, exist_ok=True)
    (root / "inbox" / ".gitkeep").write_text("")
    (root / "manifest.json").write_text(json.dumps(world.manifest, indent=2) + "\n")
    return root


# --- Background company ----------------------------------------------------------------------


def _story_vendor_ids() -> set[str]:
    return {v.vendor_id for v in story.VENDORS}


def _background_vendors(rng: random.Random) -> list[Vendor]:
    vendors = []
    for n, name in enumerate(BACKGROUND_VENDORS, start=111):
        domain = name.lower().replace(" ", "") + ".example"
        region = rng.choice(("NA", "NA", "APAC", "EU"))
        vendors.append(Vendor(f"V{n}", name, region, round(rng.uniform(78, 98), 1), (domain,)))
    return vendors


def _background_items(rng: random.Random) -> list[Item]:
    taken = {i.part_number[:4] for i in story.ITEMS} | {"9999"}
    numbers = [n for n in range(1000, 9900) if str(n) not in taken]
    picked = rng.sample(numbers, CONSIGNED_COUNT + TURNKEY_COUNT)
    items = []
    for n, number in enumerate(picked):
        turnkey = n >= CONSIGNED_COUNT
        letter, noun, variants = rng.choice(TURNKEY_KINDS if turnkey else CONSIGNED_KINDS)
        description = f"{noun}, {rng.choice(variants)}"
        items.append(
            Item(f"{number}-{letter}", description, single_source=rng.random() < 0.6,
                 turnkey=turnkey)
        )  # fmt: skip
    return items


def _bom_entry(rng: random.Random, item: Item) -> dict[str, int]:
    weights = {"R1": 0.55, "A1": 0.4, "D1": 0.2}
    skus = [sku for sku, w in weights.items() if rng.random() < w] or [rng.choice(list(weights))]
    per = (10, 20, 40) if item.turnkey else (1, 1, 1, 2, 2, 4, 6, 8)
    return {sku: rng.choice(per) for sku in skus}


def _demand(uses: dict[str, int]) -> list[tuple[date, int]]:
    """(need-by date, qty) for every build in the horizon that uses the part (PRD §5b)."""
    end = SIM_DATE + timedelta(days=HORIZON_DAYS)
    return [
        (subtract_working_days(w.start_date, DOCK_TO_BUILD_DAYS), w.qty * uses[w.sku])
        for w in story.WORK_ORDERS
        if w.status in DEMAND_STATUSES and SIM_DATE <= w.start_date <= end and w.sku in uses
    ]


def _calm_supply(
    rng: random.Random, part_number: str, uses: dict[str, int], price: float
) -> tuple[Stock, list[tuple]]:
    """Stock and two open deliveries sized with margin, each landing well before the builds
    it serves: stock covers February, a delivery in late February covers March, one in early
    March covers April and May."""
    needs = _demand(uses)
    early = sum(q for day, q in needs if day < d(3, 1))
    march = sum(q for day, q in needs if d(3, 1) <= day < d(3, 30))
    later = sum(q for day, q in needs if day >= d(3, 30))
    margin = rng.uniform(1.15, 1.6)
    on_hand = _pack(early * margin + rng.randint(5, 60))
    stock = Stock(part_number, on_hand, min(on_hand // 10, rng.randint(0, 20)))
    deliveries = []
    for window, qty, promised in (
        ("march", march, d(2, rng.randint(15, 22))),
        ("later", later, d(3, rng.randint(8, 12))),
    ):
        if qty:
            ordered = promised - timedelta(days=rng.choice((35, 42, 49, 56)))
            deliveries.append((window, ordered, _pack(qty * margin), 0, price, promised))
    if rng.random() < 0.35:  # history: a delivery received in full in January
        qty = _pack(rng.randint(40, 400))
        deliveries.append(("history", d(11, 30, 2026), qty, None, price, d(1, 14)))
    return stock, deliveries


def _number_background_pos(rng: random.Random, lines: list) -> list[Line]:
    """Group background deliveries into multi-line POs (one per vendor and delivery window,
    dated at the earliest order) numbered outside the story's range; every line keeps its own
    promised date."""
    story_lines = [r for r in lines if isinstance(r, Line)]
    groups: dict[tuple[str, str], list] = {}
    for part, vendor, window, ordered, qty, received, price, promised in (
        r for r in lines if not isinstance(r, Line)
    ):
        groups.setdefault((window, vendor), []).append(
            (ordered, part, qty, received, price, promised)
        )
    rank = {"history": 0, "march": 1, "later": 2}
    numbered, po = [], 10400
    for (_window, vendor), parts in sorted(groups.items(), key=lambda g: (rank[g[0][0]], g[0][1])):
        po += rng.randint(1, 3)
        ordered = min(p[0] for p in parts)
        for line_no, (_, part, qty, received, price, promised) in enumerate(sorted(parts), start=1):
            got = qty if received is None else received
            numbered.append(
                Line(str(po), vendor, ordered, line_no, part, qty, got, price, promised)
            )
    return story_lines + numbered


# --- Formatting, the way each source system exports ------------------------------------------


def _csv(header: list[str], rows) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return out.getvalue()


def _us(day: date) -> str:
    return day.strftime("%m/%d/%Y")


def _yn(flag: bool) -> str:
    return "Y" if flag else "N"


def _qty(n: int) -> str:
    return f"{n:,}"  # the ERP writes thousands separators: "1,200"


def _pack(qty: float) -> int:
    step = 50 if qty > 500 else 10
    return max(step, ceil(qty / step) * step)
