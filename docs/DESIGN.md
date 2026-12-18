# Design: taste and product experience

How the product looks, reads and feels, and the record of every taste decision.

**What this file owns:** design principles, the feel of each screen, the visual language, the
words on screen, and the **taste log**. **What it doesn't:** what each screen shows and the rules
the code enforces ([PRD §8b](PRD.md#8b-interface-v1)), architecture and its decisions
([PRD §10](PRD.md#10-agent-design), [§15](PRD.md#15-risks-and-open-questions)), and the demo
script ([storyboard](demo-storyboard.md)). Each decision has one home; this file links to the
others rather than restating them.

---

## 1. How taste decisions are made

- **Taste is the owner's call.** When a question of taste comes up, Claude builds **3–4
  versions that differ in direction, not in details** (for example a dense table vs. a card
  stack vs. a split view) as one clickable prototype, using the synthetic data (the Acme card).
  Each version is labeled with its trade-off. No recommendation unless the owner asks for one.
- **The owner picks**, and the pick goes in the [taste log](#7-taste-log) with the versions
  explored, a link to the prototype and the reason.
- **Revisiting is cheap and expected.** A pilot user's reaction or a demo that falls flat
  reopens a decision; the new entry links the one it replaces.
- **Architecture is different:** options with a recommendation, then the owner's pick, recorded
  in the PRD.

## 2. Principles

1. **A work queue, not a chatbot.** The agent does the work before the buyer arrives. Nobody
   should have to type a question to get value.
2. **The worst problem is always first.** Order by build risk, not arrival time.
3. **Calm and dense.** Buyers handle dozens of these a day. Color only for severity; no
   decoration competing with it.
4. **Every claim can be checked in one click.** A fact opens the email text it came from; a
   number opens the rows it came from.
5. **Show what the agent did, and what it didn't.** The trace is one click away. When the agent
   didn't read something (an attachment) or won't compute something (a CM-bought part), the
   screen says so plainly.
6. **Honest labels.** Replay vs. live, replayed eval data vs. live approvals ("replay, n = 64"),
   "a question, not a commitment". Nothing is passed off as more than it is.
7. **The demo is the product.** No captions, presenter notes or demo-only screens; demo mode
   only adds a clock and arrivals ([storyboard §2](demo-storyboard.md#2-how-demo-mode-works)).

## 3. Screens: how each should feel

Contents are specified in [PRD §8b](PRD.md#8b-interface-v1). Open taste questions are marked
**open** and get prototypes when we reach them.

| Screen | Should feel like | Open |
|---|---|---|
| **Queue** | A triage list you can clear: the top item is obviously the one to do now | **open:** density (rows vs. cards), what one item shows before it's opened |
| **Review** | Everything needed to decide, without scrolling or switching tabs; evidence next to each claim | **open:** layout of email, facts, impact and proposal; how the agent trace is shown |
| **Builds at risk** | The ops lead's answer to "what should I worry about this week?" in one glance | **open:** which charts, and how many |
| **Autonomy + evals** | Policy you can read: why each type is or isn't trusted yet | **open:** how gates and before/after results are shown |
| **Ops health** | A control room: is it working, what does it cost, and the andon cord within reach | **open:** layout, and how the two kill-switch levels look different |
| **Demo bar + scoreboard** | Out of the way; the buyer's day at a glance | **open:** placement and controls |
| **Deployment profiles** | Three customers side by side; differences jump out | **open:** comparison layout |

## 4. Visual language

**Open.** Known constraints: server-rendered HTML and CSS with HTMX (no JavaScript framework, no
build step); four severity levels (High, Medium, Low, None) are the only use of color; type,
spacing and the severity palette are settled by prototype, then recorded here.

## 5. Words on screen

- Exception types use the PRD §6 names, in plain words: "Delay", "Shipment discrepancy",
  "Request to us".
- **Needs info** always comes with the specific question: "Two open POs match: 10262 or 10275?"
- **Not reviewed by the agent** for anything the agent couldn't see, such as an attachment.
- A proposal that asks the supplier something says so: "a question, not a commitment".
- Numbers carry units and dates carry the weekday where it matters: "12 units from Tue 3/2".
- Every card in demo mode carries **Replay** or **Live**.

## 6. Interaction

Interaction rules the code enforces (reason codes, `needs_info` triggers) are in
[PRD §8b](PRD.md#8b-interface-v1). Keyboard shortcuts on the review screen (A / E / R, J / K) are
**v2** (moved 2026-12-16 to fund the context layer); the layout should leave room for them.

## 7. Taste log

Newest first. Entries before 2026-12-18 were settled in discussion, before the prototype rule.

| Date | Question | Versions explored | Picked | Why |
|---|---|---|---|---|
| 2026-12-18 | How does the buyer judge an extracted fact? | A confidence score per fact; the email text each fact came from | **The email text it came from** | Checkable in one click; a model's rating of its own certainty is unreliable (PRD §10) |
| 2026-12-18 | Is the agent's work visible on the review screen? | Hidden; a trace for admins only; a collapsed trace on every card | **A collapsed, step-by-step trace on every card** | Transparency the buyer can use, and the demo can show what the agent did (storyboard beats 3–4) |
| 2026-12-17 | What's on screen during a demo? | Captions and presenter notes; the product only | **The product only** | Captions feel clunky; the presenter's own notes carry the talking points |
| 2026-12-17 | Recorded or live agent runs in a demo? | Replay only; live only; the presenter chooses | **The presenter chooses, badge on every card** | Replay is reliable, live proves it's real; the badge keeps it honest |
| 2026-12-17 | Keep the scoreboard? | Drop it; keep as a demo device; keep as a product feature | **Keep, as the buyer's day at a glance** | Useful outside the demo; counted from SQL, never typed in |
| 2026-12-16 | Keyboard shortcuts in v1? | v1; v2 | **v2** | Funds the context layer; layout leaves room for them |
| 2026-12-16 | Chat assistant or work queue? | Chat; work queue | **Work queue** | Buyers work queues; the value arrives before anyone asks |

## 8. Open taste questions

Each gets a prototype when the build reaches it:

- [ ] Review screen layout and how the agent trace is shown
- [ ] Queue density
- [ ] Visual language: type, spacing, severity colors
- [ ] Demo bar and scoreboard
- [ ] Builds-at-risk charts
- [ ] Autonomy + evals page
- [ ] Ops health and the two kill-switch levels
- [ ] Deployment profiles page, and which three profiles ([storyboard beat 9](demo-storyboard.md#beat-9--how-this-would-be-deployed-for-real-and-how-that-changes-by-customer-60-s))
- [ ] The company name (placeholder "Northbeam Robotics")
- [ ] Whether to keep demo beat 1, the manual morning
