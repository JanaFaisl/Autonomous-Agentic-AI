# CREW vs NOCREW — isolating the framework

20 runs, 10 paired, all completed. 5 projects x 2 repeats x 2 arms, both arms
run back to back in one process against the same project, starting arm rotated.
`claude-sonnet-4-6`, temperature 0.2, `max_tokens` 16000, read timeout 600 s on
both paths. No CREW run degraded to the direct path (`fallbacks` empty,
`path=ok` throughout), so CREW really exercised the framework.

## What the two arms are

| arm | framework | role framing | schema enforcement |
|---|---|---|---|
| **CREW** | CrewAI | `Agent(role/goal/backstory)` | `output_json` Pydantic |
| **NOCREW** | none | the API's `system` field | forced tool call, `input_schema` |

This is the comparison the earlier CREW/ANTHROPIC contrast could not make. That
one removed three things at once, so a tie could not say which mattered. Here
the role text is lifted verbatim from the same `role_spec` dict that builds
`Agent(**kwargs)`, and the tool's `input_schema` is generated from the same
Pydantic model `output_json` uses. **Only the framework differs.**

## Cost and time: five measures, all against the framework

| measure | CREW | NOCREW | diff | p |
|---|---|---|---|---|
| total tokens | 102,856 | **85,190** | **+20.7%** | **0.005** |
| input tokens | 79,042 | **64,689** | +22.2% | **0.003** |
| output tokens | 23,814 | **20,501** | +16.2% | **0.014** |
| API calls | 6.5 | **6.0** | +0.5 | **0.015** |
| latency (s) | 340.1 | **304.7** | +35.4 | **0.015** |

The half-call is not noise: three CREW runs took 7 calls, meaning the bounded
schema-repair loop fired. Every NOCREW run took exactly 6.

## Quality: tie on everything

| measure | CREW | NOCREW |
|---|---|---|
| **schema-valid artifacts** | **40/40** | **40/40** |
| completion (PCR) | 10/10 | 10/10 |
| gold recall (required) | 1.000 | 1.000 |
| consistency composite (see below) | 0.972 | 0.969 (p=0.627) |
| unlinked screens / tables / tasks | ~0 | ~0 |
| WCAG AA contrast pass rate | 76.7% | 71.7% |

**The framework's one previously measured advantage is gone.** The bare arm
failed schema validation on 10 of 10 design artifacts; adding the role framing
and a forced schema tool brings the no-framework path to 40/40, matching CREW.

## A measurement artifact, caught before it was reported as a result

The composite first came out CREW 0.9424 against NOCREW 0.9725 (p=0.029), with
`fk_integrity` at 0.707 for CREW. That reads as "the framework emits broken
foreign keys". It does not. A CREW relationship looks like:

```json
{ "to_table": "notes", "fk": "notes.user_id", "ref": "users.id" }
```

declared inside the `users` table. The relationship is correct -- `users` has
many `notes` via `notes.user_id` referencing `users.id` -- but the names are
table-qualified, while the checker expects a bare column of the declaring table
and a bare column of the target. Two of its three conditions fail, giving 0.333.

**76 of CREW's 152 relationships (50%) use qualified names; 0 of NOCREW's 135
do.** Excluding that one sub-score: **CREW 0.9719, NOCREW 0.9691, p=0.627** --
a tie. The entire consistency difference was a naming convention.

`DBRelationshipModel` constrains neither form, so both validate. The checker
should accept `table.column` as well as `column`.

## Blind judge: 18-2 for NOCREW, and why that is a breadth preference

10 pairs, 20 verdicts, no API failures, judge `claude-opus-4-6`.

| dimension | CREW | NOCREW | tie |
|---|---|---|---|
| completeness | 1 | **19** | 0 |
| correctness | 1 | **19** | 0 |
| internal consistency | 7 | **12** | 1 |
| feasibility | **8** | 5 | 7 |
| **overall** | **2** | **18** | 0 |

2 of 10 pairs flipped with presentation order.

Every stated reason is about having *more*: extra screens, extra tables, extra
fields. That is measurable:

| artifact | CREW | NOCREW | diff | p |
|---|---|---|---|---|
| screens | 7.7 | **10.7** | +39.0% | **<0.0001** |
| tasks | 13.7 | **16.8** | +22.6% | **0.020** |
| tables | 7.9 | 9.2 | +16.5% | 0.051 |
| ui_components | 9.6 | 9.4 | −2.1% | 0.591 |

So the judge's 18-2 restates one fact: the no-framework arm elaborates about a
third further. Note the one dimension that went the other way -- **feasibility,
8-5 for CREW** -- which is the same fact read as a cost. Whether 10.7 screens
beats 7.7 for an MVP is a judgement a human reviewer may not share, and no
deterministic measure separated the two arms.

## Verdict

**The framework is replaceable on these inputs.** Identical schema validity,
completion, recall, traceability and consistency, for 20.7% fewer tokens and
35 s less latency, plus the 121 transitive packages, 60k lines of library code
and ~141 lines of adapter code that CrewAI brings and this arm does not.

The price is about fifteen lines per agent: move the role text into `system`,
and force a tool whose `input_schema` is the agent's existing Pydantic model.

## Caveats

* n=10 pairs. A tie is "no detectable difference at this size", not equality.
* **The mechanism is model-bound.** Forced `tool_choice` is refused by
  `claude-sonnet-5-5` ("type 'tool' and 'any' are not supported for this
  model"), while the API's own `output_config.format` cannot carry this
  pipeline's Design schema ("too many optional parameters (36)"; marking every
  property required trades that for "too many parameters with union types
  (29)"). Neither mechanism covers both model families, so NOCREW's
  implementation follows the model.
* NOCREW is held to a *stricter* contract: its schema sets
  `additionalProperties: false` on every object, which `output_json` does not.
  The asymmetry favours CREW, and it is reported rather than hidden.
* The judge is the same model family as the generator -- a proxy for human
  rating, not a substitute.
* Quality and Support agents do not retry on network errors, unlike
  Requirements. Two runs were lost to transient TLS failures and re-run rather
  than counted; unifying retry across the six agents would remove that source
  of spurious incompleteness.
