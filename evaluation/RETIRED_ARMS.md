# Retired arms, 2026-12-14

Everything the repository can still run that is **not** one of the three in
`ARMS.md`. They are here so the main comparison reads as three arms and not as
eleven.

**Retired is not deleted, and the distinction is the point of this file.**

* The code stays. Every arm below runs on an explicit
  `--arms <NAME>`; only `DEFAULT_CONDITIONS` changed.
* The stored runs stay -- 280 project directories, 27 MB under `evaluation/`,
  every one of them paid for and none of them reproducible without paying
  again.
* The findings stay. Several of the limits and withdrawals recorded in
  MEASURES.md are *supported by these arms' data*, so deleting them would turn
  recorded conclusions into assertions. The "still load-bearing for" column is
  the list of what would break.
* The condition name is also the stored directory name
  (`evaluation/runs/<condition>/project_<id>/`), so none of these labels is
  renamed even when a better word exists.

---

## Apparatus: the two that defend the treatment's legitimacy

These are not partial arms. They exist to answer the two standing objections to
CREWAI, they are built and tested, and neither has a sample size that could
change a conclusion. **Keep them cited in the paper's apparatus section.**

### CREWAI_NATIVE -- "your gate is not CrewAI's gate"

Hands the whole quality function to the framework and keeps none of it:
CrewAI's own `LLMGuardrail` builds its own `Agent(role="Guardrail Agent", ...)`
and returns its own `LLMGuardrailResult{valid, feedback}`; the cycle is
`Task._invoke_guardrail_function` looping `guardrail_max_retries + 1`; the
budget is the framework's default of 3. Three of the seven roles our machinery
plays have no CrewAI equivalent and are simply gone.

*Data:* project 2 only. One pilot lost at $1.05, one corrected run that
completed for 29% more calls with an identical artifact. **Apparatus, not a
quality claim.**

### CREWAI_MAX -- "you did not apply everything"

`agents/native_maximal.FEATURE_INVENTORY`, 78 rows, each with a file and line
in crewai 1.15.47: 53 ON, 13 EXCLUSIVE, 4 DEPRECATED, 7 WITHHELD, 1 INERT.
Eleven of the 25 exclusions are CrewAI's own and fourteen are ours.

Two things it establishes for free: **"apply everything" is not a
configuration the framework admits**, and it is **not a superset of CREWAI** --
`Flow` and a single hierarchical `Crew` are two topologies, so this arm has
every feature and no Flow while CREWAI has the Flow and fewer features. The
strictly complete arm (Flow + maximal crews + native guardrails) is two keyword
arguments away, `UnifiedCrewPipeline` already accepting both, and was not built
because n <= 5 caps the sign test at p = 0.0625 and the cost ceiling is
unknown.

*Data:* **never run.** Its value is six free findings about the framework.

---

## Partial framework arms

| arm | what it exercises | why it is not the treatment | still load-bearing for |
|---|---|---|---|
| **CREW** | the agent layer, one private one-agent crew per agent, `allow_delegation=False` | no agent can reach another, so it is framework machinery without agency; presenting it as "CrewAI" is a strawman | the strongest answer to "try another framework": machinery without agency was asked three times and answered the same, free |
| **CREW_FULL** | the agent layer in full -- hierarchical, manager, delegation, tools, `reasoning`, `cache` | no orchestration layer, memory deliberately off | the delegation-shape finding at `crew.py:1866`, and ~4x CREW's cost |
| **B3** | CrewAI owning the sequencing only: one crew, six context-chained tasks, one kickoff, `Process.sequential` | the minimum legitimate shape, not the full one | the B2/B3 contrast, which is what first showed that comparing two wirings of one crew cannot show what the crew contributes |
| **FLOW / FLOW_CYCLES** | `Flow` with `llm.call` steps -- imports `LLM` and `Flow` and **no `Agent`, `Task` or `Crew` at all** | not a multi-agent application; a state machine over an LLM | the proof that the old arms do not add up: FLOW was never "more framework" than CREW, it was a thinner, different slice |

## Baselines and controls superseded by NOCREW_CYCLES

| arm | what it is | why it is not the control | still load-bearing for |
|---|---|---|---|
| **NOCREW** | matched pipeline, no gate and no repair | differs from CREWAI by two variables, not one | **the B0 anchor in `ARMS.md` is measured against this arm**, so it is cited there directly |
| **ANTHROPIC** | the Messages API alone -- no framework, no role framing, no schema enforcement | CREW/ANTHROPIC differs three ways at once | why a CREW/ANTHROPIC tie attributes nothing, which is the reason `core/direct_mode.py` exists |
| **B2** | the bare pipeline: six agents and nothing else, both `direct_mode` switches off | a CREWAI/B2 difference bundles four variables | measured, it does not even favour the framework: CREWAI 0.9670 against B2 0.9798, 0 up and 3 down, p = 0.20 -- which is the evidence that the bundled contrast is not merely unattributable but misleading |
| **B1** | the bare pipeline with the Quality agent removed | an ablation of B2, not a control for CREWAI | the one question "does the Quality agent add anything" |

---

## Naming, for the prose

Retiring an arm does not retire the obligation to call it what it is.

| arm | never write | write |
|---|---|---|
| CREW | "we applied CrewAI" | framework machinery without agency |
| FLOW | "a multi-agent system" | orchestration with no agents |
| B2 | "the full system" or "multi-agent" | the bare pipeline -- **six prompts**: with `ROLE_FRAMING` off, five of its six requests carry no `system` field at all, so "agent" there is a property of our Python classes and not of anything the model is told |
| CREWAI_MAX | "contains CREWAI and more" | a second topology, never run |

By Xia, Deng, Dunn and Zhang's definition (arXiv:2407.01489, FSE 2025), a
design that "does not allow LLMs to autonomously decide future actions or
operate with any complex tools" is **agentless** -- which is every direct arm
here, B2, NOCREW and NOCREW_CYCLES alike. The word names the family, not one
arm, and it is the literature's term for our side of the comparison.
