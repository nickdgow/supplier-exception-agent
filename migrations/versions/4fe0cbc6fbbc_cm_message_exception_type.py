"""cm_message exception type (PRD §6).

Messages from the contract manufacturer get their own type: valid on exceptions and in the
autonomy policy, never auto-closed (the existing auto_close_only_allowed_types rule already
excludes it), and never given a severity, because impact is computed per supplier PO line.
Autogenerate can't see CHECK-constraint changes, so this migration is hand-written.

Revision ID: 4fe0cbc6fbbc
Revises: 50bf4ff61dfb
Create Date: 2026-12-17 10:05:41.965189

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4fe0cbc6fbbc"
down_revision: str | Sequence[str] | None = "50bf4ff61dfb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


OLD_TYPES = "'delay', 'partial_shipment', 'price_change', 'quality_hold', 'end_of_life', 'substitution', 'not_exception'"
NEW_TYPES = "'delay', 'partial_shipment', 'price_change', 'quality_hold', 'end_of_life', 'substitution', 'not_exception', 'cm_message'"


# Every table whose CHECK constraint lists the exception types.
TYPED_COLUMNS = (
    ("exceptions", "type"),
    ("autonomy_policy", "exception_type"),
    ("playbook", "exception_type"),
    ("eval_cases", "expected_type"),
)


def _type_checks(types: str) -> None:
    for table, column in TYPED_COLUMNS:
        name = op.f(f"ck_{table}_type_valid")  # op.f: already converted, don't prefix again
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"{column} IN ({types})")


def upgrade() -> None:
    _type_checks(NEW_TYPES)
    op.create_check_constraint(
        op.f("ck_exceptions_cm_message_has_no_severity"),
        "exceptions",
        "type <> 'cm_message' OR severity IS NULL",
    )


def downgrade() -> None:
    # Never delete data to make a downgrade fit: CM messages may be referenced by the audit log,
    # which is kept for years (PRD §15). Refuse, and let a person decide what to do with them.
    conn = op.get_bind()
    for table, column in TYPED_COLUMNS:
        found = conn.exec_driver_sql(
            f"SELECT count(*) FROM {table} WHERE {column} = 'cm_message'"
        ).scalar()
        if found:
            raise RuntimeError(
                f"{found} {table} row(s) use cm_message; resolve them before downgrading"
            )
    op.drop_constraint(
        op.f("ck_exceptions_cm_message_has_no_severity"), "exceptions", type_="check"
    )
    _type_checks(OLD_TYPES)
