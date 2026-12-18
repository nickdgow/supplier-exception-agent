# Deployment brief: Supplier Exception Agent

**Phase:** 1, Scoping (PRD §16) · **Status:** Draft skeleton · **Customer:** synthetic (see below)

This is the document a customer's ops lead, IT security reviewer and buyer lead would read and sign before go-live. It answers four questions: what changes in their workflow, what data goes where, what the agent is allowed to do, and what has to be true before it goes live.

Boxes marked **Your call** are judgment calls for the owner of this deployment. Everything else follows from decisions already recorded in [PRD.md](PRD.md).

**Customer (synthetic):** a 150-person robotics company building ~40 units/month through one contract manufacturer. ~150 purchased parts, ~25 suppliers, a rolling 12-week build schedule. No real company's data is used anywhere in this project.

---

## 1. Workflow today

```
Supplier email → shared buyer inbox → buyer reads it → looks up the PO in the ERP
  → checks the build schedule spreadsheet → estimates impact in their head
  → logs it in an "open issues" sheet → replies to the supplier → messages the ops lead if it looks bad
```

> **Your call: what discovery found.** Fill this from the discovery calls (PRD §13):
> - How many supplier messages a day, and what share need action? (Hypothesis: 10–40/day, 20–30%.)
> - Which step is slowest? (Hypothesis: impact assessment, not reading.)
> - Baseline: how long from a supplier message to a decided action today?
> - The last supplier problem that hurt a build: how was it found, and how late?
> - Anything that contradicts the hypotheses in PRD §4, and what you'd change because of it.

## 2. Workflow with the agent

```
Supplier email → agent extracts facts, matches the PO line, calculates build impact (SQL),
  proposes an action from the playbook + drafts a reply
  → buyer reviews in a risk-ordered queue: approve / edit / reject (with reason)
  → approved action recorded; reply sent by the buyer from their own email (v1 never sends)
```

**Human decision points:** every action in v1 (Stage 1). Escalations route to the approver role the playbook names: ops lead for commercial changes (price, MOQ, terms) over 5% or $2K and for agreeing to expedite fees, engineering for part changes and substitutions, quality for quality holds. When a supplier is waiting on something from us ("request to us"), the agent drafts our answer for the buyer. **Messages from the CM** (a build start moving, stock quarantined at the CM, a CM-bought material short) get their own type: summarized and routed to the buyer, with no impact number.

**What the agent never does:** send email, change a PO, accept a commercial change, switch suppliers, approve a part change or substitution, answer a supplier's request on our behalf, auto-close anything with a build at risk or any message from the CM, or change its own autonomy stage (PRD §7, §10). **It also never writes its own memory:** what it knows about past exceptions comes from a read-only history tool over structured records, and anything learned from overrides is approved by a person before the agent can read it.

### How the agent works (decided 2026-12-18)

A chain of steps with a check in code after each. The model reads the email, matches it to a PO line only when code can't, and picks among the actions the playbook allows. Code owns every number, permission and limit. Green is code, purple is a model call, yellow is a check in code; every step writes to the run's trace (PRD §10).

```mermaid
flowchart TD
    email(["Supplier or CM email"]) --> prep

    prep["0. Prepare (code)<br/>remove contact details<br/>identify supplier from sender domain<br/>record attachments, never send them"]
    prep --> read

    read["1. Read (model)<br/>exception type + facts,<br/>each quoting the email text it came from"]
    read --> g1{"Check: valid output?<br/>every quote found in the email?"}
    g1 -->|no| flagged
    g1 -->|yes| route{"Route by type"}

    route -->|"has a PO line"| match
    route -->|"CM message, request to us"| compute
    route -->|"not an exception"| policy

    match["2. Match PO line<br/>code first; model looks up<br/>only if 0 or 2+ candidates (few steps)"]
    match --> g2{"Check: exactly one<br/>line per item?"}
    g2 -->|no| needsinfo["needs_info:<br/>a specific question"]
    g2 -->|yes| compute

    compute["3. Impact + lookups (code + SQL)<br/>build impact, severity,<br/>allowed actions, contract terms,<br/>approved context, history"]
    compute --> decide

    decide["4. Decide + draft (model)<br/>choose one allowed action<br/>draft the reply"]
    decide --> g3{"Check: action allowed?<br/>no number outside SQL or the email?"}
    g3 -->|no| flagged
    g3 -->|yes| policy

    policy{"Autonomy policy + kill switch<br/>(data, not the model)"}
    policy -->|"auto-close earned<br/>(delay, not an exception only)"| closed(["Auto-closed, logged"])
    policy -->|otherwise| queue

    needsinfo --> queue
    flagged["Flagged for a person"] --> queue
    queue(["Buyer review queue:<br/>approve, edit, reject with reason"])

    classDef code fill:#e7f5e9,stroke:#2e7d32
    classDef model fill:#efe7fb,stroke:#6a3fb5
    classDef check fill:#fff6d6,stroke:#b58a00
    class prep,compute code
    class read,decide,match model
    class g1,g2,g3,route,policy check
```

## 3. Success metrics

| Metric | Target | Baseline |
|---|---|---|
| Median time from supplier message to approved action (North Star) | Same day | _from discovery_ |
| Buyer minutes per exception, manual vs. agent (pilot) | _set after baseline_ | _from pilot manual runs_ |
| Build-at-risk exceptions flagged before the shortfall date | 100% | — |
| Wrong-PO matches on the test set | 0 | — |
| False alarms on not-exceptions | ≤ 10% (launch gate, §8) | — |
| Proposals approved without edits, by type | 95% to unlock Stage 2 for that type | — |

## 4. Systems and data

The agent reads from systems of record and writes only to its own tables. v1 replaces each source with seeded synthetic data behind the same interface (PRD §8).

| Data | Source system (typical) | Fields used | Access | Sensitivity |
|---|---|---|---|---|
| Supplier messages | Buyer inbox (Microsoft 365 / Google Workspace) | Sender, subject, body, thread, Message-ID | Read | Confidential: commercial terms; supplier contact names and emails (personal data) |
| Purchase orders | ERP | PO number, supplier, ship-to CM, line, part, qty, qty received, unit price, promised date | Read | Confidential: pricing |
| Suppliers and approved sources | ERP vendor master, or a procurement suite (e.g. Coupa, Ariba) | Supplier, alternates, prices, lead times | Read | Confidential: pricing |
| Parts and BOMs | PLM (engineering's system of record), synced to the ERP | Part number, single-source flag, buy responsibility, qty per product | Read | Confidential: product design |
| Build schedule | ERP / planning, confirmed by the CM | Work order, product, CM, qty, start date, status | Read | Confidential: production plans |
| Contract terms | **Signed agreements, not a system:** supply agreement or MSA, quality agreement, the CM's statement of work, PO terms. Larger customers keep them in a CLM (e.g. Ironclad, Icertis), smaller ones as PDFs in a shared drive | A few typed terms (price fixed until, surcharges allowed, PCN and end-of-life notice, standard lead time, MOQ, CM schedule-change notice), each with document, clause and effective dates. **Never the document** | Keyed in by procurement; a second person approves | Highly confidential: pricing, liability, exclusivity |
| Consigned inventory | CM inventory report (often a daily or weekly file) | On hand, allocated, report date (`as_of`) | Read | Internal |
| The agent's own tables | This deployment | Exceptions, proposed actions, decisions, audit log, agent runs, eval cases | Read/write | Confidential |

**How sources connect:** each source gets a connector that maps its records into this product's own data model. Every copied row keeps the source system's ID and its sync time, so any record can be traced back ("which ERP PO is this?") and re-syncs don't create duplicates. Nothing is written back to a source system in v1. v1 replaces every connector with seeded synthetic data.

**Decision: contract terms (2026-12-17).** Some facts the agent needs are in no system of record, only in signed documents. Procurement keys in the few terms the agent uses, citing the clause; a second person approves each one before it reaches the agent. We store the term and a reference to where the contract lives, never the contract, so the customer's legal team doesn't have to approve sending contracts anywhere. If an approved term changes at source, its approval is withdrawn and logged. Where the ERP also holds a value (standard lead time), a disagreement is shown to the buyer, not settled. The same mechanism holds a provisional value for a new supplier or part the ERP doesn't have yet. Where the customer has a CLM, a connector loads the same terms from it (v2).

**Who buys what:** the agent handles **consigned** parts (we place the PO and ship to the CM). For **turnkey** parts the CM places its own POs, so supplier problems surface through the CM's shortage or clear-to-build report. That report is the first v2 source.

**Not connected in v1, worth naming:**
- **EDI:** large suppliers often send structured PO acknowledgments (855) and ship notices (856) instead of email. Email is the long tail of smaller suppliers, which is where this agent earns its keep.
- **TMS (transportation management):** in-transit shipments and tracking.
- **The CM's own systems (MES):** work-order status on the shop floor.

**Out of scope for v1:** attachments (drawings, specs, certificates). In hardware supply chains these are the most likely to carry export-controlled technical data.

**Decision: attachments and export control (2026-12-16).**

- **Attachments never reach the model.** Only each attachment's file name, type and size are stored. The contents stay in the customer's inbox.
- **A message with an attachment is never auto-closed,** even at Stage 2. A human always sees it, and the review screen shows "Attachment not reviewed by the agent."
- **Export-controlled customers (ITAR/EAR):** attachments stay out entirely, the deployment runs in a US-only region, and access is restricted to US persons. Any model endpoint must sit in an environment approved for that data.
- **Known gap, named on purpose:** many suppliers send new dates in a PDF order acknowledgment, which v1 can't read. v2 would read allow-listed document types (acknowledgments, invoices) and never drawings or specs.

Options considered: ignore attachments with only a banner (an attachment could hide the real news behind an auto-close); extract PDF text and send it to the model (best coverage, but drawings and specs are where export-controlled data lives).

## 5. Data flow

Single-tenant: one deployment and database per customer (PRD §15). The only data that leaves the deployment boundary is what the model needs for one message.

```mermaid
flowchart LR
    subgraph sources["Customer systems"]
        inbox["Buyer inbox"]
        erp["ERP / PLM: POs, suppliers,<br/>parts, BOMs, build schedule"]
        cmrep["CM inventory report<br/>(consigned stock)"]
    end

    subgraph deploy["Customer deployment (single-tenant)"]
        intake["Intake<br/>(v1: paste box + seeded inbox)"]
        db[("Postgres<br/>synced source data, exceptions,<br/>decisions, audit log, agent runs")]
        agent["Agent: chain of steps,<br/>checks in code<br/>(worker + job queue,<br/>provider interface)"]
        tools["Read-only lookups<br/>model, match step only: find_po_lines · find_parts<br/>code: build impact (SQL) · playbook · alternate sources<br/>contract terms · approved context · history"]
        ui["Web app: queue, review,<br/>dashboard, autonomy, ops health"]
    end

    subgraph provider["Model provider"]
        llm["Claude API<br/>(no training on customer data)"]
    end

    buyer(["Buyer, ops lead, quality,<br/>engineering (login + role)"])

    inbox -->|messages| intake --> db
    erp -->|read-only sync| db
    cmrep -->|read-only sync| db
    db --> agent
    agent <-->|"one message + tool results only"| llm
    agent <--> tools
    tools -->|SQL reads| db
    agent -->|proposal, trace, run record| db
    db --> ui
    buyer <-->|approve / edit / reject| ui
```

### What crosses the boundary to the model

| Data | Sent to the model? | Why |
|---|---|---|
| The message being processed (subject, body) | Yes, **with contact details removed** (default) | The model has to read it. The supplier is identified in code from the sender's domain |
| Sender address, signature, names, emails, phone numbers | **No** (default; a per-deployment setting) | Not needed to spot a delay or match a PO |
| PO lines returned by `find_po_lines` (part, qty, dates, unit price) | Yes, only the matches | To pick the right line and spot price changes |
| Impact results (affected builds, shortfall dates, units at risk, severity) | Yes | To choose an action. The numbers come from SQL; the model doesn't compute them |
| Alternate sources (supplier, lead time, price) | Yes, for one part | To judge whether an alternate is fast enough |
| Contract terms in force (term, value, citation) | Yes, only for this message's supplier, part or CM | So the agent can say "this surcharge conflicts with §4.2 of the supply agreement" |
| Contract documents | **No**, never stored or sent | Only the terms and clause references are kept; the contract stays in the customer's CLM or drive |
| Playbook rows (allowed actions, approver) | Yes | To choose only among allowed actions. Actions the playbook doesn't allow are never shown to the model |
| Approved context entries (statement, scope, expiry) | Yes, only for this message's supplier, part or CM | Knowledge that lives in no system, e.g. "this CM's build dates run 2–3 weeks late" |
| Earlier exceptions on the same PO lines or thread | Yes, as **structured records only** (type, state, dates, quantities, decisions); never earlier email text | So a follow-up updates an open exception instead of duplicating it |
| The full PO book, inventory, BOMs or build schedule | **No** | Data minimization: tools return only what one decision needs |
| Buyer identities, decisions, override history | **No** | Not needed to process a message |
| Attachments (PDFs, drawings, specs) | **No**, never in v1 | Drawings and specs are where export-controlled data lives; only file name, type and size are stored |
| **Evals only:** draft replies from the synthetic eval set | Yes, to a **different model family (Google)** acting as the checklist judge | So Claude isn't grading Claude's writing. Only fictional eval data; never customer messages |

**Decision: personal data in messages (2026-12-16).** Contact details are removed before the model call. This is a per-deployment setting, **on by default**.

- **Sender identified in code first.** The sender's email domain is matched to a supplier or the contract manufacturer before the model sees anything, so the model doesn't need the sender's identity.
- **Then redacted.** Signature blocks, names, email addresses and phone numbers are removed from the subject and body sent to the model. The original stays in the customer's database, so the buyer sees the full email.
- **A customer can turn it off** if extraction quality needs it; the choice is recorded per deployment.
- **What we tell a security reviewer:** "By default, no supplier contact details are sent to the model provider."

Options considered: always send as-is (relies only on the provider's terms) and always redact (no flexibility per customer).

## 6. Security review answers

These are the answers a customer's IT security questionnaire will ask for. Confirm the model provider's current terms at build time; don't rely on this draft.

| Question | Answer |
|---|---|
| Where is customer data stored? | In the customer's own deployment and database (single-tenant). Hosting provider and region: _Your call_ |
| What is sent to third parties? | Only the model provider receives data: the per-message content listed in §5, with supplier contact details removed by default |
| Is customer data used to train models? | No. The provider's commercial API terms don't use customer content for training by default (confirm at build time) |
| How long does the model provider keep it? | Per the provider's API retention terms; zero-data-retention arrangements can be requested where offered (confirm at build time) |
| How long do we keep it? | Tiered by data type (below). Every window is a per-deployment setting, so a stricter customer can shorten it |
| Do you store our contracts? | No. Only the few terms the agent uses, each with its clause cited and a link back to where the contract lives. Each term is approved by a second person before the agent can use it |
| Encryption | TLS in transit; encryption at rest from the database host |
| Who can access what? | Login with roles: buyer, ops lead, engineering, quality, admin. Approvals follow the playbook's approver role. SSO (OIDC/SAML) is the production integration point |
| Can the agent take actions on its own? | Not in v1 (Stage 1). Stage 2 auto-close is limited to two low-risk types, is enforced by a database constraint, and has a two-level kill switch (§9) |
| What stops a malicious email from steering it? | Tools are read-only or draft-only; the playbook, not the email, decides allowed actions; an eval case tests injection attempts (PRD §10) |
| Audit trail | Every tool call, state change, model run (model, prompt version, cost, latency) and human decision is logged |
| Subprocessors | Model provider; hosting provider; database host. _Your call: name them once chosen_ |
| Deletion on exit | Full export to the customer, then all data deleted within 30 days. Backups expire within their own backup window. Single-tenant, so deletion means shutting down that customer's deployment and database |

**Decision: tiered retention (2026-12-16).**

| Data | Kept for | Why |
|---|---|---|
| Message bodies, drafts, final replies | 12 months | A full annual cycle of supplier behavior (holiday shutdowns, year-end price changes) for evals and the learning loop |
| Full agent traces (prompts, tool calls, model output) | 90 days | Large and only needed for debugging. Traces tied to a promoted eval case are kept as long as that case |
| Agent-run records (model, prompt version, tokens, cost, latency) | Life of the contract | No message content; needed for cost and quality trends |
| Audit log | 7 years, or the customer's own policy | **Holds no message content**, only who did what and when, which is what makes long retention safe |
| Everything, when the customer leaves | Deleted within 30 days, after a full export | See "Deletion on exit" above |

A scheduled purge job enforces the windows, and each purge run is itself written to the audit log.

Options considered: keep everything for the life of the contract (most learning data, most exposure); one short window for everything (minimal exposure, but loses a year of supplier behavior and the audit trail).

## 7. Action risk tiers

| Tier | Actions | Who approves | Can it ever be autonomous? |
|---|---|---|---|
| **0. Read** | Look up POs, inventory, builds, alternates, playbook | No one (tools) | Yes: it's how the agent works |
| **1. Draft** | Propose an action, draft a supplier reply | Buyer reviews | n/a: nothing happens until approved |
| **2. Internal record** | Close a not-exception; accept a delay with zero build impact | Buyer (Stage 1); auto-close at Stage 2 | **Yes**, per type, after the 95% / 50-case gate, and never for a message with an attachment |
| **3. Internal escalation or a question** | Escalate to the ops lead or engineering; flag a quality hold (routed to quality); route a CM message to the buyer; **ask a supplier whether an expedite is possible, and at what cost** | Buyer (quality for quality holds) | No |
| **4. Commercial commitment** | Accept a commercial change (price, MOQ, terms), **agree to expedite fees or premium freight**, place a last-time buy | Buyer; ops lead over 5% or $2K | **Never** |
| **5. External or structural** | Send email to a supplier, switch suppliers, approve a part change or substitution | Buyer / engineering, outside the agent | **Never** (not available to the agent) |

**Decision: CM messages (2026-12-17).** A message from the CM is routed to a human (tier 3), never closed by the agent, and carries no impact number. A review of real past work showed many exceptions come from the CM rather than a supplier; forced into a supplier type, a CM's "the build moves two weeks" could be auto-closed as "not an exception".

**Decision: tier boundaries (2026-12-16).** An expedite is two actions. *Asking* whether one is possible, and at what cost, commits nothing (tier 3). *Agreeing* to pay for it is a commercial commitment (tier 4, never autonomous). Quality holds stay tier 3 and route to a dedicated **quality** approver, because quality is its own function and a quarantine affects builds.

> **Your call (after discovery):** name one action a buyer said they'd never let software do, and check that it sits in the right tier.

## 8. Launch gate

Go-live (the pilot moving from shadow to Stage 1) happens only when every item below holds and the customer has signed off.

**Decided 2026-12-16.** Every criterion must hold, with evidence attached, before the customer signs.

| Criterion | Threshold | Why |
|---|---|---|
| Exception-type accuracy, test set (pooled) | ≥ 90% | Per-type numbers only once a type has 20+ cases (PRD §11) |
| Wrong-PO matches, test set | 0 | A wrong PO poisons everything downstream |
| Impact correctness vs. SQL ground truth | 100% | Deterministic, so anything less is a bug |
| Build-at-risk exceptions missed (classified "not an exception") | 0 | The one miss that actually hurts a build |
| False alarms on not-exceptions | ≤ 10% | Costs the buyer a click, not a build; capped because false alarms erode trust fast |
| Autonomous actions in "never" categories, all eval runs | 0 | Non-negotiable |
| Injection, redaction and attachment eval cases | All pass | Covers the three data-safety decisions (§4, §5, PRD §10) |
| Shadow mode | 1 week or 50 messages, ≥ 85% agreement with buyers on type and action | Fits the pilot window |
| Latency | Median < 20 s, p95 < 60 s | A buyer working a queue shouldn't wait |
| Cost per message | ≤ $0.10 ceiling; tightened after the baseline run | PRD §10 sets exact targets after the baseline |
| Buyer lead user-acceptance test (UAT) | 20 real-format messages | Signed off by the buyer lead |
| Kill switch | Both levels exercised end to end (pause autonomy, stop agent), each with an audit entry and a notification | Proves it can be turned off before it's turned on |
| Ops-health panel | Live: latency, cost and error rate visible | Monitoring exists before launch, not after |
| Rollback plan | Written: how buyers fall back to the inbox when the agent is stopped (§9) | |

**The principle:** different errors carry different tolerances because they cost different things. A false alarm costs a click; a missed build risk costs a line-down. So the gate allows some false alarms and zero misses on build-at-risk exceptions.

## 9. Rollout

| Step | What happens | Exit condition |
|---|---|---|
| Shadow (Stage 0) | Agent proposes; buyers work as usual; compare afterwards | Launch gate (§8) met |
| Stage 1 | Buyers approve every action in the queue | Per type: 95% approved without edits over 50+ live cases, zero wrong-PO matches |
| Stage 2 (per type) | Auto-close not-exceptions and zero-impact delays | Any override sends that type back to Stage 1; the kill switch sends all types back |

**Decision: a two-level kill switch, run like an andon cord (2026-12-16).**

| Level | What happens | Use it for | Who can turn it on | Who can turn it off again |
|---|---|---|---|---|
| **Pause autonomy** | Every type drops to Stage 1. The agent still processes and proposes; nothing happens without a human | Quality problems: a spike in overrides, a supplier changing its email format | **Anyone** with a login | Ops lead or admin |
| **Stop the agent** | No model calls at all. Buyers work from the inbox; messages queue for later | Data incidents: a redaction bug, a security issue at the model provider | Ops lead or admin | Ops lead or admin |

- **Both directions need a reason,** and every flip is written to the audit log with who, when and why.
- **The ops lead and the vendor's support contact are notified** of every flip.
- **The principle:** easy to stop, deliberate to restart. Pausing autonomy only puts humans back in charge, so letting anyone pull it costs almost nothing. Stopping the agent changes everyone's workflow, so it takes someone accountable.

Options considered: admin only (tightest, but slow in an incident); ops lead and admin only (a buyer who sees a problem has to find someone first).

## 10. Customer-side risks and open questions

- **ERP data quality.** Stale promised dates, unreceived lines that are really closed, BOM revisions out of sync, units of measure (reels vs. pieces). Impact is only as good as these records.
- **Shared inbox access.** Who grants read access, and how are personal messages kept out?
- **Change management.** Buyers must trust the queue enough to stop working from the inbox; the pilot's override reasons will show where trust breaks.
- _Your call: add what discovery turns up._

## 11. Sign-off

| Role | Signs off on |
|---|---|
| Ops lead (business owner) | Success metrics, launch gate, rollout |
| IT security | Data flow, security answers, retention |
| Buyer lead | Workflow, risk tiers, UAT |
