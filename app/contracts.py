"""Contract terms in force, and their approval (PRD §9 contract_terms, §15).

Terms come from signed agreements (supply agreement, quality agreement, CM statement of work),
not from a system of record. They are entered by hand with the clause cited; only the term and a
reference to where the document lives are stored, never the document.

Rules:
- Only approved terms are in force, and approval takes a second person (two-person rule).
- A part-specific term beats the supplier-wide term of the same kind.
- Two approved terms in force for the same thing is ambiguous: raised, never guessed (rule 5).
- Where the ERP also holds a value (standard lead time), the two are compared and a disagreement
  is reported, not settled: the ERP owns transactional facts, the contract owns terms.

The caller passes the date (`settings.sim_date` in the app), never today's date (rule 2).
"""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.enums import TermKind, TermStatus
from app.models import ApprovedSource, AuditLog, ContractTerm


class ErpCheck(StrEnum):
    PROVISIONAL = "provisional"  # the ERP has no value yet (e.g. a new supplier or part)
    MATCHES_ERP = "matches_erp"
    CONFLICTS_WITH_ERP = "conflicts_with_erp"  # shown to the buyer; neither value wins silently


class AmbiguousContractTerm(Exception):
    """Two approved terms of the same kind are in force for the same supplier, part or CM."""


class ApprovalRefused(Exception):
    pass


@dataclass(frozen=True)
class TermInForce:
    term: TermKind
    value: date | int | bool
    document_title: str
    clause: str
    document_ref: str | None
    source_system: str
    erp_check: ErpCheck | None = None  # only for terms the ERP may also hold
    erp_value: int | None = None

    @property
    def citation(self) -> str:
        return f"{self.document_title} {self.clause}"


def terms_in_force(
    session: Session,
    *,
    on: date,
    supplier_id: int | None = None,
    cm_id: int | None = None,
    part_id: int | None = None,
) -> dict[TermKind, TermInForce]:
    """Approved terms in force on `on` for one supplier (optionally one of its parts) or the CM."""
    if (supplier_id is None) == (cm_id is None):
        raise ValueError("look up terms for exactly one party: a supplier or the CM")
    if part_id is not None and supplier_id is None:
        raise ValueError("part-specific terms belong to a supplier")

    party = (
        ContractTerm.supplier_id == supplier_id
        if supplier_id is not None
        else ContractTerm.cm_id == cm_id
    )
    parts = [ContractTerm.part_id.is_(None)]
    if part_id is not None:
        parts.append(ContractTerm.part_id == part_id)
    rows = session.scalars(
        select(ContractTerm).where(
            party,
            or_(*parts),
            ContractTerm.status == TermStatus.APPROVED,
            ContractTerm.effective_from <= on,
            or_(ContractTerm.effective_to.is_(None), ContractTerm.effective_to >= on),
        )
    ).all()

    chosen: dict[TermKind, ContractTerm] = {}
    for specific in (False, True):  # supplier-wide first, so part-specific terms overwrite them
        level = [r for r in rows if (r.part_id is not None) is specific]
        for kind in {TermKind(r.term) for r in level}:
            same = [r for r in level if r.term == kind]
            if len(same) > 1:
                cited = ", ".join(f"{r.document_title} {r.clause}" for r in same)
                raise AmbiguousContractTerm(f"{kind.value}: more than one term in force ({cited})")
            chosen[kind] = same[0]

    result = {}
    for kind, row in chosen.items():
        erp_check, erp_value = None, None
        if kind is TermKind.STANDARD_LEAD_TIME_DAYS and part_id is not None:
            erp_value = session.scalar(
                select(ApprovedSource.lead_time_days).where(
                    ApprovedSource.part_id == part_id, ApprovedSource.supplier_id == supplier_id
                )
            )
            if erp_value is None:
                erp_check = ErpCheck.PROVISIONAL
            elif erp_value == row.value_int:
                erp_check = ErpCheck.MATCHES_ERP
            else:
                erp_check = ErpCheck.CONFLICTS_WITH_ERP
        result[kind] = TermInForce(
            term=kind,
            value=_value(row),
            document_title=row.document_title,
            clause=row.clause,
            document_ref=row.document_ref,
            source_system=row.source_system,
            erp_check=erp_check,
            erp_value=erp_value,
        )
    return result


def approve_term(session: Session, term_id: int, *, approver: str, at: datetime) -> ContractTerm:
    """A second person confirms a proposed term against the signed document.

    `at` is the wall-clock decision time (an audit timestamp, so not the simulation clock).
    The audit entry holds IDs only, never the term's value or clause (CLAUDE.md rule 8).
    """
    row = session.get(ContractTerm, term_id, with_for_update=True)
    if row is None:
        raise ApprovalRefused(f"no contract term {term_id}")
    if row.status != TermStatus.PROPOSED:
        raise ApprovalRefused(f"only a proposed term can be approved; this one is {row.status}")
    if approver == row.entered_by:
        raise ApprovalRefused("a second person must approve: the approver entered this term")

    # Date ranges overlap (a NULL effective_to is open-ended).
    overlap = [
        or_(ContractTerm.effective_to.is_(None), ContractTerm.effective_to >= row.effective_from)
    ]
    if row.effective_to is not None:
        overlap.append(ContractTerm.effective_from <= row.effective_to)
    clash = session.scalar(
        select(ContractTerm.id).where(
            ContractTerm.id != row.id,
            ContractTerm.status == TermStatus.APPROVED,
            ContractTerm.term == row.term,
            ContractTerm.supplier_id.is_not_distinct_from(row.supplier_id),
            ContractTerm.cm_id.is_not_distinct_from(row.cm_id),
            ContractTerm.part_id.is_not_distinct_from(row.part_id),
            *overlap,
        )
    )
    if clash is not None:
        raise ApprovalRefused(
            f"overlaps approved contract term {clash}; end or retire it before approving this one"
        )

    row.status = TermStatus.APPROVED
    row.approved_by = approver
    row.approved_at = at
    session.add(
        AuditLog(
            actor=approver, event="contract_term_approved", payload={"contract_term_id": row.id}
        )
    )
    session.flush()
    return row


def _value(row: ContractTerm) -> date | int | bool:
    for value in (row.value_date, row.value_int, row.value_bool):
        if value is not None:
            return value
    raise ValueError(f"contract term {row.id} has no value")  # the CHECK constraint prevents this


__all__ = [
    "AmbiguousContractTerm",
    "ApprovalRefused",
    "ErpCheck",
    "TermInForce",
    "approve_term",
    "terms_in_force",
]
