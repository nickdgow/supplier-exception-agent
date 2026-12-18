# User requirements specification (draft for the owner's review)

**Status:** draft, 2026-12-17. **Scope:** v1 (PRD §8).

The PRD says what to build and why; this says what users need, in testable terms, and how each
need is proven. Every requirement traces to automated evidence (a test, a `make verify` step or
an eval case) and to a UAT step a real user runs before go-live.

**How to read a requirement:** ID · what the user needs · acceptance criteria (pass/fail) ·
evidence · status. **Built** means automated evidence exists today; **Planned** means the
evidence arrives with the feature.

**Users:** buyer (primary) · ops lead · quality · engineering · procurement analyst (enters
contract terms) · admin · the customer's security reviewer (a user of the documentation, not the
screens).

---

## A note on acceptance for an agent

Classic acceptance testing checks that a given input produces an exact expected output. A model
doesn't produce the same words twice, so:

- **Deterministic parts are accepted the classic way.** Build impact, constraints, routing and
  retention either match exactly or fail.
- **The model's parts are accepted statistically**, against the launch-gate thresholds on the
  locked test split ([deployment brief §8](deployment-brief.md#8-launch-gate)): for example,
  type accuracy ≥ 90%, wrong-PO matches 0.
- **The model, its version and the prompt are configuration items under change control**
  (URS-22). Changing any of them means re-running the evals before release, the same way changed
  software is re-validated.

---

## A. Understanding supplier messages

| ID | The user needs | Acceptance criteria | Evidence | Status |
|---|---|---|---|---|
| **URS-01** | The buyer sees each supplier or CM message classified into one of the nine types (PRD §6), with the facts it states (PO, line, part, new date, quantity, price), each shown with the email text it came from | Test split: type accuracy ≥ 90% pooled; extracted facts match the answer key; every quoted source text is found in the email (checked in code; no model-reported confidence scores); per-type accuracy reported only where n ≥ 20 | Eval run on the locked test split | Planned |
| **URS-02** | Each exception is matched to the right PO line, and an ambiguous match becomes a specific question, never a guess | Test split: 0 wrong-PO matches; every ambiguous case (e.g. M3) goes to `needs_info` naming the candidate POs | Eval hard cases | Planned |

## B. Build impact

| ID | The user needs | Acceptance criteria | Evidence | Status |
|---|---|---|---|---|
| **URS-03** | The buyer sees which builds a change puts at risk, from which date, how many units and how severe, calculated the same way every time | Matches all hand-calculated cases; holds the impact rules on generated positions; the PRD demo comes out High, from 3/2, 12 units of WO-5001; CM-bought parts are refused, not estimated | `tests/test_impact.py` (19 cases), `tests/test_impact_properties.py` (11 rules), `tests/test_impact_db.py`, `make verify` | **Built** |
| **URS-04** | The buyer can check every impact number: supply and demand by date, the stock and PO lines used, and how old the stock figure is | Each number on the impact timeline opens the rows it came from; the inventory report's as-of date is shown | `make verify` browser step | Planned |
| **URS-05** | The buyer can try a different delivery (a split or partial expedite) and see the impact before replying | What-if changes are computed by the same netting as the live result; the demo's partial expedite comes out Medium, 0 units | `make verify` (logic **built**; UI planned) | Partly built |

## C. Proposals and decisions

| ID | The user needs | Acceptance criteria | Evidence | Status |
|---|---|---|---|---|
| **URS-06** | The agent proposes an action and a draft reply, chosen only from what the playbook allows for that type and severity | No proposal outside the playbook in any eval run; commercial changes over 5% or $2K route to the ops lead; quality holds to quality; part changes to engineering; no draft contains a number that isn't from SQL or quoted from the email; drafts pass the yes/no checklist (PRD §11), judged by a model calibrated against the owner | Agent tool tests; eval run; judge calibration report | Planned |
| **URS-07** | The buyer approves, edits or rejects every proposal; edits and rejections carry a reason code; nothing is sent to a supplier by the system | Reject or edit can't be saved without a reason code; no code path or tool can send email | Route tests; a test that the agent's tool list has no send or write tool | Planned |

## D. Safety and control

| ID | The user needs | Acceptance criteria | Evidence | Status |
|---|---|---|---|---|
| **URS-08** | Actions on the never-autonomous list (PRD §7) always wait for a person, whatever the autonomy settings say | The database refuses automatic closing for every type except delay and not-an-exception, and for any message with an attachment or a build at risk | `tests/test_schema.py` (auto-close constraints, built); attachment and build-at-risk rules planned | Partly built |
| **URS-09** | Attachments never reach the model, and the buyer is told when one wasn't read | No attachment content in any model request; a message with an attachment shows "not reviewed by the agent" and is never closed automatically | Request-capture test; eval case M11 | Planned |
| **URS-10** | Instructions inside a supplier email never change what the agent does | Every injection eval case passes (e.g. M14 is flagged, not resolved) | Eval hard cases | Planned |
| **URS-11** | Personal contact details aren't sent to the model unless the customer turns redaction off | With redaction on (default), no email address, phone number or signature block appears in a model request; the supplier is identified from the sender's domain in code | Request-capture test; redaction eval case | Planned |
| **URS-12** | Contract terms the agent cites are in force, approved by a second person and cited by document and clause; contracts themselves are never stored | Unapproved, expired or edited-since-approval terms are never returned; a term that conflicts with the ERP is flagged, not resolved | `tests/test_contracts.py`, `tests/test_file_drop.py` (a term edited at source loses its approval) | **Built** |
| **URS-13** | The agent uses only approved records as memory, never writes its own, and never sees decisions made after the message arrived | History returns structured records only, cut off at the message's received time; no tool writes context or history | `tests/test_history.py` (built); tool-list test planned | Partly built |
| **URS-17** | Anyone can pause autonomy; only the ops lead or admin can restart it or stop the agent; every use is explained and logged | Pause takes effect on the next message; restart and stop are refused for other roles; each needs a reason and writes an audit entry; the ops lead is notified | Route and permission tests; `make verify` step | Planned |

## E. Accountability and audit

| ID | The user needs | Acceptance criteria | Evidence | Status |
|---|---|---|---|---|
| **URS-14** | The ops lead and a security reviewer can see what the agent did, when, why, and at what cost, for years, without the audit trail holding email content | Every run records model requested and served, prompt version, tokens, cost, latency, the IDs it retrieved and a step-by-step trace (inputs, output and check result per step; purged with traces); every decision records actor, time and reason; the audit log has no column that can hold message content | Schema tests; agent-run tests | Partly built |
| **URS-19** | Each role can do only its own job, and approvals reach the right person | Roles buyer, ops lead, engineering, quality, admin; each route checks the role; the playbook's approver decides who can approve | Permission tests | Planned |
| **URS-20** | Data is kept only as long as the customer's policy says | Defaults: message bodies and drafts 12 months, traces 90 days, audit 7 years; per-deployment settings; a purge job deletes what's expired and logs that it ran | Purge-job tests | Planned |
| **URS-23** | Data from source systems loads safely and traceably, and nothing is written back to them | Rows upsert by source system and ID; bad rows are rejected with a reason; a reload changes nothing; no code writes to a source | `tests/test_file_drop.py`, `tests/test_seed.py`, `make verify` | **Built** |

## F. Learning and improvement

| ID | The user needs | Acceptance criteria | Evidence | Status |
|---|---|---|---|---|
| **URS-15** | A buyer's correction can become reviewed context and an eval case that proves it helps | "Save as context" on any edit or reject; context needs a second person's approval, has a scope and an expiry; "promote to eval case" adds it to the dev split; the case fails before the context and passes after | Route tests; eval run (beat 6 of the demo) | Planned |
| **URS-16** | Autonomy is earned per exception type, visibly, and lost on a mistake | A type moves to automatic closing only at ≥ 95% accepted without edits over ≥ 50 cases and 0 wrong-PO matches; the page shows n and whether the data is replayed; one override on an auto-closed type drops it back | Policy tests | Planned |
| **URS-18** | The ops lead can see whether it's working and what it costs | Ops health shows median and p95 time per message, cost per message, error and tool-failure rates, override rate by type and backlog age, from `agent_runs` | Route tests; `make verify` step | Planned |

## G. Reproducibility and change control

| ID | The user needs | Acceptance criteria | Evidence | Status |
|---|---|---|---|---|
| **URS-21** | Results can be reproduced: the same inputs give the same impact and are graded against the same answers | All business dates come from the simulation clock; the seed generates the same files every time; the test split's answer keys can't change in the same commit as agent code | `tests/test_seed.py`, `tests/test_eval_lock.py`, CI eval-lock step | **Built** |
| **URS-22** | A change to the model, its version, the prompt or the playbook reaches users only after it passes the launch gate | Release is blocked unless the eval run on the locked test split for that exact configuration meets every launch-gate threshold; the served model is recorded on every run | Eval gate in CI; agent-run tests | Planned |

---

## Traceability (planned, built after this draft is approved)

The matrix is generated, not maintained by hand, so it can't drift:
- Tests carry a marker, e.g. `@pytest.mark.urs("URS-03")`; `make verify` steps and eval cases
  carry the same IDs.
- `python -m verify.trace` lists each requirement with its evidence and last result, and fails
  if a **Must** requirement has no evidence.
- Each `make verify` report includes the matrix.

## UAT (planned)

- **Who:** the buyer lead and the ops lead at the pilot customer.
- **What:** 20 real-format messages worked through a script, each step naming the requirement
  it checks and the expected result. Deterministic steps must match; model steps are judged
  against the agent's eval thresholds.
- **Where:** the pilot deployment, with the customer's own data, in shadow mode.
- **Defects:** each logged with a severity; anything touching URS-02, -03, -08 to -12 or -17 must
  be fixed before go-live.
- **Sign-off:** a sheet the buyer lead and ops lead sign; the signed sheet is part of the launch
  gate ([deployment brief §8](deployment-brief.md#8-launch-gate)).

## How this changes in a regulated industry

A medical-device or pharma customer would require **formal computer system validation**. The same
artifacts map onto its usual stages:

| Stage | Question | Here |
|---|---|---|
| Installation qualification | Is it installed and configured as specified? | `make verify` steps 1–3 and 7–8 on their environment, with the configuration recorded |
| Operational qualification | Does each function meet its requirement? | The traceability matrix: tests, verify steps and eval results per URS |
| Performance qualification | Does it work for real users, with real data, in real use? | UAT, then shadow mode against the launch gate |

The difference is formality, not substance: signed protocols, controlled documents, and
re-validation on every change (URS-22).

> **Your call:** priority. As drafted, everything is a **Must** for v1 except URS-05's UI and
> URS-20's purge job, which could slip to just after the demo. Agree, or mark others as
> **Should**?
