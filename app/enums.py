"""Fixed vocabularies from the PRD. Stored as text with CHECK constraints (see app/models.py)."""

from enum import StrEnum


class ExceptionType(StrEnum):  # PRD §6. One type per distinct next step for the buyer.
    DELAY = "delay"
    # short, over, wrong part, damaged in transit, missing packing list
    SHIPMENT_DISCREPANCY = "shipment_discrepancy"
    # price, surcharge, MOQ, payment terms, standard lead time, expedite fee quotes
    COMMERCIAL_CHANGE = "commercial_change"
    QUALITY_HOLD = "quality_hold"
    END_OF_LIFE = "end_of_life"
    # supplier proposes an alternate, or changes its own part (a PCN)
    PART_CHANGE = "part_change"
    # the supplier needs something from us before it ships
    REQUEST_TO_US = "request_to_us"
    NOT_EXCEPTION = "not_exception"
    # From the contract manufacturer, not a supplier: no PO-line impact, always seen by a human.
    CM_MESSAGE = "cm_message"


class ExceptionState(StrEnum):  # PRD §9
    NEW = "new"
    EXTRACTED = "extracted"
    MATCHED = "matched"
    IMPACT_ASSESSED = "impact_assessed"
    AWAITING_APPROVAL = "awaiting_approval"
    ACTIONED = "actioned"
    ESCALATED = "escalated"
    CLOSED = "closed"
    NEEDS_INFO = "needs_info"


class Severity(StrEnum):  # PRD §5b
    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Decision(StrEnum):
    APPROVED = "approved"
    EDITED = "edited"
    REJECTED = "rejected"


class ReasonCode(StrEnum):  # PRD §8b
    WRONG_PO = "wrong_po"
    WRONG_TYPE = "wrong_type"
    WRONG_IMPACT = "wrong_impact"
    ACTION_TOO_AGGRESSIVE = "action_too_aggressive"
    OTHER = "other"


class Approver(StrEnum):
    BUYER = "buyer"
    OPS_LEAD = "ops_lead"
    ENGINEERING = "engineering"
    QUALITY = "quality"  # quality holds: quality has its own approval path


class AutonomyStage(StrEnum):  # PRD §7
    SHADOW = "shadow"
    APPROVE_ALL = "approve_all"
    AUTO_CLOSE = "auto_close"


# PRD §7: only these types may ever reach Stage 2 (auto-close).
AUTO_CLOSABLE_TYPES = (ExceptionType.NOT_EXCEPTION, ExceptionType.DELAY)


class PolicySource(StrEnum):
    REPLAY = "replay"
    LIVE = "live"


class BuyResponsibility(StrEnum):
    """Who places the POs for a part (PRD §9). The agent only handles parts we buy."""

    OEM = "oem"  # consigned: we buy it and ship it to the contract manufacturer
    CM = "cm"  # turnkey: the contract manufacturer buys it under its own POs


class BuildStatus(StrEnum):
    PLANNED = "planned"
    RELEASED = "released"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


# Builds whose parts are still to be supplied, so they count as demand in impact (PRD §5b).
DEMAND_BUILD_STATUSES = (BuildStatus.PLANNED, BuildStatus.RELEASED)


class EvalSplit(StrEnum):
    DEV = "dev"
    TEST = "test"


class EvalOrigin(StrEnum):
    HAND_WRITTEN = "hand_written"
    GENERATED = "generated"


class TermKind(StrEnum):
    """Contract terms the agent uses that the ERP doesn't hold (PRD §9, contract_terms).

    Entered from the signed document (supply agreement, quality agreement, CM statement of work),
    with the clause cited. Only the term is stored, never the document.
    """

    PRICE_FIXED_UNTIL = "price_fixed_until"  # date; supply agreement
    SURCHARGES_ALLOWED = "surcharges_allowed"  # yes/no; supply agreement
    PCN_NOTICE_DAYS = "pcn_notice_days"  # days' notice before a part change; quality agreement
    EOL_NOTICE_DAYS = "eol_notice_days"  # days' notice before end-of-life; quality agreement
    STANDARD_LEAD_TIME_DAYS = "standard_lead_time_days"  # the ERP may hold this too: compared
    MOQ = "moq"
    # The CM's statement of work: notice owed before moving a build.
    SCHEDULE_CHANGE_NOTICE_WORKING_DAYS = "schedule_change_notice_working_days"


DATE_TERMS = (TermKind.PRICE_FIXED_UNTIL,)
BOOL_TERMS = (TermKind.SURCHARGES_ALLOWED,)
INT_TERMS = tuple(k for k in TermKind if k not in DATE_TERMS + BOOL_TERMS)
CM_TERMS = (TermKind.SCHEDULE_CHANGE_NOTICE_WORKING_DAYS,)  # all others are agreed with a supplier


class TermStatus(StrEnum):
    PROPOSED = "proposed"  # entered, not yet in force
    APPROVED = "approved"  # a second person checked it against the document
    RETIRED = "retired"


class RunOutcome(StrEnum):  # PRD §9 agent_runs
    OK = "ok"
    ERROR = "error"
    NEEDS_INFO = "needs_info"


class MatchPath(StrEnum):
    """How the PO line was found (PRD §10): code alone, the model's lookups, or not at all."""

    CODE = "code"
    MODEL = "model"
    NEEDS_INFO = "needs_info"


class JobStatus(StrEnum):  # PRD §10: the worker's job queue in Postgres
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


# Jobs still to finish. One message has at most one of these at a time.
OPEN_JOB_STATUSES = (JobStatus.QUEUED, JobStatus.RUNNING)
