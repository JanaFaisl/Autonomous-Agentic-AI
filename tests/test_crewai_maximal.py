"""Condition CREWAI_MAX: every CrewAI feature that can be on, is on.

Four sections, and the first two are the point of the file.

1. **What the installed framework does**, each assertion a claim the write-up
   makes. These are the arm's findings, and they are findings about CrewAI
   1.15.47, so they are pinned against the installed library rather than
   against our description of it: a version bump then fails a free test
   instead of surviving into a paid run.

2. **Our wiring**, including the two guards that keep the arm from being a
   leak: a knowledge source is retrieval, so anything in it is information
   this arm has and the arms it is compared with do not, and a criterion that
   names a field the enforced schema forbids deadlocks a run (it already cost
   one, $1.05).

3. **Arm isolation**: the maximal flag is off everywhere else, so no stored
   run changes meaning.

4. **Driver wiring**, including the accident guard: an arm this expensive must
   not be reachable by default.

Offline and free throughout. Crews are constructed, never kicked off.
"""
from __future__ import annotations

import inspect
import json
import re
import sys
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

pytest.importorskip("crewai")

from agents import native_maximal as nm  # noqa: E402
from agents.native_guardrails import GUARDRAIL_DESCRIPTIONS  # noqa: E402


STUB_KEY = "stub-key-not-real"


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", STUB_KEY)
    monkeypatch.setenv("CREWAI_DISABLE_TELEMETRY", "true")
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")


def _pipeline(**kwargs):
    from agents.crew_pipeline import UnifiedCrewPipeline
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return UnifiedCrewPipeline(STUB_KEY, **kwargs)


@pytest.fixture(scope="module")
def maximal():
    """One maximal pipeline, built once: six agents with planning is not cheap.

    Constructed, not run. No API call is made.
    """
    import os
    os.environ.setdefault("ANTHROPIC_API_KEY", STUB_KEY)
    os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")
    os.environ.setdefault("OTEL_SDK_DISABLED", "true")
    from agents.crew_pipeline import UnifiedCrewPipeline
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return UnifiedCrewPipeline(STUB_KEY, full=True, memory=True,
                                   maximal=True)


# ---------------------------------------------------------------------------
# 1. What the installed CrewAI actually does
# ---------------------------------------------------------------------------

def test_the_two_output_types_cannot_both_be_set():
    """`output_json` and `output_pydantic` are exclusive, so "all of it" is not
    achievable at this level -- one has to be chosen.

    `task.py:639`. output_json is the one kept, because it is what every
    stored crew arm in this project uses, so the maximal arm stays comparable
    with them on the one thing it must not vary silently.
    """
    from crewai import Task
    from core.models import RequirementsOutputModel

    with pytest.raises(Exception) as excinfo:
        Task(description="d", expected_output="e",
             output_json=RequirementsOutputModel,
             output_pydantic=RequirementsOutputModel)
    assert "Only one output type" in str(excinfo.value)


def test_markdown_contradicts_the_enforced_json_schema():
    """`markdown=True` tells the agent to answer in Markdown with code fences.

    Two of the framework's own features pulling the output in opposite
    directions: `output_json` enforces a JSON object, and `markdown` appends
    "Your final answer MUST be formatted in Markdown syntax" plus
    "```language for code blocks" to the prompt (`task.py:1110`). This arm
    therefore cannot apply it, and the reason is the framework's, not ours.

    Asserted on the prompt the framework builds, not on the source text, so a
    reworded instruction that still demands Markdown still fails here.
    """
    from crewai import Task
    from core.models import RequirementsOutputModel

    plain = Task(description="d", expected_output="e",
                 output_json=RequirementsOutputModel)
    marked = Task(description="d", expected_output="e",
                  output_json=RequirementsOutputModel, markdown=True)
    plain_prompt = plain.prompt()
    marked_prompt = marked.prompt()
    assert "markdown" not in plain_prompt.lower()
    assert "markdown" in marked_prompt.lower()
    assert "```" in marked_prompt, (
        "markdown=True no longer asks for code fences; re-check whether it "
        "still contradicts output_json before changing the inventory")
    assert nm.FEATURE_INVENTORY["markdown"][0] == "EXCLUSIVE"


def test_training_needs_a_human_and_dismantles_the_hierarchical_arm():
    """`crew.train()` is doubly impossible here, and both halves are in source.

    `_setup_for_training` (`crew.py:945`) sets `task.human_input = True` on
    every task -- a human reviewing each answer at a terminal, which an
    unattended costed run has nobody for -- AND `allow_delegation = False` on
    every agent, which is the hierarchical arm's only mechanism. So training
    this arm would train a different arm.
    """
    from crewai.crew import Crew
    src = inspect.getsource(Crew._setup_for_training)
    assert "human_input = True" in src
    assert "allow_delegation = False" in src
    assert nm.FEATURE_INVENTORY["crew.train()"][0] == "EXCLUSIVE"


def test_code_execution_is_a_no_op():
    """`allow_code_execution` is deprecated and grants no tool.

    `get_code_execution_tools()` warns "CodeInterpreterTool is no longer
    available" and returns [] (`agent/core.py:1607`). Applying it would add a
    DeprecationWarning and no capability, which is why the inventory calls it
    DEPRECATED rather than ON.
    """
    from crewai import Agent
    agent = Agent(role="r", goal="g", backstory="b")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        tools = agent.get_code_execution_tools()
    assert tools == []
    assert any("no longer available" in str(w.message) for w in caught)
    assert nm.FEATURE_INVENTORY["allow_code_execution"][0] == "DEPRECATED"


def test_reasoning_is_superseded_by_planning_config():
    """The field CREWAI and CREW_FULL use is the deprecated one.

    `agent/core.py:517` warns "The 'reasoning' parameter is deprecated. Use
    'planning_config=PlanningConfig()' instead." The maximal arm applies the
    successor, and that is why `_apply_maximal_agent` pops `reasoning`.
    """
    from crewai import Agent
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        Agent(role="r", goal="g", backstory="b", reasoning=True)
    messages = " ".join(str(w.message) for w in caught)
    assert "planning_config" in messages
    assert nm.FEATURE_INVENTORY["reasoning"][0] == "DEPRECATED"


def test_output_file_cannot_leave_the_working_tree():
    """An absolute `output_file` is silently relativized; `..` is rejected.

    `task.py:578` returns `value[1:]` for a path starting with "/", with no
    warning, so a sweep launched from the repository root and asking for
    /var/folders/... writes var/folders/... inside the repository. This is why
    `native_maximal.output_file_for` returns a relative path on purpose.
    """
    from crewai import Task

    absolute = Task(description="d", expected_output="e",
                    output_file="/tmp/somewhere/design.json")
    assert absolute.output_file == "tmp/somewhere/design.json", (
        "crewai no longer strips the leading slash; OUTPUT_FILE_DIR and its "
        "note in MEASURES.md are now wrong")

    with pytest.raises(Exception) as excinfo:
        Task(description="d", expected_output="e",
             output_file="../outside/design.json")
    assert "traversal" in str(excinfo.value).lower()

    # And the path WE build must already be relative. This assertion is the
    # one with teeth: a mutation making `output_file_for` absolute again is
    # invisible on the built Task, because crewai has already normalized it
    # by the time the field can be read. Checked here it fails, and it was a
    # mutation run that showed the Task-level check alone was vacuous.
    for key in ("design", "requirements"):
        built = nm.output_file_for(key, "run_tag")
        assert not built.startswith("/"), built
        assert ".." not in built, built
        assert built.startswith(nm.OUTPUT_FILE_DIR + "/"), built


def test_the_crew_level_function_calling_llm_rejects_the_base_class():
    """Three of Crew's four LLM fields take `BaseLLM`; this one takes `LLM`.

    So the `AnthropicCompletion` that CrewAI's own factory builds -- and that
    `manager_llm`, `planning_llm` and `chat_llm` all accept -- is refused by
    `function_calling_llm`. The arm passes the model string there instead,
    which all four accept. If this is ever fixed, `model_string` can go.
    """
    from crewai import Crew
    base_typed = {"manager_llm", "planning_llm", "chat_llm"}
    for field in base_typed:
        assert "BaseLLM" in str(Crew.model_fields[field].annotation), field
    assert "BaseLLM" not in str(
        Crew.model_fields["function_calling_llm"].annotation)
    assert nm.model_string() and nm.model_string().startswith("anthropic/")


def test_a_checkpoint_cannot_rebuild_this_arm():
    """The callable guardrails are dropped when a checkpoint is serialized.

    `utilities/guardrail.py:23` warns "Callable 'guardrail' cannot be
    JSON-serialized and will be dropped during checkpointing; restored
    checkpoints will not run this guardrail." The live run keeps them, so
    enabling `checkpoint` is honest -- but a restore is a different arm, and
    nothing but this warning says so.
    """
    from crewai.utilities.guardrail import serialize_guardrail_for_json

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = serialize_guardrail_for_json(lambda _out: (True, None))
    assert result is None
    assert any("dropped" in str(w.message) for w in caught)
    # And a string guardrail survives, which is the form this arm cannot use
    # (it requires task.agent, which hierarchical leaves unset).
    assert serialize_guardrail_for_json("a description") == "a description"


def test_the_framework_ships_no_condition_for_a_conditional_task():
    """`ConditionalTask.condition` is a callable the caller supplies.

    `should_execute` raises "No condition function set for conditional task"
    without one (`tasks/conditional_task.py:51`), and CrewAI ships no
    conditions. So turning the feature on does not move the decision to the
    framework -- it moves where the decision is hosted, which is the same
    thing `@router` did in the Flow arm. Applying it is how that gets
    recorded.
    """
    from crewai.tasks.conditional_task import ConditionalTask
    task = ConditionalTask(description="d", expected_output="e")
    with pytest.raises(ValueError) as excinfo:
        task.should_execute(object())
    assert "No condition" in str(excinfo.value)
    assert "ours" in nm.FEATURE_INVENTORY["ConditionalTask"][2]


def test_the_conditional_task_reads_only_its_immediate_predecessor():
    """`check_conditional_skip` evaluates against `task_outputs[-1]`.

    Not a declared dependency -- the previous task's output, whatever it is
    (`crews/utils.py:199`). That is why `CONDITIONAL_TASK` is the last task
    and not an arbitrary one: anywhere else the predicate would be judging an
    artifact it was not written for.
    """
    from crewai.crews.utils import check_conditional_skip
    src = inspect.getsource(check_conditional_skip)
    assert "task_outputs[-1]" in src
    assert nm.CONDITIONAL_TASK == "support_package"


def test_stream_returns_something_that_has_to_be_drained():
    """`stream=True` changes what `kickoff` returns, so the arm drains it.

    `crew.py:1032` wraps the run in a thread and returns a
    `CrewStreamingOutput` whose `.result` is the CrewOutput. `drain_stream`
    exists for that and is a pass-through for anything else, so the kickoff
    site does not branch on the flag.
    """
    from crewai.types.streaming import CrewStreamingOutput
    assert hasattr(CrewStreamingOutput, "result")

    class _Fake:
        def __init__(self):
            self.iterated = 0
        def __iter__(self):
            self.iterated += 1
            return iter(["chunk"])
        @property
        def result(self):
            return "the-crew-output"

    fake = _Fake()
    assert nm.drain_stream(fake) == "the-crew-output"
    assert fake.iterated == 1, "the stream must be drained before .result"
    sentinel = object()
    assert nm.drain_stream(sentinel) is sentinel


def test_async_is_legal_only_where_the_graph_allows_it():
    """The two concurrent tasks are derived from the graph, not chosen.

    `Crew.validate_async_task_cannot_include_sequential_async_tasks_in_context`
    forbids an async task having an async task in its context, and
    `validate_end_with_at_most_one_async_task` forbids ending with more than
    one. `cycle_plan` and `quality_report` read neither each other, and the
    last task is synchronous, so this pair is the maximum the chain permits.
    """
    from agents.crew_pipeline import _task_specs
    specs = _task_specs()
    assert set(nm.ASYNC_TASKS) == {"cycle_plan", "quality_report"}
    for key in nm.ASYNC_TASKS:
        others = set(nm.ASYNC_TASKS) - {key}
        assert not (others & set(specs[key]["context"])), (
            f"{key} depends on another async task, which crewai forbids")
    assert nm.CONDITIONAL_TASK not in nm.ASYNC_TASKS, (
        "validate_async_tasks_not_async forbids an async ConditionalTask")


# ---------------------------------------------------------------------------
# 2. Our wiring, and the two guards that keep the arm honest
# ---------------------------------------------------------------------------

def test_every_feature_row_has_a_known_verdict_and_a_source():
    """The inventory is the deliverable, so it is checked like one."""
    assert len(nm.FEATURE_INVENTORY) >= 60
    for name, row in nm.FEATURE_INVENTORY.items():
        assert len(row) == 3, name
        verdict, where, note = row
        assert verdict in nm.VERDICTS, (name, verdict)
        assert where and note, name
        if verdict != "ON":
            assert len(note) > 40, (
                f"{name}: a feature that cannot be on needs its reason "
                f"spelled out, not a label")


def test_the_knowledge_store_carries_no_information_the_other_arms_lack():
    """A knowledge source is retrieval, so its content is an advantage.

    This is a measurement boundary rather than a style rule. The store is
    restricted to the output contract -- field names already in every arm's
    prompt -- and this test enforces it two ways: every backticked or named
    field must exist in the Pydantic model that task enforces, and no gold
    keyword from the evaluation's reference may appear. The second check is
    the one that matters: `evaluation/gold/gold_reference.json` is the answer
    key the recall measure scores against, and putting it in a retrieval
    store would make this arm score better by knowing the test.
    """
    from core import models as m

    def fields_of(model, seen=None):
        seen = seen if seen is not None else set()
        if model in seen:
            return set()
        seen.add(model)
        names = set()
        for name, field in getattr(model, "model_fields", {}).items():
            names.add(name)
            annotation = str(field.annotation)
            for candidate in dir(m):
                obj = getattr(m, candidate)
                if (isinstance(obj, type)
                        and hasattr(obj, "model_fields")
                        and candidate in annotation):
                    names |= fields_of(obj, seen)
        return names

    key_to_model = {
        "requirements": m.RequirementsOutputModel,
        "database_schema": m.DatabaseSchemaModel,
        "design": m.DesignOutputModel,
        "cycle_plan": m.CyclePlanOutputModel,
        "quality_report": m.QualityReportOutputModel,
        "support_package": m.SupportGovernanceOutputModel,
    }

    for key, text in nm.KNOWLEDGE_CONTRACT.items():
        allowed = fields_of(key_to_model[key])
        cited = set(re.findall(r"`([a-z_][a-z0-9_]*)`", text))
        missing = sorted(cited - allowed)
        assert not missing, (
            f"{key} knowledge names {missing}, which the enforced schema does "
            f"not have. The same mistake in a guardrail criterion cost a run")

    # The answer key itself, not the whole file. `gold_recall` scores an
    # artifact by looking for the keyword lists under `features` -- the ids
    # and their `any_of` alternatives. Those are the answers. The project's
    # `input` prose is given to every arm anyway, so sharing a word with it
    # proves nothing.
    #
    # A gold keyword that is also a schema field name is not a leak either:
    # `tasks`, `interaction` and `message` are fields of the enforced models,
    # every arm's prompt names them, and the contract has to. What would be a
    # leak is a DOMAIN keyword -- "catalog", "courier", "basket" -- because
    # that is the arm being told the answer through retrieval.
    gold_path = ROOT / "evaluation" / "gold" / "gold_reference.json"
    assert gold_path.exists(), (
        "the gold reference is missing, so this check proved nothing")
    gold = json.loads(gold_path.read_text(encoding="utf-8"))
    projects = gold.get("projects") or {}
    assert projects, "the gold reference has no projects"

    answers: set = set()
    for spec in projects.values():
        features = (spec or {}).get("features") or {}
        for group in features.values():
            for entry in group or []:
                if not isinstance(entry, dict):
                    continue
                for phrase in [entry.get("id", "")] + list(
                        entry.get("any_of") or []):
                    for word in re.findall(r"[A-Za-z]{4,}", str(phrase)):
                        answers.add(word.lower())
    assert len(answers) > 20, (
        f"only {len(answers)} gold keywords were found; the reference's shape "
        f"must have changed and this check is no longer testing anything")

    schema_tokens: set = set()
    for model in key_to_model.values():
        for field_name in fields_of(model):
            schema_tokens.add(field_name)
            schema_tokens |= set(field_name.split("_"))

    blob = " " + " ".join(nm.KNOWLEDGE_CONTRACT.values()).lower() + " "
    leaked = sorted(w for w in answers - schema_tokens
                    if re.search(rf"\b{re.escape(w)}\b", blob))
    assert not leaked, (
        f"the knowledge store contains gold answer keywords {leaked[:8]} that "
        f"are not schema field names; that is the answer key reaching this "
        f"arm through retrieval, and no other arm has it")


def test_the_skill_documents_are_loadable_skill_md():
    """Inline skills must satisfy the framework's own loader and validator.

    `load_skill` treats a string as inline SKILL.md only when it opens with a
    frontmatter fence (`skills/loader.py:188`), and the name must match
    `skills/validation.SKILL_NAME_PATTERN`. Checked through the loader rather
    than by eye.
    """
    from crewai.skills.loader import load_skill

    docs = nm.skill_documents()
    assert len(docs) == len(nm.KNOWLEDGE_CONTRACT)
    for doc in docs:
        assert doc.startswith("---\n")
        loaded = load_skill(doc)
        assert len(loaded) == 1
        skill = loaded[0]
        assert skill.frontmatter.name
        assert skill.frontmatter.description
        assert skill.instructions.strip()


def test_the_arm_attaches_both_guardrails_to_every_task(maximal):
    """Two judges per artifact: one on the task, one on the agent.

    They are separate fields with separate budgets, and both are CrewAI's own
    `LLMGuardrail`. The agent's one is attached because it is a feature
    `CREWAI_NATIVE` left unused -- and it is never consulted on the path a
    Crew takes, which
    `test_the_agent_guardrail_is_unreachable_from_the_crew_path` pins. This
    test checks that both are attached; it does not claim both run.
    """
    from crewai.tasks.llm_guardrail import LLMGuardrail

    assert not maximal.build_error, maximal.build_error
    assert maximal.crew is not None
    assert len(maximal.tasks) == 6 and len(maximal.agents) == 6
    for key, task in maximal.tasks.items():
        assert isinstance(task.guardrail, LLMGuardrail), key
        assert task.guardrail_max_retries == nm.GUARDRAIL_MAX_RETRIES, key
    for key, agent in maximal.agents.items():
        assert isinstance(agent.guardrail, LLMGuardrail), key
    # Same criterion on both, deliberately: two different wordings would make
    # the judges disagree by construction.
    assert set(GUARDRAIL_DESCRIPTIONS) == set(maximal.tasks)


def test_the_agent_guardrail_is_unreachable_from_the_crew_path():
    """`agent.guardrail` is set, accepted, and never read by a Crew.

    This is why the arm's cost estimate sits near `CREWAI_NATIVE`'s measured
    $1.10 instead of a multiple of it: the second judge costs nothing because
    it never runs. Asserted against the installed CrewAI's own source, so a
    version that starts honouring the field fails this test rather than
    quietly making the inventory's INERT verdict wrong.
    """
    import inspect

    from crewai.agent.core import Agent
    from crewai.task import Task

    # The one reader of the field, and the one method that calls it.
    guard_src = inspect.getsource(Agent._guard_kickoff_output)
    assert "self.guardrail" in guard_src
    callers = [
        name for name, fn in inspect.getmembers(Agent, inspect.isfunction)
        if "_guard_kickoff_output" in inspect.getsource(fn)
        and name != "_guard_kickoff_output"
    ]
    # Both are kickoff finalizers -- the sync one and its async twin.
    assert sorted(callers) == ["_afinalize_kickoff", "_finalize_kickoff"], callers

    # The path a Crew takes instead, which reads no guardrail, sync or async.
    for name in ("execute_task", "aexecute_task", "_finalize_task_execution"):
        method = getattr(Agent, name, None)
        if method is None:
            continue
        assert "guardrail" not in inspect.getsource(method), name

    # And that this is the path: a Task invokes execute_task, not kickoff.
    task_src = inspect.getsource(Task)
    assert "agent.execute_task(" in task_src
    assert "agent.kickoff(" not in task_src

    assert nm.FEATURE_INVENTORY["agent.guardrail"][0] == "INERT"


def test_the_arm_turns_on_what_the_inventory_says_it_does(maximal):
    """Every ON row that names a Crew field must be set on the built crew.

    A built crew is proof on its own -- an unknown or wrongly typed kwarg
    makes `Crew(**kwargs)` raise, which is how the `function_calling_llm`
    typing was found -- but this checks the inventory has not drifted from
    the code.
    """
    crew = maximal.crew
    assert crew.planning is True
    assert crew.stream is True
    assert crew.cache is True
    assert crew.artifacts is True
    assert crew.max_rpm == nm.MAX_RPM
    assert crew.tool_failure_policy is not None
    assert crew.checkpoint is not None
    assert crew.output_log_file
    assert len(crew.knowledge_sources or []) == 6
    assert len(crew.skills or []) == 6
    assert len(crew.before_kickoff_callbacks) == 1
    assert len(crew.after_kickoff_callbacks) == 1
    assert crew.step_callback is not None
    # And the two that must stay off, because they would publish this
    # project's prompts and artifacts to a third party.
    assert not crew.share_crew
    assert not crew.tracing
    assert nm.FEATURE_INVENTORY["share_crew"][0] == "WITHHELD"
    assert nm.FEATURE_INVENTORY["tracing"][0] == "WITHHELD"


def test_the_agents_carry_the_successor_and_not_the_deprecated_field(maximal):
    """`planning_config` at full effort, and `reasoning` left off."""
    for key, agent in maximal.agents.items():
        assert agent.planning_config is not None, key
        assert agent.planning_config.reasoning_effort == "high", key
        assert agent.planning_config.observe_steps is True, key
        assert agent.planning_config.max_steps == nm.PLANNING_MAX_STEPS, key
        assert agent.reasoning is False, (
            f"{key} still carries the deprecated reasoning flag")
        assert agent.multimodal is True, key
        assert agent.inject_date is True, key
        assert agent.max_rpm == nm.MAX_RPM, key
        assert agent.max_retry_limit == nm.AGENT_MAX_RETRY_LIMIT, key
        assert len(agent.knowledge_sources or []) == 6, key
        assert len(agent.skills or []) == 6, key


def test_the_maximal_planner_is_bounded_tighter_than_the_default(maximal):
    """Raising the effort and lowering the ceilings, in the same object.

    This is the one place where "apply everything" makes the arm cheaper,
    and the costing turns on it. `PlanningConfig`'s own defaults -- which is
    what the full arms get, because crewai builds the object for them out of
    `reasoning=True` -- are `max_steps=20`, `max_replans=3` and
    `max_attempts=None`, the last of which the field's own description calls
    "continue until the agent indicates readiness".

    Multiplied against `max_step_iterations`, the default configuration
    admits 20 x (1+3) x 15 = 1200 LLM calls for a single task. This arm's
    12 x (1+1) x 15 = 360. So the maximal arm's configured worst case is
    under a third of the arm already stored, and the only loop it widens is
    the per-step one it pays a fixed price for.
    """
    from crewai.agent.planning_config import PlanningConfig

    default = PlanningConfig()
    assert default.max_steps == 20 and default.max_replans == 3
    assert default.max_attempts is None
    assert default.reasoning_effort == "medium"

    for key, agent in maximal.agents.items():
        config = agent.planning_config
        assert config.max_steps < default.max_steps, key
        assert config.max_replans < default.max_replans, key
        assert config.max_attempts == nm.PLANNING_MAX_ATTEMPTS, key
        assert config.max_attempts is not None, key
        assert config.max_replans == nm.PLANNING_MAX_REPLANS, key


def test_the_tasks_carry_the_task_level_features(maximal):
    """Including the one ConditionalTask and the two concurrent tasks."""
    from crewai.tasks.conditional_task import ConditionalTask

    for key, task in maximal.tasks.items():
        assert task.response_model is task.output_json, key
        assert task.output_file, key
        assert task.output_file.startswith(nm.OUTPUT_FILE_DIR + "/"), (
            f"{key}: output_file must be relative and under "
            f"{nm.OUTPUT_FILE_DIR}; crewai strips a leading slash silently")
        assert task.artifact, key
        assert task.callback is not None, key
        assert task.prompt_context, key

    concurrent = {k for k, t in maximal.tasks.items()
                  if getattr(t, "async_execution", False)}
    assert concurrent == set(nm.ASYNC_TASKS)
    assert isinstance(maximal.tasks[nm.CONDITIONAL_TASK], ConditionalTask)
    assert maximal.tasks[nm.CONDITIONAL_TASK].condition is not None


def test_the_arm_says_its_per_task_numbers_are_approximate(maximal):
    """Concurrency breaks the measurement instrument, and the arm reports it.

    `usage_per_task` and `latency_s` are differences between consecutive
    `task_callback` firings, which is exact only while tasks run one at a
    time. Two in flight share one window. The run totals are unaffected; any
    figure built from this arm's per-task numbers has to carry this flag.
    """
    report = maximal._maximal_report()
    assert report["per_task_attribution"] == "degraded"
    assert set(report["concurrent_tasks"]) == set(nm.ASYNC_TASKS)
    assert len(report["maximal_applied"]) >= 40
    assert "crewai_hook_counts" in report


def test_the_hooks_do_not_outlive_the_run():
    """CrewAI's hook registries are process-global, so a sweep is at risk.

    One sweep runs several arms in one process. A hook left registered would
    reach CREWAI, CREW_FULL and B3 and quietly make them different arms --
    the one bug class this project cannot afford. `maximal_hooks` therefore
    unregisters in a `finally`, and this test is what keeps that true.
    """
    from crewai.hooks import (get_after_llm_call_hooks,
                              get_after_tool_call_hooks,
                              get_before_llm_call_hooks,
                              get_before_tool_call_hooks)

    getters = (get_before_llm_call_hooks, get_after_llm_call_hooks,
               get_before_tool_call_hooks, get_after_tool_call_hooks)
    before = [len(get()) for get in getters]

    with nm.maximal_hooks() as counts:
        during = [len(get()) for get in getters]
        assert all(d > b for b, d in zip(before, during)), (
            "the hooks were not registered at all")
        assert set(counts) >= {"before_llm_call", "after_llm_call",
                               "before_tool_call", "after_tool_call"}

    after = [len(get()) for get in getters]
    assert after == before, "a hook survived the run and now reaches other arms"


def test_the_hooks_survive_an_exception():
    """The unregistering is in a `finally`, not after the `yield`."""
    from crewai.hooks import get_before_llm_call_hooks
    before = len(get_before_llm_call_hooks())
    with pytest.raises(RuntimeError):
        with nm.maximal_hooks():
            raise RuntimeError("the run died")
    assert len(get_before_llm_call_hooks()) == before


def test_the_kickoff_callbacks_hand_back_what_they_were_given(maximal):
    """Returning None would erase the inputs, or the result.

    The framework assigns both return values back
    (`crews/utils.py:304`, `crew.py:1080`), so a counting callback has to be
    a pass-through. This is the kind of mistake that would show up as an
    empty kickoff rather than as an error.
    """
    sentinel_in = {"user_input": "x"}
    assert maximal._before_kickoff(sentinel_in) is sentinel_in
    sentinel_out = object()
    assert maximal._after_kickoff(sentinel_out) is sentinel_out
    assert maximal.hook_counts.get("before_kickoff", 0) >= 1
    assert maximal.hook_counts.get("after_kickoff", 0) >= 1


def test_the_telemetry_guard_pins_the_environment(monkeypatch):
    """The WITHHELD rows have to be true at run time, not only in the config.

    CrewAI reads the environment as well as the fields, so a machine with
    `CREWAI_TRACING_ENABLED` set would ship this project's prompts and
    artifacts to a third party while the code said otherwise.
    """
    monkeypatch.setenv("CREWAI_TRACING_ENABLED", "true")
    monkeypatch.setenv("CREWAI_DISABLE_TELEMETRY", "false")
    nm.guard_telemetry()
    import os
    assert os.environ["CREWAI_TRACING_ENABLED"] == "false"
    assert os.environ["CREWAI_DISABLE_TELEMETRY"] == "true"
    assert os.environ["OTEL_SDK_DISABLED"] == "true"


# ---------------------------------------------------------------------------
# 3. No stored arm changes
# ---------------------------------------------------------------------------

def test_the_flag_is_off_everywhere_by_default():
    """`maximal` defaults to False in all three layers it passes through."""
    from agents.crew_pipeline import UnifiedCrewPipeline
    from evaluation.pipeline_runner import run_crew_pipeline

    for func in (UnifiedCrewPipeline.__init__, run_crew_pipeline):
        param = inspect.signature(func).parameters.get("maximal")
        assert param is not None, func
        assert param.default is False, func


def test_no_other_arm_gains_a_single_one_of_these_features():
    """CREWAI_NATIVE, CREW_FULL and B3 must be byte-for-byte what they were.

    Checked on the built objects rather than on the flag, because the flag is
    not what a stored run was produced with -- the configuration is.
    """
    for label, kwargs in (
            ("CREWAI_NATIVE", dict(full=True, memory=True,
                                   native_guardrails=True)),
            ("CREW_FULL", dict(full=True)),
            ("B3", dict()),
    ):
        pipeline = _pipeline(**kwargs)
        assert pipeline.maximal is False, label
        assert pipeline.maximal_applied == [], label
        if pipeline.crew is None:
            continue
        assert pipeline.crew.planning is False, label
        assert pipeline.crew.stream is False, label
        assert not pipeline.crew.knowledge_sources, label
        assert not pipeline.crew.skills, label
        assert pipeline.crew.checkpoint in (None, False), label
        assert pipeline.crew.max_rpm is None, label
        assert not pipeline.crew.artifacts, label
        for key, agent in pipeline.agents.items():
            assert getattr(agent, "guardrail", None) is None, (label, key)
            assert agent.multimodal is False, (label, key)
            # NOT `planning_config is None`. The full arms pass the
            # deprecated `reasoning=True`, and crewai converts it into
            # `PlanningConfig()` itself (agent/core.py:523) -- so those arms
            # have been running the framework's planner at MEDIUM effort all
            # along, under a deprecated name. What must not leak into them is
            # the maximal arm's configuration, which is a different object.
            config = agent.planning_config
            if config is not None:
                assert config.reasoning_effort != "high", (label, key)
                assert config.observe_steps is not True, (label, key)
                assert config.max_steps != nm.PLANNING_MAX_STEPS, (label, key)
        for key, task in pipeline.tasks.items():
            assert task.output_file is None, (label, key)
            assert not getattr(task, "async_execution", False), (label, key)
            assert task.response_model is None, (label, key)


def test_maximal_implies_the_task_guardrail():
    """The maximal arm is the native arm plus everything else.

    So `maximal=True` without `native_guardrails=True` must still carry the
    task guardrail: an arm that silently dropped the feature it is built on
    top of would be a third configuration nobody asked for.
    """
    pipeline = _pipeline(full=True, memory=True, maximal=True)
    assert pipeline.native_guardrails is True
    assert all(getattr(t, "guardrail", None) is not None
               for t in pipeline.tasks.values())


# ---------------------------------------------------------------------------
# 4. Driver wiring, and the accident guard
# ---------------------------------------------------------------------------

def test_the_condition_is_registered_but_not_a_default():
    """Reachable only on an explicit `--arms CREWAI_MAX`.

    Two guardrails per artifact, crew planning, per-step observation and a
    planner that replans make this the most expensive arm the project can
    build. A default that can spend that without being asked for is not a
    default.
    """
    from evaluation import crew_vs_direct as cvd
    assert cvd.CREWAI_MAX == "CREWAI_MAX"
    assert cvd.CREWAI_MAX in cvd.ALL_CONDITIONS
    assert cvd.CREWAI_MAX not in cvd.DEFAULT_CONDITIONS


def test_the_dispatch_asks_for_the_maximal_configuration():
    """The branch must pass `maximal=True`, and the rest of the arm with it.

    Read with comments stripped, because an earlier version of this test in
    `test_crewai_native.py` passed by reading an argument out of the branch's
    own comment -- a vacuous test that a mutation run exposed.
    """
    source = (ROOT / "evaluation" / "crew_vs_direct.py").read_text(
        encoding="utf-8")
    marker = "elif condition == CREWAI_MAX:"
    assert marker in source
    branch = source.split(marker, 1)[1].split("elif condition ==", 1)[0]
    code = "\n".join(line for line in branch.splitlines()
                     if not line.strip().startswith("#"))
    code = code.split("condition=condition", 1)[0]
    for argument in ("maximal=True", "native_guardrails=True", "memory=True",
                     "full=True"):
        assert argument in code, f"the CREWAI_MAX branch dropped {argument}"


def test_the_runner_names_the_condition_from_the_flag():
    """`maximal=True` must label the run CREWAI_MAX and nothing else must.

    Checked by calling the runner with the pipeline stubbed out, so this is
    the behaviour rather than the text of the default expression -- the
    version of this check in `test_crewai_native.py` pinned the source string
    and broke the moment a branch was added above it.
    """
    from evaluation import pipeline_runner as pr
    import agents.crew_pipeline as cp

    stub = {"id": 1, "domain": "d", "complexity": "Low", "input": "x"}

    class _NoCrew:
        crew = None
        build_error = "stubbed: not built"

    saved = cp.UnifiedCrewPipeline
    try:
        cp.UnifiedCrewPipeline = lambda *a, **k: _NoCrew()
        assert pr.run_crew_pipeline(
            stub, "k", full=True, maximal=True).condition == "CREWAI_MAX"
        assert pr.run_crew_pipeline(
            stub, "k", full=True,
            native_guardrails=True).condition == "CREWAI_NATIVE"
        assert pr.run_crew_pipeline(stub, "k").condition == "B3"
    finally:
        cp.UnifiedCrewPipeline = saved


def test_the_runner_reports_the_configuration_to_metrics():
    """`PipelineResult.maximal` exists and is empty for every other arm.

    It carries which features took effect on the installed crewai, what the
    framework's hooks counted, and whether per-task attribution is exact. A
    stored maximal run that did not say the last of those would invite a
    per-task cost figure that is not one.
    """
    from dataclasses import fields
    from evaluation.pipeline_runner import PipelineResult

    names = {f.name for f in fields(PipelineResult)}
    assert "maximal" in names
    blank = PipelineResult(condition="B3", project_id=1, domain="d",
                           complexity="Low", user_input="x")
    assert blank.maximal == {}


def test_measures_md_states_the_same_verdict_counts_as_the_inventory():
    """The inventory is the deliverable; the document is how it is read.

    `MEASURES.md`'s verdict table said "54 ON" for three days after
    `agent.guardrail` moved to `INERT`, and nothing failed. The table is
    quoted in the write-up, so a stale row there is a wrong number in the
    paper -- which is exactly the class of defect this project pins with a
    free test rather than discovering later.

    Both the table and the prose sentence are checked, because the sentence
    carries the claim ("N of 78 are on") and the table carries the breakdown.
    """
    import re
    from collections import Counter
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    text = (root / "evaluation" / "MEASURES.md").read_text(encoding="utf-8")

    start = text.index("## Condition CREWAI_MAX, 2026-12-13: nothing left unused")
    end = text.index("\n## ", start + 10)
    section = text[start:end]

    counted = Counter(row[0] for row in nm.FEATURE_INVENTORY.values())
    stated = {m.group(1): int(m.group(2)) for m in
              re.finditer(r"^\|\s*\*\*(\w+)\*\*\s*\|\s*(\d+)\s*\|", section,
                          re.M)}

    assert stated, "the verdict table is gone from MEASURES.md"
    assert stated == dict(counted), (
        f"MEASURES.md says {stated}, the inventory says {dict(counted)}")
    assert sum(stated.values()) == len(nm.FEATURE_INVENTORY)

    prose = re.search(r"(\d+) of (\d+) are on", section)
    assert prose, "the 'N of 78 are on' sentence is gone"
    assert int(prose.group(1)) == counted["ON"]
    assert int(prose.group(2)) == len(nm.FEATURE_INVENTORY)

    # And the complement, which is where the first correction of this table
    # left an inconsistency: 54 became 53 and "the 24 that are out" stayed.
    out = re.search(r"the (\d+) that are out", section)
    assert out, "the 'the N that are out' sentence is gone"
    assert int(out.group(1)) == len(nm.FEATURE_INVENTORY) - counted["ON"], (
        f"MEASURES.md says {out.group(1)} are out; the inventory has "
        f"{len(nm.FEATURE_INVENTORY) - counted['ON']}")

    # The reason split is a claim about whose decision each exclusion is, and
    # it was wrong once in the direction that flatters the arm, so it is
    # pinned too.
    whose = re.search(r"\*\*(\w+) of the twenty-five are CrewAI's\*\*.*?"
                      r"\*\*(\w+) are\s*\nours\*\*", section, re.S)
    assert whose, "the reason split is gone from MEASURES.md"
    words = {"eleven": 11, "fourteen": 14, "ten": 10, "twelve": 12,
             "thirteen": 13, "fifteen": 15}
    theirs, mine = words[whose.group(1)], words[whose.group(2)]
    assert theirs + mine == len(nm.FEATURE_INVENTORY) - counted["ON"]
    framework = sum(1 for v, _, _ in nm.FEATURE_INVENTORY.values()
                    if v in ("DEPRECATED", "INERT"))
    assert framework == 5, framework   # 4 deprecated + agent.guardrail
    assert mine >= sum(1 for v, _, _ in nm.FEATURE_INVENTORY.values()
                       if v == "WITHHELD")
