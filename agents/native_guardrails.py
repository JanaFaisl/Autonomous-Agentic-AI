"""Condition CREWAI_NATIVE: the quality function belongs to CrewAI, not to us.

Why this exists
---------------
The CREWAI arm's quality machinery is ours. Six pieces of it:

    the agent that issues the verdict   our Quality Analyst, one of the six
    reading the verdict                 our `gate_of` / `_gate_of`
    the repair budget                   our `MAX_REPAIR_CYCLES`
    the run ceiling                     our `RUN_WALL_CLOCK_S`
    dropping unapplicable fixes         our `applicable_fixes`
    aiming the repair pass              our `targets_of`
    refusing a regressive repair        our `_refuse_regressive_repair`

So "does the framework's gate and cycle buy anything" was never a question
about CrewAI's gate and cycle -- CrewAI has no gate and no cycle in the sense
the CREWAI arm uses the words. This arm hands the whole function to the
framework and keeps none of it, so that the comparison is the one the thesis
states: the framework with its own quality mechanism, against sequenced calls
with none.

What CrewAI actually supplies, verified against the installed 1.15.47
-------------------------------------------------------------------
  * **The judging agent.** `LLMGuardrail._validate_output` builds its own
    `Agent(role="Guardrail Agent", goal="Validate the output of the task",
    backstory="You are a expert at validating the output of a task...")` and
    calls `agent.kickoff(query, response_format=LLMGuardrailResult)`. The
    query is CrewAI's, and it ends "Focus only on identifying issues -- do not
    propose corrections."
  * **The verdict.** `LLMGuardrailResult{valid: bool, feedback: str | None}`,
    consumed by `process_guardrail`. Nothing of ours reads it.
  * **The cycle.** `Task._invoke_guardrail_function` loops
    `for attempt in range(self.guardrail_max_retries + 1)` and re-validates
    after every retry. The retry prompt is `translations/en.json:55`:
    "### Previous attempt failed validation: {error} / ### Previous result:
    {task_output} / Try again, making sure to address the validation error."
  * **The budget.** `guardrail_max_retries`, whose default is 3. This arm uses
    that default rather than the 1 the withdrawn guardrails here once used,
    because 3 is the framework's own number.

Three of the six pieces have nowhere to go, and that is a finding
----------------------------------------------------------------
  * **`applicable_fixes`.** CrewAI passes `guardrail_result.error` verbatim
    into the retry context. There is no filter. Across two paid sweeps every
    refused repair began with the gate asking for a feature to be ADDED to the
    requirements, which is not a repair target, and the pilot spent its pass
    applying the dependent half: three screens orphaned and the one
    applicable fix never attempted. This arm has no protection from that.
  * **`targets_of`.** A guardrail retries ITS OWN task. "The design is wrong,
    so fix the schema" is unreachable.
  * **`_refuse_regressive_repair`.** The guardrail receives only the new
    `task_output`. It never sees the version being replaced, so "this repair
    made things worse" is not expressible.

And a fourth piece only shrinks: `max_execution_time` is per agent
(`crewai/agent/core.py:316`); there is no run-level ceiling across a Flow of
three crews, so `RUN_WALL_CLOCK_S` has no equivalent.

The criterion is the single-artifact projection, and it must be
---------------------------------------------------------------
`LLMGuardrail.__call__` receives one `TaskOutput`. Our Quality Analyst reads
three artifacts together -- `build_quality_prompt(req, design, db)` -- so the
criteria below are what is left of that standard when only one artifact is
visible. Dropped, because they cannot be written for a single artifact:

    an affordance the schema cannot store      design x database_schema
    a screen for every requirement id          design x requirements
    a plan task for every screen               cycle_plan x design
    a foreign key that resolves                database_schema, internal, but
                                               the gate judged it against the
                                               requirements' entities

The first of those is `unbacked_affordances`, which is the defect class the
study's section 2 reports. So this arm's quality mechanism is structurally
blind to the measure the comparison runs on, and no prompt can fix that: the
other artifacts are not in the function's arguments.

Why the strings are not passed as strings
-----------------------------------------
`Task.ensure_guardrail_is_callable` raises `ValueError("Agent is required to
use LLMGuardrail")` when `task.agent is None` (`crewai/task.py:427`). The full
arm deliberately leaves `task.agent` unset so the hierarchical manager owns
delegation -- pinning it is what caused self-delegation and burned 136 calls
on two artifacts. So a bare string guardrail cannot be used with
`Process.hierarchical` as this project configures it, which is itself worth
recording.

`native_guardrail` therefore constructs CrewAI's own `LLMGuardrail` with the
llm the task's agent would have supplied anyway, and hands it over as the
callable. Every part that judges, decides and retries is CrewAI's; the only
thing passed in is the model handle, which `LLMGuardrail` would have read from
`self.agent.llm`.

One caveat that belongs in the write-up: a callable guardrail cannot be
JSON-serialized and `serialize_guardrail_for_json` drops it on checkpoint with
a warning. This arm is a single kickoff with no `@persist`, so nothing is
checkpointed; an arm that persisted state would silently lose its guardrails
on restore.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

#: CrewAI's own default (`Task.guardrail_max_retries`), used as the framework's
#: repair budget. Deliberately not the 1 that `crew_pipeline`'s withdrawn
#: guardrails used: that 1 existed to match a single re-run on the direct path,
#: and this arm is not matching anything.
CREWAI_GUARDRAIL_MAX_RETRIES = 3

#: Artifact key -> the criterion CrewAI's Guardrail Agent is asked to apply.
#: Each is judged against that task's output alone, because that is all the
#: function receives. Written as a standard to meet rather than as a defect to
#: hunt, which is the form `LLMGuardrail`'s prompt expects ("Ensure the
#: following task result complies with the given guardrail").
#:
#: **Every field a criterion names is written in backticks and must exist in
#: the Pydantic model `output_json` enforces for that task.** That rule was
#: bought with a lost run, and the cost is recorded in MEASURES.md under
#: "Condition CREWAI_NATIVE". The first version of the `cycle_plan` criterion
#: asked for "an id, a description, an owner role and an estimate".
#: `CycleTaskModel` has `id`, `title`, `assigned_agent` and `estimate` -- and
#: no `description` at all. So the guardrail demanded a field the enforced
#: schema forbids, the agent could not satisfy it however many times it tried,
#: three retries burned and the run died at the fourth task with three of six
#: artifacts delivered. `tests/test_crewai_native.py` now checks every
#: backticked name against the model, so that deadlock cannot be rebuilt.
GUARDRAIL_DESCRIPTIONS: Dict[str, str] = {
    "requirements": (
        "The result must be a complete requirements specification. Every entry "
        "of `features` carries an `id`, a `name`, a `description`, "
        "`user_stories` and `acceptance_criteria`. No field is a placeholder, "
        "a TODO or an empty string, and no entry of `acceptance_criteria` is a "
        "vague quality wish such as 'the app should be user-friendly' instead "
        "of a checkable condition."
    ),
    "database_schema": (
        "The result must be a complete database schema. Every entry of "
        "`tables` carries a `name`, a `purpose` and at least one entry in "
        "`columns`; every column carries a `name` and a `type`; exactly one "
        "column per table has `pk` true. Every entry of `relationships` names "
        "`to_table`, the foreign key column `fk` and the column `ref` it "
        "points at, and both of those columns exist in this schema."
    ),
    "design": (
        "The result must be a complete UI design. Every entry of `screens` "
        "carries a `name`, a `purpose`, the `feature_ids` it implements and "
        "its `key_components`; every component carries a `ref`, a `name`, a "
        "`styling` description and an `interaction`. No screen's "
        "`key_components` is empty, and no screen is unreachable: some other "
        "screen's `interaction`, or `navigation`, leads to it."
    ),
    "cycle_plan": (
        "The result must be a complete development plan. Every entry of "
        "`tasks` carries an `id`, a `title`, an `assigned_agent`, a `priority` "
        "and an `estimate`, and `risks` names concrete risks rather than "
        "generic ones."
    ),
    "quality_report": (
        "The result must be a complete quality report: `artifact_reviewed` "
        "names what was reviewed, `checklist` carries a result per item, every "
        "entry of `issues` carries a `severity`, an `item` and a `message`, "
        "and every entry of `required_fixes` names what to change and where."
    ),
    "support_package": (
        "The result must be a complete support package: `app_documentation` "
        "says how to run and operate what was delivered and what to do when "
        "it fails, `baseline_artifacts` records what was delivered, and "
        "`glossary` defines the terms it uses. No section is left as a "
        "placeholder."
    ),
}


def native_guardrail(key: str, llm: Any) -> Optional[Any]:
    """CrewAI's `LLMGuardrail` for this artifact, or None if unavailable.

    Returns the framework's own object: its Guardrail Agent, its prompt, its
    `LLMGuardrailResult` schema. The llm is the handle the task's agent would
    have given it (`crewai/task.py:435`), supplied here only because a bare
    string guardrail requires `task.agent`, which the hierarchical arm cannot
    set. See the module docstring.

    None when there is no criterion for the key, no llm, or CrewAI is absent,
    so a caller can attach the result unconditionally.
    """
    description = GUARDRAIL_DESCRIPTIONS.get(key)
    if not description or llm is None:
        return None
    try:
        from crewai.tasks.llm_guardrail import LLMGuardrail
    except Exception:  # noqa: BLE001 -- the direct arms run without crewai
        return None
    try:
        return LLMGuardrail(description=description, llm=llm)
    except Exception:  # noqa: BLE001 -- never cost a run for a checker
        return None
