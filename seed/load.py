"""Load the synthetic company into Postgres (seed/README.md).

Loads the exports through the same file-drop connector a customer would use, sets the simulation
clock, and has a second person approve the contract terms the story says are approved (C1–C4).
C5 stays proposed, so the agent must not use it.
"""

import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.connectors.file_drop import MANUAL, LoadReport, load_exports
from app.contracts import approve_term
from app.enums import TermStatus
from app.models import ContractTerm, Settings
from seed.generate import DOCK_TO_BUILD_DAYS
from seed.story import SIM_DATE


def load_seed(session: Session, root: Path, *, synced_at: datetime) -> LoadReport:
    manifest = json.loads((root / "manifest.json").read_text())
    report = load_exports(session, root, synced_at=synced_at)

    settings = session.get(Settings, 1)
    if settings is None:
        session.add(Settings(id=1, sim_date=SIM_DATE, dock_to_build_days=DOCK_TO_BUILD_DAYS))
    else:
        settings.sim_date, settings.dock_to_build_days = SIM_DATE, DOCK_TO_BUILD_DAYS
    session.flush()

    for term_id in manifest["approve_terms"]:
        term = session.scalars(
            select(ContractTerm).where(
                ContractTerm.source_system == MANUAL, ContractTerm.external_id == term_id
            )
        ).one()
        if term.status == TermStatus.PROPOSED:
            approve_term(session, term.id, approver=manifest["terms_approved_by"], at=synced_at)
    return report
