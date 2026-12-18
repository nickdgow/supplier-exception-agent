"""Migrations that move data are tested on a scratch database, both directions."""

import os
import uuid
from collections.abc import Iterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, create_engine, text
from sqlalchemy.engine import make_url

from tests.conftest import TEST_DATABASE_URL, _ensure_database

BEFORE_TAXONOMY_V11 = "4fe0cbc6fbbc"
TAXONOMY_V11 = "a7c3e1d2b9f0"
CONTRACT_TERMS = "8fa5882b9c34"
AGENT_RUNS = "2262bf169ac1"
SENDER_DOMAINS = "e2a7d4e6adb7"

# table -> type column, for every table whose CHECK constraint lists the exception types
TYPED = {
    "exceptions": "type",
    "autonomy_policy": "exception_type",
    "playbook": "exception_type",
    "eval_cases": "expected_type",
}
RENAMES = {
    "partial_shipment": "shipment_discrepancy",
    "price_change": "commercial_change",
    "substitution": "part_change",
}


@pytest.fixture
def scratch() -> Iterator[tuple[Config, str]]:
    """An empty database of its own, dropped afterwards."""
    url = make_url(TEST_DATABASE_URL).set(database=f"sea_mig_{uuid.uuid4().hex[:8]}")
    try:
        _ensure_database(url.render_as_string(hide_password=False))
    except Exception as exc:
        if os.environ.get("REQUIRE_DB") == "1":
            raise
        pytest.skip(f"Postgres not reachable: {exc.__class__.__name__}")
    cfg = Config("alembic.ini")
    cfg.attributes["database_url"] = url.render_as_string(hide_password=False)
    yield cfg, cfg.attributes["database_url"]
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'drop database "{url.database}" with (force)'))
    admin.dispose()


def _seed_one_of_each(conn: Connection, types: list[str]) -> None:
    msg_id = conn.scalar(
        text(
            "insert into messages (received_at, sender, subject, body, source_system) "
            "values (now(), 'a@b.example', 's', 'b', 'manual') returning id"
        )
    )
    for t in types:
        conn.execute(
            text("insert into exceptions (message_id, type) values (:m, :t)"), {"m": msg_id, "t": t}
        )
        conn.execute(text("insert into autonomy_policy (exception_type) values (:t)"), {"t": t})
        conn.execute(
            text(
                "insert into playbook (exception_type, severity, allowed_actions, approver) "
                "values (:t, 'none', '[]', 'buyer')"
            ),
            {"t": t},
        )
        conn.execute(
            text(
                "insert into eval_cases (message_id, expected_type, split, origin) "
                "values (:m, :t, 'dev', 'hand_written')"
            ),
            {"m": msg_id, "t": t},
        )


def _types_in(conn: Connection) -> dict[str, list[str]]:
    return {
        table: sorted(conn.scalars(text(f"select {col} from {table}")).all())
        for table, col in TYPED.items()
    }


def test_taxonomy_rename_carries_existing_rows_forward_and_back(scratch):
    cfg, url = scratch
    command.upgrade(cfg, BEFORE_TAXONOMY_V11)
    engine = create_engine(url)
    with engine.begin() as conn:
        _seed_one_of_each(conn, [*RENAMES, "delay"])

    command.upgrade(cfg, TAXONOMY_V11)
    with engine.connect() as conn:
        renamed = sorted([*RENAMES.values(), "delay"])
        assert _types_in(conn) == {table: renamed for table in TYPED}

    command.downgrade(cfg, BEFORE_TAXONOMY_V11)
    with engine.connect() as conn:
        original = sorted([*RENAMES, "delay"])
        assert _types_in(conn) == {table: original for table in TYPED}
    engine.dispose()


def test_taxonomy_downgrade_refuses_while_request_to_us_rows_exist(scratch):
    cfg, url = scratch
    command.upgrade(cfg, TAXONOMY_V11)
    engine = create_engine(url)
    with engine.begin() as conn:
        _seed_one_of_each(conn, ["request_to_us"])
    with pytest.raises(RuntimeError, match="request_to_us"):
        command.downgrade(cfg, BEFORE_TAXONOMY_V11)
    engine.dispose()


def test_contract_terms_downgrade_refuses_while_terms_exist(scratch):
    cfg, url = scratch
    command.upgrade(cfg, CONTRACT_TERMS)
    engine = create_engine(url)
    with engine.begin() as conn:
        supplier = conn.scalar(text("insert into suppliers (name) values ('S') returning id"))
        conn.execute(
            text(
                "insert into contract_terms (supplier_id, term, value_int, document_title, clause,"
                " effective_from, entered_by) values (:s, 'pcn_notice_days', 90, 'QA', '§7',"
                " '2026-01-01', 'analyst')"
            ),
            {"s": supplier},
        )
    with pytest.raises(RuntimeError, match="contract terms exist"):
        command.downgrade(cfg, TAXONOMY_V11)
    with engine.begin() as conn:  # nothing was dropped
        assert conn.scalar(text("select count(*) from contract_terms")) == 1
    engine.dispose()


def test_contract_terms_downgrade_runs_when_empty(scratch):
    cfg, url = scratch
    command.upgrade(cfg, CONTRACT_TERMS)
    command.downgrade(cfg, TAXONOMY_V11)
    engine = create_engine(url)
    with engine.connect() as conn:
        assert conn.scalar(text("select to_regclass('contract_terms')")) is None
    engine.dispose()


def _a_message(conn: Connection) -> int:
    return conn.scalar(
        text(
            "insert into messages (received_at, sender, subject, body) values"
            " ('2027-02-10T09:00Z', 'a@acme.example', 's', 'b') returning id"
        )
    )


def test_agent_upgrade_refuses_to_drop_confidence_scores_that_exist(scratch):
    """Dropping `confidence` would silently lose data if anything had written it."""
    cfg, url = scratch
    command.upgrade(cfg, CONTRACT_TERMS)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text("insert into exceptions (message_id, type, confidence) values (:m, 'delay', 0.9)"),
            {"m": _a_message(conn)},
        )
    with pytest.raises(RuntimeError, match="confidence"):
        command.upgrade(cfg, AGENT_RUNS)
    engine.dispose()


def test_agent_downgrade_refuses_while_agent_runs_exist(scratch):
    """Run records are the audit trail of what the agent did; a rollback can't erase them."""
    cfg, url = scratch
    command.upgrade(cfg, AGENT_RUNS)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into agent_runs (message_id, model_requested, prompt_version, outcome)"
                " values (:m, 'claude-opus-5-5', 'agent-v1', 'ok')"
            ),
            {"m": _a_message(conn)},
        )
    with pytest.raises(RuntimeError, match="agent runs exist"):
        command.downgrade(cfg, CONTRACT_TERMS)
    with engine.begin() as conn:
        assert conn.scalar(text("select count(*) from agent_runs")) == 1
    engine.dispose()


def test_agent_downgrade_refuses_while_evidence_exists(scratch):
    cfg, url = scratch
    command.upgrade(cfg, AGENT_RUNS)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into exceptions (message_id, type, evidence) values"
                " (:m, 'delay', '{\"new_date\": \"ship 3/14\"}')"
            ),
            {"m": _a_message(conn)},
        )
    with pytest.raises(RuntimeError, match="evidence"):
        command.downgrade(cfg, CONTRACT_TERMS)
    engine.dispose()


def test_agent_migration_round_trips_when_empty(scratch):
    cfg, url = scratch
    command.upgrade(cfg, AGENT_RUNS)
    command.downgrade(cfg, CONTRACT_TERMS)
    engine = create_engine(url)
    with engine.connect() as conn:
        assert conn.scalar(text("select to_regclass('agent_runs')")) is None
        cols = (
            conn.execute(
                text(
                    "select column_name from information_schema.columns"
                    " where table_name='exceptions'"
                )
            )
            .scalars()
            .all()
        )
        assert "confidence" in cols and "evidence" not in cols
    engine.dispose()
    command.upgrade(cfg, AGENT_RUNS)


def test_sender_domains_keep_existing_supplier_domains_both_ways(scratch):
    cfg, url = scratch
    command.upgrade(cfg, AGENT_RUNS)
    engine = create_engine(url)
    with engine.begin() as conn:
        s = conn.scalar(text("insert into suppliers (name) values ('Acme') returning id"))
        conn.execute(
            text("insert into supplier_domains (supplier_id, domain) values (:s, 'acme.example')"),
            {"s": s},
        )
    command.upgrade(cfg, SENDER_DOMAINS)
    with engine.connect() as conn:
        assert conn.scalar(text("select domain from sender_domains")) == "acme.example"
    command.downgrade(cfg, AGENT_RUNS)
    with engine.connect() as conn:
        assert conn.scalar(text("select domain from supplier_domains")) == "acme.example"
    engine.dispose()
    command.upgrade(cfg, SENDER_DOMAINS)  # and forward again, with the renamed sequence


def test_sender_domains_downgrade_refuses_while_a_cm_owns_a_domain(scratch):
    cfg, url = scratch
    command.upgrade(cfg, SENDER_DOMAINS)
    engine = create_engine(url)
    with engine.begin() as conn:
        cm = conn.scalar(
            text("insert into contract_manufacturers (name) values ('M') returning id")
        )
        conn.execute(
            text("insert into sender_domains (cm_id, domain) values (:c, 'm.example')"), {"c": cm}
        )
    with pytest.raises(RuntimeError, match="contract manufacturer"):
        command.downgrade(cfg, AGENT_RUNS)
    with engine.connect() as conn:
        assert conn.scalar(text("select count(*) from sender_domains")) == 1
    engine.dispose()
