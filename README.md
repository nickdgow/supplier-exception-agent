# Supplier Exception Agent

An agent for hardware teams that build with contract manufacturers. It reads each supplier message (delays, shipment discrepancies, price and other commercial changes, part changes, end-of-life notices, requests that need our answer), matches it to the PO line, calculates which scheduled builds are at risk, and proposes an action and a draft reply. A buyer approves, edits or rejects every action. Autonomy is earned one exception type at a time, only after measured accuracy.

**Status:** early build. See [docs/PRD.md](docs/PRD.md) for the full spec, [docs/DESIGN.md](docs/DESIGN.md) for the product experience and taste decisions, and [docs/deployment-brief.md](docs/deployment-brief.md) for how it would be deployed.

All data in this repo is synthetic.

## Stack

Python · FastAPI · Postgres · Jinja + HTMX · Claude (tool use)

## Run locally

Requires Python 3.12+ and Docker.

```bash
cp .env.example .env
make install
make db-up
make migrate
make dev        # http://localhost:8000
make test
```
