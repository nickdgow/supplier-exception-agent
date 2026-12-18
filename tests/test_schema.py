"""Constraints that encode product rules in the database (PRD §7, §8b, §9).

Each test inserts a row that breaks one rule and expects Postgres to refuse it,
so the rule holds even if application code forgets to check.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Action,
    ApprovedSource,
    AutonomyPolicy,
    ContractManufacturer,
    ContractTerm,
    EvalCase,
    Inventory,
    Message,
    Part,
    Playbook,
    POLine,
    PurchaseOrder,
    SenderDomain,
    Settings,
    Supplier,
    SupplierException,
)


def _refused(session: Session, row: object) -> None:
    session.add(row)
    with pytest.raises(IntegrityError):
        session.flush()


def _supplier(db: Session) -> Supplier:
    s = Supplier(name="Acme Plastics", region="APAC")
    db.add(s)
    db.flush()
    return s


def _cm(db: Session, name: str = "Meridian Assembly") -> ContractManufacturer:
    cm = ContractManufacturer(name=name, region="NA")
    db.add(cm)
    db.flush()
    return cm


def _part(db: Session, pn: str = "4410-B") -> Part:
    p = Part(part_number=pn, description="Housing", single_source=False)
    db.add(p)
    db.flush()
    return p


def _message(db: Session) -> Message:
    m = Message(
        received_at=datetime(2027, 2, 10, 9, 0, tzinfo=UTC),
        sender="ops@acme.example",
        subject="PO 10233 update",
        body="Remaining 300 pcs will ship 3/14.",
    )
    db.add(m)
    db.flush()
    return m


def test_migrations_match_models(db_engine):
    """A model changed without a migration (or vice versa) fails here."""
    command.check(Config("alembic.ini"))


def test_commercial_change_can_never_be_auto_closed(db):
    _refused(
        db, AutonomyPolicy(exception_type="commercial_change", stage="auto_close", source="replay")
    )


def test_delay_can_be_auto_closed(db):
    db.add(AutonomyPolicy(exception_type="delay", stage="auto_close", source="replay"))
    db.flush()


def test_accepted_without_edit_cannot_exceed_cases(db):
    _refused(
        db,
        AutonomyPolicy(
            exception_type="delay", stage="approve_all", cases=10, accepted_without_edit=11
        ),
    )


def test_rejection_requires_reason_code(db):
    exc = SupplierException(message_id=_message(db).id, type="delay", state="awaiting_approval")
    db.add(exc)
    db.flush()
    _refused(db, Action(exception_id=exc.id, proposed_action="accept", decision="rejected"))


def test_edit_requires_reason_code(db):
    exc = SupplierException(message_id=_message(db).id, type="delay", state="awaiting_approval")
    db.add(exc)
    db.flush()
    _refused(db, Action(exception_id=exc.id, proposed_action="accept", decision="edited"))


def test_approval_needs_no_reason_code(db):
    exc = SupplierException(message_id=_message(db).id, type="delay", state="awaiting_approval")
    db.add(exc)
    db.flush()
    db.add(Action(exception_id=exc.id, proposed_action="accept", decision="approved"))
    db.flush()


def test_unknown_exception_state_refused(db):
    _refused(db, SupplierException(message_id=_message(db).id, type="delay", state="resolved"))


def test_unknown_exception_type_refused(db):
    _refused(db, SupplierException(message_id=_message(db).id, type="lost_in_transit", state="new"))


def test_one_message_can_create_several_exceptions(db):
    msg = _message(db)
    db.add_all(
        [
            SupplierException(message_id=msg.id, type="delay", state="new"),
            SupplierException(message_id=msg.id, type="commercial_change", state="new"),
        ]
    )
    db.flush()


def test_exception_cannot_supersede_itself(db):
    exc = SupplierException(message_id=_message(db).id, type="delay", state="new")
    db.add(exc)
    db.flush()
    exc.supersedes_exception_id = exc.id
    with pytest.raises(IntegrityError):
        db.flush()


def test_qty_received_cannot_exceed_qty(db):
    po = PurchaseOrder(po_number="10233", supplier_id=_supplier(db).id, ship_to_cm_id=_cm(db).id)
    db.add(po)
    db.flush()
    _refused(
        db,
        POLine(
            po_id=po.id,
            line_no=1,
            part_id=_part(db).id,
            qty=500,
            qty_received=501,
            unit_price=Decimal("1.25"),
            promised_date=date(2027, 2, 21),
        ),
    )


def test_po_line_numbers_unique_within_po(db):
    po = PurchaseOrder(po_number="10233", supplier_id=_supplier(db).id, ship_to_cm_id=_cm(db).id)
    db.add(po)
    db.flush()
    part = _part(db)
    line = dict(
        po_id=po.id,
        line_no=1,
        part_id=part.id,
        qty=10,
        unit_price=Decimal("1"),
        promised_date=date(2027, 2, 21),
    )
    db.add(POLine(**line))
    db.flush()
    _refused(db, POLine(**line))


def test_allocated_cannot_exceed_on_hand(db):
    _refused(
        db,
        Inventory(
            part_id=_part(db).id, cm_id=_cm(db).id, on_hand=10, allocated=11, as_of=date(2027, 2, 9)
        ),
    )


def test_only_one_primary_source_per_part(db):
    part = _part(db)
    a = Supplier(name="Acme Plastics", region="APAC")
    b = Supplier(name="Borealis Molding", region="NA")
    db.add_all([a, b])
    db.flush()
    db.add(
        ApprovedSource(
            part_id=part.id,
            supplier_id=a.id,
            unit_price=Decimal("1"),
            lead_time_days=30,
            is_primary=True,
        )
    )
    db.flush()
    _refused(
        db,
        ApprovedSource(
            part_id=part.id,
            supplier_id=b.id,
            unit_price=Decimal("1"),
            lead_time_days=56,
            is_primary=True,
        ),
    )


def test_settings_is_a_single_row(db):
    db.add(Settings(id=1, sim_date=date(2027, 2, 10), dock_to_build_days=5))
    db.flush()
    _refused(db, Settings(id=2, sim_date=date(2027, 2, 10), dock_to_build_days=5))


def test_part_buy_responsibility_must_be_oem_or_cm(db):
    _refused(db, Part(part_number="X-1", buy_responsibility="vendor"))


def test_inventory_is_held_per_contract_manufacturer(db):
    """The same part can sit at two CMs; one CM can't have two stock rows for it."""
    part = _part(db)
    a, b = _cm(db, "Meridian Assembly"), _cm(db, "Harbor Electronics")
    as_of = date(2027, 2, 9)
    db.add_all(
        [
            Inventory(part_id=part.id, cm_id=a.id, on_hand=5, allocated=0, as_of=as_of),
            Inventory(part_id=part.id, cm_id=b.id, on_hand=7, allocated=0, as_of=as_of),
        ]
    )
    db.flush()
    _refused(db, Inventory(part_id=part.id, cm_id=a.id, on_hand=1, allocated=0, as_of=as_of))


def test_resync_of_same_source_record_is_refused(db):
    """(source_system, external_id) is unique, so a re-sync can't create a duplicate."""
    db.add(Supplier(name="Acme Plastics", source_system="erp", external_id="V100"))
    db.flush()
    _refused(db, Supplier(name="ACME Plastics Inc", source_system="erp", external_id="V100"))


def test_same_external_id_from_another_system_is_allowed(db):
    db.add_all(
        [
            Supplier(name="Acme Plastics", source_system="erp", external_id="V100"),
            Supplier(name="Borealis Molding", source_system="procurement", external_id="V100"),
        ]
    )
    db.flush()


def test_messages_dedupe_on_message_id_header(db):
    row = dict(
        received_at=datetime(2027, 2, 10, 9, 0, tzinfo=UTC),
        sender="ops@acme.example",
        subject="PO 10233 update",
        body="Remaining 300 pcs will ship 3/14.",
        source_system="email",
        external_id="<abc123@acme.example>",
    )
    db.add(Message(**row))
    db.flush()
    _refused(db, Message(**row))


def test_quality_holds_can_route_to_a_quality_approver(db):
    db.add(
        Playbook(
            exception_type="quality_hold",
            severity="high",
            allowed_actions=["quarantine", "escalate"],
            approver="quality",
        )
    )
    db.flush()


def test_unknown_approver_role_refused(db):
    _refused(
        db,
        Playbook(
            exception_type="delay", severity="low", allowed_actions=["accept"], approver="cfo"
        ),
    )


def test_an_email_domain_belongs_to_one_sender(db):
    """Otherwise a sender could match two parties before the model call (PRD §10)."""
    a = Supplier(name="Acme Plastics")
    b = Supplier(name="Borealis Molding")
    db.add_all([a, b])
    db.flush()
    db.add(SenderDomain(supplier_id=a.id, domain="acme-plastics.example"))
    db.flush()
    _refused(db, SenderDomain(supplier_id=b.id, domain="acme-plastics.example"))


def test_a_cm_can_own_an_email_domain(db):
    """So an email from the contract manufacturer is recognized in code (decided 2026-12-18)."""
    db.add(SenderDomain(cm_id=_cm(db).id, domain="meridian-assembly.example"))
    db.flush()


def test_a_domain_belongs_to_a_supplier_or_a_cm_never_both_or_neither(db):
    s, cm = _supplier(db), _cm(db)
    _refused_by(
        db,
        SenderDomain(supplier_id=s.id, cm_id=cm.id, domain="x.example"),
        "ck_sender_domains_one_party",
    )
    db.rollback()
    _refused_by(db, SenderDomain(domain="y.example"), "ck_sender_domains_one_party")


def _refused_by(session: Session, row: object, constraint: str) -> None:
    """Refused, and by the named constraint, not some other rule."""
    session.add(row)
    with pytest.raises(IntegrityError) as err:
        session.flush()
    assert err.value.orig.diag.constraint_name == constraint


def test_cm_message_is_a_valid_type(db):
    """Messages from the contract manufacturer get their own route (PRD §6)."""
    db.add(
        SupplierException(message_id=_message(db).id, type="cm_message", state="awaiting_approval")
    )
    db.add(AutonomyPolicy(exception_type="cm_message", stage="approve_all", source="replay"))
    db.flush()


def test_cm_message_has_a_playbook_and_eval_cases(db):
    """Every table that lists exception types must accept the new one."""
    db.add(
        Playbook(
            exception_type="cm_message",
            severity="none",
            allowed_actions=["route_to_buyer"],
            approver="buyer",
        )
    )
    db.add(
        EvalCase(
            message_id=_message(db).id,
            expected_type="cm_message",
            split="dev",
            origin="hand_written",
        )
    )
    db.flush()


def test_cm_message_can_never_be_auto_closed(db):
    """A real CM slip classified and closed unseen is the failure this type exists to prevent."""
    _refused_by(
        db,
        AutonomyPolicy(exception_type="cm_message", stage="auto_close", source="replay"),
        "ck_autonomy_policy_auto_close_only_allowed_types",
    )


def test_cm_message_carries_no_impact_number(db):
    """Impact is computed per supplier PO line; a CM message has no computed severity."""
    _refused_by(
        db,
        SupplierException(message_id=_message(db).id, type="cm_message", severity="high"),
        "ck_exceptions_cm_message_has_no_severity",
    )


# PRD §6 taxonomy v1.1 (2026-12-17): three types broadened and renamed, one added.
NEW_TYPES = ["shipment_discrepancy", "commercial_change", "part_change", "request_to_us"]
RETIRED_TYPES = ["partial_shipment", "price_change", "substitution"]


@pytest.mark.parametrize("type_", NEW_TYPES)
def test_new_types_are_valid_in_every_typed_table(db, type_):
    msg = _message(db)
    db.add(SupplierException(message_id=msg.id, type=type_, state="new"))
    db.add(AutonomyPolicy(exception_type=type_, stage="approve_all", source="replay"))
    db.add(Playbook(exception_type=type_, severity="none", allowed_actions=[], approver="buyer"))
    db.add(EvalCase(message_id=msg.id, expected_type=type_, split="dev", origin="hand_written"))
    db.flush()


@pytest.mark.parametrize("type_", RETIRED_TYPES)
def test_retired_type_names_are_refused(db, type_):
    _refused_by(
        db,
        SupplierException(message_id=_message(db).id, type=type_, state="new"),
        "ck_exceptions_type_valid",
    )


def test_request_to_us_can_never_be_auto_closed(db):
    """The supplier is waiting on us, often holding a shipment: a person must answer."""
    _refused_by(
        db,
        AutonomyPolicy(exception_type="request_to_us", stage="auto_close", source="replay"),
        "ck_autonomy_policy_auto_close_only_allowed_types",
    )


# --- Contract terms (PRD §9): typed terms with the clause they come from, never the document --


def _term(db: Session, **overrides: object) -> ContractTerm:
    """A valid supplier term; each test breaks one thing."""
    fields: dict[str, object] = {
        "supplier_id": _supplier(db).id,
        "term": "price_fixed_until",
        "value_date": date(2027, 6, 30),
        "document_title": "Cobalt supply agreement",
        "document_ref": "clm://agreements/SA-0042",
        "clause": "§4.2",
        "effective_from": date(2026, 7, 1),
        "entered_by": "procurement.analyst",
    }
    fields.update(overrides)
    return ContractTerm(**fields)


def test_a_cited_supplier_term_is_accepted(db):
    db.add(_term(db))
    db.flush()


def test_unknown_contract_term_refused(db):
    _refused_by(db, _term(db, term="exclusivity"), "ck_contract_terms_term_valid")


def test_a_term_names_exactly_one_party(db):
    both = _term(db, cm_id=_cm(db).id)
    _refused_by(db, both, "ck_contract_terms_one_party")


def test_a_term_with_no_party_is_refused(db):
    _refused_by(db, _term(db, supplier_id=None), "ck_contract_terms_one_party")


def test_a_part_scoped_term_belongs_to_a_supplier(db):
    row = _term(
        db,
        supplier_id=None,
        cm_id=_cm(db).id,
        part_id=_part(db).id,
        term="schedule_change_notice_working_days",
        value_date=None,
        value_int=10,
    )
    _refused_by(db, row, "ck_contract_terms_part_needs_supplier")


def test_cm_terms_belong_to_the_cm(db):
    row = _term(db, term="schedule_change_notice_working_days", value_date=None, value_int=10)
    _refused_by(db, row, "ck_contract_terms_party_matches_term")


def test_supplier_terms_cannot_be_given_to_the_cm(db):
    row = _term(db, supplier_id=None, cm_id=_cm(db).id)
    _refused_by(db, row, "ck_contract_terms_party_matches_term")


@pytest.mark.parametrize(
    ("term", "values"),
    [
        ("price_fixed_until", {"value_date": None, "value_int": 30}),  # a date term needs a date
        ("pcn_notice_days", {"value_date": date(2027, 1, 1)}),  # a day count needs a number
        ("pcn_notice_days", {"value_date": None, "value_int": -5}),  # and it can't be negative
        ("surcharges_allowed", {"value_date": None, "value_int": 1}),  # a yes/no needs a boolean
        ("price_fixed_until", {"value_bool": True}),  # exactly one value, not two
    ],
)
def test_the_value_must_match_the_terms_type(db, term, values):
    _refused_by(db, _term(db, term=term, **values), "ck_contract_terms_value_matches_term")


def test_effective_to_cannot_precede_effective_from(db):
    row = _term(db, effective_from=date(2027, 1, 1), effective_to=date(2026, 12, 31))
    _refused_by(db, row, "ck_contract_terms_effective_range")


def test_every_term_cites_a_clause(db):
    _refused_by(db, _term(db, clause="  "), "ck_contract_terms_clause_present")


def test_an_approved_term_records_who_approved_it_and_when(db):
    _refused_by(db, _term(db, status="approved"), "ck_contract_terms_approval_recorded")


def test_a_proposed_term_carries_no_approval(db):
    row = _term(db, approved_by="ops.lead", approved_at=datetime(2027, 1, 5, tzinfo=UTC))
    _refused_by(db, row, "ck_contract_terms_approval_recorded")


def test_whoever_entered_a_term_cannot_approve_it(db):
    row = _term(
        db,
        status="approved",
        approved_by="procurement.analyst",
        approved_at=datetime(2027, 1, 5, tzinfo=UTC),
    )
    _refused_by(db, row, "ck_contract_terms_two_person_rule")
