"""File-drop connector: load source-system exports from a folder (seed/README.md, PRD §15).

Each source system's quirks are translated here, at the boundary: US dates and Y/N flags from the
ERP, its own words for buy responsibility and build status, ISO dates from the CM report, raw
.eml files from the inbox. Every row is upserted by (source_system, external_id), so loading the
same exports twice changes nothing. A row that can't be mapped is rejected with a reason and the
rest of the file still loads. Nothing is ever written back to a source.
"""

import csv
import email
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from email import policy
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.enums import BOOL_TERMS, DATE_TERMS, BuildStatus, BuyResponsibility, TermKind, TermStatus
from app.models import (
    ApprovedSource,
    AuditLog,
    BomLine,
    Build,
    ContractManufacturer,
    ContractTerm,
    Inventory,
    Message,
    MessageAttachment,
    Part,
    POLine,
    Product,
    PurchaseOrder,
    SenderDomain,
    Supplier,
)

ERP, PLM, CM_REPORT, EMAIL = "erp", "plm", "cm_report", "email"
# Procurement's onboarding sheet of contract terms, keyed from the signed documents. A CLM export
# would load the same rows as "clm".
MANUAL = "manual"
_TERMS = {kind.value: kind for kind in TermKind}

# The ERP's vocabulary, translated into ours.
_BUY = {"consigned": BuyResponsibility.OEM, "turnkey": BuyResponsibility.CM}
_BUILD_STATUS = {
    "PLANNED": BuildStatus.PLANNED,
    "RELEASED": BuildStatus.RELEASED,
    "IN_PROCESS": BuildStatus.IN_PROGRESS,
    "COMPLETE": BuildStatus.COMPLETED,
    "CANCELLED": BuildStatus.CANCELLED,
}


@dataclass(frozen=True)
class Rejection:
    file: str
    row: int  # line number in the file (header = 1); 0 for a whole file such as an email
    reason: str


@dataclass
class LoadReport:
    inserted: Counter[str] = field(default_factory=Counter)
    updated: Counter[str] = field(default_factory=Counter)
    rejected: list[Rejection] = field(default_factory=list)
    missing_files: list[str] = field(default_factory=list)
    # Approved contract terms that changed at source and went back to proposed.
    needs_reapproval: list[str] = field(default_factory=list)
    # Email domains listed for two parties in one load: kept with the first, for a person to fix.
    domain_conflicts: list[str] = field(default_factory=list)


class RowError(ValueError):
    """A source row that can't be mapped. It becomes a Rejection, never a partial load."""


def load_exports(session: Session, root: Path, *, synced_at: datetime) -> LoadReport:
    """Load every export under `root` into the canonical tables, in dependency order."""
    loader = _Loader(session, root, synced_at)
    loader.each_row("erp/contract_manufacturers.csv", loader.contract_manufacturer)
    loader.each_row("erp/vendors.csv", loader.vendor)
    loader.each_row("erp/items.csv", loader.item)
    loader.each_row("plm/bom.csv", loader.bom_line)
    loader.each_row("erp/approved_sources.csv", loader.approved_source)
    loader.each_row("erp/po_lines.csv", loader.po_line)
    loader.each_row("erp/build_schedule.csv", loader.build)
    loader.each_row("cm/inventory_report.csv", loader.inventory)
    loader.each_row("contracts/contract_terms.csv", loader.contract_term)
    loader.each_email("inbox")
    return loader.report


# --- value parsing: each source's formats ------------------------------------------------


def _us_date(value: str) -> date:
    try:
        return datetime.strptime(value.strip(), "%m/%d/%Y").date()
    except ValueError:
        raise RowError(f"unreadable date {value!r} (expected MM/DD/YYYY)") from None


def _iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise RowError(f"unreadable date {value!r} (expected YYYY-MM-DD)") from None


def _int(value: str) -> int:
    try:
        return int(value.replace(",", "").strip())
    except ValueError:
        raise RowError(f"unreadable number {value!r}") from None


def _decimal(value: str) -> Decimal | None:
    if not value.strip():
        return None
    try:
        return Decimal(value.replace(",", "").strip())
    except InvalidOperation:
        raise RowError(f"unreadable number {value!r}") from None


def _yes_no(value: str) -> bool:
    v = value.strip().upper()
    if v not in ("Y", "N"):
        raise RowError(f"expected Y or N, got {value!r}")
    return v == "Y"


def _lookup(mapping: dict[str, Any], value: str, what: str) -> Any:
    try:
        return mapping[value.strip()]
    except KeyError:
        raise RowError(f"unknown {what} {value!r}") from None


# --- loading -------------------------------------------------------------------------------


class _Loader:
    def __init__(self, session: Session, root: Path, synced_at: datetime) -> None:
        self.session = session
        self.root = root
        self.synced_at = synced_at
        self.report = LoadReport()
        self._seen: dict[tuple[type, str, str], Any] = {}  # rows already upserted in this load
        self._domain_owner: dict[str, str] = {}  # domain -> the row that claimed it in this load
        self._pending: list[tuple[str, str]] = []  # counts for the row in progress

    # generic machinery

    def each_row(self, rel: str, handle: Callable[[dict[str, str]], None]) -> None:
        path = self.root / rel
        if not path.exists():
            self.report.missing_files.append(rel)
            return
        with path.open(newline="") as f:
            for row_no, row in enumerate(csv.DictReader(f), start=2):
                self._guarded(rel, row_no, lambda r=row: handle(r))

    def _guarded(self, rel: str, row_no: int, work: Callable[[], None]) -> None:
        """Run one row in a savepoint: it loads completely or not at all."""
        self._pending = []
        try:
            with self.session.begin_nested():
                work()
        except RowError as exc:
            self.report.rejected.append(Rejection(rel, row_no, str(exc)))
            return
        except IntegrityError as exc:
            constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            reason = f"violates {constraint}" if constraint else "violates a database constraint"
            self.report.rejected.append(Rejection(rel, row_no, reason))
            return
        for kind, table in self._pending:
            (self.report.inserted if kind == "inserted" else self.report.updated)[table] += 1

    def upsert(self, model: type, source_system: str, external_id: str, **fields: Any) -> Any:
        key = (model, source_system, external_id)
        if key in self._seen:  # e.g. a PO header repeated on every one of its lines
            return self._seen[key]
        obj = self.session.scalars(
            select(model).where(
                model.source_system == source_system, model.external_id == external_id
            )
        ).one_or_none()
        if obj is None:
            obj = model(source_system=source_system, external_id=external_id, **fields)
            self.session.add(obj)
            self._pending.append(("inserted", model.__tablename__))
        else:
            for name, value in fields.items():
                setattr(obj, name, value)
            self._pending.append(("updated", model.__tablename__))
        obj.synced_at = self.synced_at
        self.session.flush()
        self._seen[key] = obj
        return obj

    def ref(self, model: type, source_system: str, external_id: str, what: str) -> int:
        """ID of an already-loaded row, or reject the current row."""
        found = self.session.scalar(
            select(model.id).where(
                model.source_system == source_system, model.external_id == external_id.strip()
            )
        )
        if found is None:
            raise RowError(f"unknown {what} {external_id.strip()!r}")
        return found

    # one handler per export

    def contract_manufacturer(self, row: dict[str, str]) -> None:
        cm = self.upsert(
            ContractManufacturer, ERP, row["cm_id"], name=row["name"], region=row["region"] or None
        )
        # Optional column: many ERPs hold no email domains for a CM.
        self._own_domains(row.get("email_domains") or "", f"CM {row['cm_id']}", cm_id=cm.id)

    def vendor(self, row: dict[str, str]) -> None:
        supplier = self.upsert(
            Supplier,
            ERP,
            row["vendor_id"],
            name=row["vendor_name"],
            region=row["region"] or None,
            on_time_pct=_decimal(row["on_time_pct"]),
        )
        self._own_domains(
            row["email_domains"], f"vendor {row['vendor_id']}", supplier_id=supplier.id
        )

    def _own_domains(
        self, raw: str, owner: str, *, supplier_id: int | None = None, cm_id: int | None = None
    ) -> None:
        """Each listed domain now belongs to this supplier or CM, whoever held it in an earlier
        load. Two parties claiming one domain in the same load is a conflict: the domain stays
        with the first and is reported, since the sender's domain decides how an email is routed.
        The row itself still loads, so a domain typo can't block a vendor's POs."""
        for domain in [d.strip().lower() for d in raw.split(";") if d.strip()]:
            claimed = self._domain_owner.setdefault(domain, owner)
            if claimed != owner:
                self.report.domain_conflicts.append(
                    f"{domain}: listed for {claimed} and {owner}; kept with {claimed}"
                )
                continue
            existing = self.session.scalars(
                select(SenderDomain).where(SenderDomain.domain == domain)
            ).one_or_none()
            if existing is None:
                self.session.add(SenderDomain(supplier_id=supplier_id, cm_id=cm_id, domain=domain))
            else:
                existing.supplier_id, existing.cm_id = supplier_id, cm_id
        self.session.flush()

    def item(self, row: dict[str, str]) -> None:
        self.upsert(
            Part,
            ERP,
            row["part_number"],
            part_number=row["part_number"].strip(),
            description=row["description"] or None,
            single_source=_yes_no(row["single_source"]),
            buy_responsibility=_lookup(_BUY, row["buy_responsibility"], "buy responsibility"),
        )

    def bom_line(self, row: dict[str, str]) -> None:
        sku, pn = row["product_sku"].strip(), row["part_number"].strip()
        part_id = self.ref(Part, ERP, pn, "part")
        qty_per = _int(row["qty_per"])
        product = self.upsert(Product, PLM, sku, sku=sku, name=row["product_name"])
        self.upsert(
            BomLine, PLM, f"{sku}:{pn}", product_id=product.id, part_id=part_id, qty_per=qty_per
        )

    def approved_source(self, row: dict[str, str]) -> None:
        pn, vid = row["part_number"].strip(), row["vendor_id"].strip()
        part_id = self.ref(Part, ERP, pn, "part")
        supplier_id = self.ref(Supplier, ERP, vid, "vendor")
        self.upsert(
            ApprovedSource,
            ERP,
            f"{pn}:{vid}",
            part_id=part_id,
            supplier_id=supplier_id,
            unit_price=_decimal(row["unit_price"]),
            lead_time_days=_int(row["lead_time_days"]),
            is_primary=_yes_no(row["primary"]),
        )

    def po_line(self, row: dict[str, str]) -> None:
        po_number, line_no = row["po_number"].strip(), _int(row["line_no"])
        supplier_id = self.ref(Supplier, ERP, row["vendor_id"], "vendor")
        cm_id = self.ref(ContractManufacturer, ERP, row["ship_to_cm"], "contract manufacturer")
        part_id = self.ref(Part, ERP, row["part_number"], "part")
        fields = dict(
            line_no=line_no,
            part_id=part_id,
            qty=_int(row["qty_ordered"]),
            qty_received=_int(row["qty_received"]),
            unit_price=_decimal(row["unit_price"]),
            promised_date=_us_date(row["promised_date"]),
        )
        order_date = _us_date(row["order_date"]) if row["order_date"].strip() else None
        po = self.upsert(
            PurchaseOrder,
            ERP,
            po_number,
            po_number=po_number,
            supplier_id=supplier_id,
            ship_to_cm_id=cm_id,
            order_date=order_date,
        )
        self.upsert(POLine, ERP, f"{po_number}:{line_no}", po_id=po.id, **fields)

    def build(self, row: dict[str, str]) -> None:
        product_id = self.ref(Product, PLM, row["product_sku"], "product")
        cm_id = self.ref(ContractManufacturer, ERP, row["cm_id"], "contract manufacturer")
        self.upsert(
            Build,
            ERP,
            row["work_order"].strip(),
            product_id=product_id,
            cm_id=cm_id,
            qty=_int(row["qty"]),
            start_date=_us_date(row["start_date"]),
            status=_lookup(_BUILD_STATUS, row["status"], "build status").value,
        )

    def inventory(self, row: dict[str, str]) -> None:
        cm, pn = row["cm_id"].strip(), row["part_number"].strip()
        cm_id = self.ref(ContractManufacturer, ERP, cm, "contract manufacturer")
        part_id = self.ref(Part, ERP, pn, "part")
        self.upsert(
            Inventory,
            CM_REPORT,
            f"{cm}:{pn}",
            part_id=part_id,
            cm_id=cm_id,
            on_hand=_int(row["on_hand"]),
            allocated=_int(row["allocated"]),
            as_of=_iso_date(row["report_date"]),
        )

    def contract_term(self, row: dict[str, str]) -> None:
        """A term keyed from a signed agreement. Loads as proposed: approval happens in the app.

        If an approved term changes at source (value, dates, scope or citation), its approval is
        withdrawn and logged: what the approver checked is no longer what is stored.
        """
        term_id = row["term_id"].strip()
        kind = _lookup(_TERMS, row["term"], "contract term")
        vendor, cm, pn = row["vendor_id"].strip(), row["cm_id"].strip(), row["part_number"].strip()
        raw = row["value"]
        if kind in DATE_TERMS:
            values = {"value_date": _iso_date(raw), "value_int": None, "value_bool": None}
        elif kind in BOOL_TERMS:
            values = {"value_date": None, "value_int": None, "value_bool": _yes_no(raw)}
        else:
            values = {"value_date": None, "value_int": _int(raw), "value_bool": None}
        effective_to = row["effective_to"].strip()
        fields = dict(
            supplier_id=self.ref(Supplier, ERP, vendor, "vendor") if vendor else None,
            cm_id=self.ref(ContractManufacturer, ERP, cm, "contract manufacturer") if cm else None,
            part_id=self.ref(Part, ERP, pn, "part") if pn else None,
            term=kind.value,
            **values,
            document_title=row["document_title"].strip(),
            document_ref=row["document_ref"].strip() or None,
            clause=row["clause"].strip(),
            effective_from=_iso_date(row["effective_from"]),
            effective_to=_iso_date(effective_to) if effective_to else None,
            entered_by=row["entered_by"].strip(),
        )
        existing = self.session.scalars(
            select(ContractTerm).where(
                ContractTerm.source_system == MANUAL, ContractTerm.external_id == term_id
            )
        ).one_or_none()
        changed = (
            existing is not None
            and existing.status == TermStatus.APPROVED
            and any(getattr(existing, name) != value for name, value in fields.items())
        )
        if changed:  # withdraw approval first, so the row never holds an approved new value
            existing.status, existing.approved_by, existing.approved_at = (
                TermStatus.PROPOSED,
                None,
                None,
            )
        term = self.upsert(ContractTerm, MANUAL, term_id, **fields)
        if changed:
            self.session.add(
                AuditLog(
                    actor="connector",
                    event="contract_term_changed_at_source",
                    payload={"contract_term_id": term.id},
                )
            )
            self.session.flush()
            self.report.needs_reapproval.append(term_id)

    def each_email(self, rel: str) -> None:
        folder = self.root / rel
        if not folder.is_dir():
            self.report.missing_files.append(f"{rel}/")
            return
        for path in sorted(folder.glob("*.eml")):
            self._guarded(f"{rel}/{path.name}", 0, lambda p=path: self.message(p))

    def message(self, path: Path) -> None:
        msg = email.message_from_bytes(path.read_bytes(), policy=policy.default)
        assert isinstance(msg, EmailMessage)
        message_id = (msg["Message-ID"] or "").strip()
        if not message_id:
            raise RowError("no Message-ID header")
        exists = self.session.scalar(
            select(Message.id).where(
                Message.source_system == EMAIL, Message.external_id == message_id
            )
        )
        if exists is not None:
            return  # emails never change; the same Message-ID is the same email

        try:
            received_at = parsedate_to_datetime(msg["Date"])
        except (TypeError, ValueError):
            raise RowError(f"unreadable Date header {msg['Date']!r}") from None
        references = (msg["References"] or "").split()
        thread_id = references[0] if references else (msg["In-Reply-To"] or message_id).strip()
        body_part = msg.get_body(preferencelist=("plain",))
        body = body_part.get_content() if body_part is not None else ""

        row = self.upsert(
            Message,
            EMAIL,
            message_id,
            received_at=received_at,
            sender=parseaddr(msg["From"] or "")[1].lower(),
            sender_name=parseaddr(msg["From"] or "")[0] or None,
            subject=msg["Subject"] or "",
            body=body,
            thread_id=thread_id,
        )
        for attachment in msg.iter_attachments():
            payload = attachment.get_payload(decode=True) or b""
            self.session.add(
                MessageAttachment(
                    message_id=row.id,
                    filename=attachment.get_filename() or "(unnamed)",
                    mime_type=attachment.get_content_type(),
                    size_bytes=len(payload),  # contents themselves are never stored
                )
            )
        self.session.flush()
