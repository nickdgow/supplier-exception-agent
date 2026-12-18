"""ORM models for PRD §9. Product rules that the database can enforce are CHECK constraints here.

Tables copied in from a customer system (ERP, PLM, inbox, CM reports) carry SourceMixin: which
system the row came from, its ID there, and when it was synced. The schema is our own canonical
model; per-system connectors map into it (PRD §15). Nothing here is written back to a source.

After changing a model: `alembic revision --autogenerate -m "..."`, read the file, then upgrade.
"""

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.enums import (
    AUTO_CLOSABLE_TYPES,
    BOOL_TERMS,
    CM_TERMS,
    DATE_TERMS,
    INT_TERMS,
    OPEN_JOB_STATUSES,
    Approver,
    AutonomyStage,
    BuildStatus,
    BuyResponsibility,
    Decision,
    EvalOrigin,
    EvalSplit,
    ExceptionState,
    ExceptionType,
    JobStatus,
    MatchPath,
    PolicySource,
    ReasonCode,
    RunOutcome,
    Severity,
    TermKind,
    TermStatus,
)

__all__ = [
    "Base",
    "Supplier",
    "SenderDomain",
    "ContractManufacturer",
    "ContractTerm",
    "Part",
    "ApprovedSource",
    "PurchaseOrder",
    "POLine",
    "Inventory",
    "Product",
    "BomLine",
    "Build",
    "Message",
    "MessageAttachment",
    "SupplierException",
    "Action",
    "Playbook",
    "AutonomyPolicy",
    "Settings",
    "AuditLog",
    "EvalCase",
    "AgentRun",
    "AgentJob",
]


def _in(column: str, values: type[StrEnum] | tuple[StrEnum, ...]) -> str:
    return f"{column} IN ({', '.join(f"'{v.value}'" for v in values)})"


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class SourceMixin:
    """Where a synced row came from. Unique per (source_system, external_id) so re-syncs upsert."""

    source_system: Mapped[str] = mapped_column(String(50), server_default="manual")
    external_id: Mapped[str | None] = mapped_column(String(200))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


def _source_unique() -> UniqueConstraint:
    return UniqueConstraint("source_system", "external_id")


# --- Supply side -------------------------------------------------------------


class Supplier(SourceMixin, Base):
    __tablename__ = "suppliers"
    __table_args__ = (
        CheckConstraint("on_time_pct BETWEEN 0 AND 100", name="on_time_pct_range"),
        _source_unique(),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    region: Mapped[str | None] = mapped_column(String(50))
    on_time_pct: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))


class SenderDomain(Base):
    """Email domains a supplier or the contract manufacturer sends from, so a sender is matched in
    code before any model call (PRD §10). CM domains decided 2026-12-18: a CM email is then a fact
    code can check, not only the model's reading of the text."""

    __tablename__ = "sender_domains"
    __table_args__ = (
        CheckConstraint("(supplier_id IS NULL) <> (cm_id IS NULL)", name="one_party"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"), index=True)
    cm_id: Mapped[int | None] = mapped_column(ForeignKey("contract_manufacturers.id"), index=True)
    domain: Mapped[str] = mapped_column(String(255), unique=True)  # stored lowercase


class ContractManufacturer(SourceMixin, Base):
    """Where builds happen. Consigned parts ship here; inventory is the stock held here."""

    __tablename__ = "contract_manufacturers"
    __table_args__ = (_source_unique(),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    region: Mapped[str | None] = mapped_column(String(50))


def _value_matches_term() -> str:
    """Exactly one value column is set, and it is the one the term's type uses."""
    columns = {"value_date": DATE_TERMS, "value_int": INT_TERMS, "value_bool": BOOL_TERMS}
    cases = []
    for column, terms in columns.items():
        unset = " AND ".join(f"{other} IS NULL" for other in columns if other != column)
        cases.append(f"({_in('term', terms)} AND {column} IS NOT NULL AND {unset})")
    return f"({' OR '.join(cases)}) AND (value_int IS NULL OR value_int >= 0)"


class ContractTerm(SourceMixin, Base):
    """A term of a signed agreement that the ERP doesn't hold, with the clause it comes from.

    Stores the term and a reference to where the document lives (the customer's CLM or drive),
    never the document itself: contracts stay in the customer's systems, owned by their legal team.
    Entered by hand today (source_system "manual"); a CLM connector would load the same rows.
    A term reaches the agent only once a second person has approved it (app/contracts.py).
    """

    __tablename__ = "contract_terms"
    __table_args__ = (
        CheckConstraint(_in("term", TermKind), name="term_valid"),
        CheckConstraint(_in("status", TermStatus), name="status_valid"),
        # A term is agreed with one party: a supplier, or the contract manufacturer.
        CheckConstraint("(supplier_id IS NULL) <> (cm_id IS NULL)", name="one_party"),
        CheckConstraint("part_id IS NULL OR supplier_id IS NOT NULL", name="part_needs_supplier"),
        CheckConstraint(
            f"({_in('term', CM_TERMS)}) = (cm_id IS NOT NULL)", name="party_matches_term"
        ),
        CheckConstraint(_value_matches_term(), name="value_matches_term"),
        CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from", name="effective_range"
        ),
        CheckConstraint("btrim(clause) <> ''", name="clause_present"),
        CheckConstraint(
            # Approver and time come together; approved needs them, proposed has neither.
            "(approved_by IS NULL) = (approved_at IS NULL)"
            " AND (status <> 'approved' OR approved_by IS NOT NULL)"
            " AND (status <> 'proposed' OR approved_by IS NULL)",
            name="approval_recorded",
        ),
        CheckConstraint("approved_by IS NULL OR approved_by <> entered_by", name="two_person_rule"),
        _source_unique(),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"), index=True)
    cm_id: Mapped[int | None] = mapped_column(ForeignKey("contract_manufacturers.id"), index=True)
    part_id: Mapped[int | None] = mapped_column(ForeignKey("parts.id"), index=True)
    term: Mapped[str] = mapped_column(String(50))
    value_date: Mapped[date | None] = mapped_column(Date)
    value_int: Mapped[int | None]
    value_bool: Mapped[bool | None]
    document_title: Mapped[str] = mapped_column(String(200))
    document_ref: Mapped[str | None] = mapped_column(String(500))  # where it lives, not its content
    clause: Mapped[str] = mapped_column(String(50))
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)  # inclusive; NULL = open-ended
    status: Mapped[str] = mapped_column(String(10), server_default=TermStatus.PROPOSED.value)
    entered_by: Mapped[str] = mapped_column(String(50))
    approved_by: Mapped[str | None] = mapped_column(String(50))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


class Part(SourceMixin, Base):
    __tablename__ = "parts"
    __table_args__ = (
        CheckConstraint(
            _in("buy_responsibility", BuyResponsibility), name="buy_responsibility_valid"
        ),
        _source_unique(),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    part_number: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    single_source: Mapped[bool] = mapped_column(server_default=text("false"))
    buy_responsibility: Mapped[str] = mapped_column(
        String(10), server_default=BuyResponsibility.OEM.value
    )


class ApprovedSource(SourceMixin, Base):
    __tablename__ = "approved_sources"
    __table_args__ = (
        UniqueConstraint("part_id", "supplier_id"),
        CheckConstraint("lead_time_days >= 0", name="lead_time_nonneg"),
        CheckConstraint("unit_price >= 0", name="unit_price_nonneg"),
        # At most one primary source per part.
        Index(
            "uq_approved_sources_one_primary",
            "part_id",
            unique=True,
            postgresql_where=text("is_primary"),
        ),
        _source_unique(),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"))
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    lead_time_days: Mapped[int]
    is_primary: Mapped[bool] = mapped_column(server_default=text("false"))


class PurchaseOrder(SourceMixin, Base):
    __tablename__ = "purchase_orders"
    __table_args__ = (_source_unique(),)

    id: Mapped[int] = mapped_column(primary_key=True)
    po_number: Mapped[str] = mapped_column(String(50), unique=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    # v1: every PO we place is for consigned parts, shipped straight to the CM.
    ship_to_cm_id: Mapped[int] = mapped_column(ForeignKey("contract_manufacturers.id"), index=True)
    order_date: Mapped[date | None] = mapped_column(Date)


class POLine(SourceMixin, Base):
    __tablename__ = "po_lines"
    __table_args__ = (
        UniqueConstraint("po_id", "line_no"),
        CheckConstraint("qty > 0", name="qty_positive"),
        CheckConstraint("qty_received >= 0 AND qty_received <= qty", name="qty_received_range"),
        CheckConstraint("unit_price >= 0", name="unit_price_nonneg"),
        _source_unique(),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    po_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"))
    line_no: Mapped[int]
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"), index=True)
    qty: Mapped[int]
    qty_received: Mapped[int] = mapped_column(server_default=text("0"))
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    promised_date: Mapped[date] = mapped_column(Date)


class Inventory(SourceMixin, Base):
    """Consigned stock at one CM, as of the CM's last inventory report."""

    __tablename__ = "inventory"
    __table_args__ = (
        CheckConstraint("on_hand >= 0", name="on_hand_nonneg"),
        CheckConstraint("allocated >= 0 AND allocated <= on_hand", name="allocated_range"),
        _source_unique(),
    )

    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"), primary_key=True)
    cm_id: Mapped[int] = mapped_column(ForeignKey("contract_manufacturers.id"), primary_key=True)
    on_hand: Mapped[int] = mapped_column(server_default=text("0"))
    allocated: Mapped[int] = mapped_column(server_default=text("0"))
    as_of: Mapped[date] = mapped_column(Date)  # date of the CM report; shows how stale stock is


# --- Demand side -------------------------------------------------------------


class Product(SourceMixin, Base):
    """Not listed in PRD §9, but boms and builds both reference a product."""

    __tablename__ = "products"
    __table_args__ = (_source_unique(),)

    id: Mapped[int] = mapped_column(primary_key=True)
    sku: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str] = mapped_column(String(200))


class BomLine(SourceMixin, Base):
    __tablename__ = "boms"
    __table_args__ = (CheckConstraint("qty_per > 0", name="qty_per_positive"), _source_unique())

    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), primary_key=True)
    part_id: Mapped[int] = mapped_column(ForeignKey("parts.id"), primary_key=True, index=True)
    qty_per: Mapped[int]


class Build(SourceMixin, Base):
    """A work order at a contract manufacturer."""

    __tablename__ = "builds"
    __table_args__ = (
        CheckConstraint("qty > 0", name="qty_positive"),
        CheckConstraint(_in("status", BuildStatus), name="status_valid"),
        _source_unique(),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    cm_id: Mapped[int] = mapped_column(ForeignKey("contract_manufacturers.id"), index=True)
    qty: Mapped[int]
    start_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), server_default=BuildStatus.PLANNED.value)


# --- Messages, exceptions, decisions ------------------------------------------


class Message(SourceMixin, Base):
    """external_id holds the email Message-ID header, so the same email is never ingested twice."""

    __tablename__ = "messages"
    __table_args__ = (_source_unique(),)

    id: Mapped[int] = mapped_column(primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    sender: Mapped[str] = mapped_column(String(320))
    # The From display name, kept so redaction can remove it before the model call (PRD §10).
    sender_name: Mapped[str | None] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    thread_id: Mapped[str | None] = mapped_column(String(200), index=True)


class MessageAttachment(Base):
    """Attachment metadata only. Contents are never stored or sent to the model (PRD §10)."""

    __tablename__ = "message_attachments"
    __table_args__ = (CheckConstraint("size_bytes >= 0", name="size_nonneg"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), index=True)
    filename: Mapped[str] = mapped_column(String(500))
    mime_type: Mapped[str] = mapped_column(String(200))
    size_bytes: Mapped[int]


class SupplierException(Base):
    __tablename__ = "exceptions"
    __table_args__ = (
        CheckConstraint(_in("type", ExceptionType), name="type_valid"),
        CheckConstraint(_in("state", ExceptionState), name="state_valid"),
        CheckConstraint(_in("severity", Severity), name="severity_valid"),
        CheckConstraint("supersedes_exception_id <> id", name="not_self_superseding"),
        # PRD §6: impact is computed per supplier PO line, so a CM message never gets a severity.
        CheckConstraint(
            f"type <> '{ExceptionType.CM_MESSAGE.value}' OR severity IS NULL",
            name="cm_message_has_no_severity",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), index=True)
    type: Mapped[str] = mapped_column(String(30))
    po_line_id: Mapped[int | None] = mapped_column(ForeignKey("po_lines.id"), index=True)
    extracted_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    severity: Mapped[str | None] = mapped_column(String(10))
    state: Mapped[str] = mapped_column(String(30), server_default=ExceptionState.NEW.value)
    # PRD §9 (decided 2026-12-18): for each fact, the email text it came from, checked in code.
    # Replaces a model-reported confidence score, which is unreliable.
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    supersedes_exception_id: Mapped[int | None] = mapped_column(ForeignKey("exceptions.id"))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Action(Base):
    __tablename__ = "actions"
    __table_args__ = (
        CheckConstraint(_in("decision", Decision), name="decision_valid"),
        CheckConstraint(_in("reason_code", ReasonCode), name="reason_code_valid"),
        # PRD §8b: an edit or rejection always carries a reason code.
        CheckConstraint(
            "decision NOT IN ('edited', 'rejected') OR reason_code IS NOT NULL",
            name="reason_required_for_edit_or_reject",
        ),
        CheckConstraint("review_seconds >= 0", name="review_seconds_nonneg"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    exception_id: Mapped[int] = mapped_column(ForeignKey("exceptions.id"), index=True)
    proposed_action: Mapped[str] = mapped_column(Text)
    draft_reply: Mapped[str | None] = mapped_column(Text)
    final_reply: Mapped[str | None] = mapped_column(Text)
    decision: Mapped[str | None] = mapped_column(String(10))
    reason_code: Mapped[str | None] = mapped_column(String(30))
    review_seconds: Mapped[int | None]
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _created_at()


# --- Policy and configuration ---------------------------------------------------


class Playbook(Base):
    __tablename__ = "playbook"
    __table_args__ = (
        UniqueConstraint("exception_type", "severity"),
        CheckConstraint(_in("exception_type", ExceptionType), name="type_valid"),
        CheckConstraint(_in("severity", Severity), name="severity_valid"),
        CheckConstraint(_in("approver", Approver), name="approver_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    exception_type: Mapped[str] = mapped_column(String(30))
    severity: Mapped[str] = mapped_column(String(10))
    allowed_actions: Mapped[list[str]] = mapped_column(JSONB)
    approver: Mapped[str] = mapped_column(String(20))


class AutonomyPolicy(Base):
    __tablename__ = "autonomy_policy"
    __table_args__ = (
        CheckConstraint(_in("exception_type", ExceptionType), name="type_valid"),
        CheckConstraint(_in("stage", AutonomyStage), name="stage_valid"),
        CheckConstraint(_in("source", PolicySource), name="source_valid"),
        CheckConstraint(
            "cases >= 0 AND accepted_without_edit >= 0 AND accepted_without_edit <= cases",
            name="counts_valid",
        ),
        # PRD §7: only "not an exception" and delays may ever be auto-closed.
        CheckConstraint(
            f"stage <> 'auto_close' OR {_in('exception_type', AUTO_CLOSABLE_TYPES)}",
            name="auto_close_only_allowed_types",
        ),
    )

    exception_type: Mapped[str] = mapped_column(String(30), primary_key=True)
    stage: Mapped[str] = mapped_column(String(20), server_default=AutonomyStage.SHADOW.value)
    cases: Mapped[int] = mapped_column(server_default=text("0"))
    accepted_without_edit: Mapped[int] = mapped_column(server_default=text("0"))
    source: Mapped[str] = mapped_column(String(10), server_default=PolicySource.REPLAY.value)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Settings(Base):
    """Single-row table (id is always 1): the simulation clock and planning constants."""

    __tablename__ = "settings"
    __table_args__ = (
        CheckConstraint("id = 1", name="single_row"),
        CheckConstraint("dock_to_build_days >= 0", name="dock_to_build_nonneg"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    sim_date: Mapped[date] = mapped_column(Date)
    dock_to_build_days: Mapped[int] = mapped_column(server_default=text("5"))
    # The andon cord (PRD §16): pausing autonomy sends every type back to human approval;
    # stopping the agent stops all model calls. Who, when and why go in audit_log.
    autonomy_paused: Mapped[bool] = mapped_column(server_default=text("false"))
    agent_stopped: Mapped[bool] = mapped_column(server_default=text("false"))
    # PRD §10: contact details are replaced with placeholders before any text reaches the model.
    redact_contact_details: Mapped[bool] = mapped_column(server_default=text("true"))


class AuditLog(Base):
    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = _created_at()
    actor: Mapped[str] = mapped_column(String(50))  # "agent", "system", or a user id
    event: Mapped[str] = mapped_column(String(100))  # e.g. "tool_call", "state_change"
    exception_id: Mapped[int | None] = mapped_column(ForeignKey("exceptions.id"), index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


class EvalCase(Base):
    __tablename__ = "eval_cases"
    __table_args__ = (
        CheckConstraint(_in("expected_type", ExceptionType), name="type_valid"),
        CheckConstraint(_in("split", EvalSplit), name="split_valid"),
        CheckConstraint(_in("origin", EvalOrigin), name="origin_valid"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), index=True)
    expected_type: Mapped[str] = mapped_column(String(30))
    expected_fields: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    expected_po_line_id: Mapped[int | None] = mapped_column(ForeignKey("po_lines.id"))
    expected_impact: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    expected_action: Mapped[str | None] = mapped_column(Text)
    split: Mapped[str] = mapped_column(String(10))
    origin: Mapped[str] = mapped_column(String(20))


# --- The agent (PRD §10) ----------------------------------------------------------


class AgentRun(Base):
    """One run of the agent on one message (PRD §9). `steps` and `error` are message content
    (purged with agent traces after 90 days); the rest is kept for cost and quality reporting.
    `retrieved` holds IDs only, never content."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint(_in("outcome", RunOutcome), name="outcome_valid"),
        CheckConstraint(
            f"match_path IS NULL OR {_in('match_path', MatchPath)}", name="match_path_valid"
        ),
        CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 AND cost_usd >= 0 AND latency_ms >= 0",
            name="counts_nonneg",
        ),
        CheckConstraint(
            f"outcome <> '{RunOutcome.ERROR.value}' OR error IS NOT NULL", name="error_explained"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"), index=True)
    exception_id: Mapped[int | None] = mapped_column(ForeignKey("exceptions.id"), index=True)
    model_requested: Mapped[str] = mapped_column(String(100))
    # What actually answered: a fallback or an alias can differ from what was asked for.
    model_served: Mapped[str | None] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(50))
    input_tokens: Mapped[int] = mapped_column(server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(server_default=text("0"))
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 6), server_default=text("0"))
    latency_ms: Mapped[int] = mapped_column(server_default=text("0"))
    outcome: Mapped[str] = mapped_column(String(20))
    error: Mapped[str | None] = mapped_column(Text)
    match_path: Mapped[str | None] = mapped_column(String(20))
    retrieved: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    started_at: Mapped[datetime] = _created_at()


class AgentJob(Base):
    """The worker's queue (PRD §10, decided 2026-12-18). The worker claims a queued job with
    SELECT ... FOR UPDATE SKIP LOCKED, so two workers never run the same message."""

    __tablename__ = "agent_jobs"
    __table_args__ = (
        CheckConstraint(_in("status", JobStatus), name="status_valid"),
        CheckConstraint("attempts >= 0", name="attempts_nonneg"),
        CheckConstraint(
            f"status <> '{JobStatus.FAILED.value}' OR last_error IS NOT NULL",
            name="failure_explained",
        ),
        Index(
            "uq_agent_jobs_one_open_per_message",
            "message_id",
            unique=True,
            postgresql_where=text(_in("status", OPEN_JOB_STATUSES)),
        ),
        Index("ix_agent_jobs_queue", "status", "available_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id"))
    status: Mapped[str] = mapped_column(String(20), server_default=JobStatus.QUEUED.value)
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    available_at: Mapped[datetime] = _created_at()
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
