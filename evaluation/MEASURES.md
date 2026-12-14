# Candidate measures, and what the data actually supports

> **Read `ARMS.md` first.** As of 2026-12-14 the study is three arms -- CREWAI,
> NOCREW_CYCLES and B0 -- and `ARMS.md` is the whole of that design.
> `RETIRED_ARMS.md` holds every other condition the repository can still run,
> with what each is still load-bearing for.
>
> **This file is the measurement log and is not trimmed to three arms.** It is
> the record of what was measured, when, on which apparatus, and what was
> withdrawn and why, so it names arms that the paper no longer reports -- B1,
> B2, B3, CREW, CREW_FULL, FLOW, ANTHROPIC, NOCREW. Those entries are the
> evidence behind the limits and the withdrawals; removing them would turn
> recorded conclusions into assertions. Nothing here is deleted when an arm is
> retired.
>
> One consequence to read carefully: the paragraph below, and the earliest
> entries, predate the current arms. "CREW is the shipped CrewAI pipeline" was
> true then and is not now -- see `RETIRED_ARMS.md`, and "Naming the arms,
> 2026-12-09".

One entry per proposed measure: what it would mean, how it is (or could be)
computed in this repository, what the 30-run three-arm sweep found, and whether
it can be used as a claim.

Numbers come from `runs_three_way/` (B0, CREW, NOCREW; 10 paired runs each) and,
where stated, from pooling it with `runs_crew_vs_direct/` for 20 CREW/NOCREW
pairs. CREW is the shipped CrewAI pipeline; NOCREW is the same six agents and
prompts with the framework removed; B0 is a single prompt for all six artifacts.

Legend: **USABLE** -- supported, cite it. **USABLE AGAINST B0 ONLY** -- the
organization beats the single prompt, the two framework arms tie. **AGAINST THE
FRAMEWORK** -- measurable, but the result does not favour CrewAI. **NOT USABLE**
-- saturated or an artifact. **NOT YET MEASURED** -- needs work first.

---

## 1. Higher Architectural Coherence and Traceability

**Status: USABLE AGAINST B0 ONLY.**

*What it would mean.* That the artifacts agree with each other: every
requirement reaches a screen, a table and a task, and nothing dangles.

*How it is measured.* `core/traceability.build_trace_matrix` links features to
screens, tables and tasks and reports coverage plus orphans;
`evaluation/quality_eval.py` folds that into a composite with eight other
deterministic sub-scores.

*Result.* Consistency composite: B0 **0.691**, CREW 0.979, NOCREW 0.989
(CREW vs B0 p<0.0001; CREW vs NOCREW p=0.248). Coverage: B0 0.962, CREW 0.995,
NOCREW 1.000.

*Verdict.* A decisive result against the single prompt and no result between
the framework arms. Do not use the phrase on its own: it is an umbrella, and a
reviewer will ask which number is behind it. Name the composite and its
sub-scores.

---

## 2. Reduced Structural Hallucination

**Status: PARTLY MEASURED -- the most promising item on the list.**

*What it would mean.* The specification refers only to things it actually
defines: no foreign key to a missing table, no screen citing a feature id that
does not exist, no task pointing at an absent requirement.

*How it is measured today.* `quality_eval.py` has two of these:
`fk_checkable` (what share of declared relationships are machine-resolvable at
all) and `fk_integrity` (do the resolvable ones point at tables and columns
that exist).

*Result.* `fk_checkable`: B0 **0.000**, CREW 1.000, NOCREW 1.000.
`fk_integrity`: 1.000 for both framework arms, undefined for B0 because it has
nothing checkable. B0 states relationships as prose -- "each user has one cart"
-- which is true, readable, and unusable by code.

*Verdict.* Already a strong result against B0 and a clean null between the
arms. Worth extending to dangling references (screen -> feature id, task ->
requirement id), which is cheap, deterministic, needs no human reference, and
is not yet saturated. This is the measure to build next.

---

## 3. Lower Code Bloat

**Status: AGAINST THE FRAMEWORK. Rename it before using it.**

*How it is measured.* Three separate things, and they must not be mixed:
application code attributable to each path, the dependency footprint shipped,
and dead code.

*Result.*

| | with CrewAI | direct |
|---|---|---|
| application code, Planning agent | ~61 lines | ~32 lines |
| transitive packages | 121 | 1 |
| library lines shipped | 60,386 | — |
| `import` time | 1165 ms | 263 ms |

Adapter overhead -- code whose only job is to discover what the framework
returned (`tasks_output`, `json_dict`, `json`, then a 99-line
`extract_crewai_output`) -- is about **141 lines** across the six agents and
`core/utils.py`. The direct path reads one documented JSON path.

A `vulture` scan found **no dead code difference between the paths** and almost
none anywhere: four items at >=90% confidence, since removed. So dead code is
not a comparison factor; implementation cost is.

*Verdict.* Usable, but it argues against the framework, so report it honestly
or leave it out. Call it **implementation cost** or **integration overhead**;
"bloat" carries a judgement that invites a fight. And place it in discussion,
not in the results table: it is a static engineering figure with no p-value,
and mixing it with tested measures blurs two kinds of evidence.

*Caveat you owe the reader.* The direct path implements no schema validation or
retry, which the framework provides. A feature-equivalent direct implementation
would need an estimated 20-40 more lines per agent, narrowing the code gap
while leaving the dependency footprint untouched.

---

## 4. Reducing Maintenance Overhead

**Status: NOT YET MEASURED. Measurable by experiment, not by argument.**

*How to measure it.* Pick a realistic change and count what it costs in each
arm: add a field to one artifact's schema, or add a seventh agent, and record
the files and lines that had to change, plus whether the tests still pass.
Repeat for two or three changes. That is a reproducible protocol; an opinion
about maintainability is not.

*What exists now as a proxy.* The 141 lines of adapter overhead above, and the
121-package dependency tree, both of which a maintainer carries.

*Verdict.* Do not claim it from the current data. Either run the change
experiment or present the proxies as proxies and say so.

---

## 5. Improving end-to-end requirement alignment

**Status: USABLE AGAINST B0 ONLY -- saturated between the arms.**

*How it is measured.* `gold_recall` in `quality_eval.py` against
`evaluation/gold/gold_reference.json`, at two tiers: items the input sentence
states, and items a competent specification would imply.

*Result.* Required-tier recall: B0 **0.917**, CREW 1.000, NOCREW 1.000. B0
failed to produce the `store` and `user` entities in two runs.

*Verdict.* Saturated at 1.000 for both framework arms, so it cannot separate
them. Note also that the gold file is the only human judgement in this
measurement and **has not been reviewed by the author** -- that review is
required before the numbers are cited.

---

## 6. Number of Unlinked Tables and Screens

**Status: USABLE AGAINST B0, for plan tasks. NOT USABLE as a framework
advantage.** Which normalisation you choose decides the answer, so all three are
reported.

### Against the single-prompt baseline (10 paired runs)

| | built / run | unlinked / run | / requirement | **/ built (strict)** |
|---|---|---|---|---|
| **tasks** B0 | 33.1 | 17.3 | 2.102 | **0.551** |
| **tasks** CREW | 15.4 | 0.5 | 0.125 | **0.042** |
| | p=0.0004 | p<0.0001 | p<0.0001 | **p<0.0001, W=0.002** |
| **tables** B0 | 9.1 | 2.6 | 0.286 | 0.233 |
| **tables** CREW | 5.5 | 0.3 | 0.070 | 0.114 |
| | p=0.006 | p=0.005 | p=0.030 | **p=0.287 (ns)** |
| **screens** B0 | 14.0 | 0.2 | 0.022 | 0.008 |
| **screens** CREW | 6.8 | 0.1 | 0.025 | 0.017 |
| | p=0.005 | p=0.68 (ns) | p=0.94 (ns) | p=0.65 (ns) |

**Plan tasks are the sound use of this measure.** 55.1% of B0's tasks trace to
no requirement against 4.2% of the pipeline's, significant on both the paired
t-test and Wilcoxon, and the effect survives the strict normalisation -- so it
is not an artifact of B0 writing more.

**Tables hold on the first two normalisations and fail on the strict one**
(23.3% vs 11.4%, p=0.287). B0 builds *more* tables (9.1 vs 5.5), so its larger
unlinked count is partly volume. Report the per-requirement figure with that
limitation stated, or drop tables and keep tasks.

**Screens do not differ under any normalisation.** Report as a null result.

### Between the framework arms: not usable

*Result, pooled over 20 CREW/NOCREW pairs:*

| measure | CREW | NOCREW | t-test | Wilcoxon |
|---|---|---|---|---|
| tables produced / run | 5.70 | **11.50** | p<0.0001 | p=0.0003 |
| tables unlinked / run | **0.40** | 1.15 | p=0.028 | p=0.027 |
| tables unlinked / requirement | **0.090** | 0.233 | p=0.042 | p=0.071 |
| **tables unlinked / tables built** | 0.128 | **0.089** | p=0.446 | **p=0.981** |
| screens unlinked / requirement | 0.013 | **0.000** | p=0.330 | p=0.317 |

*Why the first three rows are not a result.* Both arms produce the same number
of requirements (4.8), so "per requirement" divides by an identical constant
and inherits the raw count's bias: an arm that builds half as many tables has
half as many chances to leave one unlinked. The only normalisation that
controls for output volume -- unlinked as a share of tables actually built --
shows no difference whatever, and if anything favours the no-crew arm.

**The framework does not link its tables better. It builds fewer tables.**

Screens are saturated on every normalisation: ~0 unlinked everywhere, because
each screen carries explicit `feature_ids`, so the link is declared rather than
inferred and no condition can get it wrong.

*What it can still be used for.* Against B0, where unlinked plan tasks per
requirement are **2.102** against 0.125 for CREW (p<0.0001) -- that one is real
and large. And as a reported null result for screens, which shows rigour.

*Note for the paper's existing coverage table.* It reports unlinked counts per
run, which rewards a condition for producing less. Report a rate.

---

## 7. Speed

**Status: USABLE AGAINST B0 ONLY.**

*Result.* B0 **159.7 s**, CREW 267.2 s, NOCREW 293.3 s. CREW vs B0 p=0.0002;
CREW vs NOCREW p=0.242 (no difference). Per-stage latencies are recorded, so
the bottleneck agent can be named.

*Verdict.* The single prompt is decisively faster and the two framework arms
are indistinguishable. Report it as a cost of organization, which is the honest
framing: the organization is slower and better.

---

## 8. Cost (in tokens)

**Status: USABLE, and the strongest measured argument *against* the framework.**

*How it is measured.* `evaluation/usage_probe.py` patches `requests.post` and
`httpx.Client.send`, so both the direct and orchestrated paths are counted by
one counter at the transport layer. This closed a real gap: before it, only the
unified-crew condition reported tokens at all, which made measurability look
like a framework benefit when it was an instrumentation shortfall.

*Result.* B0 **11,460** tokens (1 call), CREW 86,417 (6.1 calls), NOCREW 76,013
(6.0 calls). CREW vs NOCREW +14% total, p=0.021, driven by input tokens -- the
role, goal and backstory are resent on every call. CREW vs B0 7.5x, p<0.0001.
Separately, the unified-crew condition B3 spent 36 calls and ~470k tokens for
output no better than the sequential pipeline's: automatic delegation was a net
loss.

*Verdict.* Cite it. It is clean, instrumented at the transport layer, and
consistent in direction across every project.

---

## 9. Schema and scaffold validity

**Status: schema validity USABLE; scaffold validity FULLY SATURATED -- a clean
null result, worth reporting as one.**

*How it is measured.* `evaluation/sbr_harness.py` renders each specification
into a Node project via `utils/code_scaffold.py` and checks, in increasing
strictness: files rendered, `npm install` resolves, `schema.sql` executes
against a real SQLite database, the Express server boots and answers
`/api/health`, and the Vite frontend build succeeds. The renderer makes no LLM
calls, so a failure is attributable to the specification and never to
generation variance. That makes it an oracle-free functional measure -- no gold
file, no judge, no opinion.

*Result -- the full harness, all five stages, 30 runs.*

| stage | pass | fail |
|---|---|---|
| render | 30 | 0 |
| `npm_install` | 29 | 1 (ETIMEDOUT -- network, excluded as environmental) |
| `schema_exec` | 30 | 0 |
| `server_start` | 29 | 0 |
| `frontend_build` | 29 | 0 |

**Scaffold Build Rate = 29/29 scorable = 100% in all three conditions.** The
measure is fully saturated: every specification, B0's included, renders into a
Node project whose dependencies resolve, whose schema executes, whose Express
server boots and answers `/api/health`, and whose Vite frontend builds. The one
failure was a registry timeout, which the harness itself classified as
environmental and excluded from the denominator rather than charging it to the
specification.

*The finding inside the null, and it matters.* B0 passes every stage while
writing its relationships as prose and leaving 55% of its plan tasks unlinked.
It passes because the scaffold builder extracts tables and columns and silently
drops what it cannot parse, producing valid DDL with **no foreign keys at all**.
So SBR measures *renderability*, not specification correctness, and a 100% pass
rate is compatible with a specification that has lost its referential
structure. The harness should report dropped constructs alongside the pass
before SBR is quoted as a quality figure.

*Verdict.* Keep it; it is the most defensible measure in the study because it
needs no human reference. But report which stages saturate rather than quoting
a single pass rate.

---

## 10. Schema conformance

**Status: USABLE. The only measured advantage the framework has.**

*How it is measured.* Validate every saved artifact against the Pydantic models
in `core/models.py` -- the same models the framework enforces through
`output_json`.

*Result.* CREW **40/40** valid. NOCREW **30/40**: all ten design artifacts fail,
every one on the same field, `ui_components[].type`. B0 **0/40**, each artifact
failing on a different missing field (`technical_requirements`,
`tables[].purpose`, `color_scheme.accent`, `plan_name`).

*Why it is deterministic rather than noisy.* Every orchestrated component
carries all nine model fields, including explicit nulls for the optional ones;
every unorchestrated component carries exactly two, `name` and `description`.
No run mixes the two shapes. The cause is a gap in the design prompt, which
spells out field names for a screen's components but writes only
`"ui_components": [...]` for the component library. The framework closes that
gap by carrying the schema to the model.

*The honest wording.* The framework **enforces conformance where the prompt
leaves it unspecified** -- not "produces better design". A reviewer can check
this, and the weaker claim is the one that survives.

*The test that would settle its value.* Name the `ui_components` fields in the
prompt, as they are already named two lines above for screen components, and
re-run. If the direct path then validates 10/10, the framework's last measured
advantage is replaceable by two lines of prompt. Either outcome is publishable;
it costs about twenty minutes.

---

## 11. Does the repair cycle repair anything?

**Status: NOT YET MEASURED -- PRE-REGISTERED. This entry was written before the
sweep that will answer it, and the criterion below must not be edited
afterwards.**

*What it would mean.* That the orchestrated arm's bounded repair cycle makes the
artifacts measurably better, not merely different. This is the one capability
the framework has that the direct arm does not have at all: NOCREW writes a
quality report, CREW acts on it. If repair converges, that is a contribution of
the orchestration rather than of the prompt, the model or the budget -- all of
which are identical across arms by construction.

*Why it is not already answered.* The reviewer's issue count cannot answer it.
The quality report is produced by a model afresh on every pass, so a rise from
one issue to three may mean the reviewer looked harder rather than that the
artifacts got worse. It is not a stable ruler and must not be used as one.

*How it will be measured.* Deterministically, on the artifacts themselves. Each
repair pass now stores the version it replaced (`design_cycle0`,
`database_schema_cycle1`, ...) beside the verdict it was aimed at
(`quality_report_cycle0`, ...), same cycle index. `evaluation/quality_eval.py`'s
existing sub-scores are computed on the replaced version and on the version that
superseded it: the consistency composite, `fk_checkable`, `fk_integrity`,
traceability coverage and orphan counts. No gold reference and no judge is
involved.

*The criterion, fixed in advance.* Over a sweep of at least 5 projects with
repair passes, the cycle **converges** if and only if:

1. the consistency composite is **non-decreasing** across every stored pass in
   at least 4 of 5 projects, and
2. `fk_integrity` never falls in any pass, and
3. no pass turns a `checklist` field from true to false.

Anything else is a **failure to converge**, and is to be reported as such.

*What the old loop did, and why it is not evidence either way.* The loop as it
stood regenerated each target artifact wholesale, with the required fixes
appended to the ordinary generation prompt. In `runs_sonnet55_d32/CREWAI/run_1`
every project entered repair with exactly one Medium issue; after two passes
four of five ended with more issues than they started with, one reached zero,
and project 2 ended with a High issue and `requirements_complete: false`. The
kickoff labels show the mechanism -- `database_schema+design+quality_report
(repair)` -- a 32000-token regeneration at temperature returns a different
design, which then mismatches the schema regenerated beside it.

The loop has since been changed: a repair pass is handed the current version of
the artifact and told to apply only the named fixes, changing nothing else.
**Runs from before that change are not comparable with runs after it**, so this
measure needs its own sweep in a fresh output directory. The pre-change runs
remain valid evidence about the pre-change loop, and the paragraph above is what
they support.

---

### Apparatus note, 3 Dec 2026 -- the criterion above is unchanged

The criterion is pre-registered and has not been edited. What follows is a
record of a change to the apparatus it will be applied to, and of the one
paid run taken before that change.

**The pilot.** `evaluation/runs_repair/CREWAI/run_1/project_2` -- one project,
one repeat, two passes, gate FAIL both times, $2.10 at list rates. The
deterministic composite fell, 0.959 to 0.945, attributable to the design alone
(the schema's repair moved nothing). The cause was not the model being
careless: the gate asked for a two-part fix -- add an authentication feature to
the REQUIREMENTS, its own example naming it F5, then point the Sign In, Create
Account and Profile screens at it instead of F4. The requirements are
deliberately not repairable, so the loop applied the half it could reach, and
three screens ended up citing a feature the specification does not define.
Half of a cross-artifact fix is worse than none of it. `n=1`, so this is an
observation, not a result.

**The change.** Both repair loops -- `agents/org_flow` for the crew arm and the
cycle block in `evaluation/pipeline_runner` for the direct one -- now refuse a
repaired artifact that cites more undefined feature ids than the version it
replaces, restoring the previous version and recording it as `rolled_back`
beside `repaired`. The rule is defined once, in
`core.traceability.newly_unknown_feature_ids`, so the two arms cannot diverge on
which repairs they accept; a test asserts neither keeps its own copy. The loop
still cannot apply a fix that needs the specification changed -- that remains
out of reach by design -- it simply no longer makes the artifacts worse while
reporting a repair.

**Consequence for the measure.** Runs taken before this change and runs taken
after it are not one dataset: the pilot above could accept a regressive repair
and later runs cannot. The pilot stays as a pilot. The sweep that answers this
entry must be taken after the change, in its own directory, with `n` at least
the five projects the criterion needs.

**Every stored run that entered repair is pre-guard**, not only the pilot:
`runs_crew_vs_nocrew/CREWAI/run_1/project_{2,3,4,5}` (one pass each),
`runs_repair/CREWAI/run_1/project_2` (two), `runs_sonnet55_d32/CREWAI/run_1/project_{1..5}`
(two each, already excluded above) and `runs_sonnet55_probe/CREWAI/run_1/project_1`
(two). All are CREWAI. The four in `runs_crew_vs_nocrew` carry post-repair
artifacts produced by a loop that could accept a regressive repair, and they
also predate the change from regeneration to editing -- so they are out on two
counts, and this note says so rather than leaving a reader to check.

**Measured 3 Dec 2026: 16000 design tokens loses the design on this model.**
`runs_repair_post` is a five-project CREWAI sweep run at the default
`EVAL_DESIGN_MAX_TOKENS` of 16000. Three of the five designs were truncated
mid-structure -- projects 1, 3 and 4, at 36441, 31131 and 37836 characters --
so only two runs completed, for $11.43. Project 3 shows the cascade: with no
design, the plan and the quality report produced nothing and the support
package failed outright, four artifacts lost to one truncation. The two
complete runs cannot answer this entry (the criterion wants five, one of the
three scored runs is vacuous, and the design did not change in any of them, so
what they measure is schema repair alone). The directory is kept as the record
of that result; the sweep that answers the entry is taken at 32000, which is
what `runs_sonnet55_d32` was named for.

**The sweep at 32000, and why it still does not answer this entry.**
`runs_repair_d32` is the same five projects at `EVAL_DESIGN_MAX_TOKENS=32000`
on apparatus `d95186d`: 5 of 5 completed, 41.6 minutes, $9.83, and not one
design truncated -- they came back at 29,646 to 73,370 characters, which is
several times the length at which the 16000 runs were cut.

It is cheaper than the failed sweep because only two projects entered repair at
all. Projects 1, 4 and 5 passed the gate at cycle 0, so they spent no repair
pass and left no snapshots; `repair_eval` sees two runs where the criterion
wants five. Of those two, project 2 is vacuous -- the F5 repair was refused
twice, exactly as in the pilot -- and project 3 is the only run in either sweep
with an accepted repair: the schema in both passes and the design in the first,
at a composite delta of **zero** (0.978 before and after).

**An unmeasured observation that matters for the design of the next sweep.** At
16000 the gate failed on every run that completed; at 32000 it passed on three
of five. The plausible reading is that a complete, detailed design satisfies
the reviewer while a thin or truncated one does not -- which would mean the
token budget and the gate-failure rate are not independent, and any comparison
of repair rates across budgets is confounded. This was not tested.

**What the two sweeps support, and what they do not.** Three findings stand:
16000 loses the design in 3 of 5 projects on this model and one truncation
costs four artifacts; the repair loop cannot converge when the gate's fix
belongs in the requirements, observed twice in project 2 across two independent
sweeps; and when a repair is accepted it moves the deterministic composite not
at all (project 3). None of those is the question this entry asks. Answering it
needs more non-vacuous pairs, and the obstacle is not money -- at 32000 the
gate passes most projects, so more projects or repeats would not yield pairs at
a useful rate. That is an experiment-design decision, not a spending one.

**Third apparatus change, 6 Dec 2026: an unapplicable fix no longer costs a
pass.** Both sweeps showed the same mechanism. `requirements` is not a repair
target, but the gate kept asking for a feature to be added to them -- in those
words, in every refused repair across both sweeps. Because such a fix also
names screens, it dominated the aim and sent the pass to the design, where it
could only be half-applied. `agents.org_flow.applicable_fixes` now filters each
required fix individually and drops the "add X to the requirements" shape
before a pass is spent, and both arms use it: `targets_of` for the aim, and
each loop's own repair instruction for what the agent is told. The rule is
narrow on purpose -- a fix that merely mentions the requirements while asking
for a change elsewhere is kept.

Measured consequences on the stored reports: `runs_repair_d32` project 2 cycle
0 carried that fix alone, so the aim is now empty and the loop hands over
instead of spending two futile passes; and the pilot's "Align due_date between
Design and Database", the one applicable fix in its report, comes into scope
for the first time. The dependent fix ("point those screens at the new
authentication feature") is still not detectable from its own text, so the
post-hoc refusal guard remains its backstop.

**Consequence for this entry: `runs_repair_d32` and `runs_repair_post` are now
pre-change too.** Three apparatus changes have landed since the criterion was
fixed -- the refusal guard, the refused-pass verdict, and this filter -- and
each one alters which repairs are attempted at all. Every stored run predates
at least one of them. The sweep that answers the entry has to be taken after
this, and the entry's own problem is unchanged: at 32000 the gate passes most
projects, so the obstacle to five non-vacuous pairs is the experiment's design,
not its budget.

**This entry is a CREWAI-only measure, and that is a limitation of the
evidence, not of the rule.** The acceptance rule and the refused-pass verdict
are shared by both repair loops -- `core.traceability.newly_unknown_feature_ids`
and `all_targets_refused`, imported by `agents/org_flow` and by the cycle block
in `evaluation/pipeline_runner`. The *evidence* is not shared: only
`org_flow._finish` writes the `*_cycleN` snapshots, so `repair_eval.score_run`
returns `None` for a NOCREW_CYCLES run and `collect()` drops it. A
crew-versus-direct claim about repair therefore needs `run_pipeline` to write
the same snapshots first; until it does, nothing here may be read as comparing
the arms on repair. The guard's direct half is correct and tested
(`tests/test_repair_refusal_symmetry.py` drives the real loop) but unmeasured
by this entry.

**Correction: the budget does not move the gate verdict.** The paragraph
above says "at 32000 the gate passes most projects" and offers that as the
obstacle to five non-vacuous pairs. Recomputed over every stored run that
records both a gate and a design budget, CREWAI passes 7 of 17 at 32000 (41%)
and 2 of 5 at 16000 (40%): `runs_repair_d32` 3 PASS / 2 FAIL,
`runs_sonnet55_d32` 1 PASS / 4 FAIL, `runs_pass_vs_framework` 3 PASS / 2 FAIL,
`runs_repair_filtered` and `runs_sonnet55_probe` 0 PASS / 1 FAIL each, against
`runs_repair_post` 2 PASS / 2 FAIL / 1 UNKNOWN and `runs_repair` 0 PASS / 1
FAIL at 16000. The verdict varies by project and by arm, not by budget, so the
sentence was wrong about the cause. The entry's conclusion is unaffected: the
obstacle to five non-vacuous pairs is still the experiment's design, since a
gate that passes two runs in five leaves too few repaired pairs either way.

### Apparatus note: one measure does separate the arms, and it is not the composite

`runs_pass_vs_framework` (2026-12-06, apparatus `da4204f`, clean tracked tree,
`EVAL_DESIGN_MAX_TOKENS=32000`, sonnet-5-5) is the first sweep in this project
to run two arms through one apparatus on the same five projects with the
starting arm alternated between pairs. CREWAI and NOCREW_CYCLES share the gate,
the router, `MAX_REPAIR_CYCLES`, the prompts, the refusal guard and
`applicable_fixes`; CrewAI itself is the only remaining difference. 10/10 runs
completed, $17.19.

Mechanical design defects, counted directly from the delivered `design.json`
and `database_schema.json` with `core.design_checks` (`unreachable_screens` +
`unbacked_affordances`), paired by project:

| project | CREWAI | NOCREW_CYCLES |
|---|---|---|
| 1 | 0 | 0 |
| 2 | 0 | 0 |
| 3 | 0 | 3 |
| 4 | 0 | 1 |
| 5 | 0 | 1 |
| **mean** | **0.00** | **1.00** |

Three of five pairs favour CREWAI, two are ties, none favours NOCREW_CYCLES.
The direction is unanimous and the exact sign test on the three non-tied pairs
gives p = 0.25 two-sided, so **this is a consistent direction at n = 5, not a
significant difference.** It is reported beside the pre-registered composite,
never inside it.

The pre-registered composite does not separate the arms: 0.973 against 0.969,
mean paired difference +0.003, 3 up / 2 down. Two sub-scores move in opposite
directions and largely cancel -- `fk_integrity` +0.103 to CREWAI,
`nfr_quantified` -0.080 to CREWAI. The null is the result.

**What this run rules out.** The free decomposition taken from stored
artifacts (NOCREW 4.30 defects, CREW 3.40, CREWAI 1.00) was read as "most of
the effect is the repair pass". That reading is now contradicted.
NOCREW_CYCLES has the repair pass and ran *more* of it than CREWAI -- 8 passes
against 7, and 2 passes on four of five projects against CREWAI's 2, 2, 1, 0 --
and still delivered 1.00 defects, the same as plain NOCREW on this model. The
repair pass bought no measurable reduction in mechanical defects; whatever
separates the arms here sits in the framework, not in the extra pass.

**Gate verdicts differ too, and also not significantly:** CREWAI 3 PASS / 2
FAIL, NOCREW_CYCLES 1 PASS / 4 FAIL (Fisher exact p = 0.52).

**Cost, the second number.** CREWAI $12.20 for 831 calls (mean $2.44/run,
166 calls/run); NOCREW_CYCLES $5.00 for 54 calls (mean $1.00/run, 10.8
calls/run). The framework costs 2.4x for a defect difference that does not
reach significance at this n.

**Two asymmetries in the evidence, neither in the loops.** `applicable_fixes`
and the refusal guard are wired into both loops
(`agents/org_flow.py:715,760` and `evaluation/pipeline_runner.py:455,467`),
and the differing logs are outcomes, not holes: the filter fired twice in
CREWAI (projects 1 and 2) and never in NOCREW_CYCLES, and the refusal guard
fired once in NOCREW_CYCLES (project 3, design, F6) and never in CREWAI. But
`org_flow._finish` does not persist `refused_reports` into `crews`, while
`pipeline_runner` writes it into `cycles`, so **refusal counts cannot be
compared across arms from `metrics.json`** -- only `rolled_back`, which is
persisted in both and is empty for every CREWAI run. And project 3, the one
NOCREW_CYCLES run whose design was rolled back, is also its worst at 3
defects; a guard that preserves a defective previous version is a plausible
contributor to that single pair and cannot be separated from the framework
effect at n = 5.

**`repair_eval` drops this sweep's NOCREW_CYCLES half entirely.** Only
`org_flow._finish` writes the `*_cycleN` snapshots, so the defect counts above
are taken from the delivered artifacts rather than from `repair_eval`, exactly
as the limitation two paragraphs up predicts. Nothing in this note is a
`repair_eval` output.

### Diagnostic: project 3 re-run, and the failure it uncovered

`runs_p3_diagnostic` (2026-12-06, apparatus identical to the sweep --
`git diff da4204f..HEAD -- '*.py'` empty -- one repeat of project 3 per arm,
$1.77). Recorded as a diagnostic: it is **not** merged into the paired mean of
`runs_pass_vs_framework` and does not replace that sweep's project 3 values.
It was run to test one thing: whether the guard's rollback on NOCREW_CYCLES
project 3, the only rollback in the sweep and the pair carrying 60% of the
defect difference, was a one-off or a behaviour.

| | sweep | diagnostic |
|---|---|---|
| CREWAI completed | yes, gate PASS, 1 pass | **no** -- crashed, gate UNKNOWN |
| CREWAI defects | 0 | 1 (in the design it produced before the crash) |
| NOCREW_CYCLES completed | yes, gate FAIL, 2 passes | yes, gate FAIL, 2 passes |
| NOCREW_CYCLES rolled_back | `design F6` | **none** |
| NOCREW_CYCLES defects | 3 | **3** |

**The rollback confound is ruled out for this pair.** The rollback did not
recur, and the three unbacked affordances appeared anyway. Project 3's defect
count is reproducible and is not an artefact of the guard preserving a
defective previous version. The objection that pair was open to is answered;
the paired result is cleaner than when it was recorded, and still p = 0.25.

**A framework failure mode, verified at the library source.** The CREWAI run
died in 0.2s on its second kickoff, before any API call (57 calls in total,
all from the first kickoff), with
`ValueError: Missing required template variable 'patient_name' in description`.
Project 3 is the appointment-booking project, whose requirements ask for a
reminder message template; the design and schema it produced contain
`{{patient_name}}`, `{{doctor_name}}` and `{{appointment_time}}`.
`crewai.utilities.string_utils.interpolate_only` raises `KeyError` for any
`{name}` in a task description that is absent from `kickoff(inputs=...)`, and
**doubling the braces does not escape it** -- there is no escape mechanism.
Checked directly against crewai 1.15.47:

    interpolate_only('use {{patient_name}} here', {'user_input': 'X'})
    -> KeyError: Template variable 'patient_name' not found

Our task descriptions carry `UPSTREAM_FROM_CONTEXT` placeholders, not inline
artifact text (`agents/crew_pipeline.py:153-196`), so prior output reaches a
later task through `context`. The path by which artifact text reaches a
*description* is CrewAI's own persistence of an interpolated description
across kickoffs (`crewai/task.py:1150`, `_input_description`), which this
pipeline exposes because it calls `kickoff()` several times on one crew. That
last link is read from the library source, not instrumented, and is the one
part of this mechanism not directly verified.

**Consequence for any quality claim: completion is not free in this arm.**
Across every stored run, excluding credit-balance and API-400 outages, the two
NOCREW read timeouts in the excluded `runs_crew_v1_unfair_prompt` directory, and
the post-fix CREWAI runs (`runs_p3_postfix`, `runs_p6`), which belong to the
changed apparatus described below:

| arm | complete | incomplete | rate |
|---|---|---|---|
| CREWAI | 24 | 5 | **83%** |
| CREW | 41 | 0 | 100% |
| NOCREW | 44 | 0 | 100% |
| NOCREW_CYCLES | 6 | 0 | 100% |
| B0 / B2 / B3 / ANTHROPIC / CREW_FULL | all | 0 | 100% |

CREWAI is the only arm that ever fails to complete. **This is specific to the
CREWAI arm, not to CrewAI the library:** CREW is also CrewAI-based and is
41/41. The five, each recomputed from the stored runs on 2026-12-14:

| # | run | cause |
|---|---|---|
| 1-3 | `runs_repair_post` p1/p3/p4 | design JSON cut mid-object at `design_max_tokens` 16000, at characters 36,441 / 31,131 / 37,836 |
| 4 | `runs_sonnet55` p1 | the same class at the same 16000 budget, character 36,267 |
| 5 | `runs_p3_diagnostic` p3 | the interpolation crash above, at 32000, with the design parsing cleanly |

**This table replaces an earlier split of "three truncated, one the pilot's
task-execution error, and the interpolation crash."** That split was wrong in
both directions: it named `runs_pilot_crewai`, whose failure is the
credit-balance 400 that the sentence above this table excludes from the 29, and
it omitted `runs_sonnet55` p1, a fourth truncation. The rate is unaffected --
the denominator was built on the stated exclusion and not on this list, and
24/29 = 0.828 reproduces exactly -- but the attribution was: four truncations
and one framework crash, not three and a pilot.

**So four of the five are a token budget the arm outgrew, not a property of the
arm.** Across the two budgets CREWAI is 3/6 at 16000 and 19/20 at 32000, and no
direct-arm run was ever attempted at 16000, so the truncations cannot be
attributed to the framework by comparison -- there is nothing to compare them
against. What can be attributed to it is why this arm meets a ceiling first:
CrewAI appends `expected_output` to the model prompt, and CREWAI's designs
average 50,172 characters over 12.0 screens against NOCREW's 30,720 over 8.4,
63% more text from the same prompt. `NOCREW_CYCLES` matches that length
(50,900 characters, 12.7 screens) and never truncated, but all seven of its runs
are at 32000, which is precisely why the comparison at 16000 does not exist.

All five CREWAI runs in `runs_pass_vs_framework` completed, so that sweep's
defect comparison is not itself survivorship-biased. But a defect count is
only defined for a run that produces a design, so **any claim that this arm
delivers fewer defects must be reported together with its completion rate**,
and the one CREWAI design here that never reached the gate carried a defect
where the completed one carried none.

### 2026-12-14: an attempt to measure the post-fix completion rate, run at the wrong budget

`runs_postfix_16k`, six CREWAI runs intended at 32000 and **run at 16000**, so
it does not measure what it was launched to measure. $4.50 spent. Recorded
because the data is paid and because two things in it are worth keeping.

**The operator error, stated so it is not repeated.** `core/constants.py` sets
`DESIGN_MAX_TOKENS = 32000` and says in the comment directly above it that this
is *not* the value the harnesses run at -- `evaluation/interleaved_runner`
rebinds it from `EVAL_DESIGN_MAX_TOKENS`, default 16000 -- and that the
effective value is to be read from a run's `metrics.json` or from the header
the driver prints before it spends. The pre-flight read the constant. The
driver then printed `max_tokens 16000 and 16000 for design, on BOTH paths` and
the sweep was launched anyway. The stored 32000 sweeps
(`runs_pass_vs_framework`, `runs_p6`) were taken with that variable exported;
this one was not.

**What it does measure: the 16000 truncation reproduces on current code.**
Three runs reached the API before the credit balance ran out; projects 4-6
never started and are outages.

| project | result | `stop_reasons.max_tokens` | `max_output_tokens` |
|---|---|---|---|
| 1 | design cut at character 36,440 | **10 calls** | 16000 |
| 2 | complete | **0** | 7,654 |
| 3 | design cut at character 35,860 | **9 calls** | 16000 |

So 1 of 3 at this budget, pooling with the stored 3 of 6 to 4 of 9. The
repair-parity change in `core/prompts.py` did not alter the exposure, and
project 1 truncated one character from where `runs_repair_post` p1 truncated
(36,440 against 36,441) on a different apparatus eleven days apart.

**`stop_reasons` is a better diagnostic than the character offset** and was not
being read: the run that completed hit the cap on no call and peaked at 7,654
output tokens, while the two that failed hit it on ten and nine calls. A run
whose `max_output_tokens` equals the cap is a run at risk whether or not its
JSON happens to parse, which no measure here currently reports.

**The post-fix rate at 32000 remains unmeasured.** It needs a fresh directory
and `EVAL_DESIGN_MAX_TOKENS=32000`, and the credit balance is exhausted.

### 2026-12-14: the post-fix completion rate at 32000, measured

`runs_postfix_32k`, six CREWAI runs, projects 1-6, apparatus `41b1b62`,
`claude-sonnet-5-5`, crewai 1.15.47, `EVAL_DESIGN_MAX_TOKENS=32000` exported
and the driver's header read before spending (`max_tokens 16000 and 32000 for
design, on BOTH paths`). **6 of 6 complete.** $13.80, 56.1 minutes, 986 calls.

**The rate does not reject the pre-change 83%, and the mechanism does.** Six
completions have probability 0.321 under a true rate of 0.828, so the exact
one-sided 95% lower bound is 0.607 and nothing here rules out 83%. What rules
it out is the diagnostic the pre-change failures left behind:

| project | calls | `max_tokens` stops | peak output | design chars | screens |
|---|---|---|---|---|---|
| 1 | 149 | **0** | 17,721 | 68,139 | 17 |
| 2 | 100 | **0** | 8,618 | 29,234 | 6 |
| 3 | 205 | **0** | 18,264 | 64,481 | 16 |
| 4 | 117 | **0** | 13,014 | 62,788 | 15 |
| 5 | 202 | **0** | 17,290 | 58,410 | 12 |
| 6 | 213 | **0** | 18,919 | 59,858 | 13 |

**Zero `max_tokens` stops in 986 calls, and four of the six peaked above
16,000** -- 17,721, 18,264, 17,290 and 18,919. Those four runs would have been
cut by the old cap and were not cut by this one. So the four pre-change
truncations are explained rather than merely superseded: the artifact outgrew
the ceiling, the ceiling moved, and the largest output observed here uses 59%
of it, 1.69x of headroom.

**What this is and is not.** It is the completion rate of the apparatus as it
stands, on one sweep. It is deliberately not pooled with `runs_p3_postfix` and
`runs_p6`, which are post-fix at 32000 but on earlier apparatus; pooling would
give 8 of 8, a 0.688 lower bound, and still would not reject 83%. The
`completion, pre-fix` row in ARMS.md stays as it is, because it describes the
apparatus the n=6 pair was run on, and this sweep was not.

**A correction to the arithmetic of 2026-12-14.** The exact one-sided 95%
lower bound for x of x is `0.05**(1/n)`, not `1 - 0.05**(1/n)`. The two
post-fix runs were reported here as licensing a 77.6% floor; they license
22.4%. The error made 2 of 2 look nine times more informative than it was, and
is the reason this sweep was worth running rather than resting on those two.

### Apparatus change: the brace crash is fixed, so every stored run is pre-change for completion

`agents/crew_pipeline.brace_identity_inputs`, added 2026-12-06. Every brace
name carried by a task's own description or expected_output is passed to
`kickoff(inputs=...)` mapped to itself, so CrewAI's substitution becomes an
identity and the text the agent reads is byte-for-byte the text this pipeline
wrote. `{user_input}` still interpolates, because a name already in `inputs`
is left alone.

Verified against the artifacts of the run that died, not only in a fixture.
Rebuilding the failed kickoff's description from
`runs_p3_diagnostic/CREWAI/run_1/project_3` the way `_build` appends a
dependency owned by an earlier kickoff gives brace names
`appointment_time`, `patient_name`, `user_input`; `interpolate_only` raises
`KeyError: patient_name` on it before the change and returns 44,593
characters after it, identical to the input apart from `{user_input}`.

`tests/test_crew_brace_inputs.py` pins both halves: our mirrored pattern
against the installed `crewai.utilities.string_utils._VARIABLE_PATTERN` over
nine probe strings, so a version bump that widens CrewAI's pattern fails a
free test instead of a paid run; and the identity mapping, including that a
real input is never shadowed. Suite 760 -> 766.

**Arm symmetry.** The change touches only the CrewAI boundary, because only
there is a description interpolated; the direct arm passes artifact JSON into
a prompt with no interpolation layer and needed nothing. Because the mapping
is an identity, the CREWAI agent now reads the same bytes the NOCREW agent
reads, so this removes an asymmetry rather than adding one.

**Consequence for the completion-rate measure above: it is now a pre-change
number.** CREWAI's 83% (24/29) was measured with this defect present, and one
of its five failures is this crash exactly. Three of the remaining four are
design JSON truncated at the 16000 budget and one is the pilot's task-execution
error, so the post-change rate is not predictable from the pre-change one and
must be measured, not inferred. Until it is measured, the completion-rate row
may be cited only as the behaviour of the pre-change apparatus, and
`runs_pass_vs_framework` keeps its standing: all five of its CREWAI runs
completed, so its defect comparison never depended on this.

The failure mode itself remains a finding about building on CrewAI, and the
fix does not retract it: a framework that interpolates task descriptions and
offers no way to escape a brace will kill a run on its own agents' output
whenever that output legitimately contains one. What the fix changes is that
this pipeline no longer pays for it.

### The paid verification of that fix proved nothing, and the free one proves it

`runs_p3_postfix` (CREWAI, project 3, apparatus `a20595b`, clean tree,
32000): **COMPLETE**, 803s, 199 calls, gate FAIL after 2 repair passes,
support package delivered, `errors: {}`. $3.28, not the ~$1.70 estimated,
because this run spent two repair passes where the sweep's project 3 spent
one.

It does not verify the fix. **Not one artifact in the run carried a brace** --
every `*.json` in the directory scans clean for `{name}`. The trigger never
appeared, so the kickoff would have completed with or without the change.
What the run does establish is narrower and worth keeping: a full CREWAI run
on the patched apparatus, every kickoff, two repair passes and the support
package, completes with no error. It is a regression check on the paid path,
not a verification, and is recorded as one.

The trigger rate was measurable for free before spending, and was not
measured: across all stored runs, **3 of 45 project-3 runs carry braces
(6.7%), and 0 of every other project's**. The brace comes from the reminder
message template that project 3's requirements ask for, which is why no other
project produces one. A paid re-run therefore exercises this fix about 7% of
the time. Of the two CREWAI runs that did carry braces, both died
(`runs_p3_diagnostic`, and the UNKNOWN gate in `runs_repair_post`); the one
NOCREW_CYCLES run that carried them
(`runs_pass_vs_framework/NOCREW_CYCLES/project_3`, five names including
`{{doctor_name}}` and `{{appointment_date}}`) completed, as an arm with no
interpolation layer must.

Verification is therefore offline and deterministic, where it belongs.
`tests/test_crew_brace_inputs.py` now drives the real
`UnifiedCrewPipeline.run()` with a seeded schema that carries
`{{patient_name}}`, over the `quality_report` task -- whose context takes the
schema, and which sat in the kickoff that actually died -- and applies
CrewAI's own `interpolate_only` to every description the pipeline built, which
is exactly what kills a kickoff. A companion test asserts that the same
description raises `KeyError` when the inputs are left bare, so the first test
cannot pass by failing to reproduce the condition. The first version of it did
seed `cycle_plan`, which does not take the schema, and so proved nothing;
that is the shape of mistake the companion test exists to catch. Suite
766 -> 768.

**The completion-rate row stays a pre-change number.** Nothing here measures
the post-change rate: one completed run at a 7% trigger rate is no estimate of
it, and saying otherwise would be the same error twice.

### Project 6 completes the set, ties, and changes nothing

`runs_p6` (both arms, project 6, apparatus `33cc37f`, clean tree, 32000):
2/2 complete, $3.94. Run because it is the sixth and last project in
`evaluation/crew_vs_direct.PROJECTS` and had never been run on any arm, not
because of what it might show.

**Pooling with `runs_pass_vs_framework` is valid by proof, not by assumption.**
The only apparatus change between them is `brace_identity_inputs`, which
alters a CrewAI kickoff's inputs and nothing else, and is inert unless a brace
name appears in a task's text. No artifact of either project 6 run carries one,
and no CREWAI run in the sweep carries one either, so for all twelve runs the
descriptions and inputs are what they would have been before the change. (The
sweep's NOCREW_CYCLES project 3 does carry five brace names and completed; its
arm interpolates no description, so the fix cannot touch it.)

Both arms scored 0 defects on project 6 -- 11 screens each, gate FAIL in both,
2 repair passes in both, no rollback in either. **The prediction written before
the run failed.** It said that if complexity drives the measure, project 6
(high complexity, like 3 and 5) should favour CREWAI. It tied.

Pooled over all six projects:

| project | complexity | CREWAI | NOCREW_CYCLES | diff |
|---|---|---|---|---|
| 1 | Medium | 0 | 0 | 0 |
| 2 | Low | 0 | 0 | 0 |
| 3 | High | 0 | 3 | -3 |
| 4 | Medium | 0 | 1 | -1 |
| 5 | High | 0 | 1 | -1 |
| 6 | High | 0 | 0 | 0 |
| **mean** | | **0.00** | **0.83** | |

Three non-tied pairs, all favouring CREWAI, three ties. Exact sign test
p = 0.25, Wilcoxon p = 0.25, paired t p = 0.141. Adding the sixth project
moved the sign test not at all (a tie carries no information in it) and the
paired t from 0.1419 to 0.1412. **The direction is still unanimous and the
difference still does not reach significance.**

**What this buys is a decision about the next $21, and it argues against it.**
Half the set -- projects 1, 2 and 6, spanning low, medium and high complexity
-- produces no mechanical defect in either arm in a single run. Complexity
does not predict which projects discriminate, so the saturation is not a
property of the easy end of the set. A second repeat helps only insofar as it
breaks ties:

| if a second repeat... | non-tied | sign p | paired-t p |
|---|---|---|---|
| leaves every tie a tie | 3 | 0.250 | 0.141 |
| breaks one tie | 4 | 0.125 | 0.043 |
| breaks all three | 6 | 0.031 | 0.004 |

Which of those happens is exactly what is unknown, and it is the whole value of
the $21. Note also that the sign test cannot go below 0.031 with six projects
whatever is spent, so this measure's ceiling on this project set is
marginal significance at best.

The earlier projection in this file -- "6 projects, repeats averaged,
p = 0.03" -- assumed project 6 would favour CREWAI, because that is the value
it plugged in. It tied, so that projection is void and the table above
replaces it.

### Exploratory: the shipped defect measure is one-directional, and symmetry dissolves the arm difference

**Exploratory, not a test.** Eleven candidate quantities were computed over
the twelve pooled runs and ranked by *dynamic range* -- how many of the six
pairs they leave non-tied, and their spread -- never by which arm they favour.
Choosing among eleven post-hoc and reporting the one that moves a conclusion
is a forking path, so nothing below may be cited as a result. What it produces
is a hypothesis and a candidate to pre-register.

Six of the eleven are dead on this data: `fk_dangling`,
`dangling_feature_ids`, `icons_undeclared` and `components_without_interaction`
are zero in all twelve runs; `unreachable_strict` and `plan_screens_missing`
fire once each. Removing the once-per-kind dedup inside
`unbacked_affordances` widens its ceiling (3 to 9 on project 3) but still
leaves ten of twelve runs at zero, so the dedup is not what saturates it.

One candidate has real range, and it is the mirror image of the shipped check.
`core.design_checks.orphan_tables` counts tables the design never uses, where
`unbacked_affordances` counts design elements the schema cannot store. The
gate's own reports raise both directions -- "the design shows data the schema
cannot store" and "the database includes favourites, bouquet_reviews ... none
of which any requirement asks for" -- so both are real defect classes and a
measure that sees only one favours whichever arm errs in its blind spot.

| measure | CREWAI | NOCREW_CYCLES | non-tied | sign p | diffs by project |
|---|---|---|---|---|---|
| design-ahead (shipped) | 0.00 | 0.83 | 3/6 | 0.25 | 0, 0, -3, -1, -1, 0 |
| schema-ahead (`orphan_tables`) | 1.67 | 1.50 | 5/6 | 1.00 | +3, 0, -2, +2, -1, -1 |
| **symmetric sum** | **1.67** | **2.33** | **5/6** | **1.00** | +3, 0, -5, +1, -2, -1 |

**The hypothesis this generates.** CREWAI never commits the design-ahead error
in these six runs and commits the schema-ahead error at NOCREW_CYCLES' rate,
so measuring both directions leaves no arm difference at all: three projects
favour CREWAI, two favour NOCREW_CYCLES, sign p = 1.00. The shipped measure's
one-sided result is consistent with being an artefact of its direction. It is
also consistent with CREWAI genuinely being better in the direction that
matters more; nothing here separates those, and the symmetric measure has the
range the shipped one lacks (five of six pairs non-tied, values 0 to 9).

**How `orphan_tables` was validated, and how far.** Its first version matched
the full table name as a substring and judged 14 of 21 tables orphaned in a
design that plainly covered them -- it was measuring naming convention, since
a design says "Comments" where the schema says `note_comments`. The shipped
version requires every token of the name, singularised, to appear somewhere
in the design. Inspected on project 4 it returns `universities`, `roles`,
`user_roles` for CREWAI and `email_verification_tokens` for
NOCREW_CYCLES, which are plausible: neither design has a role-management or
email-verification screen. That is inspection of two runs, not validation.
Before this measure carries any weight it needs checking against the gate's
own schema-ahead issues across all twelve runs.

**Deliberately not wired in.** `orphan_tables` is absent from `defect_notes`
and `summary`, and `tests/test_orphan_tables.py` asserts that it stays absent.
`defect_notes` is imported by `agents/design_agent` and rebuilt by the crew
path, so a check added there changes what both arms are told and therefore
what the experiment measures. Wiring it in is an apparatus change and must be
recorded as one. Suite 768 -> 774.

**What this says about the $21.** It argues against spending it on the shipped
measure specifically. The symmetric measure already has the range the repeats
were meant to buy, costs nothing to compute on runs already paid for, and
currently shows no arm difference -- which is a finding about the arms or
about the measure, and the next free step is to tell which.

### Withdrawn: `orphan_tables` failed validation, and so does the claim built on it

The note above reports that a symmetric measure dissolves the arm difference.
**That claim is withdrawn.** It rested on `orphan_tables`, which has now been
checked against the twelve pooled runs and does not measure what it claims to.

Of the nineteen tables it flagged, the gate's own reports name **zero** --
neither by exact table name nor by every token of it. Classified by hand:

| class | count | examples |
|---|---|---|
| depluralisation bug | 7 | `categories` vs a design saying "category"; `specialties` vs "specialty"; `universities` vs "university" |
| infrastructure with no screen expected | 7 | `auth_tokens`, `user_sessions`, `password_reset_tokens`, `email_verification_tokens`, `audit_logs` |
| plausible real orphan | 5 | `stock_adjustments`, `roles`, `user_roles`, `availability_rules`, `appointment_status_history` |

So fourteen of nineteen are false positives, and the five survivors are
"plausible" by my inspection alone, with no independent confirmation.

`_singular` dropped a trailing "s" and nothing more, so it turned `categories`
into `categorie`. Fixed for -ies and -es, with tests; flagged tables fall from
19 to 12. **Excluding infrastructure, the whole schema-ahead direction has
five observations across twelve runs** -- CREWAI 0.50, NOCREW_CYCLES 0.33,
three of six pairs non-tied, sign p = 1.00. That is *less* range than the
shipped measure, not more.

**What this corrects, and what it leaves standing.**

- The dissolution claim is void. It was produced by the depluralisation bug
  and by counting auth and audit tables as defects, which is 14 of its 19
  observations.
- The concern that prompted it -- that the shipped measure counts only one
  direction -- is conceptually sound but **empirically idle on this data**.
  There is almost nothing real in the other direction for it to miss. That is
  a reason to trust the shipped measure more than before this exercise, not
  less.
- The shipped measure therefore stands unchallenged and unimproved: CREWAI
  0.00 against NOCREW_CYCLES 0.83 over six projects, three non-tied pairs all
  one way, sign test p = 0.25, and three projects where neither arm produces a
  defect at all.
- **The exploration returned a null.** Eleven candidates, and none has both
  range and validity on this project set. No measure was found to replace or
  supplement the composite, and the honest report of an exploration that fails
  is that it failed.

`core.design_checks.orphan_tables` is kept, unwired, with the failure written
into its docstring, as the starting point for a measure that excludes
infrastructure -- a decision that belongs in a pre-registration, not in a
helper. `tests/test_orphan_tables.py` pins the plural fix and pins that
infrastructure tables are still flagged, so the limitation cannot be forgotten
quietly. Suite 774 -> 777.

## Synthesis, 2026-12-06: CREWAI against NOCREW_CYCLES on one apparatus

Paper-ready consolidation of one day's work. Every number below is recomputed
from `evaluation/runs_pass_vs_framework` (projects 1-5, apparatus `da4204f`)
and `evaluation/runs_p6` (project 6, apparatus `33cc37f`), twelve runs, all
complete. The apparatus notes above hold the derivations; this section holds
what may be written down, and in which register.

**Design.** Six projects, both arms, one repeat, paired within project, the
starting arm alternated between pairs. The arms share the gate, the router,
`MAX_REPAIR_CYCLES`, the prompts, the refusal guard and `applicable_fixes`;
CrewAI itself is the only intended difference. Unit of analysis is the
project, so n = 6 throughout and the sign test cannot go below p = 0.031
however many runs are added. Pooling the two directories is licensed by proof,
not assumption: their only apparatus difference is `brace_identity_inputs`,
inert unless a task's text carries a brace, and no CREWAI run in either
directory carries one.

### 1. Pre-registered composite: a null, now cleanly so

`quality_eval.deterministic_quality`, composite over its sub-scores:

| | CREWAI | NOCREW_CYCLES |
|---|---|---|
| mean composite | 0.966 | 0.969 |
| mean paired difference | **-0.003** | |
| signs | **3 up / 3 down** | |
| paired t | **p = 0.70** | |

Report as a null. Two sub-scores move in opposite directions and cancel:
`fk_integrity` +0.092 to CREWAI, `nfr_quantified` -0.117 to CREWAI. Note for
honesty in the write-up: on five projects this statistic was +0.003 and on six
it is -0.003, the sixth project alone contributing -0.035. A measure whose
sign turns on one project is measuring noise, and saying so is stronger than
reporting either sign.

### 2. Reported beside the composite, never inside it: mechanical design defects

`core.design_checks.unreachable_screens` + `unbacked_affordances` on the
delivered `design.json` and `database_schema.json`:

| project | complexity | CREWAI | NOCREW_CYCLES |
|---|---|---|---|
| 1 | Medium | 0 | 0 |
| 2 | Low | 0 | 0 |
| 3 | High | 0 | 3 |
| 4 | Medium | 0 | 1 |
| 5 | High | 0 | 1 |
| 6 | High | 0 | 0 |
| **mean** | | **0.00** | **0.83** |

Three non-tied pairs, all favouring CREWAI; three ties. Sign test p = 0.25,
Wilcoxon p = 0.25, paired t p = 0.14. **The correct sentence is that the
direction is unanimous and the difference does not reach significance at
n = 6.** It must travel with three qualifications: half the project set
produces no defect in either arm, so the measure saturates; complexity does
not predict which projects discriminate (project 6 is High and tied); and a
defect count exists only for a run that produced a design, which section 5
qualifies.

**WITHDRAWN as a statement about the framework, 2026-12-07.** The counts in
the table are correct; the attribution is not. The arms did not run the same
repair, and the difference between the two repair prompts points the same way
as the result. See section 8.

### 3. The strongest result, and it is about cost

| | CREWAI | NOCREW_CYCLES | ratio |
|---|---|---|---|
| cost per run | $2.50 | $1.03 | **2.44x** |
| API calls per run | 168.8 | 11.0 | **15.3x** |
| wall-clock per run | 611s | 490s | 1.25x |

n = 6 per arm, list prices for `claude-sonnet-5-5`. This is the measure with
no saturation problem and no interpretive dispute.

### 4. What the framework buys is not the repair pass

Both arms ran the same bounded repair loop: CREWAI 9 passes over six projects
(2, 0, 1, 2, 2, 2), NOCREW_CYCLES 10 (2, 0, 2, 2, 2, 2). The arm with *more*
repair delivered *more* defects, at the same 0.83-1.00 level as plain NOCREW
on this model. **The repair pass bought no measurable reduction in mechanical
defects.** This contradicts the earlier free decomposition
(NOCREW 4.30 -> CREW 3.40 -> CREWAI 1.00) read as "most of the effect is the
repair pass", and that reading is withdrawn.

**This section is itself withdrawn, 2026-12-07.** "Both arms ran the same
bounded repair loop" is false: the loops are the same, the instruction inside
them is not. The sentence that survives is narrower -- a repair pass that
regenerates bought no measurable reduction -- and it says nothing about the
repair pass CREWAI actually runs. See section 8.

Gate verdicts differ and also do not reach significance: CREWAI 3 PASS / 3
FAIL, NOCREW_CYCLES 1 PASS / 5 FAIL (Fisher p = 0.52 on the five-project
version).

### 5. A framework failure mode that needs no sample size

`crewai.utilities.string_utils.interpolate_only` raises `KeyError` for every
`{name}` in a task description absent from `kickoff(inputs=...)`, and
**doubling the braces does not escape it** -- crewai 1.15.47 has no escape
mechanism. Verified against the installed library, not inferred. Because this
pipeline appends artifact JSON to a later task's description -- the only route
a separate kickoff leaves open -- a design that legitimately contains
`{{patient_name}}` kills the run before any API call. Observed twice, both on
the project whose requirements ask for a reminder message template.

Pre-change completion, excluding credit-balance and API outages: **CREWAI
24/29 = 83%; CREW 41/41, NOCREW 44/44, NOCREW_CYCLES 6/6, B0, B2, B3 all
100%.** CREWAI is the only arm that ever fails to complete, and CREW is also
CrewAI-based, so this belongs to the CREWAI arm's configuration rather than to
the library in general. Of the five failures, three are design JSON truncated
at the 16000 budget, one is the pilot's task-execution error, one is this
crash.

Fixed in `brace_identity_inputs` and covered by eight tests, one of which pins
our brace pattern against the installed library so a version bump fails a free
test rather than a paid run. The finding is not retracted by the fix: a
framework that interpolates task descriptions with no way to escape a brace
will die on its own agents' output. What the fix changes is that this pipeline
no longer pays for it. **The 83% is a pre-change number and the post-change
rate is unmeasured** -- at a 6.7% trigger rate, the paid run taken to verify
the fix carried no brace at all and could not test it.

### 6. Null results worth reporting as nulls

- **No deterministic measure with both range and validity was found.** Eleven
  candidates were computed over the twelve runs and ranked by dynamic range,
  not by which arm they favoured. Six are zero in all twelve runs; two fire
  once. The one with range, `orphan_tables`, failed validation: of nineteen
  tables it flagged the gate named none, seven were a depluralisation bug and
  seven were infrastructure that correctly has no screen. Excluding
  infrastructure, the whole schema-ahead direction holds five observations in
  twelve runs.
- **The shipped measure's one-directionality is therefore conceptually real
  and empirically idle.** There is almost nothing in the direction it cannot
  see. This strengthens it rather than weakening it.
- **The design budget does not move the gate verdict.** CREWAI passes 7 of 17
  at 32000 (41%) and 2 of 5 at 16000 (40%).

### 7. Limits to state in the paper, not in a footnote

1. n = 6 projects, one repeat. The sign test's floor on this set is 0.031.
2. The defect measure saturates on half the set.
3. `org_flow._finish` does not persist `refused_reports` into `crews`, so
   refusal counts are not comparable across arms from `metrics.json`;
   `rolled_back` is persisted in both and is empty for every CREWAI run.
4. `repair_eval` drops every NOCREW_CYCLES run, because only `org_flow`
   writes the `*_cycleN` snapshots. No claim here comes from `repair_eval`.
5. Single model (`claude-sonnet-5-5`), single temperature, single input style
   -- one-sentence project briefs, which is the saturation mechanism this file
   has recorded since before today.
6. Three predictions written before their runs failed today: that the repair
   pass drove the defect difference, that the rollback on project 3 had
   contaminated its pair, and that project 6 would favour CREWAI because it is
   High complexity. All three are recorded above with the data that refuted
   them.
7. **The defect result in section 2 is confounded by a prompt asymmetry and is
   withdrawn.** Section 8. It is withdrawn rather than deferred: three of the
   six projects tie at zero in both arms, so the exact sign test cannot go
   below 0.25 on this set and no resweep can recover the claim.
8. **The design step is not given the same inputs in both arms** -- the crew
   arm's design task has the database schema in its `context` and the direct
   arm's design agent has no schema parameter at all. Unfixed, and it is a
   second and independent reason the defect attribution in section 2 does not
   hold. Section 8.

## Synthesis, 2026-12-07: the arms were not running the same repair

An arm-parity review of every change since the last audit found one asymmetry
that matters, and it points the same way as the result reported in section 2.
The finding is recorded here in full because the claim it withdraws was written
in this file a day earlier.

### What the two arms were actually told

`cc4bd32` ("A repair pass now edits the artifact instead of regenerating it")
fixed a real and well-diagnosed defect. Its own message states the mechanism:
"a 32000-token regeneration at temperature returns a different design, which
then mismatches the schema regenerated beside it in the same pass." The fix is
to hand the agent the version being replaced and require a change-only edit.

It was applied to `agents/crew_pipeline.py` and `agents/org_flow.py`. It was
not applied to the direct loop. `git show --stat cc4bd32` touches
`evaluation/pipeline_runner.py` in eleven lines, and all eleven are the
`OPTIONAL_ARTIFACT_FILES` snapshot names -- not the repair.

So from `cc4bd32` until today:

| | CREWAI | NOCREW_CYCLES |
|---|---|---|
| the version being replaced | embedded whole in the task | **not sent** |
| the instruction | "Return that same artifact with ONLY the required fixes applied. Keep every other field, id, name, ordering and value exactly as it is." | **"Produce a corrected design"** |
| the operation requested | an edit | **a regeneration** |

`core/prompts.py` carried, directly above the function responsible, the
comment "It matters that all three say the same thing. The arms are compared on
what the orchestration does, so a repair that reaches one agent with a
different instruction than another would put wording inside the measurement."
The comment was right and the code did not honour it.

### Why this is not a theoretical objection

From the stored runs of `runs_pass_vs_framework` and `runs_p6`:

- All five repairing NOCREW_CYCLES runs regenerated **both** `design` and
  `database_schema`, twice each (`cycles.repaired = {'database_schema': 2,
  'design': 2}`; project 2 passed the gate and never repaired).
- **Four of its five mechanical defects are `unbacked_affordances`** -- a
  design element the schema cannot store. That is precisely the design/schema
  divergence `cc4bd32` says regeneration causes.
- On the crew side the edit instruction demonstrably held: in all four CREWAI
  runs that have a `design_cycle0.json`, the screen count and the list of
  screen names are identical before and after repair (16/16, 19/19, 9/9,
  11/11).

A second asymmetry travels with it. The direct arm's feedback channel was
design-specific prose -- "the previous **design** was rejected ... add the
missing **screens/components**" -- and it is the channel for the schema and
plan agents too. Every one of the ten stored NOCREW_CYCLES repair passes
included `database_schema`, so **every stored schema repair in this arm was
told it was a rejected design.**

### What is withdrawn, and what survives

| claim | status |
|---|---|
| Section 2: defects 0.00 vs 0.83, "direction unanimous" | counts stand; **attribution to the framework withdrawn** |
| Section 4: "both arms ran the same bounded repair loop" | **false** |
| Section 4: "the repair pass bought no measurable reduction" | narrowed to: *a repair pass that regenerates* bought none |
| Section 1: the composite null | unaffected in direction; it was a null either way |
| Section 3: cost 2.44x, calls 15.3x, p = 0.031 | **stands**, and the asymmetry ran **against** CREWAI: the embedded artifact cost it 10-19k input tokens per target per pass, so equalising the arms narrows the ratio by of order 10% rather than widening it |

The defect comparisons in the older directories are untouched: CREW and NOCREW
have no repair loop at all, so no repair prompt separates them.

### A second reason the attribution fails: the design step is not given the same inputs

Found on 2026-12-07 while answering a question about what each arm's agents
can see, and **not fixed**. It is older than the arm-parity review's scope
(`cc4bd32..HEAD`), which is why that review did not surface it.

In the CREWAI arm the design task declares
`"context": ["requirements", "database_schema"]` (`agents/crew_pipeline.py`,
the `design` task spec), and CrewAI feeds a task's context to the model. In
the direct arm the call is `design_agent.generate_design(requirements)` --
there is no schema parameter at all, so it cannot be passed without a code
change. **The crew arm's design model sees the database schema; the direct
arm's does not.**

This matters because of which defect class produced the difference in section
2. `unbacked_affordances` counts a design element the schema cannot store, and
the four such defects in the direct arm were a password-reset link with no
token table, a rating control with no ratings table, and a favourites control
with no favourites table. A design that was shown the schema is less likely to
offer an affordance the schema cannot back. The mechanism is at least as
plausible as "the framework coordinates better", and it is available to any
pipeline for the price of one argument.

The fair statement of the other side: context chaining IS the framework, and a
crew's topology is exactly what decides which step sees what, so this could be
counted as part of the intended variable. That reading is defensible -- but it
changes the claim from "the framework coordinates better" to "the framework
hands this step more information", and those are different findings. The
second one is reproducible without a framework.

Every other step was checked and the two arms are equal:

| step | CREWAI model is given | direct model is given | equal |
|---|---|---|---|
| requirements | the brief | the brief | yes |
| database_schema | requirements | requirements | yes |
| **design** | requirements + **schema** | requirements | **no** |
| cycle_plan | requirements + design | requirements + design | yes |
| quality_report | requirements + schema + design | requirements + design + schema | yes |
| support_package | all four | all four | yes |

The `quality_report` row needed checking twice. `generate_quality_report` takes
`cycle_plan` as a fourth argument, which looks like the direct arm seeing more
-- but `build_quality_prompt` takes three artifacts and the plan never reaches
the model. It is read by `core.plan_checks` and its provable defects are
merged into `required_fixes` by `_with_plan_defects`, which
`agents/crew_pipeline.py` applies to the crew's report as well. So the
deterministic plan defects reach both gates and neither model reviews the plan
in prose. Symmetric, by a longer route than the signature suggests.

No reported number falls because of this: the defect claim it bears on is
already withdrawn, for the repair-prompt reason above. What it withdraws is
the *explanation* -- that the difference, had it been real, was the
framework's coordination. Left unfixed deliberately, because passing the
schema to the direct design step is a treatment change and the right time to
make one is before a sweep that could use it, not between two that cannot.

### Fixed, 2026-12-07

The repair addendum now lives in `core/prompts.py` as `repair_preamble` and
`required_fixes_block`, and `agents/crew_pipeline.py` imports both rather than
holding its own copy. `REPAIR_ARTIFACT_MAX_CHARS` moved there too: while only
the crew module held it, there was no artifact size at which the two arms
behaved alike. The three repairable agents take `current=`, the direct loop
passes the version it is replacing, and the design-specific wording is now
artifact-neutral. `tests/test_repair_prompt_parity.py` (21 tests) asserts the
two arms' repair text is byte-identical for each repairable kind, drives the
real loop rather than reimplementing it, and pins both fall-backs.

Two further defects were fixed in passing. `with_review_feedback` iterated a
string `feedback` character by character, turning one fix into a bullet per
letter; both arms shared it, so it was never an asymmetry. And the direct arm
now writes the `*_cycleN` snapshots, which closes limit 4 above: `repair_eval`
was a CREWAI-only measure, and it had been blind to the only arm that
diverged. A test asserts the snapshots cannot shift what the next pass aims at,
since they share the dict handed to `targets_of`.

### What this costs in data

The NOCREW_CYCLES halves of `runs_pass_vs_framework` and `runs_p6` are not one
dataset with any post-fix run, so no defect claim can be drawn from them.
Section 3 is unaffected and its direction is safe either way. `metrics.json`
records `git_commit` and `git_dirty`, so which side of the change a run
belongs to is readable per run rather than inferred.

### The resweep was costed and NOT bought, and the reason is arithmetic

An earlier version of this section said sections 2 and 4 "need a 6x2 resweep
before any defect claim can be made". That was written before the cost was
checked against what the measure can return, and it is wrong in a way worth
recording: the resweep cannot produce a claim on this project set at any
price.

**1. The measure cannot reach significance here.** The exact sign test at
n = 6 needs all six pairs non-tied and unanimous to give p = 0.031; five
unanimous non-tied pairs give 0.0625, already over the threshold. Three of
these six projects (1, 2 and 6) tie at zero defects in BOTH arms, and CREWAI
scores zero on all six, so only the three projects where the direct arm has a
defect can be non-tied at all. With three non-tied pairs the **smallest p the
test can return is 0.25** -- and the fix can only remove defects from the
direct arm, so it can only remove non-ties. A re-run could of course produce a
new CREWAI defect and make a currently-tied project non-tied, but in the
direction that weakens the claim, not strengthens it.

**2. The fix is expected to raise the number of ties, not lower it.** Four of
the five NOCREW_CYCLES defects are `unbacked_affordances`, which is exactly
the design/schema divergence that regeneration causes and the fix removes. The
predicted post-fix state is five or six ties at zero -- a null on a saturated
measure, bought at full price.

**3. The free data already shows the editing repair has almost nothing to
repair.** Defects in the CREWAI arm before and after its repair pass, from the
`design_cycle0` snapshots:

| project | before | after |
|---|---|---|
| 1 | 1 (`save / wishlist`) | 0 |
| 4 | 0 | 0 |
| 5 | 0 | 0 |
| 6 | 0 | 0 |
| 2, 3 | no repair pass | -- |

So CREWAI's 0.00 is not "the repair removed them" but "they were not there" in
four of five, plus one genuine fix. A convergence comparison over both arms --
the one measure the new snapshots make possible, and the best reason to spend
-- would therefore have little to act on either.

**What this means for the claim.** The defect comparison is not awaiting data.
On six one-sentence projects it is **unanswerable**, and the honest form in the
paper is that the measure saturates on half the set and the design cannot
reach significance on it -- not that a sweep is pending. The binding
constraint stopped being the apparatus when section 9 closed: it is n and the
input style, which is the same obstacle entry 11 names, and no amount of money
at this n moves it.

**The methodological point, which is worth more than the result it cost.** The
suite was green at 777 tests when this shipped, and two of those tests claimed
to assert exactly this parity -- by grepping the source for a function name.
A test that greps for a shared helper cannot see an entire instruction present
on one arm and absent from the other. Parity has to be asserted on the text
the model receives.

**And the first version of the new tests passed on the broken code.** Mutating
one call site back to its old form -- dropping `current=` from the design
repair alone -- left both new tests green, because the fixture they used aimed
its pass at the schema and never at the design. Running that mutation is what
exposed a second, worse problem: `_repair_call` swallows the agent's
exception, so the shared repair fixture's stubs, whose signatures did not have
`current`, turned every repair in three test files into a swallowed
`TypeError`. Those files asserted on what was recorded *before* the call, so
they reported passing while no repair landed at all. The stubs now require the
version they are replacing, and a test asserts that a run whose `repaired`
counter moved does not also carry "did not land" in its history. The lesson
is narrower than "write tests": a test that exercises a path through a stub
proves nothing until the mutation it is supposed to catch has been shown to
fail it.

## Synthesis, 2026-12-07b: the four parity debts, closed on their own merits

(Closed for the apparatus, not for a planned sweep. Section 8 records why the
resweep was costed and not bought.)

The same review that found section 8's asymmetry found four more differences
between the loops. All four were confirmed in the code and shown, from the
stored runs, to be **inert in the data collected so far** -- none corrects a
reported number. They are closed anyway, because "it has not fired yet" is a
property of the data, not of the apparatus, and the next sweep is new data.

| | difference | which arm it favoured | why it never fired |
|---|---|---|---|
| 1 | continuation: crew loop `!= "FAIL"`, router and direct loop an allowlist | NOCREW_CYCLES on passes and cost | of 266 stored quality reports, none carries a verdict outside PASS/FAIL |
| 2 | wall-clock ceiling: crew 4500s, direct loop none | NOCREW_CYCLES on completion, CREWAI on cost | the direct arm's worst case under the per-call timeouts is about 4.1k s |
| 3 | partial refusal: the crew reviews inside the kickoff that produced the refused version | CREWAI on passes, cost and gate verdict | `rolled_back` is empty for every CREWAI run in the reported sweeps |
| 4 | the crew loop's default repair target `or ["design"]` | CREWAI, by aiming a paid pass at nothing | the router only enters with non-empty targets |

**1 and 4** are now one predicate and no default. `gate_accepted` and
`GATE_ACCEPTED` live in `agents/org_flow.py` and both loops call them; the
crew arm was not even consistent with itself, since its router already used
the allowlist and only its repair loop compared against `"FAIL"`. The
allowlist wins for that reason. `or ["design"]` is gone and the crew loop now
hands over on re-entry with no target, as the direct loop always did.

**2** reads the same `RUN_WALL_CLOCK_S`, checked in the same place -- before a
pass is begun, never mid-call -- so neither arm may spend wall-clock the other
may not.

**3 is the one where the arms legitimately differ in mechanism**, and saying
why matters more than the fix. The crew arm rewrites and re-reviews in ONE
kickoff, so its reviewer has read every new version including any then rolled
back; the direct arm's `_accept` runs BEFORE its separate re-review, so its
verdict always describes exactly what the store holds. The property to
equalise is "the stored verdict describes the stored artifacts", not the shape
of the test. So `core.traceability` now offers both questions:
`any_target_refused` for the crew arm, where one refusal is enough to spoil
the verdict, and `all_targets_refused` for the direct arm, which keeps its
re-review on a partial refusal because that re-review is correct. Equalising
by degrading the direct arm would have made both arms wrong instead of both
right. On a partial refusal the aimed verdict is stale for the target that was
accepted, so neither verdict is exact; keeping the aimed one can only cost the
crew arm an extra pass, never save it one, which is the conservative
direction.

**Residue, recorded rather than fixed.** In a partially refused kickoff a
target downstream of a refused one -- a `cycle_plan` built against a design
that was then rolled back -- was still produced against the refused version.
Correcting it needs another kickoff, which would make the arms differ in what
they spend. It is a limit of the crew arm, not a difference the direct arm
exploits.

### The tests, and what they cost to get right

`tests/test_repair_loop_parity.py`, and every one of the four was
mutation-checked: the fix was reverted, the test run, and the test required to
fail. The first run of that check said **2 of 4 NOT CAUGHT**.

Both misses were in the same helper. The two differences that live inside the
crew's Flow closure cannot be called without building a flow and a crew, so
they are guarded by a ban on the superseded form rather than by behaviour --
and the helper that reads the code for those bans first failed on its own
docstring, which quotes the form it forbids, then was "fixed" by skipping
every string token, which deleted `"FAIL"` and `"design"` -- the literals the
bans look for. Both bans then passed against mutated code. Comments now go by
token type, docstrings by AST position, every other string stays, and
whitespace is stripped so reformatting cannot evade a match.

A ban that cannot fail is worse than no ban, because it reads as coverage.
That is the same failure as section 8's grep tests, found twice in two days,
and the only reason it was found at all is that the mutation was actually run.
Suite at 810 passed.

## Naming the arms, 2026-12-09

The condition labels are stored directory names, so they are never renamed --
renaming one orphans its stored runs. These are the words for the prose, and
the reason each is the right word.

| condition | call it | what distinguishes it |
|---|---|---|
| B0 | single-prompt baseline | one call produces every artifact |
| B1 | bare pipeline, Quality removed | the B2 ablation |
| **B2** | **bare pipeline** | six agents and **nothing else** |
| B3 | one crew, one kickoff | CrewAI owns the sequencing only |
| NOCREW | **matched pipeline** | role framing and schema enforcement restored *without* the framework |
| NOCREW_CYCLES | matched pipeline + shared repair | the same gate, targeting, budget and refusal guard |
| CREWAI | the framework arm | manager, tools, memory, `context` |

**"B2" was documented as "full system, all six agents"** from the era when
B0-B3 were the whole study. That is now the opposite of true: B2 is the
poorest multi-agent arm in the project. The docstring in
`evaluation/pipeline_runner.py` is corrected.

**The word that earns a comparison is "matched".** NOCREW may be contrasted
with CREWAI because `core/direct_mode.py` restores to it the two things that
are not the framework -- the role/goal/backstory text, verbatim from the same
`role_spec`, in the `system` field; and schema enforcement, generated from the
same Pydantic model `output_json` uses -- so what remains between the arms is
the framework. B2 is a baseline, not a counterpart: a CREWAI/B2 difference
bundles four variables (framework, role framing, schema enforcement, repair)
and can attribute nothing to any of them. Measured, on `claude-sonnet-4-5`
over the four shared projects, it does not even favour the framework: CREWAI
0.9670 against B2 0.9798, 0 projects up and 3 down, p = 0.20.

### Is B2 "multi-agent"? Two answers, and the distinction is the point

**By decomposition, yes.** Six distinct agents, six distinct task prompts, six
distinct artifacts, in a fixed order.

**By agency, no** -- and the literature has a word for this. Xia, Deng, Dunn
and Zhang (arXiv:2407.01489, FSE 2025) coined **agentless** for a design that
"does not allow LLMs to autonomously decide future actions or operate with any
complex tools", following instead "a simple ... process" of fixed phases. By
that definition **every direct arm here is agentless** -- B2, NOCREW and
NOCREW_CYCLES alike, since no agent in any of them chooses its next action.
The word names the family, not one arm, and it is the literature's term for
our side of the comparison. Their stated aim, "to help reset the baseline,
starting point, and horizon" for agents, is this project's aim as well.

**And a third answer, sharper than either.** In B2 specifically, the role,
goal and backstory never reach the model at all: `ROLE_FRAMING` is off, so
`payload_extras` returns `{}` and `system_field` passes its base through
untouched. Five of its six requests carry no `system` field whatsoever. So as
far as the model can tell, B2 is not six agents -- it is **six prompts**, each
a stateless request with a different task description. "Agent" there is a
property of our Python classes, an engineering convenience, not of anything
the model is told.

That is why the honest name is *bare pipeline* and not *multi-agent system*:
the second invites the agentic reading, and nothing in B2 earns it.

## Synthesis, 2026-12-10: the instrument measures what the prompt names

Asked whether "number of unlinked tables and screens" could serve as a
CREWAI/NOCREW_CYCLES comparison, and then whether design principles and rules
could be added to it. Both were computed on `runs_pass_vs_framework`, the
one-apparatus paired sweep. Nothing was spent. The answer to the question as
asked is no, and the reason turned into the more useful finding.

### 1. Unlinked screens: already measured, and one pair

`unreachable_screens` over the delivered designs: CREWAI 0, NOCREW_CYCLES 1
(`Upload Note`, project 4), from 64 and 65 screens. One non-tied pair in five.

### 2. Unlinked tables: the raw measure runs against the framework, and is wrong

A table the design never names, counted directly:

| project | CREWAI | NOCREW_CYCLES |
|---|---|---|
| 1 | 6 / 19 | 3 / 16 |
| 2 | 0 / 2 | 0 / 2 |
| 3 | 8 / 15 | 6 / 15 |
| 4 | 11 / 21 | 10 / 21 |
| 5 | 5 / 12 | 4 / 12 |
| **total** | **30 / 69 (43.5%)** | **23 / 66 (34.8%)** |

Four pairs of five favour NOCREW_CYCLES, one ties. So the measure as proposed
says the framework is *worse*.

It should not be reported in either direction, because all 58 flagged tables
are bridged by a foreign key to a table the design does name:

    user_roles          -> roles, users
    order_items         -> bouquets, orders
    doctor_specialties  -> doctors, specialties
    alert_notifications -> alerts, users

These are junction and detail tables, which no screen names by design. The
measure is counting normalisation depth, and CREWAI normalises more (69 tables
against 66), so the raw form penalises it for that. Parsing the foreign keys --
which these schemas write in a column's `notes` as free text, "FK to users.id",
as well as in `relationships` -- and asking for a table that is neither named
by the design nor reachable from a named one:

| | CREWAI | NOCREW_CYCLES |
|---|---|---|
| truly orphaned storage | **0 / 69** | **0 / 66** |

Zero against zero, 135 tables, ten runs. The existing Summary row for this
measure ("tables weaker, screens null; not usable between the arms") stands,
and this is the arithmetic behind it.

### 3. The design-system family is saturated, and the checks are not vacuous

Five deterministic checks over `design.json` alone, so clean of limit 8:

| check | CREWAI | NOCREW_CYCLES |
|---|---|---|
| `undefined_component_refs` -- a ref the `ui_components` library never defines | 0 | 0 |
| `off_palette_colors` -- a hex not in the declared `color_scheme` | 0 | 0 |
| `off_set_icons` -- an icon outside the declared set | 0 | 0 |
| `inert_screens` -- every component display-only | 0 | 0 |
| `dangling_nav_items` -- a nav destination with no screen | 4 | 5 |

The one row that moves is not a framework difference: three of five projects
carry the identical defect in both arms, and it is a naming mismatch rather
than a broken link -- the navigation offers `Home` and the screen is called
`Dashboard`. Each of the five was mutation-checked on a real design (a planted
`Nonexistent Widget`, `#123456`, `rocket`, an all-display-only screen, a
`Teleporter` nav item); all five fire. The zeros are clean designs, not checks
that cannot fail.

### 4. Why they saturate, which is the finding

`agents/design_agent.py`'s prompt names these rules itself:

| the prompt says | the measure that then saturates |
|---|---|
| "a screen nothing opens is reported as an error" | `unreachable_screens` |
| "NEVER invent a ref ... the design is sent back" | `undefined_component_refs` |
| twelve icons, listed by name | `off_set_icons` |
| `color_scheme` declared, then used | `off_palette_colors` |
| "every requirement id must appear in at least one screen" | `req_has_screen` = 1.000 |

So the ceiling is the prompt's work, not the framework's. The arms are being
compared on properties that were guaranteed before either arm's orchestration
began.

### 5. The published heuristics are NOT saturated

`core/heuristic_checks.py` implements the five of Nielsen's ten and
Shneiderman's eight that admit a mechanical check over `design.json`
(Nielsen 1994, CHI'94 152-158; Shneiderman et al. 2016, 6th ed. 3.3.4). After
narrowing, on the paired sweep:

| check | heuristic | CREWAI | NOCREW_CYCLES |
|---|---|---|---|
| `destructive_without_confirm` | N5 / S5+6 | 1 | 1 |
| `committing_action_without_feedback` | N1 / S3 | 1 | 0 |
| `no_back_affordance` | N3 | 0 | 0 |
| `list_without_empty_state` | N10 | 7 | 7 |
| `inputs_without_error_feedback` | N9 | 4 | 7 |
| `component_count_out_of_band` | N8 | 4 | 1 |
| `inconsistent_icon_for_component` | N4 / S1 | 0 | 0 |
| `flow_without_closure` | S4 | 0 | 0 |

**No row separates the arms** -- that is a sixth null, not a result. What the
family does show is headroom: 33 defensible violations across ten delivered
designs on rules nobody disputes, against zero on every rule the prompt
states. `component_count_out_of_band` is the sharpest, because it asserts the
prompt's own band: five screens are built with 5 components where the prompt
asks for 6-12.

### 6. What narrowing cost, and the precision discipline

The first draft was eight one-line heuristics and about 290 flags, and seven
of the eight were dominated by false positives. Six narrowings, each named in
the module docstring and each pinned by a test that fails when the narrowing is
reverted:

| reported | why it is not a defect |
|---|---|
| `Sign Out Button` with no confirmation | no guideline asks to confirm a sign-out; 4 of 6 flags |
| `Remove Item` from a Cart | Shneiderman 6 answers this with easy reversal, not confirmation |
| `Sign In` with no back control | reached from a sign-out, but its own button opens Home: not a trap |
| `Home Catalog` as an unreachable sub-screen | the nav item is `Home`; the match must run both ways |
| `Order Confirmation` / `Profile` lists with no empty state | line items and account rows cannot be empty; `List Row` is one static row, not a collection |
| `Search & Filters`, a Cart stepper, a sort dropdown, with no validation message | a search box and a bounded control have no invalid value to diagnose |
| `Pinned Notice Editor`, "Limits text to 200 characters" | stating a limit is error prevention, a different rule |
| `Icon Button`: `filter` then `heart`; then `Bottom Nav`: `home` then `user` | a generic ref carries a different icon per use; nav chrome shows the ACTIVE destination |

The calibration target is deliberately **not** `design_checks`'s. That module
is narrowed until the designs the gate passed on their own merits come back
clean, because its claim is "this has a dangling reference". The claim here is
"this does not do what the published heuristics ask", and a design the gate
passed can still fail that -- the gate never asked. What is required instead is
that every surviving flag be defensible one by one, which
`tests/test_heuristic_checks.py` asserts screen by screen from fixtures copied
out of the stored runs, and that the weakest surviving class be named: three
of the eleven `inputs_without_error_feedback` flags are comment and message
composers, where "Accepts message text" plausibly leaves the error path to the
platform.

### 7. Nothing here is scored, and nothing here reaches a prompt

`core/heuristic_checks.py` is a separate module from `core.design_checks`
because `defect_notes` and the run summary read `design_checks`, and both arms
read those -- a check added there changes the treatment for every arm at once.
`test_no_agent_gate_prompt_or_summary_imports_these_checks` asserts that no
file under `agents/`, nor `core/prompts.py`, `core/design_checks.py`,
`evaluation/pipeline_runner.py` or `evaluation/quality_eval.py`, mentions the
module. The moment one of these checks reaches a prompt it stops being a
measurement and becomes part of what is measured.

### 8. And none of it could have produced a claim anyway

n = 5. If one arm won all five pairs, the exact two-sided sign test gives
2 x 0.5^5 = 0.0625, which is larger than 0.05. **No measure can reach
significance on this apparatus, whatever it finds** -- the same arithmetic that
declined the $21 resweep (see "The resweep was costed and NOT bought").

### What the literature says about doing this with a model instead

Asked, and the answer is against it. Automated UI-defect work splits the way
this module does: narrow static analysis is accurate on a tightly defined
defect (the Blob-listener analysis in `InspectorGuidget` reports 36 of 37
instances, 97.37% precision), while model-based evaluation is not -- GPT-4o
matched only 21.2% of the issues human experts found on web interfaces, did
better on heuristics with checkable layout properties and worse on
`Aesthetic and Minimalist Design` and `Flexibility and Efficiency of Use`, and
in one study most of the issues a model described were not heuristic
violations at all. Deque finds automated checks for 16 of 50 WCAG 2.1 AA
criteria, about 32%, for the same reason.

That matters here because our gate is not free: a repair kickoff is about 45%
of a run (599 s / 184 calls with one against 333 s / 105 without). Feeding
model-judged heuristic verdicts into it buys false positives at the price of
repair passes. The deterministic checks are the ones worth having, and only
for the rules that admit them.

### Limit 9, for the paper

**The null between the arms is measured on properties the design prompt
already guarantees.** Eight of nine scored measures sit at the ceiling in both
arms, and section 4 traces each ceiling to a line of the prompt. On rules the
prompt does not state, the same delivered designs carry 33 defensible
violations. So "the framework buys no quality" is established only over the
measured set, and the measured set is close to the prompt's own checklist.
This is a limit on the instrument. It does not weaken the cost result, and it
does not license the opposite claim either: the heuristic family does not
separate the arms, so nothing here says the framework would have won on a
wider instrument. The honest statement is that a one-sentence brief plus a
prompt this prescriptive leaves little for orchestration to do, and we have
not measured an input where it would.

## Condition CREWAI_NATIVE, 2026-12-10: the quality function handed to the framework

Built, tested offline, **not run**. Nothing spent. The prediction below is
written before the data exists, which is the point of writing it here.

### Why the arm exists

The CREWAI arm's quality machinery is ours, all of it:

| the role | whose it is in CREWAI |
|---|---|
| the agent that issues the verdict | our Quality Analyst, one of the six |
| reading the verdict | our `gate_of` / `_gate_of` |
| the repair budget | our `MAX_REPAIR_CYCLES` |
| the run ceiling | our `RUN_WALL_CLOCK_S` |
| dropping unapplicable fixes | our `applicable_fixes` |
| aiming the repair pass | our `targets_of` |
| refusing a regressive repair | our `_refuse_regressive_repair` |

So "does the framework's gate and bounded cycle buy anything" was never a
question about CrewAI's gate and cycle. CrewAI has neither in the sense the
CREWAI arm uses the words: `@router` is a conditional, and the condition it
routes on is ours. This arm hands the whole function over and keeps none of
it, so that the comparison is the one the thesis states.

### What the framework actually supplies, verified against 1.15.47

Each row is pinned by a test in `tests/test_crewai_native.py`, so a version
bump fails a free test instead of a paid run.

| CrewAI's own | where |
|---|---|
| its own judging agent: `Agent(role="Guardrail Agent", goal="Validate the output of the task")`, with a prompt ending "Focus only on identifying issues -- do not propose corrections" | `tasks/llm_guardrail.py:69` |
| its own verdict: `LLMGuardrailResult{valid, feedback}` | same file |
| its own cycle: `for attempt in range(guardrail_max_retries + 1)`, re-validating after each retry | `task.py:1529` |
| its own budget: `guardrail_max_retries`, default **3** | `task.py:303` |
| its own repair instruction | `translations/en.json:55` |

### Three of the seven roles have nowhere to go

- **`applicable_fixes`.** `guardrail_result.error` goes verbatim into the
  retry context; there is no filter anywhere. Across two paid sweeps every
  refused repair began with the gate asking for a feature to be ADDED to the
  requirements, which is not a repair target, and the pilot spent its pass
  applying the dependent half: three screens orphaned and the one applicable
  fix never attempted. This arm has no protection from that.
- **`targets_of`.** A guardrail retries ITS OWN task. "The design is wrong,
  so fix the schema" is unreachable.
- **`_refuse_regressive_repair`.** `LLMGuardrail.__call__` receives only the
  new `TaskOutput` and never the version being replaced, so "this repair made
  things worse" is not expressible. Pinned by signature.

And a fourth only shrinks: `max_execution_time` is per agent
(`crewai/agent/core.py:316`); there is no run-level ceiling, so
`RUN_WALL_CLOCK_S` has no equivalent.

### The role that does move, moves into a weaker form

`LLMGuardrail.__call__(task_output)` takes one artifact. Our Quality Analyst
reads three together -- `build_quality_prompt(req, design, db)`. So the
criteria in `agents/native_guardrails.py` are the single-artifact projection
of that standard, and four criteria had to be dropped because they cannot be
written for one artifact:

    an affordance the schema cannot store      design x database_schema
    a screen for every requirement id          design x requirements
    a plan task for every screen               cycle_plan x design
    a foreign key judged against the entities  database_schema x requirements

The first is `unbacked_affordances`, which is the defect class section 2
reports. **This arm's quality mechanism is structurally blind to the measure
the comparison runs on**, and no description can fix it: the other artifacts
are not in the function's arguments. A test forbids a criterion from naming an
artifact its judge never sees, because such a description would read as
coverage while producing verdicts on something unseen.

### Two things found while building it, both free and both reportable

**The documented string form is unusable in this configuration.**
`Task.ensure_guardrail_is_callable` raises `ValueError("Agent is required to
use LLMGuardrail")` when `task.agent is None` (`task.py:427`), and the full arm
deliberately leaves `task.agent` unset so the hierarchical manager owns
delegation -- pinning it gives the delegation tool a coworker list of exactly
itself, which is what burned 136 calls on two artifacts. So the arm constructs
CrewAI's `LLMGuardrail` itself and passes the object, with the llm the task's
agent would have supplied anyway.

**The framework's guardrail is a completion hazard, not only a quality one.**
`LLMGuardrail.__call__` catches every exception and returns
`(False, "Error while validating the task output: ...")` -- an adverse verdict.
`Task._invoke_guardrail_function` then `raise`s after the budget: "Task failed
guardrail validation after 3 retries." So a flaky validation call spends the
whole budget and loses the run. Our `_failsafe` does the opposite on purpose,
and its docstring records why: a broken checker must cost nothing.

### Removing our gate collapses the orchestration layer

The arm runs through `run_crew_pipeline`, not `run_org_pipeline`, and that is
a finding rather than a shortcut. Our gate is what the Flow's `@router` routes
on, so with the gate gone the router has nothing to decide and the three-crew
Flow collapses to a single kickoff. **The Flow was hosting our decision; the
decision was never the framework's.**

### Pre-registered prediction, six parts

`CREWAI_NATIVE` will be **worse than CREWAI**, by these named mechanisms:

1. the single-artifact judge cannot see `unbacked_affordances`, the measure
   section 2 reports;
2. without `applicable_fixes`, retries are spent on "add a feature to the
   requirements", which nothing in a run can do;
3. without `targets_of`, a defect in one artifact cannot be repaired in
   another;
4. "Try again" is regeneration, so a retry may introduce defects the first
   pass did not have;
5. up to 3 retries x 6 tasks on top of 168.8 calls per run -- the most
   expensive arm in the project;
6. **lower completion than CREWAI's pre-change 83%**, because an exhausted
   guardrail budget raises.

Three predictions written before their runs are already recorded in this file,
and the data refuted all three. This is the fourth, and it is recorded the
same way.

### Costed, 2026-12-10: $11 floor, $18 expected, $44 ceiling over five projects

Built from the five measured CREWAI runs in `runs_pass_vs_framework` -- same
model (`claude-sonnet-5-5`), same six agents, same prompts, same hierarchical
manager -- using `metrics.json`'s `usage_per_task` deltas rather than run
totals, priced with `core/usage_meter.PRICES` as read on 2026-12-01.

**The validations are nearly free.** One `LLMGuardrail` call per artifact, its
input the artifact plus the criterion and its output a small verdict:

| artifact | ~tokens | validation |
|---|---|---|
| design | 15,330 | $0.0335 |
| database_schema | 9,849 | $0.0225 |
| cycle_plan | 1,492 | $0.0058 |
| requirements | 1,339 | $0.0055 |
| support_package | 961 | $0.0047 |
| quality_report | 367 | $0.0035 |
| **all six** | | **$0.0755** |

**The cost is retries, because a retry re-executes the task.** Measured task
costs: design $0.916, quality_report $0.466, database_schema $0.449,
support_package $0.155, cycle_plan $0.104, requirements $0.040. So three
retries on the design alone is $2.85 -- more than a whole CREWAI run.

| project | complexity | floor (all pass first) | one retry on the two dearest | all pass on the 4th attempt |
|---|---|---|---|---|
| 1 | Medium | $3.07 | $5.24 | $12.27 |
| 2 | Low | **$0.95** | $1.52 | $3.80 |
| 3 | High | $1.50 | $2.31 | $6.00 |
| 4 | Medium | $3.04 | $5.24 | $12.17 |
| 5 | High | $2.47 | $4.05 | $9.88 |
| **five** | | **$11.03** | **$18.36** | **$44.12** |

Two things to note against the prediction above. The floor, **$11.03, is
cheaper than CREWAI's own measured $12.20 on the same five projects**, because
dropping the Flow and our gate loop saves more than six validations cost. If
the guardrails pass first time, prediction part 5 ("the most expensive arm in
the project") is wrong, and it was recorded before the run so it will be
scored either way.

And there is a fourth case outside the table: an exhausted budget raises, so
the run is lost. The dearest form is the design exhausting -- requirements and
schema pass, the design burns three retries, then the run dies with three
artifacts, at about **$4.32 for nothing**.

**The whole variance is the failure rate of a judge we have never run.** One
run on project 2 pins it for $0.95 to $3.80, which is the order `RUNBOOK.md`
already prescribes: cheapest first.

### The pilot ran, 2026-12-10: $1.05, and the run was lost

One run, project 2, `runs_crewai_native`, `claude-sonnet-5-5`, crewai 1.15.47,
apparatus `b5a7d5a`, clean tree. **INCOMPLETE: three artifacts of six.**
342.5 s, 143 calls, **$1.048**.

Against the same project's CREWAI run, which completed:

| task | CREWAI | CREWAI_NATIVE |
|---|---|---|
| requirements | 3 calls / $0.036 | 10 calls / $0.060 |
| database_schema | 15 / $0.111 | 23 / $0.152 |
| design | 16 / $0.280 | 19 / $0.238 |
| cycle_plan | 3 / $0.098 | **never produced** |
| quality_report | 19 / $0.268 | never reached |
| support_package | 3 / $0.113 | never reached |
| **run** | **98 / $1.070** | **143 / $1.048** |
| completed | True | **False** |

**The same money, 46% more calls, half the artifacts.**

Retry counts are not persisted (`Task._guardrail_retry_counts` is private
state), so the call deltas are the evidence: all three tasks that finished
spent more calls than CREWAI's same task, which one validation each cannot
account for. The guardrail was adverse at least once on every artifact it
judged, and those three recovered.

#### What killed it, and it is a deadlock between two CrewAI features

```
Exception: Task failed guardrail validation after 3 retries. Last error:
The result does not fully comply with the guardrail. The guardrail requires
every task to carry an id, a description, an owner role and an estimate. All
14 tasks (T1-T14) have an id, an owner role (assigned_agent) and an estima...
```

`CycleTaskModel` carries `id`, `title`, `assigned_agent`, `priority`,
`feature_ids`, `estimate`, `depends_on`. **There is no `description`.** So the
criterion demanded a field `output_json` forbids. The agent could not comply on
any attempt, the three retries were spent proving it, and then the framework
raised and took the run.

Two honest halves to that.

**The criterion was my error** -- one word, `description` where the schema says
`title`. It is fixed, every field a criterion names is now backticked, and
`test_no_criterion_demands_a_field_the_enforced_schema_forbids` checks each
name against that task's model. The mutation that restores the exact criterion
which lost this run fails that test.

**The failure mode is the framework's.** `output_json` and `guardrail` are both
CrewAI features, they can contradict, and CrewAI detects none of it: no
pre-flight, no warning, no distinction between "the agent can do better" and
"the agent cannot do this at all". It spends the whole budget and raises. This
is exactly what `applicable_fixes` and an empty `targets_of` exist to absorb on
our side -- a fix nothing in the run can carry out is dropped, and a report
that aims at nothing hands over instead of repairing. Those are two of the
three pieces with nowhere to go in this arm, and the pilot priced their absence
at one lost run for $1.05.

#### The prediction, scored

| part | outcome |
|---|---|
| 1. blind to `unbacked_affordances` | **not reached** -- the design passed its own guardrail; the cross-artifact question never arose |
| 2. retries spent on feedback nothing can act on | **CONFIRMED**, and in the strongest available form: not merely unapplicable but impossible, three retries against an enforced schema |
| 3. no cross-artifact repair | **not reached** |
| 4. "Try again" is regeneration | **observed** -- each retry re-executed the task, which is where the call deltas come from |
| 5. the most expensive arm in the project | **REFUTED** -- $1.048 against CREWAI's $1.070 on the same project, and the five-project floor was already costed below CREWAI |
| 6. completion below CREWAI's pre-change 83% | **CONFIRMED** -- 0/1 |

Four predictions have now been written before their runs in this file. The
first three were refuted. This one scores 2 confirmed, 1 refuted, 1 observed
and 2 unreached, and part 5 is the interesting miss: dropping the Flow and our
gate saves about what six validations plus the retries cost, so the arm is not
dearer -- it is the same price for less.

#### What a five-project sweep would now be worth

The one thing the pilot bought is the failure rate, and it is high: adverse at
least once on 3 of 3 judged artifacts, and fatal on the 4th. With the
criterion corrected the deadlock is gone, but the rate is not a function of
that bug -- it was adverse on three artifacts that had no such contradiction.
So the floor estimate ($11.03) is the wrong anchor and the middle one ($18.36)
is optimistic.

And n = 5 still caps the sign test at 0.0625, so a sweep cannot produce a
significant quality claim whatever it finds. What it can produce is a
completion rate and a cost, both of which the pilot already indicates. **The
recommendation is not to buy the sweep**: re-run the one project to confirm the
corrected criterion completes, and report the arm as a mechanism finding --
single-artifact judging, verbatim feedback, no filter, no targeting, no
regression guard, and a schema-versus-criterion deadlock the framework cannot
see -- rather than as a quality comparison it is not powered to make.

#### The corrected criterion completes, at the same price and the same quality

Re-run of the same project with `description` corrected to `title`, into a
fresh directory so the lost run stays as evidence (`runs_crewai_native_fixed`,
apparatus `a3fc311`). **COMPLETE, 6/6 artifacts, 458.0 s, 126 calls, $1.099.**

| | CREWAI | NATIVE (lost) | NATIVE (fixed) |
|---|---|---|---|
| requirements | 3 / $0.036 | 10 / $0.060 | 4 / $0.041 |
| database_schema | 15 / $0.111 | 23 / $0.152 | 27 / $0.190 |
| design | 16 / $0.280 | 19 / $0.238 | 17 / $0.291 |
| cycle_plan | 3 / $0.098 | -- | 14 / $0.123 |
| quality_report | 19 / $0.268 | -- | 21 / $0.126 |
| support_package | 3 / $0.113 | -- | 28 / $0.262 |
| **run** | **98 / $1.070** | 143 / $1.048 | **126 / $1.099** |
| completed | True | False | **True** |
| latency | 364 s | 343 s | 458 s |

So the lost run was the deadlock alone, and the arm is measurable. The price of
handing the quality function to the framework, on this project:
**+29% calls, +26% wall clock, +2.7% cost.**

The per-task shape is where the guardrail shows: `support_package` went from 3
calls to 28 and `cycle_plan` from 3 to 14, while `quality_report` cost less
than half ($0.126 against $0.268) -- it is judged by a criterion now rather
than being the judge.

**And the quality is identical, to four decimals.**

| | CREWAI | NATIVE (fixed) |
|---|---|---|
| composite | **0.9537** | **0.9537** |
| mechanical defects | 0 | 0 |
| every sub-score | `feature_fields` 1.0, `req_has_screen` 1.0, `req_has_table` 1.0, `req_has_task` 1.0, `not_orphaned` 1.0, `fk_checkable` 1.0, `fk_integrity` 0.8333, `criteria_structured` 1.0, `nfr_quantified` 0.75 | identical, field for field |

n = 1 and project 2 is the Low-complexity one, so this is an observation and
not a result. But it is the seventh measurement family to come back null, and
the first in which the framework owned the whole quality function rather than
hosting ours.

#### The prediction, final score

| part | outcome |
|---|---|
| 1. blind to `unbacked_affordances` | **untested** -- both runs produced 0 defects, so the measure had nothing to be blind to |
| 2. retries on feedback nothing can act on | **CONFIRMED** by the lost run |
| 3. no cross-artifact repair | **untested**, same reason as 1 |
| 4. "Try again" is regeneration | **observed** -- 126 calls against 98 for the same six artifacts |
| 5. the most expensive arm in the project | **REFUTED** -- +2.7% on cost, and the five-project floor was already below CREWAI |
| 6. completion below 83% | **confirmed once, then recovered**: 0/1 on the deadlock, 1/1 with it fixed. The honest statement is that the hazard is real and its trigger was one word, not that the arm cannot complete |

Two of six confirmed, one refuted, one observed, two untested. Written before
the runs, scored after, and parts 5 and 6 both moved against what I expected.

#### What the arm is for, after $2.15

Not a quality comparison: identical to four decimals on one project, and n = 5
would cap the sign test at 0.0625 anyway. What it establishes is a set of
mechanism findings, each free or already paid for:

1. CrewAI's own quality mechanism judges **one artifact at a time**, by
   signature, so the cross-artifact criteria our gate applies cannot be
   written for it at all.
2. Its own repair instruction is **"Try again"** with the previous result in
   context -- regeneration, not the edit our crew path was given.
3. It has **no filter, no targeting and no regression guard**, and the first
   pilot shows what the absence costs.
4. `output_json` and `guardrail`, two of its own features, **can deadlock**,
   and the framework detects nothing: no pre-flight, no warning, no
   distinction between "could do better" and "cannot do this at all". It
   spends the budget and raises.
5. The documented **string form of the feature is unusable** under
   `Process.hierarchical`, because it requires `task.agent`.
6. Doing all of this costs **+29% calls and +26% time for the same artifacts
   and the same quality**, on the one project measured.

Total spent on the arm: **$2.15** ($1.048 lost + $1.099 complete).

### Status

`agents/native_guardrails.py`, the `native_guardrails` flag on
`UnifiedCrewPipeline` and `run_crew_pipeline`, the `CREWAI_NATIVE` condition in
`evaluation/crew_vs_direct.py`, and 23 offline tests. 857 passed, 18
deselected. $0, and the arm has never been run.

Two guards, both mutation-checked. The flag defaults to False everywhere, so
**no stored arm changes behaviour** -- `CREWAI`, `CREW`, `CREW_FULL` and `B3`
carry no guardrail, checked directly. And `CREWAI_NATIVE` is in
`ALL_CONDITIONS` but deliberately **not** in `DEFAULT_CONDITIONS`: a default
that can spend $11 to $44 without being asked for is not a default, so the arm
runs only on an explicit `--arms CREWAI_NATIVE`.

## Apparatus defect, 2026-12-10: the published repository could not build its own crew arm

CI was added to this project today, and its first run failed. The cause is not
in the change it was testing, and it is worth recording because it is the kind
of defect a passing local suite cannot see.

```
tests/test_offline_arms.py::TestCrewaiRunsEndToEnd::
  test_nothing_rejected_goes_out_and_the_count_is_honest  FAILED
  PipelineResult.artifacts was {} -- "CrewAI unavailable or crew not initialized"
1 failed, 853 passed, 4 skipped, 18 deselected
```

Reproduced in a clean virtualenv built only from `requirements.txt`. The real
error, once the construction handlers were made to record one:

```
Crew: ImportError: ONNXMiniLM_L6_V2 requires chromadb.
                   Install it with: pip install crewai[chromadb]
```

`core/constants.MEMORY_EMBEDDER` is `{"provider": "onnx"}`. In crewai,
`chromadb` is an **extra** -- `chromadb~=1.5.9; extra == "chromadb"` in 1.15.47
and in 1.15.51 alike, so this was never a version regression -- and
`requirements.txt` never asked for it. So on a fresh install `Crew(...)` is
never built, and **every arm that turns memory on, CREWAI and CREWAI_NATIVE,
cannot initialize at all.**

It passed locally for the whole study because this machine carries chromadb
**1.1.1** from some earlier install: not the `~=1.5.9` crewai asks for, and not
required by any file in the repository. A dependency only the environment
supplies is not a dependency of the project, it is an accident, and an arm that
depends on an accident is not reproducible. Anyone following `requirements.txt`
to reproduce the paper's framework arm got a run that could not start, and
nothing said why.

### What was changed

1. **`requirements.txt` asks for `crewai[chromadb]`**, with the error text
   beside it. crewai then pins the compatible chromadb itself.
2. **The three construction handlers record why they failed.**
   `UnifiedCrewPipeline._build` has three `except` blocks -- Agent, Task, Crew
   -- that leave the pipeline empty and return, and all three discarded the
   exception. `build_error` now carries the first one, `run()` includes it in
   its error string and `run_crew_pipeline` puts it in
   `res.errors["crew"]`, so it reaches `metrics.json`. This is what turned the
   failure from "not initialized" into the ImportError above, on its first
   use. It changes nothing an arm does; only what a failure can say.
3. **`tests/test_environment_contract.py`**, three tests: that
   `requirements.txt` covers whatever `MEMORY_EMBEDDER` needs, that a crew with
   `memory=True` actually builds, and that a planted construction failure
   reaches the caller's report rather than dying silently.

### Verified both ways

| environment | result |
|---|---|
| this machine: crewai 1.15.47, chromadb 1.1.1 | **861 passed, 18 deselected** |
| clean venv from `requirements.txt`: crewai 1.15.51, chromadb 1.5.9 | **861 passed, 18 deselected, 0 skipped** |

The four skips in the CI run were the same cause: tests that skip when the
crew cannot be constructed. With the extra declared, nothing skips.

### What it does not change

No stored run moves. Every paid run in this file was produced on this machine
with chromadb 1.1.1, and that is now a recorded fact about the apparatus rather
than an invisible one. The suite is offline and asserts that the embedder
*imports*, never anything about its output, so a fresh install resolving
chromadb 1.5.9 makes the tests runnable without making any claim about the
stored runs. **Whether to upgrade this machine's chromadb to the version crewai
asks for is a treatment question, not a housekeeping one -- the embedder is
inside the CREWAI arm -- so it is left alone and noted here.**

### And the point about CI

The argument for adding the workflow was that 858 tests pinning the
experiment's parity properties ran only when someone remembered to run them.
The first run found a defect that had been in the repository for the whole
study, that no local run could have found, and that broke the headline arm for
every reader. That is a better argument than the one made for it.

## Summary

| measure | verdict |
|---|---|
| Schema conformance | **USABLE** -- the framework's one win |
| Cost (tokens) | **USABLE** -- against the framework (+14%) |
| Speed | against B0 only; arms tie |
| Architectural coherence / traceability | against B0 only; name the metric |
| End-to-end requirement alignment | against B0 only; saturated between arms |
| Reduced structural hallucination | partly measured; **best thing to build next** |
| Schema and scaffold validity | schema conformance usable; **SBR saturates at 100% in all three arms** -- report as a null, and note it measures renderability, not correctness |
| Lower code bloat | measurable but **against the framework**; rename, move to discussion |
| Reducing maintenance overhead | **not measured**; needs a change experiment |
| Number of unlinked tables and screens | **USABLE against B0 for plan tasks** (55.1% vs 4.2%, survives strict normalisation); tables weaker, screens null; not usable between the arms; between the arms, truly orphaned storage is 0 vs 0 once foreign keys are resolved -- see Synthesis 2026-12-10 |

**The pattern across all ten.** On one-sentence inputs most binary pass/fail
measures saturate (completion, unlinked screens, end-to-end alignment, render,
schema execution). Only graded measures and strict ones separate the
conditions. That is a methodological finding, and it explains the original
study's null results better than sample size alone does.

## Condition CREWAI_MAX, 2026-12-13: nothing left unused

Built, tested offline, **not run**. Nothing spent. The prediction below is
written before the data exists, which is why it is here.

### Why the arm exists

`CREWAI_NATIVE` hands CrewAI the quality function and keeps the rest. Asked
which CrewAI features it leaves unused, the answer was a list of twelve.
Asked to leave nothing unused, this arm is the answer: every capability the
installed framework exposes that can coexist with the others is on.

`agents/native_maximal.FEATURE_INVENTORY` is the result, 78 rows, each with a
file and line in crewai 1.15.47:

| verdict | rows | meaning |
|---|---|---|
| **ON** | 53 | applied by this arm, and read on the path it runs |
| **EXCLUSIVE** | 13 | the framework itself forbids it alongside something else that is on |
| **DEPRECATED** | 4 | present, but a no-op or superseded |
| **WITHHELD** | 7 | would send this project's data to a third party, or needs a human at a terminal |
| **INERT** | 1 | set by this arm, accepted by the framework, and never read on the path this arm runs |

**So "apply everything" is not a configuration the framework admits**, and
that is the arm's first finding. 53 of 78 are on, and the 25 that are out are
out for these reasons, which are not all the framework's:

| why it is out | rows | whose reason |
|---|---|---|
| the framework raises, or there is no run path | `output_pydantic`, `markdown`, `crew.train()`, `crew.test()`, `crew.chat()`, `conversational` | **CrewAI's** |
| the framework deprecates it | `function_calling_llm`, `allow_code_execution`, `reasoning`, `task.max_retries` | **CrewAI's** |
| applying it puts OUR prompt or converter in place of the framework's | `prompt_file`, `system_template`, `prompt_template`, `response_template`, `converter_cls`, `agent.state` | ours, and it means *less* framework, not more |
| a different topology, measured already as condition CREWAI | `Flow` / `@persist` / `@router` | ours |
| our data or experiment boundary | the 7 `WITHHELD` rows | **ours** |
| applied, accepted, never read | `agent.guardrail` | CrewAI's, found by tracing |

Counted: **eleven of the twenty-five are CrewAI's** -- six refusals, four
deprecations, one field it accepts and never reads -- and **fourteen are
ours**. The fourteen are boundaries this project states elsewhere rather than
capabilities it could not reach: six would replace the framework's prompting
or state model with ours, one is the Flow topology that condition CREWAI
already measures, and seven would send this project's prompts and artifacts to
a third party or need a human at a terminal.

The earlier wording of this paragraph said all of them were out "for reasons
in CrewAI's own source, not in ours". That was true of the file-and-line
column, which every row carries, and false of the reasons: the seven
`WITHHELD` rows are our decision, and so is leaving our own prompt templates
off.

So the arm is **maximal within those boundaries**, which is a narrower claim
than "everything CrewAI can do", and the narrower claim is the true one.

The `INERT` row is `agent.guardrail`, and this table read "54 ON" until the
cost estimate traced that field's reachability through the installed source
and found a Crew never gets to it. The sentence the arm supports is therefore
**every feature that can be applied is applied**, which is not the sentence
**every feature has an effect**; only the first is true. See "Refutation 1:
the second judge costs nothing, because it never runs".

### What is on

Crew: `process=hierarchical`, `manager_agent`, `memory`, `embedder`, `cache`,
`planning` + `planning_llm`, `knowledge_sources`, `skills`, `artifacts`,
`function_calling_llm`, `max_rpm`, `output_log_file`, `tool_failure_policy`,
`checkpoint`, `stream`, `before_kickoff_callbacks`, `after_kickoff_callbacks`,
`step_callback`, `task_callback`.

Agent: `planning_config` at `reasoning_effort="high"` with `observe_steps`,
`max_reasoning_attempts`, `respect_context_window`, `tools`,
`knowledge_sources`, `skills`, `memory`, `embedder`, `multimodal`,
`artifacts`, `inject_date`, `use_system_prompt`, `cache`, `max_retry_limit`,
`max_rpm`, `max_tokens`, `tool_failure_policy`, `step_callback`, and
`guardrail` + `guardrail_max_retries` -- **a second `LLMGuardrail`, separate
from the task's**, so every artifact is judged twice per attempt.

Task: `output_json`, `response_model`, `guardrail` + `guardrail_max_retries`,
`context`, `callback`, `output_file` + `create_directory`, `tools`,
`prompt_context`, `artifact`, `async_execution` on the two tasks whose
dependencies allow it, and one `ConditionalTask`.

Process-wide: CrewAI's four `crewai.hooks` interception points, registered for
one run and unregistered in a `finally` -- the registries are process-global,
and a sweep runs several arms in one process.

### Six findings, all free, all from building it

**1. The framework's own features contradict each other, twice.**
`output_json` and `output_pydantic` raise if both are set (`task.py:639`), so
one has to be chosen. And `markdown=True` appends "Your final answer MUST be
formatted in Markdown syntax" and "```language for code blocks" to the prompt
(`task.py:1110`) -- against `output_json`'s enforced object and the arm's own
"no markdown fences" rule. Two CrewAI features pulling the output in opposite
directions, with nothing in the framework noticing. This is the second
instance of the class the native pilot paid $1.05 to find.

**2. `output_file` cannot write where you ask.** An absolute path has its
leading `/` stripped silently -- `return value[1:]`, `task.py:578`, documented
as "For regular paths, leading slashes are stripped" -- and `..` is rejected
outright. A sweep launched from the repository root asked for
`/var/folders/.../design.json` and got `var/folders/.../design.json` **inside
the repository**, with no warning. So the feature cannot leave the working
directory, and the arm writes into a named, git-ignored directory instead.

**3. One of `Crew`'s four LLM fields is typed on the wrong class.**
`manager_llm`, `planning_llm` and `chat_llm` are `str | BaseLLM | None`;
`function_calling_llm` is `str | LLM | None` -- the concrete class. So the
`AnthropicCompletion` that CrewAI's own factory builds, and that the other
three accept, is refused:

```
function_calling_llm.function-after[...LLM]
  Input should be a valid dictionary or instance of LLM
  [input_type=AnthropicCompletion]
```

The string form is accepted by all four, so the arm passes the string at crew
level and the object at agent level. The field is also deprecated.

**4. `crew.train()` would train a different arm.** `_setup_for_training`
(`crew.py:949`) sets `task.human_input = True` on every task **and**
`agent.allow_delegation = False` on every agent. So training needs a human at
a terminal for every task of every iteration, and it switches off the one
mechanism the hierarchical arm has.

**5. The checkpoint this arm writes cannot rebuild this arm.** A callable
guardrail is dropped on serialization with a `UserWarning`
(`utilities/guardrail.py:23`), so the checkpoint is written without the
guardrails that define the arm. The live run keeps them; a restore is a
different configuration, and only that warning says so.

**6. And a finding about the runs already in this file.** `reasoning=True` is
deprecated, and crewai converts it into `PlanningConfig()` itself
(`agent/core.py:523`). So **CREWAI and CREW_FULL have been running the
framework's planner at `reasoning_effort="medium"` all along**, under a
deprecated name, and nothing in their records said so. No stored number
changes -- the behaviour was always that -- but the description of those arms
was incomplete.

### Two things the arm costs the measurement, both reported in the run record

**Per-task attribution stops being exact.** `usage_per_task` and `latency_s`
are differences between consecutive `task_callback` firings, which is exact
only while tasks run one at a time. `async_execution` puts `cycle_plan` and
`quality_report` in flight together, so those two share one window. The run
totals are unaffected. `metrics.json` carries
`maximal.per_task_attribution: "degraded"` and the pair of names, so no figure
can be built from this arm's per-task numbers without seeing it.

**The conditional gate is still ours.** `ConditionalTask.condition` is a
callable the caller supplies; CrewAI ships none, and `should_execute` raises
without one (`tasks/conditional_task.py:51`). So turning the feature on moves
where the decision is *hosted*, not who makes it -- exactly what `@router` did
in the Flow arm, reached now from the other side. The predicate is
deliberately the weakest honest one (run unless the previous task produced
nothing), because the arm is here to use the feature, not to invent a gate.

### The contamination boundary, and the test that holds it

A knowledge source is retrieval: whatever is in it is information this arm has
and the arms it is compared with do not. So `KNOWLEDGE_CONTRACT` and the
inline SKILL.md documents are restricted to the output contract already in
every arm's prompt -- artifact keys and their field names -- and two tests
enforce it. Every field a contract names must exist in the Pydantic model that
task enforces (the check that exists because a criterion naming a field the
schema forbids cost a run), and no gold answer keyword that is not a schema
field name may appear. `evaluation/gold/gold_reference.json` is the answer key
the recall measure scores against; putting it in a retrieval store would end
the comparison. The first draft of the contract failed that test on the word
"list", and the contract was reworded rather than the test exempted.

### Pre-registered prediction, five parts

`CREWAI_MAX` will be **the most expensive arm in the project and no better
than CREWAI**, by these mechanisms:

1. two `LLMGuardrail`s per artifact, each with a budget of 3, on top of
   CREWAI_NATIVE's measured 126 calls;
2. `planning_config(reasoning_effort="high", observe_steps=True)` adds an LLM
   observation after **every step**, plus replanning;
3. crew-level `planning` is blind under hierarchical -- `planning_handler.py`
   reads `task.agent` for the agent, its goal and its tools, and the
   hierarchical contract leaves `task.agent` unset, so all three are None
   (which is why CREWAI and CREW_FULL set it False) -- so it will cost a
   planning call per task and plan without knowing a single role;
4. quality will be **indistinguishable from CREWAI and CREWAI_NATIVE**, which
   scored 0.9537 against 0.9537 on project 2 with every sub-score equal;
5. completion will be **lower**, because the completion hazards multiply: two
   guardrail budgets that each raise when exhausted, a planner that can
   replan, and a `ConditionalTask` that can skip.

Five predictions have now been written before their runs in this file. The
first three were refuted; the fourth scored 2 confirmed, 1 refuted, 1
observed, 2 untested. This is the fifth.

### Not costed, and not recommended

No estimate is given because the one measured input it would need does not
exist: the native pilot shows the *task* guardrail's failure rate (adverse at
least once on 3 of 3 judged artifacts), and nothing shows what a second judge
and a per-step observer do on top of it. The honest statement is that the
floor is CREWAI_NATIVE's $1.10 on project 2 and the ceiling is unknown.

And the arm's value does not depend on running it. The six findings above are
free, each pinned by a test against the installed library, and the one claim a
run could add -- "the fullest configuration of the framework is no better" --
is a claim n = 1 cannot make and n = 5 caps at p = 0.0625.

### Status

`agents/native_maximal.py`, the `maximal` flag on `UnifiedCrewPipeline` and
`run_crew_pipeline`, `PipelineResult.maximal`, the `CREWAI_MAX` condition in
`evaluation/crew_vs_direct.py`, and **31 offline tests** in
`tests/test_crewai_maximal.py`. Suite: **892 passed, 18 deselected**. $0, and
the arm has never been run.

Three guards, all mutation-checked -- eight mutations, eight caught, and one
of them exposed a vacuous assertion that was then fixed (the Task-level
`output_file` check could not see an absolute path, because crewai normalizes
it before the field can be read):

1. **The flag defaults to False in all three layers**, so no stored arm
   changes. Checked on the built objects rather than on the flag: `CREWAI`,
   `CREWAI_NATIVE`, `CREW_FULL` and `B3` must have no crew planning, no
   stream, no knowledge, no skills, no checkpoint, no RPM controller, no
   agent-level guardrail, no `output_file`, no `async_execution` and no
   `response_model`.
2. **`CREWAI_MAX` is in `ALL_CONDITIONS` and deliberately not in
   `DEFAULT_CONDITIONS`.** Two judges per artifact, crew planning and
   per-step observation make this the dearest arm the project can build, and
   a default that can spend that unasked is not a default. It runs only on an
   explicit `--arms CREWAI_MAX`.
3. **`share_crew` and `tracing` stay off**, in the configuration and in the
   environment: `guard_telemetry()` pins `CREWAI_DISABLE_TELEMETRY`,
   `OTEL_SDK_DISABLED` and `CREWAI_TRACING_ENABLED` at run time, because
   CrewAI reads the environment as well as the fields and a machine with
   tracing enabled would ship this project's prompts and artifacts to a third
   party while the code said otherwise. Turning either on is the user's
   decision, not a default.

## Condition CREWAI_MAX, 2026-12-13: the estimate, and two predictions refuted before the run

The entry above says "no estimate is given because the one measured input it
would need does not exist". That was wrong in a way worth recording: the
missing input was not measurable by running the arm, it was measurable by
reading what the installed framework does with each feature and by building
both crews offline and diffing them. Doing that cost $0 and refuted two of
the five pre-registered mechanisms before a single call was made.

**Everything below is computed from stored run data and from objects built
offline. No API call was made for it.**

### The base, recomputed

`runs_crewai_native_fixed`, project 2, `claude-sonnet-5-5`, crewai 1.15.47,
apparatus `a3fc311`, clean tree, 6/6 artifacts:

| | |
|---|---|
| calls | **126** |
| cost | **$1.0986** |
| wall clock | **458 s** |
| per call | $0.00872 |
| per task | $0.1721 average over the six |
| throughput | 0.275 calls/s |

`CREWAI_MAX` runs the same single kickoff of the same six tasks through
`run_crew_pipeline`, so this is the arm it extends and the right base.

### Refutation 1: the second judge costs nothing, because it never runs

Prediction 1 was "two `LLMGuardrail`s per artifact, each with a budget of 3".
Both are attached -- that part is true and still tested. Only the task's one
is ever consulted.

`agent.guardrail` is read in exactly one place: `Agent._guard_kickoff_output`
(`agent/core.py:2212`), called from `_finalize_kickoff` and its async twin
(2185, 2204), both reachable only from `Agent.kickoff()`. A Crew never calls
`Agent.kickoff()`. `Task` calls `agent.execute_task` (`task.py:919`, `:1583`),
which ends in `_finalize_task_execution` (`agent/core.py:945`) -- RPM cleanup,
tool results, one event, memory. The word "guardrail" appears in neither
`execute_task` nor `aexecute_task` nor that finalizer.

So the inventory gained a fifth verdict, **`INERT`**: a feature this arm sets,
that the framework accepts without complaint, and that the framework then
never reads on the path this arm runs. It is not `ON`, because nothing
happens; it is not `WITHHELD`, because we did not withhold it.

**The verdict table is now 53 ON, 13 EXCLUSIVE, 4 DEPRECATED, 7 WITHHELD, 1
INERT.** The honest summary of the arm changes with it: every feature that can
be applied is applied, and that is not the same sentence as every feature
having an effect. `test_the_agent_guardrail_is_unreachable_from_the_crew_path`
pins the reachability against the installed source, so a CrewAI release that
starts honouring the field fails a test instead of silently making this
entry's estimate too low.

### Refutation 2: per-step observation is not this arm's cost, it is already everyone's

Prediction 2 was that `reasoning_effort="high", observe_steps=True` "adds an
LLM observation after **every step**, plus replanning". The observation is
real. It is not added by this arm.

`AgentExecutor._should_observe_steps()` (`agents/agent_executor.py:780`)
returns True unless `observe_steps` is explicitly False or the effort is
`"low"`. The default effort is `"medium"`. The full arms pass the deprecated
`reasoning=True`, which crewai converts into a default `PlanningConfig()`
itself -- so **CREWAI, CREW_FULL and CREWAI_NATIVE have been running an LLM
observation after every step all along**, and CREWAI_NATIVE's measured 126
calls already contain them.

What `"high"` adds over `"medium"` is the `decide_next_action` router
(`agents/agent_executor.py:1076`), which **makes no LLM call** -- it reads the
observation object -- and `apply_refinements`, which the source says needs
none either. The only added calls come from a replan triggered when the plan
is judged invalid though the step succeeded, and that is bounded.

Then the part that inverts the prediction. Measured on the built objects:

| | CREWAI_NATIVE | CREWAI_MAX |
|---|---|---|
| `reasoning_effort` | medium | **high** |
| `max_steps` | 20 (the default) | **12** |
| `max_replans` | 3 (the default) | **1** |
| `max_attempts` | **None** -- "continue until the agent indicates readiness" | **2** |
| `max_step_iterations` | 15 | 15 |

Multiplied out, the configured worst case for one task is 20 x (1+3) x 15 =
**1200 calls** for the stored arm and 12 x (1+1) x 15 = **360** for the
maximal one. **The arm that turns everything on has under a third of the
configured ceiling of the arm already in the file**, because turning the
feature on means naming its bounds, and the stored arms inherit CrewAI's.
`test_the_maximal_planner_is_bounded_tighter_than_the_default` pins it.

### Confirmation: crew planning is blind, measured

Prediction 3 holds. Built offline, all six tasks have `task.agent is None` in
both arms, which is what `Process.hierarchical` requires, and
`planning_handler._create_tasks_summary` emits `task.agent.role if task.agent
else "None"` for the agent, its goal and its tools. The planner plans six
tasks without knowing one role. It costs a planner kickoff and buys that.

### What the arm does add, measured offline

Both pipelines were built with the stub key and diffed. `task.prompt()` is
**character-for-character identical** in the two arms on all six tasks (1937,
1178, 7004, 875, 1782, 965) -- so `response_model`, `prompt_context`,
`artifact`, `output_file` and `create_directory` add nothing to the rendered
task prompt. Agent identity text is unchanged. What is new:

| addition | measured | priced over 126 calls |
|---|---|---|
| 6 SKILL.md documents per agent | +1,483 chars (~371 tok) | +$0.09 fresh / +$0.12 cache-written |
| agent + crew knowledge context | +2,162 chars (~541 tok) | included below |
| both together | +3,645 chars (~911 tok) | **+$0.23 fresh / +$0.29 cache-written** |
| crew planner kickoff | 1-3 calls | +$0.01 to +$0.03 |
| the plan text appended to each task description | not measurable offline; ~1,500 chars assumed | +$0.09 |
| one replanned task | the per-task average | +$0.17 each, at most 6 |
| `max_rpm = 60` | never binds: 126 calls / 458 s = 16.5 rpm | $0 |
| embedding for knowledge and memory | `MEMORY_EMBEDDER = {"provider": "onnx"}`, local | $0, and nothing leaves the machine |
| async on two tasks, conditional task, hooks, callbacks, checkpoint, log file | local | $0 |

Chars are converted at 4 per token, which is an approximation and is the only
approximation in the table.

### The estimate

| | project 2 | five projects |
|---|---|---|
| **floor** -- skills only, planner cheap, no replan | **$1.20** | $6.00 |
| **central** -- both stores retrieved, plan text, a replan on 2 of 6 | **$1.78** | **$8.92** |
| **upper plausible** -- cache-written, 3 planner calls, a replan on all 6 | **$2.56** | $12.81 |
| **hard cap** -- the 3600 s wall clock at the measured throughput | **$8.63** | $43 |

The cap deserves its own sentence. `CREW_RUN_WALL_CLOCK_S = 3600` is what
actually binds: the configured ceiling is 360 calls/task x 6 tasks x 3
guardrail retries = 6,480 calls, and 3600 s at 0.275 calls/s is 990. So the
worst case is **not** the configured one -- it is a run cut by the clock at
about $8.63 with artifacts missing, which is money for nothing. If
`async_execution` doubles the call rate the clock is reached twice as fast for
the same money, $17.26, and the arm would have to be run with a lower cap to
be safe.

**So the previous entry's "floor $1.10, ceiling unknown" becomes floor $1.20,
central $1.78, cap $8.63.** The arm is not the most expensive in the project.
`CREWAI` on this same project, same model, same crewai version, has stored
runs at 98 calls / $1.07 and at 188 / $1.95 -- the difference being whether
the quality gate triggered repair cycles -- so **this estimate's whole range
sits inside the spread one existing arm already shows on one project.** That
spread is also the honest error bar: n = 1 against n = 1.

### An apparatus hazard found while costing this

This machine has two importable CrewAI installations: the project venv at
**1.15.47**, which is what every stored run records and what the suite uses,
and a miniconda site-packages at **1.13.0**. A bare `python3` reaches the
second one. Read there, 1.13.0 says `observe_steps` is not a `PlanningConfig`
field at all, that `executor_class` defaults to `CrewAgentExecutor`, and that
the plan-and-execute pipeline lives under `crewai/experimental/` -- three
answers that are each wrong for this project and each plausible enough to
write down. In 1.15.47 `observe_steps` is a field, `CrewAgentExecutor` "has
been removed", and the planner is the default executor.

Every framework claim in this file should therefore be read as a claim about
the venv's 1.15.47. The two findings above were re-derived there after being
derived in the wrong place first, and the tests that pin them import crewai,
so they run against whichever installation the suite runs under and fail if it
is not the one these claims were read from.

### Status

`tests/test_crewai_maximal.py` is now **33 offline tests**; suite **894
passed, 18 deselected**. Five further mutations, five caught: the `INERT`
verdict reverted to `ON`, `max_steps` raised to the default 20, `max_replans`
raised to 3, `max_attempts` set back to None, and the effort lowered to
medium. Total for this arm: **thirteen mutations, thirteen caught.** Still
$0, and the arm has still never been run.

The recommendation is unchanged and now has a number behind it: a single
`CREWAI_MAX` run on project 2 costs about **$1.78** and would test prediction
4 (quality indistinguishable) and 5 (completion lower) at n = 1, which is not
a claim either way. The five-project form costs about **$8.92** and caps its
own sign test at p = 0.0625.

### Apparatus note, 2026-12-13: the two findings above are not version-specific

CI's three steps were reproduced locally, including the one a long-lived
environment cannot test: a venv built from nothing but `requirements.txt`.
`requirements.txt` carries `crewai[chromadb]>=1.15.47,<2.0.0`, which is a
floor and not a ceiling, so that clean install resolved to **crewai 1.15.52 /
chromadb 1.5.9** rather than the 1.15.47 / 1.1.1 this machine carries.

| | this machine | clean venv from requirements.txt |
|---|---|---|
| python | 3.13 | 3.13.7 |
| crewai / chromadb | 1.15.47 / 1.1.1 | **1.15.52 / 1.5.9** |
| `pytest -q` | 894 passed, 18 deselected, 40 s | **894 passed, 18 deselected, 0 skipped, 66 s** |

The suite passing there is a result and not housekeeping. Both findings in the
entry above are asserted against the **installed** library rather than against
a quoted line -- `test_the_agent_guardrail_is_unreachable_from_the_crew_path`
inspects the source of `Agent._guard_kickoff_output` and its callers, and
`test_the_maximal_planner_is_bounded_tighter_than_the_default` constructs a
real `PlanningConfig()` and reads its defaults. So **neither finding is a fact
about 1.15.47 alone**: `agent.guardrail` is still unreachable from the crew
path at 1.15.52, and the planner's defaults are still 20 steps, 3 replans and
unbounded attempts. That is a stronger claim than the commit that introduced
them makes, and it cost nothing.

Two reproducibility facts follow, and both are already true rather than new.
Every paid run in this file was produced at 1.15.47 / chromadb 1.1.1, so a
reader reproducing today runs a different resolution of the same requirement;
and whether to move this machine to it stays a treatment question, not
housekeeping, because the embedder is inside the CREWAI arm. The floor, not the
exact version, is what the tests and `.github/workflows/tests.yml` pin.
