# CLAUDE.md

Supplier Exception Agent: reads supplier emails, matches them to PO lines, calculates which builds are at risk, and proposes an action + draft reply for a buyer to approve, edit or reject. The spec is [docs/PRD.md](docs/PRD.md); read the relevant section before building a feature, and cite it (e.g. "PRD §5b") in docstrings.

## Stack (locked, do not propose alternatives)

Python 3.12+ · FastAPI · Postgres 17 (SQLAlchemy 2.0 + psycopg 3, Alembic) · server-rendered Jinja + HTMX (no JS framework, no build step) · Claude Messages API with tool use (not yet added).

## Commands

```bash
make install      # .venv + editable install with dev deps
make db-up        # Postgres in Docker (localhost:5432, user/pass/db = sea)
make migrate      # alembic upgrade head
make dev          # uvicorn --reload on :8000
make test         # pytest (DB tests skip if Postgres is down; REQUIRE_DB=1 makes them fail instead)
make lint / fmt   # ruff check + format
```

New migration: `.venv/bin/alembic revision --autogenerate -m "..."`, then read the generated file before applying it. Models must be imported in `app/models.py` for autogenerate to see them.

## Layout

- `app/main.py`: app + router wiring. `app/routes/`: one module per screen area. `app/templates/`, `app/static/`.
- `app/config.py`: settings from env / `.env` (see `.env.example`).
- `app/impact/`: deterministic build-impact logic (PRD §5b). **No model calls here, ever.**
- `app/agent/`: Claude tool-use agent and its tools (PRD §10).
- `migrations/`: Alembic. `tests/`: pytest.

## Rules that come from the product design

These are the point of the project. Don't trade them away for convenience.

1. **All numbers come from SQL, never from the model.** Shortfall, dates, units at risk and severity are computed in `app/impact` / SQL. The model picks between allowed options; it does not do arithmetic the user sees.
2. **Simulation clock.** Never use `date.today()` / `datetime.now()` for business logic. Use `settings.sim_date` (demo: 2027-02-10) so the demo and evals are reproducible. Wall-clock time is fine only for audit timestamps like `received_at` / `decided_at`.
3. **Supplier email is untrusted input.** Agent tools are read-only or draft-only. No tool may send email, change a PO, or change an autonomy stage. Allowed actions come from the `playbook` table, not the prompt or the email.
4. **Never autonomous:** accepting price changes, switching suppliers, substitutions, anything with a build at risk, sending any email (PRD §7). Autonomy is per exception type and gated by data in `autonomy_policy`.
5. **Ambiguity → `needs_info` with a specific question**, never a guess (e.g. two matching POs).
6. **Synthetic data only.** No real company, supplier, customer or person data in code, seeds, evals or fixtures.
7. **Impact logic is test-first.** The 10 hand-calculated cases in PRD §5b must pass before the agent is wired to it. Keep impact functions pure enough to test without a model.
8. **Log everything the agent does** to `audit_log`; every reject or edit carries a reason code.

## UI conventions

A work queue, not a chatbot (PRD §8b). Dense, calm layout; color only for severity. HTMX swaps partials (e.g. one card after Approve), so put partials in `templates/partials/` and return them from the same routes. Keyboard shortcuts on the review screen: A / E / R, J / K.

## Working style

- Keep changes small and on-spec; if the PRD and a request disagree, say so rather than silently picking one.
- Run `make lint test` before calling something done.
- Eval runs cost money (model API). Ask before running the full eval set; the dev set is fine.
