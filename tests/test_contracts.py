"""Contract terms in force (PRD §9 contract_terms): what the agent may cite, and who let it in."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.contracts import (
    AmbiguousContractTerm,
    ApprovalRefused,
    ErpCheck,
    approve_term,
    terms_in_force,
)
from app.enums import TermKind, TermStatus
from app.models import (
    ApprovedSource,
    AuditLog,
    ContractManufacturer,
    ContractTerm,
    Part,
    Supplier,
)

SIM = date(2027, 2, 10)
NOON = datetime(2027, 2, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def world(db: Session) -> dict[str, int]:
    cobalt = Supplier(name="Cobalt Metals")
    other = Supplier(name="Granite Castings")
    housing = Part(part_number="4410-B")
    bracket = Part(part_number="5120-A")
    meridian = ContractManufacturer(name="Meridian Assembly")
    db.add_all([cobalt, other, housing, bracket, meridian])
    db.flush()
    return {
        "cobalt": cobalt.id,
        "other": other.id,
        "housing": housing.id,
        "bracket": bracket.id,
        "meridian": meridian.id,
    }


def add_term(
    db: Session,
    supplier_id: int | None,
    term: TermKind,
    value: object,
    *,
    part_id: int | None = None,
    cm_id: int | None = None,
    status: TermStatus = TermStatus.APPROVED,
    effective_from: date = date(2026, 7, 1),
    effective_to: date | None = None,
    clause: str = "§4.2",
) -> ContractTerm:
    column = {date: "value_date", bool: "value_bool", int: "value_int"}[type(value)]
    approved = status is TermStatus.APPROVED
    row = ContractTerm(
        supplier_id=supplier_id,
        cm_id=cm_id,
        part_id=part_id,
        term=term,
        **{column: value},
        document_title="Supply agreement",
        document_ref="clm://agreements/SA-0042",
        clause=clause,
        effective_from=effective_from,
        effective_to=effective_to,
        status=status,
        entered_by="procurement.analyst",
        approved_by="ops.lead" if approved else None,
        approved_at=NOON if approved else None,
    )
    db.add(row)
    db.flush()
    return row


# --- Which terms are in force ------------------------------------------------------------


def test_an_approved_term_in_force_is_returned_with_its_citation(db, world):
    add_term(db, world["cobalt"], TermKind.PRICE_FIXED_UNTIL, date(2027, 6, 30))

    terms = terms_in_force(db, on=SIM, supplier_id=world["cobalt"])

    price = terms[TermKind.PRICE_FIXED_UNTIL]
    assert price.value == date(2027, 6, 30)
    assert price.citation == "Supply agreement §4.2"
    assert price.document_ref == "clm://agreements/SA-0042"
    assert price.source_system == "manual"


@pytest.mark.parametrize("status", [TermStatus.PROPOSED, TermStatus.RETIRED])
def test_only_approved_terms_reach_the_agent(db, world, status):
    add_term(db, world["cobalt"], TermKind.PCN_NOTICE_DAYS, 90, status=status)

    assert terms_in_force(db, on=SIM, supplier_id=world["cobalt"]) == {}


@pytest.mark.parametrize(
    ("effective_from", "effective_to", "in_force"),
    [
        (date(2026, 7, 1), date(2027, 2, 9), False),  # expired the day before
        (date(2026, 7, 1), date(2027, 2, 10), True),  # last day counts
        (date(2027, 2, 10), None, True),  # first day counts
        (date(2027, 2, 11), None, False),  # not yet in force
    ],
)
def test_terms_apply_only_inside_their_effective_dates(
    db, world, effective_from, effective_to, in_force
):
    add_term(
        db,
        world["cobalt"],
        TermKind.PCN_NOTICE_DAYS,
        90,
        effective_from=effective_from,
        effective_to=effective_to,
    )

    terms = terms_in_force(db, on=SIM, supplier_id=world["cobalt"])

    assert (TermKind.PCN_NOTICE_DAYS in terms) is in_force


def test_another_suppliers_terms_are_not_returned(db, world):
    add_term(db, world["other"], TermKind.PCN_NOTICE_DAYS, 30)

    assert terms_in_force(db, on=SIM, supplier_id=world["cobalt"]) == {}


def test_a_supplier_wide_term_applies_to_each_of_its_parts(db, world):
    add_term(db, world["cobalt"], TermKind.EOL_NOTICE_DAYS, 180)

    terms = terms_in_force(db, on=SIM, supplier_id=world["cobalt"], part_id=world["housing"])

    assert terms[TermKind.EOL_NOTICE_DAYS].value == 180


def test_a_part_specific_term_beats_the_supplier_wide_one(db, world):
    add_term(db, world["cobalt"], TermKind.MOQ, 500, clause="§3.1")
    add_term(db, world["cobalt"], TermKind.MOQ, 2000, part_id=world["housing"], clause="Sch. B")

    housing = terms_in_force(db, on=SIM, supplier_id=world["cobalt"], part_id=world["housing"])
    bracket = terms_in_force(db, on=SIM, supplier_id=world["cobalt"], part_id=world["bracket"])

    assert (housing[TermKind.MOQ].value, housing[TermKind.MOQ].clause) == (2000, "Sch. B")
    assert bracket[TermKind.MOQ].value == 500


def test_a_supplier_wide_lookup_ignores_part_specific_terms(db, world):
    add_term(db, world["cobalt"], TermKind.MOQ, 2000, part_id=world["housing"])

    assert terms_in_force(db, on=SIM, supplier_id=world["cobalt"]) == {}


def test_the_cms_statement_of_work_terms_are_looked_up_by_cm(db, world):
    add_term(
        db,
        None,
        TermKind.SCHEDULE_CHANGE_NOTICE_WORKING_DAYS,
        10,
        cm_id=world["meridian"],
        clause="SOW §6",
    )

    terms = terms_in_force(db, on=SIM, cm_id=world["meridian"])

    assert terms[TermKind.SCHEDULE_CHANGE_NOTICE_WORKING_DAYS].value == 10


@pytest.mark.parametrize(
    "scope",
    [{}, {"supplier_id": 1, "cm_id": 1}, {"cm_id": 1, "part_id": 1}],
)
def test_a_lookup_names_one_party(db, scope):
    with pytest.raises(ValueError):
        terms_in_force(db, on=SIM, **scope)


def test_two_approved_terms_in_force_for_the_same_thing_is_ambiguous(db, world):
    # PRD rule: ambiguity is raised, never guessed (e.g. two overlapping agreements).
    add_term(db, world["cobalt"], TermKind.PCN_NOTICE_DAYS, 90, clause="QA §7")
    add_term(db, world["cobalt"], TermKind.PCN_NOTICE_DAYS, 60, clause="SA §12")

    with pytest.raises(AmbiguousContractTerm, match="pcn_notice_days"):
        terms_in_force(db, on=SIM, supplier_id=world["cobalt"])


# --- Lead time: the one term the ERP may also hold ------------------------------------------


def _erp_lead_time(db: Session, world: dict[str, int], days: int) -> None:
    db.add(
        ApprovedSource(
            part_id=world["housing"], supplier_id=world["cobalt"], unit_price=1, lead_time_days=days
        )
    )
    db.flush()


def _lead_time(db: Session, world: dict[str, int]):
    terms = terms_in_force(db, on=SIM, supplier_id=world["cobalt"], part_id=world["housing"])
    return terms[TermKind.STANDARD_LEAD_TIME_DAYS]


def test_a_lead_time_the_erp_lacks_is_provisional(db, world):
    add_term(db, world["cobalt"], TermKind.STANDARD_LEAD_TIME_DAYS, 42, part_id=world["housing"])

    lead = _lead_time(db, world)

    assert (lead.erp_check, lead.erp_value) == (ErpCheck.PROVISIONAL, None)


def test_a_lead_time_that_matches_the_erp_is_confirmed(db, world):
    add_term(db, world["cobalt"], TermKind.STANDARD_LEAD_TIME_DAYS, 42, part_id=world["housing"])
    _erp_lead_time(db, world, 42)

    assert _lead_time(db, world).erp_check is ErpCheck.MATCHES_ERP


def test_a_lead_time_that_disagrees_with_the_erp_is_flagged_not_settled(db, world):
    add_term(db, world["cobalt"], TermKind.STANDARD_LEAD_TIME_DAYS, 42, part_id=world["housing"])
    _erp_lead_time(db, world, 30)

    lead = _lead_time(db, world)

    assert lead.value == 42  # the contract's value is reported as the contract's
    assert (lead.erp_check, lead.erp_value) == (ErpCheck.CONFLICTS_WITH_ERP, 30)


def test_terms_the_erp_never_holds_carry_no_erp_check(db, world):
    add_term(db, world["cobalt"], TermKind.PCN_NOTICE_DAYS, 90)

    terms = terms_in_force(db, on=SIM, supplier_id=world["cobalt"], part_id=world["housing"])

    assert terms[TermKind.PCN_NOTICE_DAYS].erp_check is None


# --- Approval: a second person checks the term against the document ---------------------------


def test_approving_a_term_puts_it_in_force_and_logs_ids_only(db, world):
    row = add_term(db, world["cobalt"], TermKind.PCN_NOTICE_DAYS, 90, status=TermStatus.PROPOSED)

    approve_term(db, row.id, approver="ops.lead", at=NOON)

    assert row.status == TermStatus.APPROVED
    assert (row.approved_by, row.approved_at) == ("ops.lead", NOON)
    assert TermKind.PCN_NOTICE_DAYS in terms_in_force(db, on=SIM, supplier_id=world["cobalt"])
    log = db.scalars(select(AuditLog).where(AuditLog.event == "contract_term_approved")).one()
    assert log.actor == "ops.lead"
    assert log.payload == {"contract_term_id": row.id}  # no values or clauses: IDs only


def test_whoever_entered_a_term_cannot_approve_it(db, world):
    row = add_term(db, world["cobalt"], TermKind.PCN_NOTICE_DAYS, 90, status=TermStatus.PROPOSED)

    with pytest.raises(ApprovalRefused, match="second person"):
        approve_term(db, row.id, approver="procurement.analyst", at=NOON)
    assert row.status == TermStatus.PROPOSED


@pytest.mark.parametrize("status", [TermStatus.APPROVED, TermStatus.RETIRED])
def test_only_a_proposed_term_can_be_approved(db, world, status):
    row = add_term(db, world["cobalt"], TermKind.PCN_NOTICE_DAYS, 90, status=status)

    with pytest.raises(ApprovalRefused, match="proposed"):
        approve_term(db, row.id, approver="quality.lead", at=NOON)


def test_approval_is_refused_while_another_approved_term_covers_the_same_dates(db, world):
    add_term(db, world["cobalt"], TermKind.PCN_NOTICE_DAYS, 90)  # open-ended from 2026-07-01
    row = add_term(
        db,
        world["cobalt"],
        TermKind.PCN_NOTICE_DAYS,
        60,
        status=TermStatus.PROPOSED,
        effective_from=date(2027, 7, 1),
    )

    with pytest.raises(ApprovalRefused, match="overlaps"):
        approve_term(db, row.id, approver="ops.lead", at=NOON)


def test_a_successor_term_can_be_approved_once_the_old_one_ends(db, world):
    add_term(db, world["cobalt"], TermKind.PCN_NOTICE_DAYS, 90, effective_to=date(2027, 6, 30))
    row = add_term(
        db,
        world["cobalt"],
        TermKind.PCN_NOTICE_DAYS,
        60,
        status=TermStatus.PROPOSED,
        effective_from=date(2027, 7, 1),
    )

    approve_term(db, row.id, approver="ops.lead", at=NOON)

    assert row.status == TermStatus.APPROVED


def test_a_part_specific_term_does_not_overlap_the_supplier_wide_one(db, world):
    add_term(db, world["cobalt"], TermKind.MOQ, 500)
    row = add_term(
        db,
        world["cobalt"],
        TermKind.MOQ,
        2000,
        part_id=world["housing"],
        status=TermStatus.PROPOSED,
    )

    approve_term(db, row.id, approver="ops.lead", at=NOON)

    assert row.status == TermStatus.APPROVED


def test_a_predecessor_term_can_be_approved_if_it_ends_before_the_new_one_starts(db, world):
    add_term(db, world["cobalt"], TermKind.PCN_NOTICE_DAYS, 60, effective_from=date(2027, 7, 1))
    row = add_term(
        db,
        world["cobalt"],
        TermKind.PCN_NOTICE_DAYS,
        90,
        status=TermStatus.PROPOSED,
        effective_to=date(2027, 6, 30),
    )

    approve_term(db, row.id, approver="ops.lead", at=NOON)

    assert row.status == TermStatus.APPROVED
