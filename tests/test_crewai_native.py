"""Condition CREWAI_NATIVE: the quality function is CrewAI's, not ours.

Two kinds of test here.

The first kind pins claims about the installed library, so a version bump
fails a free test instead of a paid run. Every one of them is a sentence this
project intends to write down, and the pin is the citation: if crewai changes
the behaviour, the sentence stops being true and this file says so.

The second kind asserts the wiring -- that the arm attaches CrewAI's guardrail
to every task, that no other arm does, and that nothing of our own gate
machinery is reachable from the module that builds it.

All offline. Nothing here makes an API call.
"""
from __future__ import annotations

import inspect
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

crewai = pytest.importorskip("crewai")

from agents.native_guardrails import (  # noqa: E402
    CREWAI_GUARDRAIL_MAX_RETRIES, GUARDRAIL_DESCRIPTIONS, native_guardrail)


# ---------------------------------------------------------------------------
# 1. what the framework supplies, pinned against the installed version
# ---------------------------------------------------------------------------

def test_the_judging_agent_is_crewais_own():
    """`LLMGuardrail` builds its own agent. Ours is not involved."""
    from crewai.tasks.llm_guardrail import LLMGuardrail

    source = inspect.getsource(LLMGuardrail._validate_output)
    assert 'role="Guardrail Agent"' in source
    assert 'goal="Validate the output of the task"' in source
    # And its prompt refuses to propose corrections, which is the division of
    # labour our gate does not make.
    assert "do not propose corrections" in source


def test_the_verdict_is_a_boolean_crewai_defines():
    from crewai.tasks.llm_guardrail import LLMGuardrailResult

    fields = set(LLMGuardrailResult.model_fields)
    assert fields == {"valid", "feedback"}
    assert LLMGuardrailResult(valid=False, feedback="x").valid is False


def test_the_guardrail_sees_one_artifact_and_only_one():
    """The structural limit the arm exists to demonstrate.

    `__call__` takes a single `TaskOutput`. There is no parameter through
    which another task's artifact could arrive, so a cross-artifact criterion
    -- an affordance the schema cannot store -- is not expressible, whatever
    the description says.
    """
    from crewai.tasks.llm_guardrail import LLMGuardrail

    params = list(inspect.signature(LLMGuardrail.__call__).parameters)
    assert params == ["self", "task_output"]


def test_the_frameworks_repair_is_regeneration_not_editing():
    """The retry prompt says "Try again", and shows the previous result.

    This is the sentence the paper needs: the asymmetry that withdrew the
    defect claim -- one arm told to edit, the other to regenerate -- was OURS.
    CrewAI's own repair is the regenerating one.
    """
    import json

    path = Path(crewai.__file__).parent / "translations" / "en.json"
    blob = json.loads(path.read_text(encoding="utf-8"))
    text = blob["errors"]["validation_error"]
    assert "Try again" in text
    assert "Previous result" in text
    # And nothing resembling the instruction our crew path carries.
    assert "ONLY the required fixes" not in text
    assert "exactly as it is" not in text


def test_the_repair_budget_is_the_frameworks_number():
    from crewai.task import Task

    assert Task.model_fields["guardrail_max_retries"].default == 3
    assert CREWAI_GUARDRAIL_MAX_RETRIES == 3, (
        "the arm must use the framework's own budget, not the 1 the withdrawn "
        "guardrails used to match a single re-run on the direct path")


def test_a_guardrail_that_never_passes_kills_the_task():
    """After the budget, `raise Exception(...)`.

    Combined with the next test this is a completion hazard, not a quality
    one: a guardrail whose own call fails returns an adverse verdict, so a
    flaky validation spends the whole budget and then loses the run.
    """
    source = inspect.getsource(
        __import__("crewai.task", fromlist=["Task"]).Task._invoke_guardrail_function)
    assert "if attempt >= self.guardrail_max_retries" in source
    assert "raise Exception(" in source
    assert "failed" in source and "validation after" in source


def test_the_guardrail_turns_its_own_errors_into_adverse_verdicts():
    """`except Exception as e: return False, f"Error while validating..."`.

    Ours does the opposite on purpose -- `crew_pipeline._failsafe` passes the
    output through, because a broken checker must cost nothing. The framework's
    charges a retry for it.
    """
    from crewai.tasks.llm_guardrail import LLMGuardrail

    source = inspect.getsource(LLMGuardrail.__call__)
    assert "except Exception" in source
    assert "return False, f\"Error while validating the task output" in source


def test_a_bare_string_guardrail_needs_an_agent_on_the_task():
    """Which `Process.hierarchical` cannot have, so the arm passes the object.

    `crew_pipeline` leaves `task.agent` unset under hierarchical so the manager
    owns delegation; pinning it gives the delegation tool a coworker list of
    exactly itself. So the documented string form of the feature is unusable
    in the configuration this project measures.
    """
    from crewai.task import Task

    with pytest.raises(ValueError, match="Agent is required to use LLMGuardrail"):
        Task(description="d", expected_output="e", guardrail="some criterion")


def test_a_callable_guardrail_is_dropped_on_checkpoint():
    """A caveat for the write-up, not a problem for this arm.

    CREWAI_NATIVE is a single kickoff with no `@persist`, so nothing is
    checkpointed. An arm that persisted state would silently lose its
    guardrails on restore.
    """
    from crewai.utilities.guardrail import serialize_guardrail_for_json

    assert serialize_guardrail_for_json("a string criterion") == "a string criterion"
    with pytest.warns(UserWarning, match="cannot be JSON-serialized"):
        assert serialize_guardrail_for_json(lambda out: (True, out)) is None


# ---------------------------------------------------------------------------
# 2. our wiring
# ---------------------------------------------------------------------------

def test_there_is_a_criterion_for_every_artifact():
    from evaluation.pipeline_runner import ARTIFACT_FILES

    assert set(GUARDRAIL_DESCRIPTIONS) == set(ARTIFACT_FILES)
    for key, text in GUARDRAIL_DESCRIPTIONS.items():
        assert len(text) > 80, key


def test_the_criteria_claim_nothing_the_guardrail_cannot_see():
    """No criterion may name another artifact.

    `LLMGuardrail` receives one `TaskOutput`, so a description that said "and
    every screen's affordances are backed by the database schema" would be an
    instruction the judge cannot act on -- it would read as coverage and
    produce verdicts on an artifact it never saw. The single-artifact
    projection is the honest form, and the cost of it is recorded in
    agents/native_guardrails.py.
    """
    from evaluation.pipeline_runner import ARTIFACT_FILES

    others = {"database_schema": ("design", "cycle_plan", "support package"),
              "design": ("database schema", "cycle_plan"),
              "cycle_plan": ("database schema",),
              "requirements": ("design", "database schema", "cycle_plan")}
    for key, text in GUARDRAIL_DESCRIPTIONS.items():
        low = text.lower()
        for foreign in others.get(key, ()):
            assert foreign.lower() not in low, (
                f"{key}'s criterion names {foreign}, which its judge never sees")
    assert set(others) <= set(ARTIFACT_FILES)


def test_no_criterion_demands_a_field_the_enforced_schema_forbids():
    """The deadlock that cost a run, and it cannot be rebuilt.

    `output_json` forces the output into a Pydantic model; the guardrail then
    judges it against a text criterion. Both are CrewAI features, and they can
    contradict: the first `cycle_plan` criterion asked for a `description` per
    task, `CycleTaskModel` has `title` and no `description`, so the agent could
    not comply however often it retried. Three retries burned and the run died
    at the fourth task -- $1.05 for three of six artifacts. CrewAI detects none
    of this; it spends the budget and raises.

    So every field named in a criterion is backticked, and every backticked
    name must exist somewhere in that task's model.
    """
    import re
    import typing

    from agents.crew_tools import _MODELS

    def names(model, depth=0, seen=None):
        seen = seen if seen is not None else set()
        if model in seen or depth > 3:
            return set()
        seen.add(model)
        out = set(model.model_fields)
        for field in model.model_fields.values():
            stack = [field.annotation]
            while stack:
                ann = stack.pop()
                args = typing.get_args(ann)
                stack.extend(args)
                if hasattr(ann, "model_fields"):
                    out |= names(ann, depth + 1, seen)
        return out

    for key, text in GUARDRAIL_DESCRIPTIONS.items():
        model = _MODELS.get(key)
        assert model is not None, f"no enforced model for {key}"
        allowed = names(model)
        cited = set(re.findall(r"`([a-z_][a-z0-9_]*)`", text))
        assert cited, f"{key}'s criterion names no field in backticks"
        missing = sorted(cited - allowed)
        assert not missing, (
            f"{key}'s criterion demands {missing}, which {model.__name__} "
            f"cannot carry. Fields available: {sorted(allowed)}")


def test_the_object_handed_over_is_crewais_class_carrying_our_text():
    from crewai.tasks.llm_guardrail import LLMGuardrail

    class _Llm:
        pass

    llm = _Llm()
    rail = native_guardrail("design", llm)
    assert isinstance(rail, LLMGuardrail)
    assert rail.description == GUARDRAIL_DESCRIPTIONS["design"]
    assert rail.llm is llm, "the llm must be the one the task's agent would give"


def test_it_declines_rather_than_raises_when_it_cannot_build_one():
    assert native_guardrail("design", None) is None
    assert native_guardrail("not_an_artifact", object()) is None
    assert native_guardrail("", object()) is None


def test_the_module_touches_none_of_our_gate_machinery():
    """The point of the arm. If any of these appear, it is not CrewAI's quality.

    `applicable_fixes`, `targets_of` and the refusal guard have no equivalent
    in the framework, so the arm must do without them rather than borrow ours.
    """
    source = (ROOT / "agents" / "native_guardrails.py").read_text(encoding="utf-8")
    code = "\n".join(line for line in source.splitlines()
                     if not line.lstrip().startswith("#"))
    body = code.split('"""', 2)[-1]  # past the module docstring
    for ours in ("gate_of", "gate_accepted", "applicable_fixes", "targets_of",
                 "_refuse_regressive_repair", "RUN_WALL_CLOCK_S",
                 "MAX_REPAIR_CYCLES", "deterministic_quality"):
        assert ours not in body, f"native_guardrails reaches for our {ours}"


# ---------------------------------------------------------------------------
# 3. the arm attaches them, and no other arm does
# ---------------------------------------------------------------------------

@pytest.fixture
def built(monkeypatch):
    """Construct a pipeline without calling anything. Building is offline."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "stub-key-not-real")
    monkeypatch.setenv("CREWAI_DISABLE_TELEMETRY", "true")
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")

    def build(**kwargs):
        from agents.crew_pipeline import UnifiedCrewPipeline
        pipeline = UnifiedCrewPipeline("stub-key-not-real", memory=False, **kwargs)
        if not pipeline.tasks:
            pytest.skip("crew could not be constructed in this environment")
        return pipeline

    return build


def test_the_arm_attaches_a_guardrail_to_every_task(built):
    pipeline = built(full=True, native_guardrails=True)
    assert pipeline.native_guardrails is True
    assert pipeline.tasks, "no tasks were built"
    for key, task in pipeline.tasks.items():
        assert task.guardrail is not None, f"{key} carries no guardrail"
        assert task.guardrail_max_retries == CREWAI_GUARDRAIL_MAX_RETRIES, key
        assert task.guardrail.description == GUARDRAIL_DESCRIPTIONS[key]


def test_no_other_arm_carries_one(built):
    for kwargs in ({"full": True}, {"full": False}):
        pipeline = built(**kwargs)
        assert pipeline.native_guardrails is False
        for key, task in pipeline.tasks.items():
            assert task.guardrail is None, f"{kwargs} {key} gained a guardrail"
            assert not task.guardrails, f"{kwargs} {key} gained a guardrail chain"


def test_the_default_is_off_so_no_stored_arm_changes(built):
    from agents.crew_pipeline import UnifiedCrewPipeline

    default = inspect.signature(UnifiedCrewPipeline.__init__)
    assert default.parameters["native_guardrails"].default is False

    from evaluation import pipeline_runner as pr
    runner = inspect.signature(pr.run_crew_pipeline)
    assert runner.parameters["native_guardrails"].default is False
    # And the condition name only appears when it is asked for. Asserted on
    # behaviour rather than on the literal text of the expression: the
    # default chain gained a CREWAI_MAX branch above this one, and a test
    # that pinned the source string broke on an unrelated addition while
    # proving nothing extra.
    assert pr.run_crew_pipeline.__defaults__ is not None
    stub = {"id": 1, "domain": "d", "complexity": "Low", "input": "x"}
    import evaluation.pipeline_runner as runner_mod

    class _NoCrew:
        crew = None
        build_error = "stubbed: not built"

    original = runner_mod.UnifiedCrewPipeline if hasattr(
        runner_mod, "UnifiedCrewPipeline") else None
    assert original is None, (
        "run_crew_pipeline now imports the pipeline at module scope; this "
        "test patches the local import instead")
    import agents.crew_pipeline as cp
    saved = cp.UnifiedCrewPipeline
    try:
        cp.UnifiedCrewPipeline = lambda *a, **k: _NoCrew()
        assert pr.run_crew_pipeline(stub, "k").condition == "B3"
        assert pr.run_crew_pipeline(
            stub, "k", full=True).condition == "CREW_FULL"
        assert pr.run_crew_pipeline(
            stub, "k", full=True,
            native_guardrails=True).condition == "CREWAI_NATIVE"
    finally:
        cp.UnifiedCrewPipeline = saved


# ---------------------------------------------------------------------------
# 4. the driver can launch it, and cannot launch it by accident
# ---------------------------------------------------------------------------

@pytest.fixture
def arm_flags():
    """Snapshot every flag `set_arm` touches, and put them all back.

    These are module globals on six agent modules plus `core.llm`. A leaked
    one changes which path every later test takes, which is the kind of leak
    `tests/test_offline_arms.py`'s fixture exists to prevent.
    """
    import core.llm as llm
    from evaluation.crew_vs_direct import _agent_modules

    modules = list(_agent_modules())
    saved = [(m, getattr(m, "CREWAI_AVAILABLE", None)) for m in modules]
    saved_llm = getattr(llm, "CREWAI_AVAILABLE", None)
    try:
        yield
    finally:
        for module, value in saved:
            if value is not None:
                module.CREWAI_AVAILABLE = value
        if saved_llm is not None:
            llm.CREWAI_AVAILABLE = saved_llm


def test_the_driver_knows_the_arm():
    from evaluation.crew_vs_direct import ALL_CONDITIONS, CREWAI_NATIVE

    assert CREWAI_NATIVE == "CREWAI_NATIVE"
    assert CREWAI_NATIVE in ALL_CONDITIONS


def test_it_cannot_be_launched_by_accident():
    """The accident guard, and it is about money.

    The arm has never been run and is costed at $11 (every guardrail passes
    first time) to $44 (every task passes only on its fourth attempt) over
    five projects, with a fourth case where an exhausted budget raises and the
    run is lost. A default that can spend that without being asked for is not
    a default.
    """
    from evaluation.crew_vs_direct import (CONDITIONS, CREWAI_NATIVE,
                                           DEFAULT_CONDITIONS)

    assert CREWAI_NATIVE not in DEFAULT_CONDITIONS
    assert CREWAI_NATIVE not in CONDITIONS


def test_the_arm_turns_the_framework_on(arm_flags):
    """Behavioural, not a grep: the six module flags must actually flip."""
    import core.llm as llm
    from evaluation.crew_vs_direct import (CREWAI_NATIVE, _agent_modules,
                                           set_arm)

    assert set_arm(CREWAI_NATIVE) is True, "set_arm refused the arm"
    assert llm.CREWAI_AVAILABLE is True
    for module in _agent_modules():
        assert getattr(module, "CREWAI_AVAILABLE") is True, module.__name__


def test_the_dispatch_asks_for_the_native_guardrails():
    from evaluation import crew_vs_direct as cvd

    source = inspect.getsource(cvd.main) if hasattr(cvd, "main") else \
        (ROOT / "evaluation" / "crew_vs_direct.py").read_text(encoding="utf-8")
    assert "elif condition == CREWAI_NATIVE:" in source
    # Comments are stripped before the call is read. The first version of this
    # test was vacuous for exactly that reason: the branch carries a comment
    # explaining `memory=True`, so deleting the argument left the assertion
    # passing on the prose about it. Found by mutation, not by reading.
    branch = source.split("elif condition == CREWAI_NATIVE:", 1)[1][:900]
    code = "\n".join(line for line in branch.splitlines()
                     if not line.lstrip().startswith("#"))
    call = code.split("condition=condition", 1)[0]
    assert "native_guardrails=True" in call
    assert "full=True" in call
    # And with the framework's memory, so the intended difference from CREWAI
    # is only who owns the quality verdict.
    assert "memory=True" in call


def test_the_path_check_treats_it_as_a_unified_crew(tmp_path):
    """It stamps no `model_used`, like the other single-kickoff crew arms."""
    import json

    from evaluation.crew_vs_direct import CREWAI_NATIVE, _took_expected_path

    (tmp_path / "requirements.json").write_text(json.dumps({"features": []}))
    assert _took_expected_path(tmp_path, CREWAI_NATIVE) == "n/a (unified crew)"


def test_the_arm_does_not_go_through_our_flow(built):
    """Removing our gate leaves the router nothing to decide.

    `run_org_pipeline` is where `gate_of`, `applicable_fixes`, `targets_of`,
    the refusal guard and `RUN_WALL_CLOCK_S` live. CREWAI_NATIVE runs through
    `run_crew_pipeline` instead, and that is the finding rather than a
    shortcut: the Flow was hosting our decision.
    """
    from evaluation import pipeline_runner as pr

    source = inspect.getsource(pr.run_crew_pipeline)
    for ours in ("gate_of", "applicable_fixes", "targets_of",
                 "all_targets_refused", "RUN_WALL_CLOCK_S"):
        assert ours not in source, f"the native arm's runner reaches for {ours}"
