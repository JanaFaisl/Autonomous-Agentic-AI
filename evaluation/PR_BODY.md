<!--
The description of pull request #1, kept in the tree rather than only in
GitHub's database.

Why it is here. A pull request description is a field in a record on GitHub's
servers: nothing in this repository writes it, no local command produces it,
and it is not reviewed, diffed or dated with the work it describes. This file
is the source; the copy on GitHub is a convenience. Paste the whole file below
this comment into the Edit box on the pull request -- GitHub renders an HTML
comment as nothing, so pasting the file whole is safe.

Keep it current the way the rest of this is kept current: when a commit
changes what the branch claims, change the matching section here in the same
commit. Each numbered section corresponds to one or two commits, and the
figures in it (test counts, dollars, file counts) are the ones the suite and
the stored runs give, not the ones last remembered.
-->
## What this branch does

Four threads of work on the CREWAI vs NOCREW comparison, in order: it
withdraws a result that turned out to be confounded, it closes the parity
debts behind it, it builds the two arms that answer the objection the
withdrawal raised, and it gives the repository the CI it never had — which
then found that a reader following `requirements.txt` could not build the
framework arm at all.

**Nothing in it moves a stored number.** Every arm already measured is
asserted unchanged on its built objects, not on a flag.

### 1. The defect result is withdrawn, and for two independent reasons

The headline claim — CREWAI 0.00 mechanical design defects against
NOCREW_CYCLES 0.83 — is correct as a count and wrong as an attribution.

- **The two arms were not running the same repair.** `cc4bd32` gave the crew
  path a change-only instruction ("Repair, not regeneration … keep every other
  field, id, name, ordering and value exactly as it is") and left the direct
  path regenerating from scratch. A regeneration can introduce defects an edit
  cannot. Fixed: `core/prompts.py` is now the single source of the repair text
  and both arms pass the artifact being replaced.
- **The design step is not given the same inputs.** `agents/crew_pipeline.py`
  declares the design task's context as `["requirements", "database_schema"]`;
  the direct arm calls `generate_design(requirements)` and has no schema
  parameter at all. Three of the four NOCREW_CYCLES defects were affordances
  with no backing table — which that arm's design agent could not have known
  about. Left unfixed deliberately: passing the schema is a treatment change,
  and its time is before a sweep that can use it.

Withdrawn rather than deferred: three of six projects tie at zero in both
arms, so the exact sign test cannot go below 0.25 on this set and no resweep
can recover the claim. That arithmetic is why the $21 resweep was costed and
not bought.

### 2. Four parity debts closed, each mutation-verified

The continuation condition (`!= "FAIL"` against an allowlist, now one
`gate_accepted`), the wall-clock ceiling (the crew arm had one, the direct loop
had none), partial refusal (`any_target_refused` for the crew arm, where the
reviewer reads refused versions, and `all_targets_refused` for the direct arm,
whose `_accept` runs first), and a default repair target `or ["design"]` that
aimed a paid pass on no evidence.

Finding one of these exposed a worse problem: the test stubs lacked a `current`
parameter, so `_repair_call` was swallowing TypeErrors and **every repair in
three test files was a no-op while the suite reported 797 passing.** A
pattern-ban helper was also vacuous twice over. Both are documented in the
tests that now cover them, because a check that cannot fail reads as coverage.

### 3. The instrument measures what the prompt already names

Asked whether unlinked tables and screens, and then design principles, could
separate the arms. Neither does, and working out why is the useful part.

- Raw unlinked tables favour NOCREW (30/69 against 23/66) — but all 58 flagged
  tables are bridged by a foreign key to a table the design does name. The
  measure counts normalisation depth. Resolved properly: **0 against 0**, 135
  tables.
- The design-system family (undefined refs, off-palette colours, off-set icons,
  inert screens) is **0 against 0**, all five checks mutation-verified against
  planted defects.
- Every one of those ceilings traces to a line of `agents/design_agent.py`'s
  prompt. We have been comparing the arms on properties guaranteed before
  either arm's orchestration began.
- So `core/heuristic_checks.py` implements the five of Nielsen's ten and
  Shneiderman's eight that admit a mechanical check, and they are **not**
  saturated: 33 defensible violations across the ten delivered designs. Still
  no row separates the arms, but the headroom is real. Recorded as limit 9.

Getting those checks to 33 took six narrowings from about 290 flags; each
exclusion names its measured false positive and is pinned by a test that fails
when the narrowing is reverted.

### 4. Condition CREWAI_NATIVE: the quality function handed to the framework

The objection was fair — if the repair cycle is what distinguishes the
framework, it should count as the framework's. So this arm gives CrewAI the
whole quality function: its own `LLMGuardrail`, its own Guardrail Agent, its
own verdict schema, its own retry loop and its own budget of 3. And none of our
gate, filter, targeting, refusal guard or run ceiling.

Three of those seven roles have **no equivalent in CrewAI** and are simply
gone, each pinned by a test against the installed 1.15.47: `applicable_fixes`
(the error text goes verbatim into the retry context), `targets_of` (a guardrail
retries its own task), and the refusal guard (`__call__` receives only the new
`TaskOutput`, by signature). The role that does move, moves weaker: the judge
sees one artifact where ours reads three, so four criteria are inexpressible —
including `unbacked_affordances`, the defect class §2 reports.

Two runs, $2.15 total:

| | CREWAI | NATIVE (lost) | NATIVE (fixed) |
|---|---|---|---|
| calls | 98 | 143 | 126 |
| cost | $1.070 | $1.048 | $1.099 |
| artifacts | 6/6 | **3/6** | 6/6 |
| composite | 0.9537 | — | **0.9537** |

The first run died on a **deadlock between two CrewAI features**: the guardrail
demanded a `description` field per plan task, `CycleTaskModel` has `title` and
no `description`, so no attempt could comply. Three retries, then `raise`, and
the run was lost. The criterion was my error — one word — and it is corrected,
with every field a criterion names now backticked and a test checking each name
against that task's enforced model. The failure mode is not mine: `output_json`
and `guardrail` are both CrewAI features, they can contradict, and the
framework detects nothing.

With it fixed the arm completes, and produces a quality profile **identical to
four decimals**, sub-score for sub-score, for +29% calls and +26% wall clock.

### 5. There was no CI, and its first run showed the repository could not build its own crew arm

The repository had no `.github/workflows` at all, so the tests that pin this
experiment's parity properties ran only when someone remembered to. `pytest -q`
now runs on every pull request, plus one step asserting the installed crewai is
at or above the 1.15.47 floor — that pin is part of the measurement, because
the tests assert behaviour of the installed library and a resolver that
satisfied the requirement with something older would make them meaningless
rather than red. **No API key is given to that workflow, deliberately.**

Its first run failed, and not on the change it was testing: one end-to-end test
produced no artifacts, "CrewAI unavailable or crew not initialized". Reproduced
in a clean virtualenv built only from `requirements.txt`, the real error was

```
Crew: ImportError: ONNXMiniLM_L6_V2 requires chromadb.
                   Install it with: pip install crewai[chromadb]
```

`MEMORY_EMBEDDER` is `{"provider": "onnx"}`, chromadb is an **extra** of
crewai, and `requirements.txt` never asked for it. **So on a fresh install
every arm with memory on — CREWAI and CREWAI_NATIVE — could not initialize at
all.** It passed here for the whole study only because this machine carries
chromadb 1.1.1 from some earlier install, which no file in the repository
requires.

Three changes: `requirements.txt` asks for `crewai[chromadb]`; the three
construction handlers in `UnifiedCrewPipeline._build` stop discarding their
exception, so `build_error` reaches `metrics.json` (that field is what turned
"not initialized" into the ImportError above, on its first use); and
`tests/test_environment_contract.py` asserts that `requirements.txt` covers
whatever `MEMORY_EMBEDDER` needs. Verified both ways — on this machine and in a
clean venv from `requirements.txt`. **No stored run moves**; every paid run was
produced with chromadb 1.1.1, now a recorded fact rather than an invisible one.

### 6. Condition CREWAI_MAX: every feature that can be on, and the 24 that cannot

The instruction was to leave nothing unused. That is not a configuration CrewAI
admits, and saying so precisely is the result. Of 78 features inventoried
against the installed source, **53 are ON, 13 are EXCLUSIVE** (the framework
itself forbids them alongside something already on), **4 are DEPRECATED, 7 are
WITHHELD** (they ship this project's prompts and artifacts to a third party, or
need a human at the terminal) **and 1 is INERT** — see §7. The 24 that are not
on are excluded by CrewAI's own source, not by our wiring.

What is on: hierarchical process, manager, memory, embedder, cache, crew
`planning`, `knowledge_sources`, `skills`, `artifacts`, `max_rpm`,
`tool_failure_policy`, `checkpoint`, `stream`, all four `crewai.hooks`,
per-agent `planning_config` at `reasoning_effort="high"`, `multimodal`,
`response_model`, `async_execution` on two tasks, and one `ConditionalTask`.

Six findings, all free, all pinned by a test against the installed 1.15.47:

- **`markdown=True` contradicts `output_json`** — it appends "Your final answer
  MUST be formatted in Markdown syntax" to a prompt that an enforced object
  forbids. The same class of contradiction that cost the §4 pilot $1.05.
- **`output_file` cannot leave the working directory.** An absolute path has its
  leading `/` **silently** stripped (`task.py:578`), so a sweep from the
  repository root asking for `/var/folders/.../design.json` writes
  `var/folders/.../design.json` **inside the repository**, with no warning.
- **One of four LLM fields is typed on the wrong class.** `manager_llm`,
  `planning_llm` and `chat_llm` take `BaseLLM`; `function_calling_llm` takes the
  concrete `LLM`, so it rejects the `AnthropicCompletion` that crewai's own
  factory builds and the other three accept.
- **`crew.train()` would dismantle this arm** — it sets `human_input=True` on
  every task and `allow_delegation=False` on every agent (`crew.py:949`), so it
  needs a human and removes the only mechanism a hierarchical arm has.
- **The checkpoint cannot rebuild the arm**: a callable guardrail is dropped on
  serialization with a warning.
- **`reasoning=True` is deprecated and crewai converts it into a
  `PlanningConfig()` itself**, so CREWAI and CREW_FULL have been running the
  framework's planner at medium effort all along, under a deprecated name, with
  nothing in their logs saying so. No stored number changes — the behaviour was
  always this — but the description of those arms was incomplete.

Two costs to the measurement, both recorded in `metrics.json` rather than
hidden: `async_execution` makes per-task attribution approximate (the figures
are differences between consecutive `task_callback` firings, and two tasks in
flight share one window), so the arm reports
`per_task_attribution: "degraded"` and names the two tasks; and the
`ConditionalTask` condition is still a function we supply, because **CrewAI
ships no condition at all** — turning the feature on moves where the decision
lives, not who makes it.

The knowledge store is restricted to the output contract already in every
arm's prompt, and two tests enforce it: every field the contract names must
exist in that task's enforced model, and **no gold answer keyword that is not a
schema field name may appear.** The first draft of the contract failed that
test on the word "list", and the contract was reworded rather than the test
exempted.

### 7. Costing that arm refuted two of its own pre-registered predictions

The §6 entry said no estimate was possible because the measured input did not
exist. That was wrong: the missing input needed reading, not spending. Building
both crews offline and diffing them, plus reading what the installed framework
does with each field, cost **$0** and refuted two of the five mechanisms before
a single call.

- **The second judge costs nothing, because it never runs.** `agent.guardrail`
  is read only by `Agent._guard_kickoff_output` (`agent/core.py:2212`), called
  from the two `_finalize_kickoff` branches, reachable only from
  `Agent.kickoff()`. A Crew runs `Task` → `agent.execute_task` →
  `_finalize_task_execution` (`agent/core.py:945`), where the word "guardrail"
  does not appear. Hence the fifth verdict, **INERT**: set, accepted by the
  framework, never read on the path this arm runs. "Every feature is applied"
  stops being the same sentence as "every feature has an effect".
- **Per-step LLM observation is not this arm's cost — it is already every full
  arm's.** `_should_observe_steps()` returns True unless the effort is `"low"`,
  and the default is `"medium"`, which crewai builds for the full arms itself.
  What `"high"` adds, `decide_next_action`, makes no LLM call. And this arm
  *lowers* `max_steps` 20→12, `max_replans` 3→1 and `max_attempts` None→2, so
  its configured worst case is 360 calls per task against the stored arm's
  1200. **The arm that turns everything on has under a third of the ceiling of
  the arm already in the file**, because turning a feature on means naming its
  bounds and the stored arms inherit CrewAI's.
- Confirmed, measured on the built objects: crew `planning` is **blind** under
  hierarchical — all six tasks have `task.agent is None`, which the process
  requires, and the planner reads exactly those three fields.

The estimate, computed from the stored base (126 calls, $1.0986, 458 s) and
offline-measured prompt deltas — `task.prompt()` is character-for-character
identical in both arms on all six tasks, so the additions are 6 SKILL.md
documents and two knowledge contexts, +3,645 chars per prompt:

| | project 2 | five projects |
|---|---|---|
| floor | $1.20 | $6.00 |
| **central** | **$1.78** | **$8.92** |
| upper plausible | $2.56 | $12.81 |
| hard cap — the 3600 s wall clock at the measured throughput | $8.63 | $43 |

So "floor $1.10, ceiling unknown" becomes floor $1.20, central $1.78, cap
$8.63 — and the arm is **not** the most expensive in the project: `CREWAI` on
this same project, same model, same crewai version, has stored runs at 98
calls / $1.07 and at 188 / $1.95 depending on whether the quality gate
triggered repair cycles, so this estimate's whole range sits inside the spread
one existing arm already shows. That spread is also the honest error bar.

An apparatus hazard found while costing it, and recorded: this machine imports
**crewai 1.13.0** under a bare `python3` and **1.15.47** under
`venv/bin/python`, and the two disagree on all three facts above. Both findings
were first derived in the wrong install and redone in the right one; the tests
that pin them import crewai, so they fail if run elsewhere.

## For a reviewer

- **The diff is large because stored runs are tracked** (391 files, ~157k
  insertions). The code is `core/`, `agents/`, `evaluation/*.py`, `tests/`,
  `utils/`; everything under `evaluation/runs*/` is data behind the tables.
  This description is itself a tracked file, `evaluation/PR_BODY.md`, so that
  what the branch claims is reviewed and dated with the work rather than
  living only in GitHub's database.
- **`evaluation/MEASURES.md` is the argument.** The pre-registered criteria are
  unedited; apparatus notes are appended, never rewritten over.
- **No stored arm changes behaviour.** `native_guardrails` defaults to False
  everywhere and a test asserts it; `CREWAI` / `CREW` / `CREW_FULL` / `B3`
  carry no guardrail, checked directly. Both new arms are in `ALL_CONDITIONS`
  and deliberately **not** in `DEFAULT_CONDITIONS`, because a default that can
  spend $11–$44 (`CREWAI_NATIVE`) or reach a $8.63 wall-clock cap
  (`CREWAI_MAX`) without being asked for is not a default. The isolation test
  checks the built objects of `CREWAI`, `CREWAI_NATIVE`, `CREW_FULL` and `B3`
  for the maximal arm's planning config, stream, knowledge, skills,
  checkpoint, RPM controller, agent guardrail, `output_file`,
  `async_execution` and `response_model`.
- **Nothing here is scored into the pre-registered composite.**
  `core/heuristic_checks.py` is a separate module from `core/design_checks.py`
  because `defect_notes` and the run summary read the latter and both arms read
  those; a test asserts no agent, gate, prompt or summary imports it.
- **Five predictions have now been written before their runs in MEASURES.md.**
  The first three were refuted by their data; the fourth scored 2 confirmed, 1
  refuted, 1 observed, 2 untested — including "the most expensive arm in the
  project", which is wrong by +2.7%. The fifth had two of its five mechanisms
  refuted before its run, by §7, and the refutations are appended rather than
  edited over the prediction.
- **Every new guard is mutation-verified**, which is the only evidence a test
  is not vacuous. One such check exposed a vacuous assertion of its own: the
  Task-level `output_file` test could not see an absolute path, because crewai
  normalizes it before the field can be read. Thirteen mutations on the
  maximal arm, thirteen caught.

**894 tests pass, 18 deselected.** $2.15 spent in total, on the two runs in
§4; §5, §6 and §7 cost nothing.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
