"""Condition CREWAI_MAX: every CrewAI feature that can be on at once, is on.

Why this exists
---------------
`CREWAI_NATIVE` hands CrewAI the quality function and keeps the rest. Asked
which features it leaves unused, the answer was a list; asked to leave nothing
unused, this module is the answer. It turns on every capability the installed
framework exposes that can coexist with the others, and -- just as
importantly -- it records, with a source citation each, the ones that **cannot**
be on, because a framework whose documented features contradict each other is
a finding and not an omission.

Read `FEATURE_INVENTORY` below as the result. Four verdicts appear in it:

    ON          applied by this arm
    EXCLUSIVE   the framework itself forbids it alongside something else on
    DEPRECATED  present, but a no-op or superseded; applying it adds a warning
    WITHHELD    would send this project's data to a third party, or needs a
                human at a terminal; neither belongs in an unattended,
                pre-registered, costed run

Nothing here is a judgement about whether a feature is good. The arm is a
maximal-configuration probe: if the framework's full surface helps, this is
where it shows, and if it does not, this is the arm that says so.

What is ON, and where each one comes from
-----------------------------------------
Crew: `process=hierarchical`, `manager_agent`, `memory`, `embedder`, `cache`,
`planning` + `planning_llm`, `knowledge_sources`, `skills`, `artifacts`,
`function_calling_llm`, `max_rpm`, `output_log_file`, `tool_failure_policy`,
`checkpoint`, `stream`, `before_kickoff_callbacks`, `after_kickoff_callbacks`,
`step_callback`, `task_callback`.

Agent: `planning_config` (the successor to `reasoning`), `max_reasoning_attempts`,
`respect_context_window`, `tools`, `knowledge_sources`, `skills`, `memory`,
`embedder`, `multimodal`, `artifacts`, `inject_date` + `date_format`,
`use_system_prompt`, `cache`, `function_calling_llm`, `max_retry_limit`,
`max_rpm`, `max_tokens`, `tool_failure_policy`, `guardrail` +
`guardrail_max_retries`, `step_callback`.

Task: `output_json`, `response_model`, `guardrail` + `guardrail_max_retries`,
`context`, `async_execution` (where the dependency graph permits),
`callback`, `output_file` + `create_directory`, `tools`, `prompt_context`,
`artifact`, plus one `ConditionalTask`.

Process-wide: `crewai.hooks` before/after LLM and before/after tool
interception, registered only for the duration of one run.

Three consequences that have to be said out loud
------------------------------------------------
1. **Per-task accounting stops being exact.** `async_execution` runs two tasks
   at once, and `crew_pipeline`'s per-task latency and token figures are
   differences between consecutive `task_callback` firings. Two tasks in
   flight share one window. The run totals stay exact; `usage_per_task` for
   the two async tasks does not, and the arm reports that rather than
   pretending otherwise (`ASYNC_TASKS` names them, and the runner records
   `per_task_attribution: "degraded"`).

2. **Two judges are set and only one of them ever runs.** `agent.guardrail`
   and `task.guardrail` are separate fields and both are applied, so the
   framework's full surface is covered. Only the task's one is consulted on
   the path a Crew takes. Read `AGENT_GUARDRAIL_IS_INERT` below: the agent
   field is read exclusively inside `Agent._finalize_kickoff`, which only
   `Agent.kickoff()` reaches, and a Crew runs `Task` -> `agent.execute_task`
   -> `_finalize_task_execution`, which names no guardrail at all. This was
   written here first as "the most expensive thing in here" and it is not:
   it costs nothing, because it never fires. The correction came out of
   costing the arm, and the estimate is in `evaluation/MEASURES.md`.

3. **The checkpoint this arm writes cannot rebuild this arm.** A callable
   guardrail is dropped on serialization with a `UserWarning`
   (`utilities/guardrail.py:23`), so the checkpoint is written without the
   guardrails that define the arm. Enabling `checkpoint` is still honest --
   the live run keeps them -- but a restore is a different configuration, and
   `test_the_checkpoint_cannot_rebuild_this_arm` pins it.

The global-state hazard, and why there is a context manager
-----------------------------------------------------------
`crewai.hooks` registers into process-global registries
(`register_before_llm_call_hook` and friends). A sweep runs several arms in
one process, so a hook left registered would reach `CREWAI`, `CREW_FULL` and
`B3` and quietly make them different arms. `maximal_hooks()` is therefore a
context manager that unregisters in a `finally`, and
`test_the_hooks_do_not_outlive_the_run` fails if that ever stops being true.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Tuple

#: Tasks run concurrently by `async_execution`.
#:
#: Derived from the dependency graph in `crew_pipeline._task_specs`, not
#: chosen: `cycle_plan` reads [requirements, design] and `quality_report`
#: reads [requirements, database_schema, design]. Neither reads the other, so
#: they are the only pair in the chain that can overlap. `support_package`
#: reads both and is synchronous, which also satisfies
#: `Crew.validate_end_with_at_most_one_async_task` (`crew.py:798`).
ASYNC_TASKS: Tuple[str, ...] = ("cycle_plan", "quality_report")

#: The one task built as a `ConditionalTask`.
#:
#: `check_conditional_skip` evaluates the condition against `task_outputs[-1]`
#: (`crews/utils.py:199`) -- the immediately preceding output, not a declared
#: dependency -- so the only place a conditional is meaningful here is the last
#: task, whose predecessor is the quality report. `validate_first_task`
#: forbids the first task being conditional and
#: `validate_must_have_non_conditional_task` forbids all of them being
#: conditional, so one, last, is both the maximum and the only sensible place.
CONDITIONAL_TASK: str = "support_package"

#: CrewAI's own default for both guardrail fields.
GUARDRAIL_MAX_RETRIES: int = 3

#: Ceilings for the framework's own machinery. Chosen the way every other
#: ceiling in this project is: large enough not to bind in a normal run, small
#: enough that a runaway is bounded. `core/constants.py` records the ordering
#: the agent and run ceilings have to satisfy; these sit under them.
PLANNING_MAX_STEPS: int = 12
PLANNING_MAX_ATTEMPTS: int = 2
PLANNING_MAX_REPLANS: int = 1
AGENT_MAX_REASONING_ATTEMPTS: int = 2
AGENT_MAX_RETRY_LIMIT: int = 2
#: Requests per minute, crew-wide. CrewAI's own RPM controller, which no other
#: arm in this project switches on.
MAX_RPM: int = 60


# ---------------------------------------------------------------------------
# The inventory. This is the deliverable as much as the code is.
# ---------------------------------------------------------------------------

#: feature -> (verdict, where it is decided, what the verdict means here)
#:
#: Every EXCLUSIVE, DEPRECATED and WITHHELD row carries a file and line in the
#: installed crewai, so a version bump that changes one fails a free test
#: instead of being discovered in a paid run.
FEATURE_INVENTORY: Dict[str, Tuple[str, str, str]] = {
    # ---------------- Crew ----------------
    "process=hierarchical": ("ON", "crew.py:1541", "the manager owns delegation"),
    "manager_agent": ("ON", "crew.py:739", "ours, with the framework's own i18n prompt and our ceilings"),
    "memory": ("ON", "crew.py", "short-term, long-term and entity memory"),
    "embedder": ("ON", "core/constants.MEMORY_EMBEDDER", "onnx, which is why crewai[chromadb] is declared"),
    "cache": ("ON", "crew.py:670", "tool-result cache, shared with every agent"),
    "planning": ("ON", "crew.py + planning_handler.py", "on, and blind: see PLANNING_IS_BLIND below"),
    "planning_llm": ("ON", "crew.py", "the same model, pinned rather than defaulted"),
    "knowledge_sources": ("ON", "crew.py:719", "a StringKnowledgeSource per artifact contract"),
    "skills": ("ON", "skills/loader.py:154", "inline SKILL.md documents, progressive disclosure"),
    "artifacts": ("ON", "crew.py:1717", "CrewAI's own SaveArtifactTool, beside our publish()"),
    "function_calling_llm": ("DEPRECATED", "agent/core.py:500",
                             "applied, and the framework warns on read: 'function_calling_llm is deprecated and "
                             "will be removed in a future release'. Also the only Crew LLM field typed on the "
                             "concrete LLM rather than BaseLLM, so it takes the model string; see model_string()"),
    "max_rpm": ("ON", "crew.py:763", "the framework's RPM controller"),
    "output_log_file": ("ON", "crew.py:1917", "the framework's own execution log"),
    "tool_failure_policy": ("ON", "tools/tool_failure.py:60", "WARN: record and emit, which is the feature; RAISE would lose runs"),
    "checkpoint": ("ON", "state/checkpoint_config.py", "written per task_completed, and lossy: see the module docstring"),
    "stream": ("ON", "crew.py:1032", "kickoff returns a CrewStreamingOutput, drained by drain_stream()"),
    "before_kickoff_callbacks": ("ON", "crews/utils.py:302", "inputs in, inputs out"),
    "after_kickoff_callbacks": ("ON", "crew.py:1079", "CrewOutput in, CrewOutput out"),
    "step_callback": ("ON", "crew.py:305", "every agent step, crew-wide"),
    "task_callback": ("ON", "crew.py", "already used by every crew arm, for per-task measurement"),
    "hooks.before_llm_call": ("ON", "hooks/llm_hooks.py", "registered for one run only"),
    "hooks.after_llm_call": ("ON", "hooks/llm_hooks.py", "registered for one run only"),
    "hooks.before_tool_call": ("ON", "hooks/tool_hooks.py", "registered for one run only"),
    "hooks.after_tool_call": ("ON", "hooks/tool_hooks.py", "registered for one run only"),

    # ---------------- Agent ----------------
    "planning_config": ("ON", "agent/planning_config.py", "reasoning_effort=high, observe_steps=True: the fullest form"),
    "max_reasoning_attempts": ("ON", "agent/core.py:405", "bounded, because unbounded is the default"),
    "respect_context_window": ("ON", "agent/core.py", "already on in the full arm"),
    "tools": ("ON", "agents/crew_tools.py", "our five checkers; CrewAI has no domain tools to offer"),
    "agent.knowledge_sources": ("ON", "agent/core.py", "the same contract, per agent"),
    "agent.skills": ("ON", "agent/core.py:697", "set_skills, per agent"),
    "agent.memory": ("ON", "agent/core.py", "agent-scoped memory on top of the crew's"),
    "agent.embedder": ("ON", "agent/core.py", "the same embedder"),
    "multimodal": ("ON", "crew.py:1701", "adds AddImageTool; our artifacts are JSON, so it is capacity rather than use"),
    "inject_date": ("ON", "agent/core.py", "the run's date in the prompt"),
    "use_system_prompt": ("ON", "agent/core.py", "the framework's system/user split rather than one blob"),
    "agent.cache": ("ON", "agent/core.py", "on by default; set explicitly so it is visible"),
    "max_retry_limit": ("ON", "agent/core.py", "the executor's own retry budget"),
    "agent.max_rpm": ("ON", "agent/core.py", "per agent, under the crew's"),
    "max_tokens": ("ON", "agent/core.py", "the framework's field, matching the LLM's"),
    "agent.tool_failure_policy": ("ON", "tools/tool_failure.py", "the same policy, per agent"),
    "agent.guardrail": ("INERT", "agent/core.py:2212 (_guard_kickoff_output)",
                        "a SECOND LLMGuardrail is built and attached to every agent, and CrewAI never consults it "
                        "on the path a Crew takes: the field is read only inside `Agent._finalize_kickoff`, which "
                        "only the standalone `Agent.kickoff()` reaches. See AGENT_GUARDRAIL_IS_INERT"),
    "agent.step_callback": ("ON", "agent/core.py", "per agent, beside the crew's"),

    # ---------------- Task ----------------
    "output_json": ("ON", "task.py:1370", "the enforced schema, as in every crew arm"),
    "response_model": ("ON", "agent/core.py:1476", "native structured output; reads `response_model or output_pydantic or output_json`, so the same model"),
    "task.guardrail": ("ON", "task.py:1529", "CrewAI's LLMGuardrail, as in CREWAI_NATIVE"),
    "guardrail_max_retries": ("ON", "task.py:303", "the framework's default, 3"),
    "context": ("ON", "crew.py:1905", "the declared dependency list"),
    "async_execution": ("ON", "crew.py:1629", "cycle_plan and quality_report: see ASYNC_TASKS"),
    "task.callback": ("ON", "task.py", "per task, beside the crew-level task_callback"),
    "output_file": ("ON", "task.py:578",
                    "the framework writes each artifact itself, but only under the working directory: an absolute "
                    "path has its leading '/' stripped silently and '..' is rejected. See OUTPUT_FILE_DIR"),
    "create_directory": ("ON", "task.py", "with output_file"),
    "task.tools": ("ON", "task.py", "the task-scoped tool list"),
    "prompt_context": ("ON", "task.py", "extra context the framework splices in"),
    "task.artifact": ("ON", "artifacts.py", "saved into CrewAI's artifact store"),
    "ConditionalTask": ("ON", "tasks/conditional_task.py", "one, last: see CONDITIONAL_TASK. The condition is ours, because the framework ships none"),

    # ---------------- Cannot be on ----------------
    "output_pydantic": ("EXCLUSIVE", "task.py:639",
                        "`check_output` raises 'Only one output type can be set, either output_pydantic or output_json'. "
                        "output_json is kept, because it is what every stored crew arm uses"),
    "markdown": ("EXCLUSIVE", "task.py:1110",
                 "injects 'Your final answer MUST be formatted in Markdown syntax' and '```language for code blocks' "
                 "into the prompt, which contradicts output_json and the arm's own 'no markdown fences' rule. "
                 "Two of the framework's own features pulling the output in opposite directions"),
    "human_input": ("WITHHELD", "task.py:257",
                    "a human reviews each answer at the terminal. An unattended, pre-registered, costed run has nobody there"),
    "crew.train()": ("EXCLUSIVE", "crew.py:949",
                     "`_setup_for_training` sets `task.human_input = True` on every task AND "
                     "`agent.allow_delegation = False` on every agent, so training both needs a human and "
                     "dismantles the hierarchical arm it would be training"),
    "crew.test()": ("EXCLUSIVE", "crew.py:2362",
                    "a different entry point: it runs the crew n_iterations times and scores it with eval_llm, "
                    "returning no artifacts. Wired as `crew_test_command()` rather than as the run path, "
                    "and it costs n full runs"),
    "crew.chat()": ("EXCLUSIVE", "crew.py (chat_llm)",
                    "an interactive REPL over a finished crew. No run path, and no human in this one"),
    "Flow / @persist / @router": ("EXCLUSIVE", "flow/",
                                  "a Flow of several crews and one hierarchical Crew are two topologies, not two "
                                  "features. The project already measures the Flow form (CREWAI, via OrgFlowPipeline) "
                                  "and this arm measures the single-crew form. And @router still has nothing of the "
                                  "framework's to route on: CrewAI exposes no quality verdict, which is the same "
                                  "finding CREWAI_NATIVE reached from the other side"),
    "allow_code_execution": ("DEPRECATED", "agent/core.py:1607",
                             "`get_code_execution_tools()` returns [] and warns 'CodeInterpreterTool is no longer "
                             "available'. Setting it adds a DeprecationWarning and no capability"),
    "reasoning": ("DEPRECATED", "agent/core.py:517",
                  "'The reasoning parameter is deprecated. Use planning_config=PlanningConfig() instead.' "
                  "Applied in its successor's form. And a finding about the STORED arms: crewai converts "
                  "reasoning=True into PlanningConfig() itself (agent/core.py:523), so CREWAI and CREW_FULL "
                  "have been running the framework's planner at reasoning_effort='medium' all along, under a "
                  "deprecated name. Nothing in their records said so"),
    "task.max_retries": ("DEPRECATED", "task.py:1104",
                         "'deprecated and will be removed in CrewAI v1.0.0. Please use guardrail_max_retries'"),
    "apps": ("WITHHELD", "agent/core.py:1555",
             "`CrewaiPlatformTools` needs a CrewAI platform account, and using it would send this project's "
             "prompts and artifacts to a third party"),
    "mcps": ("WITHHELD", "mcp/",
             "needs MCP servers to connect to. Same data boundary"),
    "a2a": ("WITHHELD", "a2a/",
            "needs remote agents to delegate to. Same data boundary"),
    "from_repository": ("WITHHELD", "agent/core.py",
                        "pulls an agent definition from CrewAI's registry, which would replace the role framing "
                        "the B2/B3 comparison holds fixed"),
    "share_crew": ("WITHHELD", "crew.py:272 area",
                   "ships crew data to CrewAI's telemetry. The project sets CREWAI_DISABLE_TELEMETRY and "
                   "OTEL_SDK_DISABLED deliberately; turning this on is the user's call, not a default"),
    "tracing": ("WITHHELD", "telemetry/tracing/",
                "ships execution traces to CrewAI's platform. Same reason"),
    "prompt_file": ("EXCLUSIVE", "crew.py (prompt_file)",
                    "replaces the framework's prompt slices with ours. Applying it takes back the one thing this "
                    "arm exists to hand over"),
    "system_template": ("EXCLUSIVE", "agent/core.py",
                        "same: our prompt in place of the framework's"),
    "prompt_template": ("EXCLUSIVE", "agent/core.py",
                        "replaces the framework's user-message template with ours. Same reason as "
                        "system_template: applying it takes back the prompt this arm exists to hand over"),
    "response_template": ("EXCLUSIVE", "agent/core.py",
                          "replaces the framework's response scaffold with ours, which also changes how the "
                          "final answer is parsed. Same reason again"),
    "converter_cls": ("EXCLUSIVE", "task.py (converter_cls)",
                      "our converter in place of the framework's. Same reason"),
    "conversational": ("EXCLUSIVE", "agent/core.py",
                       "turns the agent into a chat participant that asks follow-up questions. There is nobody "
                       "to answer them, which is `human_input` by another route"),
    "agent.state": ("EXCLUSIVE", "agent/core.py",
                    "a Pydantic state model the agent reads and writes across turns. Ours by definition -- the "
                    "framework ships no state schema -- and nothing in a six-artifact chain reads it"),
}

#: The statuses `FEATURE_INVENTORY` uses, as a set, for the tests.
#:
#: `INERT` is the fifth and it was added after the fact: a feature this arm
#: sets, that the framework accepts without complaint, and that the framework
#: then never reads on the path this arm runs. It is not `ON`, because nothing
#: happens; it is not `WITHHELD`, because we did not withhold it. Keeping it
#: separate is the difference between "every feature is applied" and "every
#: feature has an effect", and only the first of those is true.
VERDICTS = ("ON", "EXCLUSIVE", "DEPRECATED", "WITHHELD", "INERT")

#: Why `agent.guardrail` is INERT rather than ON.
#:
#: The field exists on `Agent`, takes a callable or a string, and has its own
#: retry budget in `guardrail_max_retries`. Attaching it is correct and the
#: object is a real `LLMGuardrail`. It is read in exactly one place:
#: `Agent._guard_kickoff_output` (`agent/core.py:2212`), called from the two
#: branches of `Agent._finalize_kickoff` (2185, 2204), which is reached only
#: from `Agent.kickoff()`.
#:
#: A Crew does not call `Agent.kickoff()`. `Task` calls `agent.execute_task`
#: (`task.py:919` and `task.py:1583`), which ends in
#: `Agent._finalize_task_execution` (`agent/core.py:945`) -- RPM cleanup, tool
#: results, one event, memory. The word "guardrail" does not appear in it.
#:
#: So the arm carries two judges and pays for one. The task guardrail is the
#: one `CREWAI_NATIVE` already measured, which is why the cost estimate for
#: this arm is near that arm's $1.10 instead of a multiple of it.
AGENT_GUARDRAIL_IS_INERT = (
    "agent.guardrail is read only by Agent._finalize_kickoff via "
    "_guard_kickoff_output (agent/core.py:2212), reachable only from "
    "Agent.kickoff(); a Crew runs Task -> agent.execute_task -> "
    "_finalize_task_execution (agent/core.py:945), which never reads it."
)

#: Crew-level `planning` is on, and this is what it can see under
#: `Process.hierarchical`.
#:
#: `planning_handler.py` builds its prompt from `task.agent`, emitting "agent",
#: "agent_goal" and "agent_tools" per task. The hierarchical contract requires
#: `task.agent` to be unset (`crew.py:1866`: a pinned agent gives the
#: delegation tool a coworker list of exactly itself), so the planner reads
#: None for all three and plans six tasks without knowing one role, goal or
#: tool. It is guarded against crashing, not against being blind.
#:
#: CREWAI and CREW_FULL turn it off for exactly this reason. This arm turns it
#: on because the instruction was to leave nothing unused, and records what
#: the framework then does with it.
PLANNING_IS_BLIND = (
    "planning=True under Process.hierarchical: planning_handler reads "
    "task.agent for agent, agent_goal and agent_tools, and the hierarchical "
    "contract leaves task.agent unset, so all three are None."
)


# ---------------------------------------------------------------------------
# Knowledge and skills: the mechanism is the framework's, the words are ours
# ---------------------------------------------------------------------------

#: What the knowledge store and the skill documents are allowed to contain.
#:
#: This is a measurement boundary, not a style note. A knowledge source is
#: retrieval: whatever goes in it is information the arm has and the arms it is
#: compared against do not. Put the project's reference answers, the gold
#: keywords from `evaluation/quality_eval.py`, or any domain guidance in here
#: and the arm stops being a framework comparison and becomes a leak.
#:
#: So the content is restricted to the output contract that is already in every
#: arm's prompt -- the artifact keys and their required fields. The arm gains
#: CrewAI's retrieval mechanism and not one fact.
KNOWLEDGE_CONTRACT: Dict[str, str] = {
    "requirements": (
        "The requirements artifact is a JSON object. Every entry of "
        "`features` has `id`, `name`, `description`, `priority`, "
        "`user_stories` and `acceptance_criteria`. "
        "`non_functional_requirements` holds strings."
    ),
    "database_schema": (
        "The database_schema artifact is a JSON object. Every entry of "
        "`tables` has `name`, `purpose` and `columns`. Every column has "
        "`name`, `type` and may have `pk`. Every entry of `relationships` "
        "names `to_table`, `fk` and `ref`."
    ),
    "design": (
        "The design artifact is a JSON object. Every entry of `screens` has "
        "`name`, `purpose`, `feature_ids`, `key_components` and "
        "`navigation`. Every component has `ref`, `name`, `styling` and "
        "`interaction`."
    ),
    "cycle_plan": (
        "The cycle_plan artifact is a JSON object. Every entry of `tasks` has "
        "`id`, `title`, `assigned_agent`, `priority`, `feature_ids`, "
        "`estimate` and `depends_on`. `risks` names concrete risks."
    ),
    "quality_report": (
        "The quality_report artifact is a JSON object with "
        "`artifact_reviewed`, `checklist`, `issues` and `required_fixes`. "
        "Each issue has `severity`, `item` and `message`."
    ),
    "support_package": (
        "The support_package artifact is a JSON object with "
        "`app_documentation`, `baseline_artifacts` and `glossary`."
    ),
}


def knowledge_sources(keys: Optional[List[str]] = None) -> List[Any]:
    """CrewAI `StringKnowledgeSource` objects, one per artifact contract.

    Returns [] when crewai or the knowledge extra is unavailable, so a caller
    can pass the result straight through.

    The embedder is the crew's (`MEMORY_EMBEDDER`), which is why
    `requirements.txt` declares `crewai[chromadb]`: without it the knowledge
    store fails to build in exactly the way the memory store did.
    """
    wanted = list(keys) if keys else list(KNOWLEDGE_CONTRACT)
    try:
        from crewai.knowledge.source.string_knowledge_source import (
            StringKnowledgeSource)
    except Exception:  # noqa: BLE001 -- the direct arms run without crewai
        return []
    out: List[Any] = []
    for key in wanted:
        content = KNOWLEDGE_CONTRACT.get(key)
        if not content:
            continue
        try:
            out.append(StringKnowledgeSource(content=content))
        except Exception:  # noqa: BLE001 -- never cost a run for a store
            continue
    return out


def skill_documents(keys: Optional[List[str]] = None) -> List[str]:
    """Inline SKILL.md documents, one per artifact.

    `load_skill` accepts an inline SKILL.md string when it starts with a
    frontmatter fence (`skills/loader.py:188`), which is why each document
    below opens with `---`. The frontmatter contract is in
    `skills/validation.py`: a lowercase, hyphenated name of 1-64 characters
    and a description of at most 1024.

    Same boundary as `knowledge_sources`: the body restates the output
    contract that is already in the prompts and adds no information.
    """
    wanted = list(keys) if keys else list(KNOWLEDGE_CONTRACT)
    docs: List[str] = []
    for key in wanted:
        contract = KNOWLEDGE_CONTRACT.get(key)
        if not contract:
            continue
        name = key.replace("_", "-") + "-contract"
        docs.append(
            "---\n"
            f"name: {name}\n"
            f"description: The JSON shape the {key} artifact must have.\n"
            "---\n\n"
            f"# {key}\n\n{contract}\n\n"
            "Output only the JSON object. No prose, no fences.\n"
        )
    return docs


# ---------------------------------------------------------------------------
# The framework's own machinery, configured to its fullest legal form
# ---------------------------------------------------------------------------

def planning_config(llm: Any = None) -> Optional[Any]:
    """`PlanningConfig` at its fullest: observe every step, replan on failure.

    This is the successor to `reasoning=True`, which `agent/core.py:517` warns
    about and converts into exactly this object with its defaults. The arm
    sets it explicitly and at `reasoning_effort="high"`, which is the only
    level that runs the full observe -> decide -> replan pipeline
    (`agent/planning_config.py`).

    Bounded on purpose: `max_attempts` defaults to None, which the docstring
    describes as "continue until the agent indicates readiness".
    """
    try:
        from crewai.agent.planning_config import PlanningConfig
    except Exception:  # noqa: BLE001
        return None
    kwargs: Dict[str, Any] = {
        "reasoning_effort": "high",
        "observe_steps": True,
        "max_attempts": PLANNING_MAX_ATTEMPTS,
        "max_steps": PLANNING_MAX_STEPS,
        "max_replans": PLANNING_MAX_REPLANS,
    }
    if llm is not None:
        kwargs["llm"] = llm
    try:
        return PlanningConfig(**kwargs)
    except Exception:  # noqa: BLE001
        return None


def model_string(agent: str = "") -> Optional[str]:
    """The model as a `provider/model` string, for the fields that need one.

    Found by building the arm: three of `Crew`'s four LLM fields are typed
    `str | BaseLLM | None` (`manager_llm`, `planning_llm`, `chat_llm`) and
    the fourth, `function_calling_llm`, is typed `str | LLM | None` -- the
    concrete class, not the base. `core.llm.get_llm` returns an
    `AnthropicCompletion`, which is a `BaseLLM` and is what CrewAI's own
    `create_llm` builds, so the crew-level field rejects the object the
    framework made for the other three:

        function_calling_llm.function-after[...LLM]
          Input should be a valid dictionary or instance of LLM
          [input_type=AnthropicCompletion]

    The string form is accepted by all four, so the maximal arm passes the
    string at crew level and the object at agent level, where the field is
    typed on the base class and takes it. Pinned by
    `test_the_crew_level_function_calling_llm_rejects_the_base_class`.
    """
    try:
        from core.constants import DEFAULT_MODEL, model_for
    except Exception:  # noqa: BLE001
        return None
    chosen = model_for(agent) if agent else DEFAULT_MODEL
    if not chosen:
        return None
    return chosen if "/" in chosen else f"anthropic/{chosen}"


#: Where `Task.output_file` can write, which is not where you ask it to.
#:
#: Found by building the arm, and it is a silent rewrite rather than an error.
#: `Task.output_file_validation` calls `_validate_output_file_path(value,
#: allow_templates=True)`, whose last branch is:
#:
#:     if allow_templates and value.startswith("/"):
#:         return value[1:]
#:
#: (`task.py:578`; the docstring says "For regular paths, leading slashes are
#: stripped".) So an absolute path is turned into a relative one and the
#: framework writes under the process's working directory instead -- a sweep
#: launched from the repository root asked for
#: `/var/folders/.../design.json` and got `var/folders/.../design.json`
#: inside the repository, with no warning. And `..` is rejected outright
#: ("Path traversal attempts are not allowed in output_file paths"), so there
#: is no way to climb back out either.
#:
#: The feature therefore cannot write outside the CWD subtree, and the arm
#: stops pretending otherwise: it writes into this named directory, which is
#: git-ignored. Pinned by `test_output_file_cannot_leave_the_working_tree`.
OUTPUT_FILE_DIR = "crewai_task_outputs"


def output_file_for(key: str, run_tag: str = "") -> str:
    """A relative `output_file` path the framework will not silently rewrite.

    Relative on purpose; see `OUTPUT_FILE_DIR`.
    """
    parts = [OUTPUT_FILE_DIR]
    if run_tag:
        parts.append("".join(c for c in run_tag if c.isalnum() or c in "-_"))
    parts.append(f"{key}.json")
    return "/".join(parts)


def tool_failure_policy() -> Optional[Any]:
    """`ToolFailurePolicy.WARN`: record the failure, emit an event, continue.

    WARN rather than RAISE, and the reason is in the enum's own docstrings
    (`tools/tool_failure.py:60`): IGNORE is "pre-1.16 behavior: the failure is
    not recorded, emitted, or acted on", so IGNORE is the feature switched
    off. RAISE aborts the run with `ToolExecutionFailedError`, which is a
    completion hazard of the kind this project already paid for once. WARN is
    the policy switched on.
    """
    try:
        from crewai.tools.tool_failure import ToolFailurePolicy
    except Exception:  # noqa: BLE001
        return None
    return ToolFailurePolicy.WARN


def checkpoint_config(directory: str) -> Optional[Any]:
    """`CheckpointConfig` writing JSON checkpoints per completed task.

    Lossy by the framework's own design where this arm is concerned: the
    callable guardrails are dropped on serialization with a `UserWarning`
    (`utilities/guardrail.py:23`), so what is written cannot restore this
    configuration. Enabled anyway, because the instruction was to leave
    nothing unused, and recorded because a checkpoint that silently omits the
    arm's defining feature is worth knowing about.
    """
    try:
        from crewai.state.checkpoint_config import CheckpointConfig
        from crewai.state.provider.json_provider import JsonProvider
    except Exception:  # noqa: BLE001
        return None
    try:
        return CheckpointConfig(location=directory,
                                on_events=["task_completed"],
                                provider=JsonProvider())
    except Exception:  # noqa: BLE001
        try:
            return CheckpointConfig(location=directory,
                                    on_events=["task_completed"])
        except Exception:  # noqa: BLE001
            return None


def agent_guardrail(key: str, llm: Any) -> Optional[Any]:
    """The SECOND `LLMGuardrail`, attached to the agent rather than the task.

    `Agent.guardrail` and `Task.guardrail` are separate fields with separate
    retry budgets, so both are applied and every artifact is judged twice per
    attempt. This is the single most expensive thing this module turns on, and
    it is turned on because it is a feature of the framework that the native
    arm left unused.

    The criterion is the same one the task guardrail uses, from
    `agents/native_guardrails.py`, for one reason: a second, differently
    worded standard would make the two judges disagree by construction, and
    then the arm would be measuring my two descriptions rather than the
    framework's two guardrails.
    """
    from agents.native_guardrails import native_guardrail
    return native_guardrail(key, llm)


def conditional_condition(key: str):
    """The predicate for the one `ConditionalTask`, and it is ours.

    It has to be. `ConditionalTask.condition` is a `Callable` the caller
    supplies; the framework ships no conditions, and `should_execute` raises
    "No condition function set for conditional task" without one
    (`tasks/conditional_task.py:51`). So turning the feature on cannot move
    the decision to CrewAI -- it moves the *hosting* of the decision, exactly
    as `@router` did in the Flow arm. Recording that is the point of applying
    it.

    The predicate itself is deliberately the weakest honest one: run unless
    the previous task produced nothing at all. A stronger gate would skip
    `support_package` on a quality verdict and change what the arm delivers,
    and the arm is not here to invent a new gate -- it is here to use the
    feature.
    """
    def condition(previous: Any) -> bool:
        raw = getattr(previous, "raw", None)
        if raw is None:
            return True
        return bool(str(raw).strip())
    condition.__name__ = f"run_{key}_unless_upstream_empty"
    return condition


# ---------------------------------------------------------------------------
# Process-global hooks, registered for one run and unregistered in a finally
# ---------------------------------------------------------------------------

@contextmanager
def maximal_hooks(record: Optional[Dict[str, int]] = None) -> Iterator[Dict[str, int]]:
    """Register CrewAI's four interception hooks, and remove them after.

    The counters are the whole payload: the hooks observe and count, they do
    not alter a call. A hook that edited a prompt would be our instruction
    reaching the model through the framework's door, and this arm exists to
    use the framework's features rather than to smuggle instructions through
    them.

    Unregistering is not tidiness. These registries are process-global
    (`hooks/llm_hooks.py`, `hooks/tool_hooks.py`), one sweep runs several arms
    in one process, and a hook left behind would reach CREWAI, CREW_FULL and
    B3 -- an asymmetry between arms, which is the one bug class this project
    cannot afford. `test_the_hooks_do_not_outlive_the_run` fails if the
    `finally` ever goes.
    """
    counts: Dict[str, int] = record if record is not None else {}
    for name in ("before_llm_call", "after_llm_call",
                 "before_tool_call", "after_tool_call"):
        counts.setdefault(name, 0)

    registered: List[Tuple[Any, Any]] = []
    try:
        from crewai.hooks import (
            register_after_llm_call_hook,
            register_after_tool_call_hook,
            register_before_llm_call_hook,
            register_before_tool_call_hook,
            unregister_after_llm_call_hook,
            unregister_after_tool_call_hook,
            unregister_before_llm_call_hook,
            unregister_before_tool_call_hook,
        )
    except Exception:  # noqa: BLE001 -- the direct arms run without crewai
        yield counts
        return

    def _counter(name: str):
        def hook(_context: Any = None, *_a: Any, **_k: Any) -> None:
            counts[name] = counts.get(name, 0) + 1
            return None
        hook.__name__ = f"count_{name}"
        return hook

    pairs = (
        ("before_llm_call", register_before_llm_call_hook, unregister_before_llm_call_hook),
        ("after_llm_call", register_after_llm_call_hook, unregister_after_llm_call_hook),
        ("before_tool_call", register_before_tool_call_hook, unregister_before_tool_call_hook),
        ("after_tool_call", register_after_tool_call_hook, unregister_after_tool_call_hook),
    )
    try:
        for name, reg, unreg in pairs:
            hook = _counter(name)
            try:
                reg(hook)
                registered.append((hook, unreg))
            except Exception:  # noqa: BLE001 -- a counter must not cost a run
                continue
        yield counts
    finally:
        for hook, unreg in registered:
            try:
                unreg(hook)
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# stream=True changes what kickoff returns
# ---------------------------------------------------------------------------

def drain_stream(result: Any) -> Any:
    """Turn a `CrewStreamingOutput` into the `CrewOutput` behind it.

    With `stream=True`, `kickoff` runs the crew on another thread and returns
    a `CrewStreamingOutput` that must be iterated before `.result` is
    available (`crew.py:1032`, `types/streaming.py:497`). Anything that is
    already a CrewOutput passes through untouched, so the caller does not
    branch on the flag.
    """
    if result is None or not hasattr(result, "result"):
        return result
    try:
        for _chunk in result:
            pass
    except Exception:  # noqa: BLE001 -- the error is re-raised by .result
        pass
    try:
        return result.result
    except Exception:  # noqa: BLE001
        return result


# ---------------------------------------------------------------------------
# crew.test(): a different entry point, wired but not the run path
# ---------------------------------------------------------------------------

def crew_test_command(crew: Any, n_iterations: int, eval_llm: Any,
                      inputs: Optional[Dict[str, Any]] = None) -> None:
    """Run CrewAI's own `CrewEvaluator` over this crew.

    Separate from the arm's run path, and it has to be: `crew.test()` runs the
    whole crew `n_iterations` times and scores each task with `eval_llm`,
    returning None (`crew.py:2362`). It produces no artifacts, so it cannot be
    the thing a sweep calls -- and it costs n full runs plus the judging.

    Present so the feature is applied rather than described, and called by
    nothing automatic. `RUNBOOK.md`'s rule holds: a paid run is launched
    deliberately, costed first.
    """
    crew.test(n_iterations=n_iterations, eval_llm=eval_llm, inputs=inputs or {})


# ---------------------------------------------------------------------------
# The environment this arm wants
# ---------------------------------------------------------------------------

def guard_telemetry() -> Dict[str, str]:
    """Make the WITHHELD rows true at run time, not only on paper.

    `share_crew` and `tracing` are left False in the configuration, but
    CrewAI also reads the environment, and a machine with
    `CREWAI_TRACING_ENABLED` set would ship this project's prompts and
    artifacts to a third party while the code said otherwise. Returns the
    variables it set, so the runner can record them.
    """
    wanted = {
        "CREWAI_DISABLE_TELEMETRY": "true",
        "OTEL_SDK_DISABLED": "true",
        "CREWAI_TRACING_ENABLED": "false",
    }
    for key, value in wanted.items():
        os.environ[key] = value
    return dict(wanted)
