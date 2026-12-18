"""Schema for the agent (PRD §9, §10): run records, the job queue, evidence, the kill switch.

Each test inserts a row that breaks one rule and expects Postgres to refuse it by name.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import AgentJob, AgentRun, Settings, SupplierException
from tests.test_schema import _message, _refused_by


def _run(db: Session, **overrides) -> AgentRun:
    fields = dict(
        message_id=_message(db).id,
        model_requested="claude-opus-5-5",
        model_served="claude-opus-5-5",
        prompt_version="agent-v1",
        input_tokens=1200,
        output_tokens=300,
        cost_usd=Decimal("0.010800"),
        latency_ms=4200,
        outcome="ok",
        match_path="code",
        retrieved={"context_entries": [], "contract_terms": [3], "past_exceptions": []},
        steps=[{"step": "read", "check": "passed"}],
    )
    fields.update(overrides)
    return AgentRun(**fields)


def test_a_run_records_what_ran_and_what_it_cost(db):
    """Every model run is recorded: models requested and served, prompt, tokens, cost, trace."""
    run = _run(db)
    db.add(run)
    db.flush()
    db.refresh(run)
    assert run.started_at is not None
    assert run.model_served == "claude-opus-5-5"
    assert run.steps == [{"step": "read", "check": "passed"}]


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"outcome": "maybe"}, "ck_agent_runs_outcome_valid"),
        ({"match_path": "guess"}, "ck_agent_runs_match_path_valid"),
        ({"input_tokens": -1}, "ck_agent_runs_counts_nonneg"),
        ({"cost_usd": Decimal("-0.01")}, "ck_agent_runs_counts_nonneg"),
        ({"latency_ms": -5}, "ck_agent_runs_counts_nonneg"),
    ],
)
def test_a_run_record_must_be_well_formed(db, overrides, constraint):
    _refused_by(db, _run(db, **overrides), constraint)


def test_an_error_run_says_what_went_wrong(db):
    """A failed run with no error text can't be diagnosed from the ops-health panel."""
    _refused_by(db, _run(db, outcome="error", error=None), "ck_agent_runs_error_explained")


def test_a_message_gets_one_open_job_at_a_time(db):
    """Two open jobs for one email would run the agent twice and make duplicate exceptions."""
    msg = _message(db)
    db.add(AgentJob(message_id=msg.id))
    db.flush()
    db.add(AgentJob(message_id=msg.id))
    with pytest.raises(IntegrityError) as err:
        db.flush()
    assert err.value.orig.diag.constraint_name == "uq_agent_jobs_one_open_per_message"


def test_a_finished_job_allows_a_rerun(db):
    """Re-running a message (after a fix, or for replay) is a new job once the old one is done."""
    msg = _message(db)
    db.add(AgentJob(message_id=msg.id, status="done"))
    db.add(AgentJob(message_id=msg.id))
    db.flush()


def test_a_new_job_is_queued_with_no_attempts(db):
    job = AgentJob(message_id=_message(db).id)
    db.add(job)
    db.flush()
    db.refresh(job)
    assert (job.status, job.attempts) == ("queued", 0)
    assert job.available_at is not None


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"status": "lost"}, "ck_agent_jobs_status_valid"),
        ({"attempts": -1}, "ck_agent_jobs_attempts_nonneg"),
        ({"status": "failed", "last_error": None}, "ck_agent_jobs_failure_explained"),
    ],
)
def test_a_job_must_be_well_formed(db, overrides, constraint):
    _refused_by(db, AgentJob(message_id=_message(db).id, **overrides), constraint)


def test_exceptions_carry_evidence_not_a_confidence_score(db_engine):
    """PRD §9 (decided 2026-12-18): each fact quotes its email text; no model-rated confidence."""
    columns = {c["name"] for c in inspect(db_engine).get_columns("exceptions")}
    assert "evidence" in columns
    assert "confidence" not in columns


def test_evidence_defaults_to_empty(db):
    exc = SupplierException(message_id=_message(db).id, type="delay")
    db.add(exc)
    db.flush()
    db.refresh(exc)
    assert exc.evidence == {}


def test_kill_switch_and_redaction_default_to_safe_values(db):
    """Agent running, autonomy not paused, contact details redacted before the model (PRD §9)."""
    db.add(Settings(id=1, sim_date=date(2027, 2, 10), dock_to_build_days=5))
    db.flush()
    row = db.execute(
        text("select autonomy_paused, agent_stopped, redact_contact_details from settings")
    ).one()
    assert tuple(row) == (False, False, True)
