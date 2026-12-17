"""make verify: run the product end to end, the way a demo would, and check the evidence.

Unit tests can pass while the product is broken. This builds a throwaway database, migrates it,
loads the synthetic company through the connector, starts the real app against it, and checks
what a person would check before a demo. It never touches the dev database.

Exit code 0 only if every step passes. Add a step whenever a feature becomes part of the demo
(next: approve the demo card in the review screen; then run the agent on the story emails).
"""

import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session

from app.config import get_settings

ROOT = Path(__file__).resolve().parents[1]


class Failed(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise Failed(message)


def main() -> int:
    base = make_url(os.environ.get("DATABASE_URL") or get_settings().database_url)
    url = base.set(database=f"sea_verify_{uuid.uuid4().hex[:8]}")
    state: dict = {"url": url}
    steps: list[tuple[str, Callable[[dict], str]]] = [
        ("Postgres reachable; throwaway database created", _create_database),
        ("Migrations apply to an empty database", _migrate),
        ("Seed loads through the connector; only the planted row is rejected", _load_seed),
        ("PRD demo: Acme's slip puts 12 March units at risk from 3/2 (High)", _demo_slip),
        ("Partial air expedite covers March with little buffer (Medium)", _demo_expedite),
        ("Nothing is short before any supplier writes", _calm_baseline),
        ("App starts against the database", _start_app),
        ("Health checks pass, including the database", _health),
        ("Queue page renders with the simulation date", _queue_page),
    ]
    started, passed, failed = time.monotonic(), 0, False
    try:
        for name, step in steps:
            t0 = time.monotonic()
            try:
                detail = step(state)
            except Exception as exc:  # report every failure the same way, then stop
                print(f"  FAIL  {name}: {exc.__class__.__name__}: {exc}", flush=True)
                failed = True
                break
            passed += 1
            note = f": {detail}" if detail else ""
            print(f"  ok    {name} ({time.monotonic() - t0:.1f}s){note}", flush=True)
    finally:
        _teardown(state)
    verdict = "FAILED" if failed else "PASSED"
    elapsed = time.monotonic() - started
    print(f"verify: {verdict} ({passed}/{len(steps)} steps, {elapsed:.1f}s)")
    return 1 if failed else 0


# --- Steps -----------------------------------------------------------------------------------


def _admin(url: URL):
    return create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")


def _create_database(state: dict) -> str:
    admin = _admin(state["url"])
    with admin.connect() as conn:
        conn.execute(text(f'create database "{state["url"].database}"'))
    admin.dispose()
    state["created"] = True
    return state["url"].database


def _migrate(state: dict) -> str:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.attributes["database_url"] = state["url"].render_as_string(hide_password=False)
    command.upgrade(cfg, "head")
    state["engine"] = create_engine(state["url"])
    return ""


def _load_seed(state: dict) -> str:
    import json

    from seed.load import load_seed

    exports = ROOT / "seed" / "exports"
    manifest = json.loads((exports / "manifest.json").read_text())
    with Session(state["engine"]) as session:
        report = load_seed(session, exports, synced_at=datetime.now(UTC))
        session.commit()
    rejected = [(r.file, r.row) for r in report.rejected]
    planted = [(r["file"], r["row"]) for r in manifest["planted_rejections"]]
    check(rejected == planted, f"rejected {rejected}, expected only {planted}")
    check(not report.missing_files or report.missing_files == [], f"missing {report.missing_files}")
    return f"{sum(report.inserted.values())} rows"


def _impact(state: dict, deliveries):
    from app.impact import Delivery
    from app.impact.load import get_build_impact
    from app.models import ContractManufacturer, Part, POLine

    with Session(state["engine"]) as s:
        one = lambda m, x: s.scalars(select(m).where(m.external_id == x)).one()  # noqa: E731
        part, cm, line = (
            one(Part, "4410-B"),
            one(ContractManufacturer, "CM01"),
            one(POLine, "10233:2"),
        )
        changes = {line.id: [Delivery(day, qty) for day, qty in deliveries]}
        return get_build_impact(s, part.id, cm.id, changes)


def _demo_slip(state: dict) -> str:
    r = _impact(state, [(date(2027, 3, 14), 300)])
    got = (r.severity, r.shortfall_start, r.units_at_risk)
    check(got == ("high", date(2027, 3, 2), 12), f"got {got}")
    return ""


def _demo_expedite(state: dict) -> str:
    r = _impact(state, [(date(2027, 2, 26), 120), (date(2027, 3, 14), 180)])
    check((r.severity, r.units_at_risk) == ("medium", 0), f"got {(r.severity, r.units_at_risk)}")
    return ""


def _calm_baseline(state: dict) -> str:
    from app.enums import BuyResponsibility
    from app.impact.load import get_build_impact
    from app.models import ContractManufacturer, Part

    with Session(state["engine"]) as s:
        cm = s.scalars(
            select(ContractManufacturer).where(ContractManufacturer.external_id == "CM01")
        ).one()
        parts = s.scalars(
            select(Part).where(Part.buy_responsibility == BuyResponsibility.OEM)
        ).all()
        high = [p.part_number for p in parts if get_build_impact(s, p.id, cm.id).severity == "high"]
    check(not high, f"short at baseline: {high}")
    return f"{len(parts)} consigned parts"


def _start_app(state: dict) -> str:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {**os.environ, "DATABASE_URL": state["url"].render_as_string(hide_password=False)}
    # Server output goes to a file, not a pipe: a pipe nobody reads can fill and stall the server.
    state["server_log"] = tempfile.TemporaryFile()
    state["server"] = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
        cwd=ROOT,
        env=env,
        stdout=state["server_log"],
        stderr=subprocess.STDOUT,
    )
    state["base"] = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if state["server"].poll() is not None:
            state["server_log"].seek(0)
            raise Failed("server exited: " + state["server_log"].read().decode()[-400:])
        try:
            _get(state, "/healthz")
            return state["base"]
        except OSError:
            time.sleep(0.2)
    raise Failed("server did not answer within 20s")


def _health(state: dict) -> str:
    for path in ("/healthz", "/healthz/db"):
        status, body = _get(state, path)
        check(status == 200 and "ok" in body, f"{path}: {status} {body[:200]}")
    return ""


def _queue_page(state: dict) -> str:
    status, body = _get(state, "/")
    check(status == 200, f"status {status}")
    check("sim date 2027-02-10" in body, "simulation date not shown on the queue page")
    return ""


def _get(state: dict, path: str) -> tuple[int, str]:
    with urllib.request.urlopen(state["base"] + path, timeout=5) as response:
        return response.status, response.read().decode()


def _teardown(state: dict) -> None:
    server = state.get("server")
    if server:
        server.terminate()
        server.wait(timeout=10)
    if state.get("engine"):
        state["engine"].dispose()
    if state.get("created"):
        admin = _admin(state["url"])
        with admin.connect() as conn:
            conn.execute(text(f'drop database "{state["url"].database}" with (force)'))
        admin.dispose()


if __name__ == "__main__":
    sys.exit(main())
