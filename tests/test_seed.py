"""The synthetic company (PRD §9b; seed/STORY.md): generated around a hand-written story core.

These tests are the story's invariants. If any fails, the demo or an eval card no longer matches
the data, whatever else looks fine.
"""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.contracts import ErpCheck, terms_in_force
from app.enums import BuyResponsibility, Severity, TermKind
from app.impact import Delivery
from app.impact.load import get_build_impact
from app.models import (
    ApprovedSource,
    Build,
    ContractManufacturer,
    Inventory,
    Part,
    POLine,
    PurchaseOrder,
    SenderDomain,
    Supplier,
)
from seed.generate import SEED, build_world, write_world
from seed.load import load_seed

REPO = Path(__file__).resolve().parents[1]
SYNCED = datetime(2027, 2, 10, 6, 0, tzinfo=UTC)


@pytest.fixture(scope="module")
def world():
    return build_world(SEED)


@pytest.fixture(scope="module")
def _seeded(db_engine, tmp_path_factory):
    """Load the company once per module; each test then runs in a savepoint rolled back after."""
    conn = db_engine.connect()
    outer = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    root = write_world(build_world(SEED), tmp_path_factory.mktemp("seed"))
    report = load_seed(session, root, synced_at=SYNCED)
    session.commit()  # releases the savepoint into the outer transaction, rolled back below
    session.close()
    yield conn, report
    outer.rollback()
    conn.close()


@pytest.fixture
def db(_seeded):
    conn, _ = _seeded
    session = Session(bind=conn, join_transaction_mode="create_savepoint")
    savepoint = conn.begin_nested()
    yield session
    session.close()
    savepoint.rollback()


@pytest.fixture
def loaded(_seeded):
    return _seeded[1]


def one(db, model, external_id):
    return db.scalars(select(model).where(model.external_id == external_id)).one()


# --- Generation ------------------------------------------------------------------------------


def test_the_same_seed_writes_identical_files(tmp_path):
    a = write_world(build_world(SEED), tmp_path / "a")
    b = write_world(build_world(SEED), tmp_path / "b")

    files = sorted(p.relative_to(a) for p in a.rglob("*") if p.is_file())
    assert files
    assert all((a / f).read_bytes() == (b / f).read_bytes() for f in files)


def test_a_different_seed_changes_the_background_but_not_the_story():
    one_world, other = build_world(SEED), build_world(SEED + 1)

    assert one_world.exports["erp/items.csv"] != other.exports["erp/items.csv"]
    story_rows = [r for r in one_world.exports["erp/po_lines.csv"].splitlines() if "10233," in r]
    assert story_rows and all(r in other.exports["erp/po_lines.csv"] for r in story_rows)


def test_the_committed_exports_are_what_the_generator_writes(tmp_path):
    # The files in seed/exports are generated; editing them by hand would drift from the story.
    fresh = write_world(build_world(SEED), tmp_path)
    committed = REPO / "seed" / "exports"

    for path in sorted(p for p in fresh.rglob("*") if p.is_file()):
        rel = path.relative_to(fresh)
        assert (committed / rel).read_bytes() == path.read_bytes(), f"{rel} is stale: run make seed"


def test_the_company_is_at_prd_scale(world):
    items = world.exports["erp/items.csv"].splitlines()[1:]
    vendors = world.exports["erp/vendors.csv"].splitlines()[1:]
    products = {r.split(",")[0] for r in world.exports["plm/bom.csv"].splitlines()[1:]}

    assert 140 <= len(items) <= 160
    assert 22 <= len(vendors) <= 28
    assert products == {"R1", "A1", "D1"}


def test_every_email_domain_is_fictional(world):
    for row in world.exports["erp/vendors.csv"].splitlines()[1:]:
        for domain in row.rsplit(",", 1)[1].split(";"):
            assert domain.endswith(".example"), domain


# --- Loading ---------------------------------------------------------------------------------


def test_the_only_rejected_rows_are_the_planted_ones(world, loaded):
    planted = [(r["file"], r["row"]) for r in world.manifest["planted_rejections"]]

    assert planted
    assert [(r.file, r.row) for r in loaded.rejected] == planted


def test_loading_sets_the_simulation_clock(db, loaded):
    from app.models import Settings

    assert db.get(Settings, 1).sim_date == date(2027, 2, 10)


# --- The PRD demo ----------------------------------------------------------------------------


def _housing_impact(db, changes):
    part = one(db, Part, "4410-B")
    cm = one(db, ContractManufacturer, "CM01")
    line = one(db, POLine, "10233:2")
    return get_build_impact(db, part.id, cm.id, {line.id: changes})


def test_the_prd_demo_slip_puts_12_march_units_at_risk_from_march_2(db, loaded):
    r = _housing_impact(db, [Delivery(date(2027, 3, 14), 300)])

    assert (r.severity, r.shortfall_start, r.units_at_risk) == (Severity.HIGH, date(2027, 3, 2), 12)
    at_risk = [b for b in r.builds if b.units_at_risk]
    assert [db.get(Build, b.build_id).external_id for b in at_risk] == ["WO-5001"]


def test_the_partial_air_expedite_covers_march_with_little_buffer(db, loaded):
    # Card S04: 120 pcs by air on 2/26, the other 180 by sea on 3/14.
    r = _housing_impact(db, [Delivery(date(2027, 2, 26), 120), Delivery(date(2027, 3, 14), 180)])

    assert (r.severity, r.units_at_risk) == (Severity.MEDIUM, 0)


def test_nothing_is_short_before_any_supplier_writes(db, loaded):
    # A calm baseline: every exception in the demo comes from a message, not from the seed.
    cm = one(db, ContractManufacturer, "CM01")
    parts = db.scalars(select(Part).where(Part.buy_responsibility == BuyResponsibility.OEM)).all()

    high = [p.part_number for p in parts if get_build_impact(db, p.id, cm.id).severity == "high"]
    assert high == []


# --- What the eval cards and story messages rely on ------------------------------------------

CARD_LINES = {
    # external id: (part, qty, qty_received, promised date or None)
    "10233:2": ("4410-B", 500, 200, date(2027, 2, 21)),
    "10233:3": ("4410-B", 1200, 0, date(2027, 6, 30)),
    "10251:1": ("2210-M", 200, 0, None),
    "10262:1": ("5120-P", 60, 0, None),
    "10270:1": ("3105-L", 40, 0, date(2027, 2, 24)),
    "10288:1": ("6600-C", 150, 0, None),
    "10295:1": ("8015-X", 4000, 0, None),
    "10295:2": ("8015-X", 500, 0, None),
    "10301:1": ("3300-A", 100, 0, date(2027, 2, 15)),
    "10312:1": ("7020-E", 200, 0, date(2027, 2, 18)),
}


@pytest.mark.parametrize("external_id", CARD_LINES)
def test_po_lines_named_in_the_cards_exist_as_written(db, loaded, external_id):
    part_number, qty, received, promised = CARD_LINES[external_id]
    line = one(db, POLine, external_id)

    assert db.get(Part, line.part_id).part_number == part_number
    assert (line.qty, line.qty_received) == (qty, received)
    if promised:
        assert line.promised_date == promised


def test_the_cobalt_price_on_po_10288_is_84(db, loaded):
    assert one(db, POLine, "10288:1").unit_price == 84


@pytest.mark.parametrize(
    ("work_order", "sku", "qty", "start", "status"),
    [
        ("WO-5001", "R1", 40, date(2027, 3, 9), "released"),
        ("WO-5002", "D1", 6, date(2027, 2, 17), "released"),
        ("WO-5003", "A1", 10, None, "in_progress"),
    ],
)
def test_work_orders_named_in_the_cards_exist(db, loaded, work_order, sku, qty, start, status):
    from app.models import Product

    build = one(db, Build, work_order)
    assert (db.get(Product, build.product_id).external_id, build.qty, build.status) == (
        sku,
        qty,
        status,
    )
    if start:
        assert build.start_date == start


def test_consigned_stock_the_cards_mention_is_at_meridian(db, loaded):
    cm = one(db, ContractManufacturer, "CM01")
    stock = {p: db.get(Inventory, (one(db, Part, p).id, cm.id)) for p in ("2210-M", "5120-P")}

    assert stock["2210-M"].on_hand >= 180  # S06: 180 servos quarantined
    assert stock["5120-P"].on_hand >= 45  # S17: 45 packs near shelf life
    assert all(s.as_of == date(2027, 2, 8) for s in stock.values())


# --- The messy-data checklist (PRD §9b) ------------------------------------------------------


def test_every_checklist_item_is_planted_and_its_records_exist(db, world, loaded):
    models = {
        "part": Part,
        "supplier": Supplier,
        "po_line": POLine,
        "build": Build,
        "purchase_order": PurchaseOrder,
    }
    items = world.manifest["checklist"]

    assert len(items) >= 9
    for item in items:
        assert item["records"], item["item"]
        for record in item["records"]:
            kind, external_id = record.split(":", 1)
            one(db, models[kind], external_id)


def test_a_stale_past_due_line_has_no_update(db, loaded):
    sim = date(2027, 2, 10)
    stale = [
        line
        for line in db.scalars(select(POLine)).all()
        if line.promised_date < sim and line.qty_received < line.qty
    ]
    assert any(db.get(Part, line.part_id).part_number == "3300-A" for line in stale)


def test_one_supplier_answers_to_two_domains(db, loaded):
    nfe = one(db, Supplier, "V107")
    domains = set(db.scalars(select(SenderDomain.domain).where(SenderDomain.supplier_id == nfe.id)))

    assert domains == {"northfield-ec.example", "nfesupply.example"}


def test_the_cm_is_recognized_by_its_email_domain(db, loaded):
    """Meridian's emails (M15-M17 and the owner set) come from this domain."""
    meridian = one(db, ContractManufacturer, "CM01")
    domains = set(db.scalars(select(SenderDomain.domain).where(SenderDomain.cm_id == meridian.id)))
    assert domains == {"meridian-assembly.example"}


def test_the_housing_alternate_is_too_slow_and_the_servo_has_none(db, loaded):
    housing, servo = one(db, Part, "4410-B"), one(db, Part, "2210-M")
    housing_sources = db.scalars(
        select(ApprovedSource).where(ApprovedSource.part_id == housing.id)
    ).all()
    servo_sources = db.scalars(
        select(ApprovedSource).where(ApprovedSource.part_id == servo.id)
    ).all()

    alternate = [s for s in housing_sources if not s.is_primary]
    assert alternate and alternate[0].lead_time_days >= 56
    assert servo.single_source and len(servo_sources) == 1


def test_the_fastener_kit_is_bought_by_the_cm(db, loaded):
    assert one(db, Part, "7700-T").buy_responsibility == BuyResponsibility.CM


# --- Contract terms (STORY.md C1–C5) ---------------------------------------------------------


def test_c1_to_c4_are_approved_and_c5_is_not(db, loaded):
    sim = date(2027, 2, 10)
    cobalt, kestrel = one(db, Supplier, "V105"), one(db, Supplier, "V103")
    strand, meridian = one(db, Supplier, "V106"), one(db, ContractManufacturer, "CM01")
    servo, connector = one(db, Part, "2210-M"), one(db, Part, "8015-X")

    cobalt_terms = terms_in_force(db, on=sim, supplier_id=cobalt.id)
    assert cobalt_terms[TermKind.PRICE_FIXED_UNTIL].value == date(2027, 6, 30)
    assert cobalt_terms[TermKind.SURCHARGES_ALLOWED].value is False
    notice = terms_in_force(db, on=sim, cm_id=meridian.id)
    assert notice[TermKind.SCHEDULE_CHANGE_NOTICE_WORKING_DAYS].value == 10
    lead = terms_in_force(db, on=sim, supplier_id=kestrel.id, part_id=servo.id)[
        TermKind.STANDARD_LEAD_TIME_DAYS
    ]
    assert (lead.value, lead.erp_check) == (70, ErpCheck.CONFLICTS_WITH_ERP)
    strand_terms = terms_in_force(db, on=sim, supplier_id=strand.id, part_id=connector.id)
    assert TermKind.MOQ not in strand_terms


def test_the_manifest_is_written_beside_the_exports(tmp_path):
    root = write_world(build_world(SEED), tmp_path)

    manifest = json.loads((root / "manifest.json").read_text())
    assert manifest["seed"] == SEED and manifest["checklist"]
