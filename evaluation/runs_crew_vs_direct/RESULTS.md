# Crew vs. no crew — fair paired comparison

Same six agents, same prompts, same call order, same renderer, same model
(`claude-sonnet-4-5`, T=0.2, `max_tokens` 16000, read timeout 600 s on both
paths). 5 projects x 2 repeats x 2 conditions = 20 runs, both arms run back to
back in one process against the same project, pair order alternated. All 20
completed; all 20 confirmed they took the intended path (`path=ok`).

What still differs between the arms, as a bundle the agents do not separate:
CrewAI itself, the `role`/`goal`/`backstory` framing, and `output_json`
Pydantic enforcement.

## The five metrics

| metric | CREW | NOCREW | paired t | p | verdict |
|---|---|---|---|---|---|
| 1. completion (PCR) | 1.00 | 1.00 | — | — | tie |
| 1. latency (s) | 265.7 | 279.5 | −1.32 | 0.219 | tie |
| 2. total tokens | 88,503 | **74,796** | 7.28 | **0.0004** | no crew, −15.5% |
| 2. input tokens | 69,175 | **54,991** | 9.18 | **<0.001** | no crew, −20.5% |
| 2. output tokens | 19,328 | 19,805 | −0.91 | 0.387 | tie |
| 2. API calls | 6.0 | 6.0 | — | — | tie |
| 3. consistency composite | 0.982 | 0.985 | −0.69 | 0.510 | tie |
| 4. gold recall (required) | 1.000 | 1.000 | — | — | tie |
| 5. blind judge, overall | 2 | **17** | — | — | no crew (1 tie, 10 pairs) |

Cost is reported as the crew's premium: +18.3% total and +25.8% input tokens
over the no-crew arm, every project in the same direction (+9.3% to +29.3%).

## What the crew does buy: schema conformance

Validating every artifact against the Pydantic models the crew enforces:

| | requirements | database_schema | design | cycle_plan |
|---|---|---|---|---|
| CREW | 10/10 valid | 10/10 | **10/10** | 10/10 |
| NOCREW | 10/10 valid | 10/10 | **0/10** | 10/10 |

All ten no-crew design artifacts fail on the same field: `ui_components[].type`
is missing. This is the only effect of `output_json` that survived a fair
comparison, and it is narrow — `ui/main_ui.py:2055` reads that field as
`comp.get('type', '—')`, and `ui/prototype_render.py` rendered all 20 runs'
designs without error (no-crew prototypes were in fact slightly larger, 8.4
screens on average against 7.9).

## Why the blind judge preferred no crew

The judge's stated reasons are almost all about one thing, and it is
measurable:

| project | CREW tables | NOCREW tables |
|---|---|---|
| flower delivery | 8.0 | 16.0 |
| simple task manager | 2.0 | 2.0 |
| hospital booking | 6.0 | 12.0 |
| student notes | 7.0 | 11.0 |
| inventory | 6.5 | 14.5 |
| **mean** | **5.9** | **11.1** (t=−4.99, p=0.0007) |

The no-crew arm elaborates the data model about twice as far on the four
non-trivial projects and matches exactly on the trivial one, so this is
elaboration that scales with the input rather than indiscriminate inflation.
Feature counts are identical (4.8 both arms) and user roles nearly so (2.9 vs
3.2, p=0.081), so the difference is specific to the schema.

Whether 16 tables is *better* than 8 for an MVP flower-delivery app is a
judgement the LLM judge made and a human reviewer may not share; the
deterministic metrics (3 and 4) saw no difference at all. The honest statement
is that no metric favoured the crew on output, and one favoured its absence.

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

## Caveats a reader is owed

* **All 10 pairs judged, 20 verdicts, no API failures** (re-run 23 Nov after
  the account was topped up; the first attempt stopped at 8 pairs on an
  out-of-credit error). Per dimension, pooling both orders: completeness 17-3,
  correctness 17-1, internal consistency 10-3, feasibility 8-3, all for the
  no-crew arm.
* **3 of 10 pairs flipped with presentation order**, so the judge is not free of
  position bias. Pooling both orders is what makes 17-2 meaningful.
* The judge is `claude-opus-4-5`, the same family as the generator. It is a
  cheap proxy for human rating, not a substitute.
* `evaluation/gold/gold_reference.json` encodes the only human judgement in
  metrics 3 and 4 and has not yet been reviewed by the author.
* n=10 pairs. The ties are "no detectable difference at this sample size", not
  "proved equal".

## What this means for the architecture claim

The crew cannot be justified by output quality on these inputs: it costs about
a fifth more input tokens for specifications no deterministic metric separates
and a blind judge liked less. What it does deliver is schema-valid output on
the one artifact whose schema the prompt does not fully pin down, plus the
per-stage structure that makes the pipeline observable and extensible. That is
an engineering argument, and the paper should make it as one rather than as a
quality claim.

## Round 1 is parked, and says something of its own

`evaluation/runs_crew_v1_unfair_prompt/` holds an earlier 20-run sweep that is
not a fair comparison: the direct path waited 90 s against the crew's 600 s and
the Design agent's direct fallback sent its own compact prompt ordering
"screens: exactly 4 items" with no JSON field names. Under those conditions the
crew appeared to win on completion (1.00 vs 0.80), screens (7.3 vs 4.0) and
traceability (`req_has_screen` 1.00 vs 0.68). Every one of those advantages
disappeared when the prompt and the timeout were equalised. It is kept as
evidence that the pipeline's fallback path is a degraded path, not an
equivalent one.
