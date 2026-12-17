---
name: verify
description: Run the Supplier Exception Agent end to end before calling a change done or committing. Use after any change to app/, seed/, migrations/ or evals/, and whenever asked to check that the product still works.
---

# Verify by running the product

Unit tests can pass while the product is broken. Before you commit or say a change is done, run
the product the way a demo would and read the evidence.

## Steps

1. `make db-up` (Postgres in Docker), if it isn't running.
2. `make lint test verify`.
3. Read `make verify`'s output: every step prints `ok` or `FAIL` with the reason. It builds a
   throwaway database (never the dev one), migrates it, loads `seed/exports` through the
   connector, checks the PRD demo numbers and the calm baseline, starts the app against it, and
   checks health and the queue page. It cleans up after itself, pass or fail.
4. In your report, say what passed and what didn't, with the output. Don't summarize a failure as
   a pass.

## Rules

- **Never weaken a check to make it pass.** A check in `verify/`, `tests/` or an eval answer key
  changes only in its own commit, with the owner's agreement, never in the commit it judges.
- **A failing check gets fixed, not retried.** Don't add sleeps, retries or skips. If a test is
  flaky and the cause isn't found, tell the owner; don't delete it on your own.
- **Three failed fix attempts: stop.** Report what you tried and what you saw, and ask the owner.
- **Grow the run with the demo.** When a feature becomes part of the demo, add a step to
  `verify/__main__.py`. Next: approve the demo card in the review screen; then run the agent on
  the story emails and check its proposals against the eval answer key.
- **Test the check.** After adding a step, break the thing it guards once and confirm the step
  fails with a clear message, then restore it.
