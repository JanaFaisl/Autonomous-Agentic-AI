# Three-arm paired comparison — B0 vs CREW vs NOCREW

30 runs, all completed. 5 projects x 2 repeats x 3 conditions, every arm run
back to back in one process against the same project, with the starting arm
rotated so position never favours one condition. Same model
(`claude-sonnet-4-5`), same temperature, same 16000-token budget, same 600 s
read timeout, same renderer. All CREW/NOCREW runs confirmed they took the
intended path; B0 never enters an agent, so it stamps none.

This supersedes the cross-session comparisons: B0 here is measured in the same
session as the arms it is compared with, which the paper's August sweep was not.

## All metrics, paired

| metric | B0 | CREW | NOCREW | CREW vs NOCREW | CREW vs B0 |
|---|---|---|---|---|---|
| completion (PCR) | 1.00 | 1.00 | 1.00 | — | — |
| latency s | **159.7** | 267.2 | 293.3 | p=0.242 | **p=0.0002** |
| total tokens | **11,460** | 86,417 | 76,013 | p=0.021 | **p<0.0001** |
| API calls | 1.0 | 6.1 | 6.0 | — | — |
| consistency composite | 0.691 | 0.979 | **0.989** | p=0.248 | **p<0.0001** |
| gold recall (required) | 0.917 | 1.000 | 1.000 | — | — |
| unlinked tables / req | 0.286 | **0.070** | 0.225 | p=0.156 | **p=0.030** |
| unlinked screens / req | 0.022 | 0.025 | **0.000** | p=0.343 | p=0.939 |
| unlinked tasks / req | **2.102** | 0.125 | 0.050 | p=0.604 | **p<0.0001** |
| schema-valid artifacts | **0/40** | **40/40** | 30/40 | — | — |

Paired t-tests over the 10 (repeat, project) pairs.

## Unlinked screens is a saturated measure

0.022, 0.025 and 0.000 unlinked screens per requirement, no difference
significant. Every screen carries explicit `feature_ids` in all three
conditions, so the link is declared rather than inferred and the measure
cannot separate the methods. Reporting it as a null result is the honest use
of it; claiming an advantage on it is not supported for any condition.

Tables and tasks are where traceability actually differs.

## What each condition is best at

**B0 (one prompt).** Cheapest and fastest by a wide margin -- 7.5x fewer tokens
and 107 s faster, both decisive. It is also the only condition that produces
nothing the pipeline's own code can consume: 0 of 40 artifacts validate, each
failing on a different missing field (`technical_requirements`,
`tables[].purpose`, `color_scheme.accent`, `plan_name`). 2.10 plan tasks per
requirement trace to no requirement at all, against 0.13 for the crew. It is
not lazy -- it writes 14 screens and 33 tasks, more than either arm -- it is
unstructured.

**CREW (CrewAI).** Best at structural soundness: 40/40 schema-valid and the
lowest unlinked-table rate (0.070, significantly below B0's 0.286). The
mechanism is visible in the artifacts -- CREW components carry the optional
Pydantic fields explicitly (`"position": null, "icon": null`), which a model
does not volunteer, so `output_json` carried the schema into the prompt.

**NOCREW (no framework).** Cheapest of the two organized arms (-14% tokens,
p=0.021), highest consistency composite (0.989), zero unlinked screens, and
roughly twice the data model (11.9 tables vs 5.5). Its one failure is
categorical: 10 of 10 design artifacts miss `ui_components[].type`.

## Blind judge

CREW vs NOCREW, all 10 pairs, 20 verdicts, no failures:

| dimension | CREW | NOCREW | tie |
|---|---|---|---|
| completeness | 3 | **17** | 0 |
| correctness | 1 | **18** | 1 |
| internal consistency | 2 | **10** | 8 |
| feasibility | 6 | 8 | 6 |
| **overall** | **2** | **17** | 1 |

3 of 10 pairs flipped with presentation order. This replicates the independent
`runs_crew_vs_direct` sweep almost exactly (17-2 overall there as well), on
different runs, which makes it a reproduced result rather than one sweep's
quirk.

**Not collected:** CREW vs B0 (3 of 20 verdicts) and NOCREW vs B0 (0 of 20).
The Anthropic account ran out of credit again. Re-running `blind_judge.py` for
those two pairings completes metric 5 for the baseline.

## What this supports

The large, significant, reproducible effects are all B0 vs the organized arms:
consistency 0.69 -> 0.98, unlinked tasks per requirement 2.10 -> 0.13, schema
validity 0/40 -> 40/40. That is the case for the organization, and it is solid.

Between CREW and NOCREW the picture is a trade: the framework buys schema
conformance and a lower unlinked-table rate for 14% more tokens, while a blind
judge prefers the no-framework specifications 17-2 because they elaborate the
data model about twice as far. No metric here makes the framework necessary for
output quality.

A trend that looked like a crew advantage in both sweeps turned out to be a
volume artifact once the two were pooled; see the section on unlinked tables
below. It is not evidence for the framework.

## Scaffold Build Rate: saturated at 100%

`evaluation/sbr_harness.py` rendered each of the 30 specifications into a Node
project and ran all five checks. Every condition scored 29/29 scorable = 100%;
the one exclusion was an `npm` registry timeout, which the harness classified as
environmental itself.

| stage | pass | fail |
|---|---|---|
| render | 30 | 0 |
| npm_install | 29 | 1 (ETIMEDOUT, environmental) |
| schema_exec | 30 | 0 |
| server_start | 29 | 0 |
| frontend_build | 29 | 0 |

B0 passes every stage too -- while writing relationships as prose and leaving
55% of its plan tasks unlinked. It passes because the scaffold builder extracts
tables and columns and silently drops what it cannot parse, emitting valid DDL
with no foreign keys. **SBR therefore measures renderability, not
specification correctness**, and should not be quoted as a quality figure until
the harness reports what it dropped.

## Unlinked tables: a volume artifact, not a crew benefit

Pooling both sweeps (20 pairs) settles a trend that neither sweep could:

| measure | CREW | NOCREW | t-test | Wilcoxon |
|---|---|---|---|---|
| tables produced / run | 5.70 | **11.50** | p<0.0001 | p=0.0003 |
| tables unlinked / run | **0.40** | 1.15 | p=0.028 | p=0.027 |
| tables unlinked / requirement | **0.090** | 0.233 | p=0.042 | p=0.071 |
| **tables unlinked / tables built** | 0.128 | **0.089** | p=0.446 | **p=0.981** |
| screens unlinked / requirement | 0.013 | **0.000** | p=0.330 | p=0.317 |

The first three rows look like a crew advantage and are not one. Both arms
produce the same number of requirements (4.8), so "per requirement" divides by
an identical constant and inherits the raw count's bias: an arm that builds
half as many tables has half as many chances to leave one unlinked. The only
normalisation that controls for output volume -- unlinked as a share of tables
actually built -- shows no difference at all, and if anything favours the
no-crew arm (0.128 vs 0.089, Wilcoxon p=0.98).

So the crew does not link its tables better. It builds fewer tables. Any claim
of a traceability advantage for the framework must be reported against the
share of its own output, where there is none.

Screens are saturated on every normalisation and separate nothing.

## Caveats

* n=10 pairs. A tie is "no detectable difference at this size", not equality.
* The judge is `claude-opus-4-5`, same family as the generator -- a proxy for
  human rating, not a substitute.
* `evaluation/gold/gold_reference.json` holds the only human judgement in the
  consistency and recall metrics and has not been reviewed by the author.
* All inputs are one sentence long. The framework plausibly earns more on
  longer, constraint-bearing inputs; that is a hypothesis, not a result.
