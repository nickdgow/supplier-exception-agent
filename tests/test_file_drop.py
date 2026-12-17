"""File-drop connector: source-system exports in, canonical rows out (seed/README.md, PRD §15)."""

from datetime import UTC, date, datetime
from email.message import EmailMessage
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.connectors.file_drop import load_exports
from app.enums import Severity
from app.impact import Delivery
from app.impact.load import get_build_impact
from app.models import (
    Build,
    ContractManufacturer,
    Inventory,
    Message,
    MessageAttachment,
    Part,
    POLine,
    PurchaseOrder,
    Settings,
    Supplier,
    SupplierDomain,
)

SYNCED = datetime(2027, 2, 10, 6, 0, tzinfo=UTC)

# The PRD §5 demo slice, written the way each source system would export it.
EXPORTS = {
    "erp/contract_manufacturers.csv": "cm_id,name,region\nCM01,Meridian Assembly,NA\n",
    "erp/vendors.csv": (
        "vendor_id,vendor_name,region,on_time_pct,email_domains\n"
        "V100,Acme Plastics,APAC,87.5,acme-plastics.example;AcmeGroup.example\n"
    ),
    "erp/items.csv": (
        "part_number,description,single_source,buy_responsibility\n"
        "4410-B,Housing,N,consigned\n"
        "7700-T,Fastener kit,Y,turnkey\n"
    ),
    "erp/approved_sources.csv": (
        "part_number,vendor_id,unit_price,lead_time_days,primary\n4410-B,V100,1.25,30,Y\n"
    ),
    "erp/po_lines.csv": (
        "po_number,vendor_id,ship_to_cm,order_date,line_no,part_number,qty_ordered,"
        "qty_received,unit_price,promised_date\n"
        "10233,V100,CM01,12/01/2026,2,4410-B,500,200,1.25,02/21/2027\n"
        '10233,V100,CM01,12/01/2026,3,4410-B,"1,200",0,1.25,06/30/2027\n'
    ),
    "erp/build_schedule.csv": (
        "work_order,product_sku,cm_id,qty,start_date,status\nWO-5001,R1,CM01,40,03/09/2027,RELEASED\n"
    ),
    "plm/bom.csv": "product_sku,product_name,part_number,qty_per\nR1,Robot R1,4410-B,10\n",
    "cm/inventory_report.csv": (
        "report_date,cm_id,part_number,on_hand,allocated\n2027-02-08,CM01,4410-B,300,20\n"
    ),
}


def write_exports(root: Path, overrides: dict[str, str] | None = None) -> Path:
    for rel, content in {**EXPORTS, **(overrides or {})}.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    return root


def write_email(root: Path, name: str, *, attachment: bytes | None = None) -> None:
    msg = EmailMessage()
    msg["Message-ID"] = "<slip-10233@acme-plastics.example>"
    msg["Date"] = "Wed, 10 Feb 2027 09:15:00 +0000"
    msg["From"] = "Jo Rivera <jo.rivera@acme-plastics.example>"
    msg["To"] = "buyers@robotics.example"
    msg["Subject"] = "RE: PO 10233 schedule"
    msg["References"] = "<po-10233@robotics.example> <ack-10233@acme-plastics.example>"
    msg.set_content("Due to a resin shortage the remaining 300 pcs of 4410-B will ship 3/14.")
    if attachment is not None:
        msg.add_attachment(
            attachment, maintype="application", subtype="pdf", filename="drawing-4410-B.pdf"
        )
    path = root / "inbox" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(msg))


def by_source(db, model, external_id):
    return db.scalars(select(model).where(model.external_id == external_id)).one()


def test_rows_land_in_canonical_tables_with_source_ids(db, tmp_path):
    load_exports(db, write_exports(tmp_path), synced_at=SYNCED)

    line = by_source(db, POLine, "10233:2")
    assert (line.qty, line.qty_received, line.promised_date) == (500, 200, date(2027, 2, 21))
    assert (line.source_system, line.synced_at) == ("erp", SYNCED)
    assert by_source(db, POLine, "10233:3").qty == 1200  # "1,200" in the export
    po = db.get(PurchaseOrder, line.po_id)
    assert db.get(ContractManufacturer, po.ship_to_cm_id).external_id == "CM01"

    stock = by_source(db, Inventory, "CM01:4410-B")
    assert (stock.on_hand, stock.allocated, stock.as_of) == (300, 20, date(2027, 2, 8))
    assert stock.source_system == "cm_report"

    # ERP vocabulary translated into ours.
    assert by_source(db, Part, "4410-B").buy_responsibility == "oem"
    turnkey = by_source(db, Part, "7700-T")
    assert (turnkey.buy_responsibility, turnkey.single_source) == ("cm", True)
    build = by_source(db, Build, "WO-5001")
    assert (build.status, build.start_date, build.qty) == ("released", date(2027, 3, 9), 40)


def test_loaded_exports_reproduce_the_prd_demo(db, tmp_path):
    load_exports(db, write_exports(tmp_path), synced_at=SYNCED)
    db.add(Settings(id=1, sim_date=date(2027, 2, 10), dock_to_build_days=5))
    db.flush()
    part = by_source(db, Part, "4410-B")
    cm = by_source(db, ContractManufacturer, "CM01")
    line = by_source(db, POLine, "10233:2")

    r = get_build_impact(db, part.id, cm.id, {line.id: [Delivery(date(2027, 3, 14), 300)]})
    assert r.severity == Severity.HIGH
    assert r.shortfall_start == date(2027, 3, 2)
    assert r.units_at_risk == 12


def test_reloading_the_same_exports_creates_no_duplicates(db, tmp_path):
    root = write_exports(tmp_path)
    write_email(root, "slip.eml")
    first = load_exports(db, root, synced_at=SYNCED)
    second = load_exports(db, root, synced_at=SYNCED)

    assert sum(first.inserted.values()) > 0
    assert sum(second.inserted.values()) == 0
    assert db.scalar(select(func.count()).select_from(POLine)) == 2
    assert db.scalar(select(func.count()).select_from(Message)) == 1


def test_reload_picks_up_a_changed_promised_date(db, tmp_path):
    load_exports(db, write_exports(tmp_path), synced_at=SYNCED)
    changed = EXPORTS["erp/po_lines.csv"].replace("200,1.25,02/21/2027", "200,1.25,03/14/2027")
    report = load_exports(
        db, write_exports(tmp_path, {"erp/po_lines.csv": changed}), synced_at=SYNCED
    )

    assert by_source(db, POLine, "10233:2").promised_date == date(2027, 3, 14)
    assert report.updated["po_lines"] == 2
    assert report.inserted["po_lines"] == 0


def test_row_with_unknown_part_is_rejected_and_the_rest_still_loads(db, tmp_path):
    bad = EXPORTS["erp/po_lines.csv"] + "10233,V100,CM01,12/01/2026,4,9999-Z,10,0,1.00,03/01/2027\n"
    report = load_exports(db, write_exports(tmp_path, {"erp/po_lines.csv": bad}), synced_at=SYNCED)

    assert [(r.file, r.row) for r in report.rejected] == [("erp/po_lines.csv", 4)]
    assert "9999-Z" in report.rejected[0].reason
    assert by_source(db, POLine, "10233:2").qty == 500


def test_unreadable_date_is_rejected(db, tmp_path):
    bad = (
        "work_order,product_sku,cm_id,qty,start_date,status\nWO-5001,R1,CM01,40,March 9,RELEASED\n"
    )
    report = load_exports(
        db, write_exports(tmp_path, {"erp/build_schedule.csv": bad}), synced_at=SYNCED
    )

    assert [(r.file, r.row) for r in report.rejected] == [("erp/build_schedule.csv", 2)]
    assert db.scalar(select(func.count()).select_from(Build)) == 0


def test_email_is_loaded_once_with_thread_and_attachment_metadata_only(db, tmp_path):
    root = write_exports(tmp_path)
    secret = b"%PDF-1.7 CONTROLLED DRAWING DATA"
    write_email(root, "slip.eml", attachment=secret)
    load_exports(db, root, synced_at=SYNCED)

    msg = by_source(db, Message, "<slip-10233@acme-plastics.example>")
    assert msg.source_system == "email"
    assert msg.sender == "jo.rivera@acme-plastics.example"
    assert msg.subject == "RE: PO 10233 schedule"
    assert msg.received_at == datetime(2027, 2, 10, 9, 15, tzinfo=UTC)
    assert msg.thread_id == "<po-10233@robotics.example>"  # root of the References chain
    assert "remaining 300 pcs of 4410-B will ship 3/14" in msg.body
    assert "CONTROLLED DRAWING DATA" not in msg.body

    att = db.scalars(select(MessageAttachment).where(MessageAttachment.message_id == msg.id)).one()
    assert (att.filename, att.mime_type, att.size_bytes) == (
        "drawing-4410-B.pdf",
        "application/pdf",
        len(secret),
    )


def test_vendor_email_domains_map_senders_to_the_supplier(db, tmp_path):
    load_exports(db, write_exports(tmp_path), synced_at=SYNCED)
    supplier = by_source(db, Supplier, "V100")
    domains = db.scalars(
        select(SupplierDomain.domain).where(SupplierDomain.supplier_id == supplier.id)
    ).all()
    assert set(domains) == {"acme-plastics.example", "acmegroup.example"}  # lowercased


@pytest.mark.parametrize("missing", ["erp/vendors.csv", "cm/inventory_report.csv"])
def test_missing_export_file_is_reported_not_fatal(db, tmp_path, missing):
    root = write_exports(tmp_path)
    (root / missing).unlink()
    report = load_exports(db, root, synced_at=SYNCED)
    assert missing in report.missing_files


def test_reloading_an_email_does_not_duplicate_its_attachments(db, tmp_path):
    root = write_exports(tmp_path)
    write_email(root, "slip.eml", attachment=b"%PDF-1.7")
    load_exports(db, root, synced_at=SYNCED)
    load_exports(db, root, synced_at=SYNCED)
    assert db.scalar(select(func.count()).select_from(MessageAttachment)) == 1
