"""sender domains: a supplier or the CM

Decided 2026-12-18: an email domain can belong to the contract manufacturer, so a CM email is
recognized in code. supplier_domains becomes sender_domains, renamed in place so existing rows
are kept; each domain belongs to exactly one party, like contract terms.

Revision ID: e2a7d4e6adb7
Revises: 2262bf169ac1
Create Date: 2026-12-18 12:34:51.056501

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e2a7d4e6adb7"
down_revision: str | Sequence[str] | None = "2262bf169ac1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.rename_table("supplier_domains", "sender_domains")
    op.execute(
        "ALTER TABLE sender_domains RENAME CONSTRAINT pk_supplier_domains TO pk_sender_domains"
    )
    op.execute(
        "ALTER TABLE sender_domains RENAME CONSTRAINT uq_supplier_domains_domain"
        " TO uq_sender_domains_domain"
    )
    op.execute(
        "ALTER TABLE sender_domains RENAME CONSTRAINT fk_supplier_domains_supplier_id_suppliers"
        " TO fk_sender_domains_supplier_id_suppliers"
    )
    op.execute(
        "ALTER INDEX ix_supplier_domains_supplier_id RENAME TO ix_sender_domains_supplier_id"
    )
    op.execute("ALTER SEQUENCE supplier_domains_id_seq RENAME TO sender_domains_id_seq")
    op.alter_column("sender_domains", "supplier_id", existing_type=sa.Integer(), nullable=True)
    op.add_column("sender_domains", sa.Column("cm_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        op.f("fk_sender_domains_cm_id_contract_manufacturers"),
        "sender_domains",
        "contract_manufacturers",
        ["cm_id"],
        ["id"],
    )
    op.create_index(op.f("ix_sender_domains_cm_id"), "sender_domains", ["cm_id"])
    op.create_check_constraint(
        op.f("ck_sender_domains_one_party"),
        "sender_domains",
        "(supplier_id IS NULL) <> (cm_id IS NULL)",
    )


def downgrade() -> None:
    """Downgrade schema. Refuses while a CM owns a domain: the old table can't hold it."""
    cm_domains = (
        op.get_bind()
        .execute(sa.text("SELECT count(*) FROM sender_domains WHERE cm_id IS NOT NULL"))
        .scalar_one()
    )
    if cm_domains:
        raise RuntimeError(
            f"{cm_domains} email domains belong to a contract manufacturer; supplier_domains"
            " can't hold them. Remove them first."
        )
    op.drop_constraint(op.f("ck_sender_domains_one_party"), "sender_domains", type_="check")
    op.drop_index(op.f("ix_sender_domains_cm_id"), table_name="sender_domains")
    op.drop_constraint(
        op.f("fk_sender_domains_cm_id_contract_manufacturers"), "sender_domains", type_="foreignkey"
    )
    op.drop_column("sender_domains", "cm_id")
    op.alter_column("sender_domains", "supplier_id", existing_type=sa.Integer(), nullable=False)
    op.execute("ALTER SEQUENCE sender_domains_id_seq RENAME TO supplier_domains_id_seq")
    op.execute(
        "ALTER INDEX ix_sender_domains_supplier_id RENAME TO ix_supplier_domains_supplier_id"
    )
    op.execute(
        "ALTER TABLE sender_domains RENAME CONSTRAINT fk_sender_domains_supplier_id_suppliers"
        " TO fk_supplier_domains_supplier_id_suppliers"
    )
    op.execute(
        "ALTER TABLE sender_domains RENAME CONSTRAINT uq_sender_domains_domain"
        " TO uq_supplier_domains_domain"
    )
    op.execute(
        "ALTER TABLE sender_domains RENAME CONSTRAINT pk_sender_domains TO pk_supplier_domains"
    )
    op.rename_table("sender_domains", "supplier_domains")
