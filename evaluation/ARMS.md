# The three arms, 2026-12-14

The study is three conditions and no more. This file is the whole of it; every
other condition the repository can still run is in `RETIRED_ARMS.md`, out of
the way on purpose.

| arm | what it is | role |
|---|---|---|
| **CREWAI** | the framework applied at both layers | the treatment |
| **NOCREW_CYCLES** | the same organization without the framework | the control |
| **B0** | one prompt, one call, every artifact | the anchor |

`DEFAULT_CONDITIONS` in `evaluation/crew_vs_direct.py` is exactly these three,
and `tests/test_adopted_arms.py` fails if this file and that tuple disagree.

---

## CREWAI -- the treatment

A `Flow` whose steps kick off hierarchical crews, which is the composition
CrewAI itself documents as the full shape. `agents/org_flow.py`.

* **Agent layer** -- `Process.hierarchical` with a `manager_agent` we build
  ourselves, six role-framed specialists, per-agent tools, `reasoning`,
  `cache`, `respect_context_window`, `output_json`.
* **Orchestration layer** -- `@start`, `@listen`, `@router`, `or_`, and
  `@persist`: three crews in sequence, a quality gate that decides, a bounded
  repair cycle.
* **Memory** -- on, local ONNX embedder, **one store per run shared across its
  crews**. A fresh pipeline per kickoff would mint a store per kickoff and the
  crews could not remember each other, which is why `memory_dir` is passed
  down.
* **Three crews, not one** -- specification (requirements -> schema -> design),
  review (cycle plan, quality report), then the gate, then handover. The
  support package is deliberately written *after* the verdict, so it documents
  what was delivered rather than what a repair later changed.

Its delegation shape is not a guess. `crew.py:1866` injects the delegation
tool for `task.agent` with a coworker list of exactly that agent when a task
pins one, so a pinned task can only delegate to itself; leaving it unpinned
gives the manager all six specialists, which is the intended shape and the
reason an earlier configuration burned 136 calls on two artifacts.

**Two debts, both stated rather than hidden.** Its gate, repair budget, fix
filter, targeting and refusal guard are ours, not CrewAI's -- CrewAI has no
gate and no cycle in the sense this arm uses the words. And features remain
off. `CREWAI_NATIVE` and `CREWAI_MAX` exist to answer exactly those two, are
built and tested, have no sample size, and are described in `RETIRED_ARMS.md`
as apparatus.

## NOCREW_CYCLES -- the control

The same six artifacts, the same prompts, the same call order, the same gate,
router, `MAX_REPAIR_CYCLES`, refusal guard and `applicable_fixes`, sequenced by
ordinary Python. `evaluation/pipeline_runner.py` with `repair_cycles=N`.

**The word that earns the comparison is "matched".** `core/direct_mode.py`
restores the two things that are *not* the framework:

* **Role framing** -- the role, goal and backstory text in the API's `system`
  field, read verbatim from the same `role_spec` dict that builds
  `Agent(**kwargs)` on the orchestrated path, so the two cannot drift.
* **Schema enforcement** -- generated from the very Pydantic model
  `output_json` uses, as a forced tool call on `claude-sonnet-4-6` or
  `output_config` on `claude-sonnet-5-5`, since neither mechanism covers both
  models.

So what remains between CREWAI and this arm is the framework: its reasoning
loop, its own prompt additions, its retries, `expected_output`, delegation and
memory.

**The caveat the paper owes the reader.** This arm reaches schema conformance
by a *different mechanism* than CrewAI's. It answers "can conformance be had
without the framework?", not "is CrewAI's mechanism equivalent to the API's own
structured output?".

## B0 -- the anchor

One prompt, one call, all six artifacts. `run_baseline(...)`.

It is not a counterpart to either arm above and is never reported as one. It
is here because it carries the project's only large effect, and without it the
study has no positive result about quality at all.

---

## What each arm is allowed to claim

### CREWAI against NOCREW_CYCLES -- n = 6

`runs_pass_vs_framework` (projects 1-5, apparatus `da4204f`) and `runs_p6`
(project 6, apparatus `33cc37f`), both on **`claude-sonnet-5-5`**. Twelve runs,
all complete, paired within project, the starting arm alternated between
pairs. Unit of analysis is the
project, so the sign test cannot go below p = 0.031 however many runs are
added.

| measure | CREWAI | NOCREW_CYCLES | verdict |
|---|---|---|---|
| pre-registered composite | 0.966 | 0.969 | **null**: -0.003, 3 up / 3 down, p = 0.70 |
| cost per run | $2.50 | $1.03 | **2.44x**, against the framework |
| API calls per run | 168.8 | 11.0 | **15.3x**, against the framework |
| wall-clock per run | 611 s | 490 s | 1.25x |
| repair passes | 9 | 10 | the arm that repaired *more* delivered *more* defects |
| completion, pre-fix | 24/29 = 83% | 100% | the only arm that ever fails to complete |

**The pair straddles the brace fix, and the completion row counts only the half
before it.** `runs_pass_vs_framework` (`da4204f`) is pre-fix; `runs_p6`
(`33cc37f`) is post-fix, since `a20595b` is an ancestor of it. The fix maps
every brace name in a task's own description to itself, so the bytes the agent
reads are unchanged and no quality measure moves with it; what it changes is
that a design legitimately containing `{{patient_name}}` no longer kills the
run. The 83% is 24 of 29 *pre-fix* CREWAI runs over every stored directory --
32 stored, less the two post-fix runs and one credit-balance outage. Four of
its five failures are a design cut off at the 16000-token budget and one is the
brace crash; MEASURES.md carries the per-run table.

**Measured since, on current apparatus: 6 of 6** (`runs_postfix_32k`, projects
1-6 at 32000, $13.80). Six completions do not reject 83% -- their probability
under it is 0.321 -- but 986 calls stopped on `max_tokens` zero times while
four of the six designs peaked above 16,000 output tokens, which is the old cap
and the cause of four of the five failures. The ceiling moved and the artifact
no longer reaches it. The row above stays `pre-fix` regardless, because it
describes the apparatus the pair was run on and this sweep is a different one.

The composite's sign turns on one project: +0.003 on five, -0.003 on six, the
sixth contributing -0.035 alone. **A measure whose sign turns on one project
is measuring noise, and saying so is stronger than reporting either sign.**

Six further measure families were computed and none separates the arms:
mechanical design defects (withdrawn for two independent prompt asymmetries),
unlinked tables and screens (0 vs 0 once foreign keys are resolved), the
design-system family, and the Nielsen/Shneiderman heuristic family. See
MEASURES.md, "Synthesis, 2026-12-10".

### B0 against the pipeline -- n = 5, two repeats

`runs_three_way` (B0, CREW, NOCREW; 2 repeats x 5 projects; all 30 runs
complete), on **`claude-sonnet-4-5`**. **The pipeline arm on this apparatus is
NOCREW, not NOCREW_CYCLES** -- the two differ by the repair loop, so the anchor
is stated against NOCREW and not transferred.

| measure | B0 | NOCREW |
|---|---|---|
| consistency composite | **0.691** | 0.989 |
| `fk_checkable` | **0.000** | 1.000 |
| mechanical defects per run | **9.70** | 2.20 |
| completion | 100% | 100% |

Five projects of five, p < 0.0001.

`fk_checkable` at 0.000 is the concrete form of it: B0 writes "each
appointment belongs to a patient and to a doctor" where the pipeline writes
`{"to_table": "patients", "fk": "patient_id", "ref": "id"}`. Both are correct
to a reader; only the second can be verified, generated from, or found wrong
by a program. `fk_integrity` cannot be computed for B0 at all, because there is
nothing to check.

**What the decomposition buys is coherence and checkability, not content.**
B0 fills every field of every feature and gives every requirement a screen,
both at 1.000. It also writes *more* screens than the pipeline (14.0 against
9.0). What it does not do is agree with itself, because it produces all six
artifacts in one sitting without re-reading what it wrote; the sixth agent in
the pipeline has the previous five artifacts in front of it.

---

### The three arms have never been run together, and not even on one model

There is no stored directory holding B0 and CREWAI. The anchor is
`claude-sonnet-4-5` on `runs_three_way`; the framework pair is
`claude-sonnet-5-5` on `runs_pass_vs_framework` and `runs_p6`. So a
three-column table is **two comparisons chained through the pipeline arm**, not
one experiment, and the chain link is itself approximate: the pipeline arm is
NOCREW at 0.989 on one apparatus and NOCREW_CYCLES at 0.969 on the other.

What this permits and forbids. Each comparison is paired and internally valid,
so "decomposition is a large effect" and "the framework adds nothing measurable"
both stand. What may not be written is a single ranking of the three with one
p-value, or any statement that B0's gap and the framework's null were observed
under the same conditions. Reporting them as two panels rather than one table
is the honest presentation, and MEASURES.md limit 5 -- "single model
(`claude-sonnet-5-5`)" -- is accurate for the framework pair only.

## The one sentence the three arms support together

The first step is worth what it costs and the second is not, **on this input**:
decomposing one prompt into six agents is a large effect, and applying a
framework on top of that decomposition buys no measurable quality at 2.44x the
money and 15.3x the calls.

## And the limit that sentence travels with

Eight of nine scored measures sit at the ceiling in both framework-era arms,
and each ceiling traces to a line of `agents/design_agent.py`'s prompt. On
rules the prompt does not state, the same delivered designs carry 33
defensible violations. So the null is established over the measured set, and
the measured set is close to the prompt's own checklist. This is a limit on
the instrument. It does not weaken the cost result, and it does not license
the opposite claim either, since the heuristic family does not separate the
arms. See MEASURES.md, limit 9.
