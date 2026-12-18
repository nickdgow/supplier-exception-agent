"""python -m seed          write the exports to seed/exports/ (deterministic: same seed, same bytes)
python -m seed load     load seed/exports/ into the database in DATABASE_URL
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXPORTS = HERE / "exports"


def main(argv: list[str]) -> int:
    if argv[:1] == ["load"]:
        from app.db import SessionLocal
        from seed.load import load_seed

        with SessionLocal() as session:
            report = load_seed(session, EXPORTS, synced_at=datetime.now(UTC))
            session.commit()
        print("inserted:", dict(report.inserted))
        print("updated:", dict(report.updated))
        for r in report.rejected:
            print(f"rejected: {r.file} row {r.row}: {r.reason}")
        for conflict in report.domain_conflicts:
            print(f"email domain conflict: {conflict}")
        return 0

    from seed.generate import SEED, build_world, write_world

    write_world(build_world(SEED), EXPORTS)
    print(f"wrote {EXPORTS} (seed {SEED})")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
