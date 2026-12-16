"""ORM models. Tables are specified in docs/PRD.md §9; add them here, then generate a migration.

Import every model module here so Alembic autogenerate sees it.
"""

from app.db import Base

__all__ = ["Base"]
