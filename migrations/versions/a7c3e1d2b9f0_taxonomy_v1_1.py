"""Exception taxonomy v1.1 (PRD §6): three types broadened and renamed, one added.

partial_shipment -> shipment_discrepancy, price_change -> commercial_change,
substitution -> part_change, plus the new request_to_us. Existing rows in every table that
holds a type are carried across in both directions. Hand-written: autogenerate can't see
CHECK-constraint or data changes.

Revision ID: a7c3e1d2b9f0
Revises: 4fe0cbc6fbbc
Create Date: 2026-12-17 10:40:00

"""

from collections.abc import Sequence

from alembic import op

revision: str = "a7c3e1d2b9f0"
down_revision: str | Sequence[str] | None = "4fe0cbc6fbbc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RENAMES = {
    "partial_shipment": "shipment_discrepancy",
    "price_change": "commercial_change",
    "substitution": "part_change",
}
OLD = [
    "delay", "partial_shipment", "price_change", "quality_hold", "end_of_life",
    "substitution", "not_exception", "cm_message",
]  # fmt: skip
NEW = [RENAMES.get(t, t) for t in OLD] + ["request_to_us"]

# Every table whose CHECK constraint lists the exception types.
TYPED_COLUMNS = (
    ("exceptions", "type"),
    ("autonomy_policy", "exception_type"),
    ("playbook", "exception_type"),
    ("eval_cases", "expected_type"),
)


def _swap(allowed: list[str], mapping: dict[str, str]) -> None:
    """Widen the constraint, move the data, then narrow it to the target list."""
    widened = ", ".join(f"'{t}'" for t in dict.fromkeys(OLD + NEW))
    target = ", ".join(f"'{t}'" for t in allowed)
    for table, column in TYPED_COLUMNS:
        name = op.f(f"ck_{table}_type_valid")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"{column} IN ({widened})")
        for old, new in mapping.items():
            op.execute(f"UPDATE {table} SET {column} = '{new}' WHERE {column} = '{old}'")
        op.drop_constraint(name, table, type_="check")
        op.create_check_constraint(name, table, f"{column} IN ({target})")


def upgrade() -> None:
    _swap(NEW, RENAMES)


def downgrade() -> None:
    # request_to_us has no older equivalent. Never delete rows to make a downgrade fit (the
    # audit log may reference them): refuse, and let a person decide.
    conn = op.get_bind()
    for table, column in TYPED_COLUMNS:
        found = conn.exec_driver_sql(
            f"SELECT count(*) FROM {table} WHERE {column} = 'request_to_us'"
        ).scalar()
        if found:
            raise RuntimeError(
                f"{found} {table} row(s) use request_to_us; resolve them before downgrading"
            )
    _swap(OLD, {new: old for old, new in RENAMES.items()})
