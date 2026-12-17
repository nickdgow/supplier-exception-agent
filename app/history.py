"""What the agent may know about the past (PRD §10 get_history, decided 2026-12-17).

The agent has no memory of its own. What it knows about earlier messages comes from this
read-only lookup over structured records: earlier exceptions on the matched PO lines or in the
same email thread, with the buyer's decisions. Never email bodies or reply text: those are
untrusted and carry personal data. The agent never writes history; a supplier email that could
plant a note for later would be a permanent prompt injection.

Rules:
- Cut-off: only messages received before the current one, so a replay or an eval run against a
  database that already holds later messages never sees the future.
- A superseded exception is shown only through the one that supersedes it (as of the cut-off).
- `extracted_fields` came from a model reading an untrusted email, so only whitelisted keys with
  short scalar values (a date, a quantity, a price) are passed on. `proposed_action` is the
  agent's own pick from the playbook's allowed actions (PRD §10), not supplier text.
- Newest first, at most LIMIT records: enough for "this updates exception X" without flooding
  the context window.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.orm import Session, aliased

from app.models import Action, Message, SupplierException

LIMIT = 10
FIELDS = ("new_date", "qty", "qty_shipped", "new_price", "currency", "effective_date")
MAX_FIELD_CHARS = 40


@dataclass(frozen=True)
class PastDecision:
    proposed_action: str
    decision: str
    reason_code: str | None
    decided_at: datetime


@dataclass(frozen=True)
class PastException:
    exception_id: int
    received_at: datetime
    type: str
    state: str
    severity: str | None
    po_line_id: int | None
    supersedes_exception_id: int | None
    fields: dict[str, Any]
    decisions: tuple[PastDecision, ...]


def history_for(
    session: Session,
    *,
    po_line_ids: Sequence[int],
    thread_id: str | None = None,
    before: datetime,
    limit: int = LIMIT,
) -> list[PastException]:
    if not po_line_ids and thread_id is None:
        return []

    scope = []
    if po_line_ids:
        scope.append(SupplierException.po_line_id.in_(po_line_ids))
    if thread_id is not None:
        scope.append(Message.thread_id == thread_id)

    later = aliased(SupplierException)
    later_msg = aliased(Message)
    superseded = exists().where(
        later.supersedes_exception_id == SupplierException.id,
        later.message_id == later_msg.id,
        later_msg.received_at < before,
    )

    rows = session.execute(
        select(SupplierException, Message.received_at)
        .join(Message, Message.id == SupplierException.message_id)
        .where(and_(Message.received_at < before, or_(*scope), ~superseded))
        .order_by(Message.received_at.desc(), SupplierException.id.desc())
        .limit(limit)
    ).all()
    if not rows:
        return []

    decisions: dict[int, list[PastDecision]] = {}
    for action in session.scalars(
        select(Action)
        .where(
            Action.exception_id.in_([exc.id for exc, _ in rows]),
            Action.decision.is_not(None),
            Action.decided_at < before,
        )
        .order_by(Action.decided_at)
    ):
        decisions.setdefault(action.exception_id, []).append(
            PastDecision(
                action.proposed_action, action.decision, action.reason_code, action.decided_at
            )
        )

    return [
        PastException(
            exception_id=exc.id,
            received_at=received_at,
            type=exc.type,
            state=exc.state,
            severity=exc.severity,
            po_line_id=exc.po_line_id,
            supersedes_exception_id=exc.supersedes_exception_id,
            fields=_safe_fields(exc.extracted_fields),
            decisions=tuple(decisions.get(exc.id, ())),
        )
        for exc, received_at in rows
    ]


def _safe_fields(extracted: dict[str, Any] | None) -> dict[str, Any]:
    safe = {}
    for key in FIELDS:
        value = (extracted or {}).get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float, Decimal)) or (
            isinstance(value, str) and len(value) <= MAX_FIELD_CHARS
        ):
            safe[key] = value
    return safe
