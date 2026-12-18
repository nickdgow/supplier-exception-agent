# CLAUDE.md

Supplier Exception Agent: reads supplier emails, matches them to PO lines, calculates which builds are at risk, and proposes an action + draft reply for a buyer to approve, edit or reject. The spec is [docs/PRD.md](docs/PRD.md); read the relevant section before building a feature, and cite it (e.g. "PRD §5b") in docstrings.

## Stack (locked, do not propose alternatives)

Python 3.12+ · FastAPI · Postgres 17 (SQLAlchemy 2.0 + psycopg 3, Alembic) · server-rendered Jinja + HTMX (no JS framework, no build step) · Claude Messages API with tool use (not yet added).

## Commands

```bash
make install      # .venv + editable install with dev deps
make db-up        # Postgres in Docker (localhost:5432, user/pass/db = sea)
make migrate      # alembic upgrade head
make seed         # regenerate seed/exports (fixed seed: same bytes every time)
make seed-load    # load seed/exports into the dev database through the file-drop connector
make dev          # uvicorn --reload on :8000
make verify       # end-to-end smoke run on a throwaway database: run before calling a change done
make test         # pytest (DB tests skip if Postgres is down; REQUIRE_DB=1 makes them fail instead)
make lint / fmt   # ruff check + format
```

New migration: `.venv/bin/alembic revision --autogenerate -m "..."`, then read the generated file before applying it. Models must be imported in `app/models.py` for autogenerate to see them.

## Layout

- `app/main.py`: app + router wiring. `app/routes/`: one module per screen area. `app/templates/`, `app/static/`.
- `app/config.py`: settings from env / `.env` (see `.env.example`).
- `app/impact/`: deterministic build-impact logic (PRD §5b). **No model calls here, ever.** `netting.py` is pure (tested with hand-calculated cases in `tests/test_impact.py`); `load.py` reads a part's position from Postgres. Decisions the PRD leaves open (working days, horizon bounds, buffer) are listed at the top of `netting.py`.
- `app/models.py` + `app/enums.py`: PRD §9 schema. Product rules the DB can enforce are CHECK constraints (e.g. only `delay` / `not_exception` may be auto-closed); `tests/test_schema.py` proves each one.
- `app/contracts.py`: contract terms in force (PRD §9 `contract_terms`): terms from signed agreements with the clause cited, never the document. Only approved terms reach the agent; approval takes a second person.
- `app/history.py`: the read-only history lookup (PRD §10 `get_history`). The agent has no memory of its own: structured records only, never email bodies, cut off at the current message's received time.
- `app/agent/`: Claude tool-use agent and its tools (PRD §10).
- `app/connectors/`: map source-system records into the canonical model. `file_drop.py` loads the exports in `seed/` (formats in `seed/README.md`); upsert by `(source_system, external_id)`, reject bad rows with a reason, never write back to a source.
- `seed/`: synthetic company. `STORY.md` is the hand-written story core (the owner approves changes); `story.py` pins its numbers (the PRD demo, the PO lines and work orders the eval cards name); `generate.py` builds the other ~140 parts around it with a fixed seed into `exports/` (committed; a test fails if they drift from the generator); `load.py` loads them through the connector. The background is sized so nothing is short before a supplier writes.
- `evals/`: eval tooling, not part of the app. `evals/emailgen/` writes the grounded gold-set emails (PRD §11) from the owner's situation cards in `evals/owner_set/situations.toml`, using OpenAI or Google, **never Claude** (the agent must not be graded on its own model family's writing). Cards carry no label; `buyer_did` is never sent to the writer. Drafts and their provenance go to `evals/owner_set/drafts/`; never overwrite a draft the owner may have edited. `evals/drafted/` holds the ~60 messages Claude drafts: `messages.toml` (each message plus the facts it was written from; `python -m evals.drafted.build` renders the .eml files and checks them against the seed) and `intended.toml` (the drafter's intended labels, which the owner doesn't open while labeling). `evals/lock.py` locks the test split's answer keys (`evals/gold/test/`): never edit them in a commit that also changes `app/`; relabel in its own commit and run `python -m evals.lock update`.
- `migrations/`: Alembic. `tests/`: pytest.
- `private/`: the owner's real reference material. Git-ignored. Read it only when asked, and never copy names, companies, people, prices or other identifying details from it into committed files, seeds, evals or fixtures; anything derived from it is rewritten as fictional first.

## Rules that come from the product design

These are the point of the project. Don't trade them away for convenience.

1. **All numbers come from SQL, never from the model.** Shortfall, dates, units at risk and severity are computed in `app/impact` / SQL. The model picks between allowed options; it does not do arithmetic the user sees.
2. **Simulation clock.** Never use `date.today()` / `datetime.now()` for business logic. Use `settings.sim_date` (demo: 2027-02-10) so the demo and evals are reproducible. Wall-clock time is fine only for audit timestamps like `received_at` / `decided_at`.
3. **Supplier email is untrusted input.** Agent tools are read-only or draft-only. No tool may send email, change a PO, or change an autonomy stage. Allowed actions come from the `playbook` table, not the prompt or the email.
4. **Never autonomous:** accepting commercial changes (price, MOQ, terms), switching suppliers, part changes and substitutions, answering a supplier's request to us, anything with a build at risk, sending any email (PRD §7). Autonomy is per exception type and gated by data in `autonomy_policy`.
5. **Ambiguity → `needs_info` with a specific question**, never a guess (e.g. two matching POs).
6. **Synthetic data only.** No real company, supplier, customer or person data in code, seeds, evals or fixtures.
7. **Impact logic is test-first.** The 10 hand-calculated cases in PRD §5b must pass before the agent is wired to it. Keep impact functions pure enough to test without a model.
8. **Log everything the agent does** to `audit_log`; every reject or edit carries a reason code. Every model run goes in `agent_runs` with model, prompt version, tokens, cost and latency. **`audit_log` never holds message content** (no bodies, prompts or model output; IDs, actors, events and decisions only), because it is kept for years while content is purged after 12 months (PRD §15).
9. **Deployment lifecycle (PRD §16) is part of v1**, not polish: deployment brief, agent-run records, roles, ops-health panel with kill switch, and the override-to-eval loop.

## UI conventions

A work queue, not a chatbot (PRD §8b). Dense, calm layout; color only for severity. Principles, the feel of each screen, words on screen and the taste log are in [docs/DESIGN.md](docs/DESIGN.md). HTMX swaps partials (e.g. one card after Approve), so put partials in `templates/partials/` and return them from the same routes. Keyboard shortcuts (A / E / R, J / K) are v2; leave room for them.

## Decisions belong to the owner

- **The eval changes only when the owner says so (decided 2026-12-18).** The eval is what the agent is measured against and how it's scored: the gold-set messages, their labels and answer keys, the splits, the situation cards, the draft checklist and judge prompt, the scoring code, and the thresholds (95% autonomy gate, launch gate). Don't add, edit, relabel, reword, re-split or delete any of it, and don't change how it's scored, unless the owner asks for that change in so many words; an instruction covers only what it names. Work the owner already approved (e.g. drafting the ~60 messages) goes ahead, and enters the eval only when the owner accepts it. If an eval case or check looks wrong, or the agent fails one, say so and propose the change; never fix the eval to make the agent pass. Tooling that produces candidates (`evals/emailgen/`) may change; what it has already produced may not.
- **Taste is the owner's call.** For how a screen looks, reads or feels, don't pick: build 3–4 versions that differ in direction (not details) as one clickable prototype, using synthetic data, each labeled with its trade-off, and no recommendation unless asked. Record the owner's pick in the taste log in `docs/DESIGN.md`.
- **Architecture decisions are the owner's call.** That covers data model shape, tenancy, model/provider choice, data privacy and retention, the agent loop, auth and deployment, and any choice the PRD leaves open. Before building, lay out 2–3 options with trade-offs and a recommendation, then wait for a pick. Small implementation details don't need a question.
- **Explain the why.** After a decision, briefly cover the trade-off and what an enterprise customer's security or ops review would ask about it.
- **Build as if for a real enterprise customer.** Assume a security review: least-privilege tools, auditability, clear data boundaries (what leaves the system, to whom, and how long it's kept), and no shortcuts that only work for a demo without saying so.

## Working style

- Keep changes small and on-spec; if the PRD and a request disagree, say so rather than silently picking one.
- Run `make lint test verify` before calling something done (see `.claude/skills/verify/`).
- Eval runs cost money (model API). Ask before running the full eval set; the dev set is fine.
