"""Native CrewAI multi-agent pipeline: ONE crew, six agents, chained tasks.

Contrast with the per-agent modules in this package. There, each agent owns a
private single-agent crew, and ordinary Python passes dictionaries from one to
the next -- CrewAI never sees a pipeline, only six unrelated one-agent jobs.
Here CrewAI owns the sequencing: every task declares ``context=[...]`` naming
the tasks whose output it consumes, and a single ``kickoff()`` runs the chain.

Three consequences worth knowing before using this path:

1. Task descriptions no longer interpolate upstream artifacts. In the per-agent
   modules the design prompt embeds the requirements JSON via an f-string; here
   the requirements arrive through ``context``, and the description only says
   what to do with them.

2. There is no per-agent fallback. The single-agent modules each degrade to a
   direct Anthropic call when orchestration fails. A crew-level kickoff either
   completes or raises, so a failure anywhere loses the whole run. This is a
   real robustness regression and the main cost of the change.

3. Token usage becomes measurable. ``CrewOutput.token_usage`` reports the whole
   chain, which the per-agent path cannot provide.

This module is additive: nothing in agents/*.py changes, so both coordination
strategies can be run and compared on identical inputs.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import tempfile
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional

from core.constants import (DEFAULT_MODEL, MAX_EXECUTION_TIME, DESIGN_MAX_EXECUTION_TIME,
                            MEMORY_DEFAULT, MEMORY_EMBEDDER,
                            FULL_MAX_EXECUTION_TIME, FULL_DESIGN_MAX_EXECUTION_TIME,
                            CREW_RUN_WALL_CLOCK_S, MANAGER_MAX_ITER,
                            MANAGER_MAX_EXECUTION_TIME, MANAGER_MAX_RPM)
from core.llm import CREWAI_AVAILABLE, Agent, Task, Crew, Process, get_llm
from core.models import (
    PYDANTIC_AVAILABLE,
    RequirementsOutputModel,
    DatabaseSchemaModel,
    DesignOutputModel,
    CyclePlanOutputModel,
    QualityReportOutputModel,
    SupportGovernanceOutputModel,
)
from core.prompts import (
    UPSTREAM_FROM_CONTEXT,
    build_requirements_prompt,
    build_database_prompt,
    build_planning_prompt,
    build_quality_prompt,
    build_support_prompt,
    repair_preamble,
    required_fixes_block,
)
from core.prompts import REPAIR_ARTIFACT_MAX_CHARS
from core.design_catalog import expand as expand_catalog
from core.instructor_json_mode import apply as _use_json_repair_mode
from agents.quality_agent import _with_plan_defects
from agents.crew_tools import counters as tool_counters
from agents.crew_tools import publish as publish_artifact
from agents.crew_tools import reset as reset_artifacts
from agents.crew_tools import tools_for
from core.utils import parse_json_from_text
from utils.io_suppression import suppress_stderr, suppress_io

#: Artifact keys, in execution order. Matches the per-agent pipeline exactly so
#: downstream tooling (scaffold renderer, SBR harness) works on either path.
STEP_KEYS = ["requirements", "database_schema", "design", "cycle_plan",
             "quality_report", "support_package"]

_JSON_RULE = (
    "Output ONLY a single JSON object. No markdown fences, no commentary. "
    "Start with { and end with }."
)


def _agent_specs() -> List[Dict[str, Any]]:
    """Role/goal/backstory per agent, lifted verbatim from the federated modules.

    Generated from agents/*.py so the two topologies frame their agents
    identically. Role framing is a strong driver of LLM behaviour, so a
    paraphrase here would confound the B2/B3 comparison exactly as a
    reworded task prompt would. If you change a role in an agent module,
    re-sync this list.
    """
    return [
        {
            "key": 'requirements',
            "role": 'Software Requirements Analyst',
            "goal": 'Analyze user requirements and OUTPUT a complete JSON object with features, technical requirements, and user roles. You must produce the actual JSON output, not just think about it.',
            "backstory": 'You are an expert software requirements analyst with years of experience \n            in breaking down complex ideas into structured, actionable requirements. You excel at \n            identifying features, prioritizing them, and creating comprehensive technical specifications.\n            You always produce complete, valid JSON outputs without unnecessary explanations.',
        },
        {
            "key": 'database_schema',
            "role": 'Database Agent',
            "goal": 'Produce a clear, minimal database schema (tables, columns, relationships) from software requirements.',
            "backstory": 'You are a database architect. You derive practical schemas from requirements and output structured JSON.',
        },
        {
            "key": 'design',
            "role": 'UI/UX Design Specialist',
            "goal": 'OUTPUT a complete JSON object with UI/UX design specifications including components, icons, images, and realistic app previews. You must produce the actual JSON output, not just think about it.',
            "backstory": 'You are a senior product designer and UI/UX architect with extensive experience \n            creating production-ready, polished mobile applications. You think like a real product team, \n            prioritizing clarity, usability, and visual hierarchy. You excel at translating requirements \n            into detailed design specifications that resemble real iOS/Android apps, not wireframes. \n            Your designs are intentional, well-structured, and suitable for interactive prototypes. \n            You always produce complete, valid JSON outputs without unnecessary explanations.',
            "max_execution_time": DESIGN_MAX_EXECUTION_TIME,
        },
        {
            "key": 'cycle_plan',
            "role": 'Planning Manager Agent',
            "goal": 'Create a short-term MVP execution plan suitable for rapid development.',
            "backstory": 'You are an experienced project planner. You produce lightweight, immediately executable plans for single-developer or small-team MVP scenarios with fast delivery.',
        },
        {
            "key": 'quality_report',
            "role": 'Quality Manager Agent',
            "goal": 'Evaluate requirements, design, and database schema for completeness and consistency.',
            "backstory": 'You are a quality assurance expert. You inspect artifacts and produce gate decisions with clear issues and required fixes.',
        },
        {
            "key": 'support_package',
            "role": 'Support Manager Agent',
            "goal": 'Produce support governance artifacts from project state.',
            "backstory": 'You manage baselines, app documentation, and glossary for software projects.',
        },
    ]


def _task_specs() -> Dict[str, Dict[str, Any]]:
    """Description, expected output, and schema per task.

    Every description comes from ``core.prompts`` -- the same builders the
    federated agents use -- so the two topologies issue identical instructions.
    The only substitution is ``UPSTREAM_FROM_CONTEXT`` in place of an inline
    artifact, which is forced by the topology: a unified crew propagates prior
    output through ``context`` rather than by string interpolation. Without this
    sharing, any measured B2/B3 difference could be prompt wording rather than
    coordination, and the comparison would be worthless.

    ``{user_input}`` is interpolated by CrewAI from ``kickoff(inputs=...)``.
    """
    from agents.design_agent import DesignGenerationAgent

    ctx = UPSTREAM_FROM_CONTEXT
    return {
        "requirements": {
            # The federated path appends the transcript; here CrewAI substitutes
            # {user_input} at kickoff, so the placeholder stands in for it.
            "description": build_requirements_prompt("{user_input}"),
            "expected_output": (
                "A complete, valid JSON object starting with { and ending with }, containing: "
                "project_name, features, technical_requirements, user_roles. "
                "No markdown, no explanations, only JSON."
            ),
            "output_json": RequirementsOutputModel,
            "context": [],
        },
        "database_schema": {
            "description": build_database_prompt(ctx),
            "expected_output": (
                "A JSON object with tables and assumptions. Use common SQL types "
                "(uuid, int, bigint, varchar, text, timestamp, boolean, json)."
            ),
            "output_json": DatabaseSchemaModel,
            "context": ["requirements"],
        },
        "design": {
            "description": DesignGenerationAgent._build_task_prompt(ctx),
            "expected_output": (
                "A JSON object with design_overview, color_scheme, typography, navigation, "
                "screens, and ui_components. No markdown, only JSON."
            ),
            "output_json": DesignOutputModel,
            "context": ["requirements", "database_schema"],
        },
        "cycle_plan": {
            "description": build_planning_prompt(ctx, ctx),
            "expected_output": "A JSON object with plan_name, tasks, and risks.",
            "output_json": CyclePlanOutputModel,
            "context": ["requirements", "design"],
        },
        "quality_report": {
            "description": build_quality_prompt(ctx, ctx, ctx),
            "expected_output": (
                "A quality inspection report with gate decision (PASS/FAIL), checklist "
                "results, issues, and required fixes."
            ),
            "output_json": QualityReportOutputModel,
            "context": ["requirements", "database_schema", "design"],
        },
        "support_package": {
            "description": build_support_prompt(ctx, ctx, ctx, ctx),
            "expected_output": (
                "A JSON object with app_documentation, baseline_artifacts, and glossary."
            ),
            "output_json": SupportGovernanceOutputModel,
            "context": ["requirements", "database_schema", "design", "cycle_plan"],
        },
    }


# ---------------------------------------------------------------------------
# Guardrails
# ---------------------------------------------------------------------------
# There are none any more, and that is the point. `_guardrails_for` returns an
# empty chain for every task.
#
# The history, because the empty chain is a decision and not an oversight.
# Two guardrails lived here to close an asymmetry: the direct path's agent
# methods ran bounded repairs that the crew path never got, because the crew
# path does not call those methods -- it rebuilds the same prompt as a CrewAI
# Task. `_database_guardrail` mirrored `_validate_schema` -> `_fix_schema`,
# and `_design_coverage_guardrail` mirrored the design agent's one re-run on
# an uncovered feature, with `guardrail_max_retries = 1` so the crew got the
# same single round rather than CrewAI's default three.
#
# Two things then went wrong with that answer, and both were measured.
#
# The mirror had drifted. A later change widened the direct path's design
# repair to the component catalog and to `core.design_checks`, and nothing
# widened the guardrail. Counted over the stored design artifacts: the one
# check the guardrail mirrored -- `uncovered_features` -- fires 0.00 times
# per run in every arm, so the guardrail equalised nothing at all, while the
# two unmirrored checks fire on 100% of runs in every arm (catalog 46-68,
# design_checks 1.00-4.30). The asymmetry it claimed to close was wide open
# and pointed at `design_checks`, which is also the metric the arms were
# being compared on.
#
# And equalising was the wrong instrument regardless. This study asks whether
# the framework's own gate and repair cycle buy anything; putting a repair on
# both sides of that question narrows the thing being measured towards zero
# by construction. A null result arrived at that way is manufactured.
#
# So both paths are single-pass now. The agents generate once and judge
# nothing about their own content -- see agents/design_agent.generate_design
# and the note inside DatabaseAgent.generate_schema -- and every loop left in
# the study belongs to an arm that declares one: CREWAI's gate and bounded
# cycle, or NOCREW_CYCLES', which is the same cycle without the framework.
#
# What is NOT a guardrail and stays: transport and parse retries on both
# paths, `expand_catalog` on both paths, and CrewAI's own iteration inside
# the CREWAI arm.
#
# `_as_dict` and `_failsafe` are kept. They cost nothing unused, and they are
# what a future guardrail would have to be built out of -- including the
# reason a guardrail must never raise, which is recorded in `_failsafe` and
# was expensive to learn.
def _as_dict(task_output: Any) -> Optional[Dict[str, Any]]:
    """The artifact behind a TaskOutput, or None if it is not a dict."""
    try:
        got = UnifiedCrewPipeline._artifact_from(task_output)
    except Exception:  # noqa: BLE001 -- a checker must never fail a run
        return None
    return got if isinstance(got, dict) and "error" not in got else None


def _failsafe(check: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """Make a guardrail incapable of failing a run by raising.

    ``process_guardrail`` (crewai/utilities/guardrail.py:172) wraps the call in
    a try that catches only ``HookAborted`` and re-raises it; anything else
    propagates and takes the task, and with it the run. That is a real hazard
    for these checks rather than a theoretical one: ``_validate_schema`` does
    ``table.get("name")`` over whatever sits in ``tables``, so a model that
    emits ``"tables": ["users"]`` raises AttributeError inside the guardrail
    and kills a run that would otherwise have completed.

    A checker that breaks must cost nothing. On any exception this passes the
    output through unchanged, which is the behaviour the arm had before
    guardrails existed -- the asymmetry stays open for that one artifact
    instead of the run being lost.
    """
    def guarded(task_output: Any):
        try:
            return check(task_output)
        except Exception:  # noqa: BLE001 -- deliberate: see the docstring
            return (True, task_output)
    return guarded


def _schema_guardrail(key: str) -> Callable[[Any], Any]:
    """The artifact must validate against the model the task declares."""
    def check(task_output: Any):
        from agents.crew_tools import _MODELS
        got = _as_dict(task_output)
        if got is None:
            return (False, "The output is not a single JSON object. Return one "
                           "JSON object only, with no prose and no markdown.")
        model = _MODELS.get(key)
        if model is None:
            return (True, task_output)
        try:
            model(**got)
        except Exception as exc:  # noqa: BLE001 -- the message goes to the agent
            return (False, f"The JSON does not satisfy the required schema. "
                           f"Fix exactly these problems and return the whole "
                           f"object again:\n{str(exc)[:1200]}")
        return (True, task_output)
    return check


def _guardrails_for(key: str) -> List[Callable[[Any], Any]]:
    """No guardrails, for any task. See the block above for why.

    `_schema_guardrail` is defined and deliberately not used here, as it was
    before, and the numbers behind that have now been re-measured over every
    stored design artifact rather than the 30 the earlier note counted:

        crew arms (CREW, CREWAI, CREW_FULL)   0 violations of 47
        NOCREW                               10 violations of 40
        ANTHROPIC                             5 of 5,  B0  17 of 17

    The earlier note named `ui_components[].type` as the cause. That is
    stale; the violations are missing required fields -- `screens[].purpose`
    in all ten, and `responsive_design` and `accessibility` in nine.

    Two consequences. Enabling it on the crew arm would be inert, since the
    crew arm already satisfies its own declared contract every time -- so it
    cannot be the thing that distinguishes CREWAI. And the direct path has no
    Pydantic-validation retry, so adding one here would open an asymmetry in
    the opposite direction, in the one measure where the crew does hold a
    real advantage. That advantage is worth reporting as it stands: it is
    schema conformance, it is 0/47 against 10/40, and it owes nothing to any
    repair either arm was given.
    """
    return []


GUARDRAIL_MAX_RETRIES = 1


@contextmanager
def _isolated_memory(directory: Optional[str]) -> Iterator[Optional[str]]:
    """Point crew memory at a directory of this run's own, then put it back.

    Memory lands in ``$CREWAI_STORAGE_DIR/memory`` when that variable is set
    and in a shared platform data directory when it is not
    (``crewai/memory/storage/lancedb_storage.py:69-75``). The shared default
    is the problem: every run on the machine would read and write one store,
    so the second run of a sweep would recall the first one's work and ten
    repeats would stop being ten independent samples. That is the reason
    memory was off, and it is a measurement failure rather than a nuisance --
    it would inflate later runs in a way no metric would show.

    A fresh directory per run makes recall physically impossible across runs.
    The variable is restored on the way out, including on an exception, so one
    pipeline cannot leave the next one pointed at its store.

    This only sets and restores the variable; it does not create or delete the
    directory. The first version did both, and that was wrong: the crew is
    built inside one of these blocks and kicked off inside another, so a
    temporary directory made and removed per block meant construction and
    kickoff used two different stores and whatever memory was written while
    building was discarded. The directory is now owned by the pipeline for its
    whole life.
    """
    if directory is None:
        yield None
        return
    previous = os.environ.get("CREWAI_STORAGE_DIR")
    os.environ["CREWAI_STORAGE_DIR"] = directory
    try:
        yield directory
    finally:
        if previous is None:
            os.environ.pop("CREWAI_STORAGE_DIR", None)
        else:
            os.environ["CREWAI_STORAGE_DIR"] = previous


@contextmanager
def _wall_clock_cap(seconds: int) -> Iterator[None]:
    """Raise ``TimeoutError`` in this thread after ``seconds``, then restore.

    A guard of our own, because crewai's does not bind. Its
    ``max_execution_time`` raises on time and then blocks in
    ``ThreadPoolExecutor.__exit__`` waiting for the worker it just abandoned
    (``crewai/agent/core.py:946``; ``core.constants`` records the upstream
    PRs). Every per-call deadline is finite now, but seven agents' ceilings
    still compose, so a single run keeps a stated budget of its own.

    A signal rather than a watchdog thread: only a signal interrupts the main
    thread while it sits in a blocking C call, which is precisely where the
    113-minute hang lived -- a watchdog thread could set a flag that nobody
    would ever look at. Off the main thread, or on a platform without
    ``SIGALRM``, this is deliberately a no-op and the per-call timeouts stay
    the only guard; the UI calls from a worker thread, and a crash there would
    be worse than a long wait.
    """
    if seconds <= 0 or threading.current_thread() is not threading.main_thread():
        yield
        return

    def _fire(signum: int, frame: Any) -> None:
        raise TimeoutError(f"crew kickoff exceeded its {seconds}s wall-clock cap")

    try:
        previous = signal.signal(signal.SIGALRM, _fire)
    except (ValueError, AttributeError, OSError):
        yield
        return

    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


#: The cap above which the artifact being repaired is omitted rather than
#: truncated, re-exported from `core.prompts` where the repair text now lives.
#: It is imported rather than defined here because the direct arm reads the
#: same constant: when only this module held it, only this module's repair
#: pass embedded the artifact at all. The name stays bound here so a test may
#: lower this arm's cap -- but lowering one arm's alone makes the arms
#: incomparable, which is the whole lesson of MEASURES.md section 8. The
#: `from core.prompts import` above is what binds it; there is deliberately no
#: assignment here, so the value cannot drift from the one the direct arm uses.

#: CrewAI's own placeholder pattern, mirrored from
#: `crewai.utilities.string_utils._VARIABLE_PATTERN`.
#:
#: `interpolate_only` raises KeyError for every `{name}` in a task description
#: or expected_output that is absent from `kickoff(inputs=...)`, and doubling
#: the braces does NOT escape it -- crewai 1.15.47 offers no escape mechanism
#: at all. `tests/test_crew_brace_inputs.py` pins this pattern against the
#: installed library, so a version bump that widens it fails a test instead of
#: killing a paid run.
_BRACE_VAR = re.compile(r"\{([A-Za-z_][A-Za-z0-9_\-]*)}")


def brace_identity_inputs(texts: Iterator[str],
                          inputs: Dict[str, Any]) -> Dict[str, Any]:
    """`inputs` plus every brace name the crew's own text carries, mapped to itself.

    A task description on this path carries artifact JSON appended verbatim --
    dependencies owned by an earlier kickoff, a repair pass's current version,
    and the gate's required fixes -- and an artifact may legitimately contain
    braces. Project 3 asks for a reminder message template, so the design it
    produces holds `{{patient_name}}`; CrewAI then demanded `patient_name` in
    the inputs and killed the second kickoff in 0.2s, before any API call
    (`runs_p3_diagnostic`, and the UNKNOWN gate in `runs_repair_post`).

    Mapping each such name to ``"{name}"`` makes CrewAI's substitution an
    identity, so the text the agent reads is byte-for-byte the text this
    pipeline wrote, and the direct arm's agent reads the same bytes. Names
    already in `inputs` are left alone, so `{user_input}` still interpolates.
    """
    out = dict(inputs)
    for text in texts:
        for name in _BRACE_VAR.findall(text or ""):
            out.setdefault(name, "{" + name + "}")
    return out


class UnifiedCrewPipeline:
    """One crew, six agents, six context-chained tasks, a single kickoff.

    Naming, because the measurements turn on it: the default configuration
    (``full=False``) is the FLOOR, not "the organization". It runs
    ``max_iter=1`` against CrewAI's default of 25, with no tools, no
    delegation and no memory -- the least agentic arrangement the framework
    permits, chosen as a clean control. Any null result reported from it is a
    result about role-framed prompt chaining, and calling it a result about
    agentic coordination invites the one objection it cannot answer. The arm
    that carries that claim is ``full=True``.

    Args:
        api_key: Anthropic key. Only used to fail fast when absent; the LLM
            itself is built by ``core.llm.get_llm()`` from the environment.
        allow_delegation: When True, agents receive CrewAI's delegate and ask
            tools and can address any coworker in the crew. Off by default:
            delegation makes execution order emergent, which is exactly the
            property the sequential pipeline was chosen to avoid. Turn it on
            deliberately, as an experiment, not as a default.
        max_iter: Reasoning iterations per agent. Delegation is implemented as
            a tool call and therefore needs more than one iteration to happen at
            all, so raising this is a precondition for delegation being real.
        full: Turn on the coordination features the sequential crew leaves
            unused, so that "the framework was not used properly" stops being a
            defensible objection to a null result. It implies
            ``allow_delegation`` and raises ``max_iter``, and additionally sets:

            * ``Process.hierarchical`` with a ``manager_agent`` we build
              ourselves (see ``_build_manager``) -- a manager that assigns and
              reviews work instead of a fixed order. The tasks deliberately
              carry no ``agent`` in this mode, which is what CrewAI's docs
              require and what gives the manager all six specialists as
              delegation candidates rather than one;
            * ``planning`` left OFF on purpose -- the manager already plans,
              and CrewAI's standalone planner reads ``task.agent``, which the
              hierarchical contract forbids us to set (see the crew kwargs);
            * ``reasoning=True`` per agent -- an explicit think-first step;
            * ``cache=True`` and ``respect_context_window=True``;
            * a tool set per agent (``agents/crew_tools.py``) -- schema
              validation, foreign-key and traceability checks, WCAG contrast
              and reading an earlier agent's artifact. Coordination features
              exist for agents that act; without tools most of the framework
              stays idle whatever else is switched on. Read that module's
              header before reporting results from this arm: the tools can
              compute three of the measures the evaluator scores, so CREW_FULL
              differs from CREW by coordination *and* capability.

            Both manager and planner use ``get_llm()``, the same model every
            other arm uses, so the contrast stays about coordination.

            **Memory is deliberately left off.** ``Crew(memory=True)`` needs an
            embedder, and the default provider is OpenAI; with an OPENAI_API_KEY
            present in the environment it would quietly add a second vendor to a
            comparison that is supposed to hold the model fixed. Enabling it
            would measure two things at once.
    """

    def __init__(
        self,
        api_key: str,
        allow_delegation: bool = False,
        max_iter: int = 1,
        full: bool = False,
        usage_at: Optional[Callable[[], Dict[str, Any]]] = None,
        memory: Optional[bool] = None,
        memory_dir: Optional[str] = None,
        keys: Optional[List[str]] = None,
        seed: Optional[Dict[str, Any]] = None,
        extra_instruction: str = "",
        instruction_for: Optional[Any] = None,
        native_guardrails: bool = False,
        maximal: bool = False,
    ) -> None:
        self.api_key = api_key
        self.full = full
        #: Why construction failed, when it did. Empty otherwise.
        #:
        #: `_build` has three handlers that leave the pipeline empty and
        #: return -- Agent, Task and Crew -- and all three used to discard the
        #: exception. The cost of that showed up the first time CI ran this
        #: suite on a machine without a warm environment: the only thing any
        #: report could say was "CrewAI unavailable or crew not initialized",
        #: which names the symptom and not one fact about the cause. A sweep
        #: that loses the arm has to be re-run to find out why, and a re-run
        #: of a paid arm is the expensive way to read an exception.
        #:
        #: It changes nothing an arm does. Only what a failure can say.
        self.build_error: str = ""
        # Condition CREWAI_NATIVE. Attaches CrewAI's own `LLMGuardrail` to
        # every task and lets the framework own the quality verdict, the
        # feedback and the retry budget. Off everywhere else, so no stored arm
        # changes behaviour; see agents/native_guardrails.py for what the
        # framework supplies and for the three pieces of ours that have
        # nowhere to go inside it.
        self.native_guardrails = bool(native_guardrails)
        # Condition CREWAI_MAX. Turns on every CrewAI capability that can
        # coexist with the others -- crew planning, knowledge, skills, the
        # framework's artifact store, its RPM controller, its tool-failure
        # policy, checkpointing, streaming, all four kickoff/step callback
        # surfaces, per-agent planning_config, a SECOND guardrail on the agent
        # beside the task's, async execution where the dependency graph allows
        # it, and one ConditionalTask. `agents/native_maximal.py` holds the
        # inventory, including the features that CANNOT be on and the source
        # line that forbids each.
        #
        # Implies native_guardrails: the maximal arm is the native arm plus
        # everything else, so the task guardrail is part of it by definition.
        self.maximal = bool(maximal)
        if self.maximal:
            self.native_guardrails = True
        #: Counts from CrewAI's four interception hooks, when maximal.
        self.hook_counts: Dict[str, int] = {}
        #: What the maximal arm turned on, for metrics.json.
        self.maximal_applied: List[str] = []
        # Built once and shared by the crew and all six agents. A knowledge
        # source embeds its content when it is added, so building one per
        # agent would embed the same contract six times over.
        self._maximal_knowledge_cache: Optional[List[Any]] = None
        self._maximal_skills_cache: Optional[List[str]] = None
        # Before any task is built. A Task with `output_json` repairs an
        # invalid output through `instructor`, which defaults to a forced
        # `tool_choice` -- a 400 on every model this project runs, so the
        # repair silently costs the artifact it was meant to save. Idempotent,
        # and applied here so the app gets it too, not only the sweep.
        # See core/instructor_json_mode.py.
        _use_json_repair_mode()
        # Crew memory, off unless asked for, because turning it on changes
        # what the arm is. When on, the embedder is the local ONNX model so no
        # second vendor enters, and `memory_dir` is this run's own store --
        # "" means a temporary directory that is created and deleted here,
        # which is what a sweep wants so repeats stay independent. A real path
        # is kept, for an experiment that is deliberately measuring what
        # accumulates across cycles.
        self.memory = MEMORY_DEFAULT if memory is None else bool(memory)
        # Resolved once, here, and owned for this pipeline's whole life -- the
        # crew is built in one isolation block and kicked off in another, so a
        # directory that came and went per block would split the store in two.
        # A caller's path is used as given, and kept, which is what measuring
        # accumulation across cycles needs; otherwise a temporary directory of
        # our own, which the OS reaps.
        self.memory_dir: Optional[str] = None
        if self.memory:
            self.memory_dir = (memory_dir if memory_dir
                               else tempfile.mkdtemp(prefix="crew_memory_"))
        # Returns the cumulative token usage so far, if the caller has a
        # counter. Injected rather than imported because the counter lives in
        # evaluation/ and this module must not depend on it.
        #
        # It buys the figure the study actually needs. usage.json is a whole-run
        # total, so when a run ends mid-chain its cost cannot be attributed:
        # one measured run spent 47% of its calls on a design task that failed,
        # and dividing the run total by the two artifacts that did finish
        # charged them with that failure -- it reported 229,723 tokens per
        # artifact where the real figure was at most 121,126. Per-task deltas
        # make an incomplete run yield a cost per finished artifact directly,
        # which also means the arm no longer has to reach 6/6 to be measurable.
        self.usage_at = usage_at
        if full:
            allow_delegation = True
            # Delegation is a tool call, so one pass cannot reach it; but this
            # number is a multiplier, not a count. The executor these agents
            # actually run -- `crewai.experimental.agent_executor.AgentExecutor`,
            # not the `crew_agent_executor` the docs and most reading point at
            # -- sets `max_method_calls = max_iter * 10` at its line 242. So 5
            # meant a budget of 50 and 3 means 30. Two instrumented runs were
            # cut off by the wall clock with 463 and then 149 model calls, so
            # the multiplier is where the cost lives.
            max_iter = max(max_iter, 3)
        self.crew: Optional[Any] = None
        self.tasks: Dict[str, Any] = {}
        self.agents: Dict[str, Any] = {}
        self._task_order: List[str] = []
        # True only if we had to let CrewAI build the unbounded manager.
        self.manager_degraded = False

        # Which of the six this crew owns, and the artifacts it is handed from
        # outside. A Flow that orchestrates several crews needs both: each
        # crew builds only its own tasks, and a dependency that lives in an
        # earlier crew arrives as a finished artifact instead of as a
        # ``context`` task object. Defaults keep the single-kickoff arms byte
        # for byte unchanged -- every key, nothing seeded.
        self.keys: List[str] = [k for k in STEP_KEYS if k in set(keys)] if keys else list(STEP_KEYS)
        self.seed: Dict[str, Any] = dict(seed or {})
        self.extra_instruction = extra_instruction or ""
        # Which tasks the extra instruction is for: one key, several keys, or
        # None for all of them. A repair crew holds the artifacts being
        # rewritten AND the reviewer that re-checks them, and the reviewer
        # must not be handed the list of fixes -- it would then be grading
        # against a different prompt than the first review used, and the
        # gate's two verdicts would not be comparable.
        if instruction_for is None:
            self.instruction_for: Optional[frozenset] = None
        elif isinstance(instruction_for, str):
            self.instruction_for = frozenset({instruction_for})
        else:
            self.instruction_for = frozenset(str(k) for k in instruction_for)

        if not CREWAI_AVAILABLE:
            return

        # The manager and the planner are not one of the six, so they take the
        # default configuration. Each specialist gets its own LLM below.
        llm = get_llm()
        specs = [sp for sp in _agent_specs() if sp["key"] in set(self.keys)]
        task_specs = _task_specs()

        # 1. Build every agent first -- a crew's roster is its address book, so
        #    all agents must exist before any task can name a coworker.
        for spec in specs:
            kwargs = {
                "role": spec["role"],
                "goal": spec["goal"],
                "backstory": spec["backstory"],
                "verbose": False,
                "allow_delegation": allow_delegation,
                "max_iter": max_iter,
                "max_execution_time": spec.get("max_execution_time", MAX_EXECUTION_TIME),
            }
            if full:
                # The full arm's ceilings, which are larger because its agents
                # do more inside one task: delegation, reasoning and tool
                # calls on top of the generation. The lean arm keeps the
                # originals, so CREW is unaffected. See core.constants for the
                # ordering these have to satisfy.
                kwargs["max_execution_time"] = (
                    FULL_DESIGN_MAX_EXECUTION_TIME if spec["key"] == "design"
                    else FULL_MAX_EXECUTION_TIME)
            if full:
                kwargs["reasoning"] = True
                kwargs["respect_context_window"] = True
                # Tools are what make the role a capability rather than a
                # label; see agents/crew_tools.py, including the confound it
                # introduces. CREW_FULL only -- the lean arms stay text-only.
                agent_tools = tools_for(spec["key"])
                if agent_tools:
                    kwargs["tools"] = agent_tools
            # Per-agent, not one shared LLM. ``get_llm()`` with no argument
            # hands back the default token budget and the default timeout, so
            # a single shared instance gave the design agent the lighter
            # budget of the other five: 16000 max_tokens where the direct path
            # grants it 32000 via direct_call_kwargs("design"). The constants
            # file records that 16000 truncated design JSON mid-list, so the
            # orchestrated arm was being handicapped on the longest artifact
            # by the wiring rather than by the framework. It also means a
            # MODEL_<AGENT> override reaches the crew path at last.
            agent_llm = get_llm(spec["key"]) or llm
            if agent_llm is None:
                # Refuse rather than let CrewAI choose. An Agent built without
                # `llm` does not fall back to whichever provider you have a key
                # for -- `utilities/llm_utils.py:103` reads MODEL / MODEL_NAME /
                # OPENAI_MODEL_NAME and otherwise hardcodes
                # `DEFAULT_LLM_MODEL = "gpt-4.1-mini"`. Verified: with
                # ANTHROPIC_API_KEY set and OPENAI_API_KEY removed,
                # `Agent(role=..., goal=..., backstory=...)` still resolves to
                # OpenAICompletion/gpt-4.1-mini. A study that holds the model
                # fixed would then be measuring a different vendor, and nothing
                # would say so: metrics.json records our own constant, and the
                # usage probe accepts `prompt_tokens`, so OpenAI replies would
                # be counted as if they were Anthropic's. get_llm() returns
                # None on a missing key or a construction error, so this is
                # reachable. Returning here leaves self.agents empty, which the
                # callers already treat as "crew unavailable" and answer on the
                # direct Anthropic path.
                self.agents = {}
                return
            kwargs["llm"] = agent_llm
            if self.maximal:
                self._apply_maximal_agent(kwargs, spec["key"], agent_llm)
            try:
                with suppress_stderr():
                    self.agents[spec["key"]] = Agent(**kwargs)
            except Exception as exc:
                self._note_build_error(f"Agent({spec['key']})", exc)
                self.agents = {}
                return

        # 2. Build tasks in order, wiring context to the already-built tasks.
        for spec in specs:
            key = spec["key"]
            tspec = task_specs[key]
            # A dependency this crew owns travels through CrewAI's own
            # `context`; one owned by an earlier crew cannot, because its Task
            # object belongs to a crew that has already finished. Those arrive
            # as text appended to the description -- the same artifact, by the
            # only route a separate kickoff leaves open.
            description = tspec["description"]
            handed = [dep for dep in tspec["context"]
                      if dep not in self.tasks and dep in self.seed]
            for dep in handed:
                description += (
                    f"\n\n### {dep} (produced earlier in this project; "
                    f"treat as given)\n```json\n"
                    f"{json.dumps(self.seed[dep], ensure_ascii=False)[:20000]}\n```"
                )
            if self.extra_instruction and (self.instruction_for is None
                                           or key in self.instruction_for):
                # A repair pass is not a fresh generation, and appending the
                # fixes to the normal task description made it one: the agent
                # was asked to produce the artifact again *and* honour the
                # fixes. The stored runs show what that cost -- one Medium
                # issue going in and two or three coming out
                # (runs_sonnet55_d32/CREWAI), because a 32000-token
                # regeneration at temperature returns a *different* design,
                # which then mismatches the schema regenerated beside it in
                # the same pass. The cycle diverged instead of converging.
                #
                # So the version being replaced is handed back with an
                # explicit change-only-this instruction. `self.seed` is what
                # the run has so far, which for a repair target is exactly
                # that version.
                # Both texts come from core.prompts, which the direct arm's
                # three repairable agents also call through
                # `with_review_feedback`. Held in one place because when this
                # module held its own copy, this arm was the only one that
                # asked for an edit instead of a regeneration -- see
                # MEASURES.md section 8 and tests/test_repair_prompt_parity.py.
                description += repair_preamble(key, self.seed.get(key),
                                               REPAIR_ARTIFACT_MAX_CHARS)
                description += required_fixes_block(
                    self.extra_instruction[:4000])
            kwargs = {
                "name": key,
                "description": description,
                "expected_output": tspec["expected_output"],
                "context": [self.tasks[dep] for dep in tspec["context"]
                            if dep in self.tasks],
            }
            if not full:
                # Sequential only, and required there: Crew.validate_tasks
                # raises "Agent is missing in the task" when the process is
                # sequential and a task has no agent.
                #
                # Omitted under hierarchical, and that is the whole point.
                # CrewAI's docs say "Tasks are not pre-assigned; the manager
                # allocates tasks to agents based on their capabilities", and
                # `crew.py:1866` enforces it in a way that is easy to miss:
                #
                #     if task.agent:
                #         _inject_delegation_tools(tools, task.agent, [task.agent])
                #     else:
                #         _inject_delegation_tools(tools, self.manager_agent, self.agents)
                #
                # With an agent pinned to the task, the delegation tool is
                # built for that agent with a coworker list of exactly
                # itself -- it can only delegate to itself. Leaving it off
                # gives the tool to the manager with all six specialists as
                # candidates, which is the intended shape and the reason the
                # old configuration burned 136 calls on two artifacts.
                kwargs["agent"] = self.agents[key]
            if PYDANTIC_AVAILABLE and tspec.get("output_json") is not None:
                kwargs["output_json"] = tspec["output_json"]
            if PYDANTIC_AVAILABLE:
                # Both arms, because the point is to match what the direct
                # path already does, not to give the full arm something extra.
                # Only two tasks get one; the rest are left alone rather than
                # handed an empty list.
                rails = _guardrails_for(key)
                if rails:
                    kwargs["guardrails"] = rails
                    kwargs["guardrail_max_retries"] = GUARDRAIL_MAX_RETRIES
            if self.native_guardrails:
                # CREWAI_NATIVE, and it replaces nothing above: `_guardrails_for`
                # is empty for every task, so these are the only guardrails any
                # arm carries. The llm is read off the agent CrewAI would have
                # taken it from, because a bare string guardrail raises
                # "Agent is required to use LLMGuardrail" and `task.agent` is
                # deliberately unset under hierarchical.
                from agents.native_guardrails import (
                    CREWAI_GUARDRAIL_MAX_RETRIES, native_guardrail)
                agent_for_llm = self.agents.get(key)
                rail = native_guardrail(key, getattr(agent_for_llm, "llm", None))
                if rail is not None:
                    kwargs["guardrail"] = rail
                    kwargs["guardrail_max_retries"] = CREWAI_GUARDRAIL_MAX_RETRIES
            task_cls = Task
            if self.maximal:
                task_cls = self._apply_maximal_task(kwargs, key)
            try:
                self.tasks[key] = task_cls(**kwargs)
                self._task_order.append(key)
            except Exception as exc:
                self._note_build_error(f"Task({key})", exc)
                self.tasks = {}
                return

        # 3. One crew holding every agent and every task. Built inside the
        #    isolation context because the memory objects are created here and
        #    read CREWAI_STORAGE_DIR as they are built.
        try:
            with _isolated_memory(self.memory_dir), suppress_stderr():
                crew_kwargs = {
                    "agents": [self.agents[s["key"]] for s in specs],
                    "tasks": [self.tasks[s["key"]] for s in specs],
                    "process": Process.sequential,
                    "verbose": False,
                }
                if self.memory:
                    crew_kwargs["memory"] = True
                    crew_kwargs["embedder"] = dict(MEMORY_EMBEDDER)
                if full:
                    crew_kwargs.update({
                        "process": Process.hierarchical,
                        # planning is deliberately OFF here, and it used to be
                        # on. CrewAI's standalone planner builds its prompt
                        # from `task.agent`: `planning_handler.py:155-160`
                        # emits "agent", "agent_goal" and "agent_tools" per
                        # task. Dropping the pinned agent -- which the
                        # hierarchical contract requires -- leaves the planner
                        # reading None for all three, so it would plan six
                        # tasks without knowing a single role, goal or tool.
                        # It is guarded against crashing, not against being
                        # blind. And it is redundant anyway: the docs give the
                        # manager "planning, delegation, and validation", so
                        # this was a second, now worse, planner. Removing it
                        # also takes the arm from four overlapping
                        # coordination mechanisms to three, which is what
                        # makes a cost figure attributable at all.
                        "planning": False,
                        "cache": True,
                    })
                    manager = self._build_manager()
                    if manager is not None:
                        crew_kwargs["manager_agent"] = manager
                    else:
                        # Falling back to the framework's own manager keeps
                        # the arm runnable, but that manager has no ceilings,
                        # so the run is not the configuration we claim to
                        # measure. Flag it: run() reports it, the harness
                        # writes it to metrics.json, and no figure is built
                        # from a run that carries it.
                        crew_kwargs["manager_llm"] = llm
                        self.manager_degraded = True
                if self.maximal:
                    # After the full-arm block on purpose: the maximal arm
                    # overrides `planning` back to True, which CREWAI and
                    # CREW_FULL deliberately set False. The override is the
                    # whole point and it is recorded, not silent -- see
                    # native_maximal.PLANNING_IS_BLIND.
                    self._apply_maximal_crew(crew_kwargs, llm)
                self.crew = Crew(**crew_kwargs)
        except Exception as exc:
            self._note_build_error("Crew", exc)
            self.crew = None

    # ------------------------------------------------------------------
    # Condition CREWAI_MAX. Three helpers, one per construction level.
    #
    # Each one is additive and each one records what it set in
    # `self.maximal_applied`, so metrics.json carries the configuration that
    # actually took effect rather than the one this module intended. A field
    # the installed crewai does not have is skipped rather than passed: the
    # feature surface moves between versions, and a maximal arm that refuses
    # to build on a version bump would be a worse instrument than one that
    # reports which features it found.
    # ------------------------------------------------------------------
    def _maximal_set(self, kwargs: Dict[str, Any], model: Any,
                     field: str, value: Any, label: str) -> None:
        """Set `field` if this crewai has it, and record that it was set."""
        if value is None:
            return
        try:
            if model is not None and field not in getattr(model, "model_fields", {}):
                return
        except Exception:  # noqa: BLE001
            return
        kwargs[field] = value
        if label not in self.maximal_applied:
            self.maximal_applied.append(label)

    def _maximal_knowledge(self) -> List[Any]:
        if self._maximal_knowledge_cache is None:
            from agents.native_maximal import knowledge_sources
            self._maximal_knowledge_cache = knowledge_sources(self.keys)
        return self._maximal_knowledge_cache

    def _maximal_skills(self) -> List[str]:
        if self._maximal_skills_cache is None:
            from agents.native_maximal import skill_documents
            self._maximal_skills_cache = skill_documents(self.keys)
        return self._maximal_skills_cache

    def _apply_maximal_agent(self, kwargs: Dict[str, Any], key: str,
                             agent_llm: Any) -> None:
        """Every Agent-level capability the installed crewai exposes."""
        from agents.native_maximal import (AGENT_MAX_REASONING_ATTEMPTS,
                                           AGENT_MAX_RETRY_LIMIT,
                                           GUARDRAIL_MAX_RETRIES, MAX_RPM,
                                           agent_guardrail, planning_config,
                                           tool_failure_policy)
        from core.constants import DEFAULT_MAX_TOKENS, DESIGN_MAX_TOKENS

        model = Agent
        # `reasoning=True` is deprecated in favour of planning_config
        # (agent/core.py:517), and setting both makes the framework warn and
        # then build the config itself. So the deprecated field goes and its
        # successor arrives, at the only effort level that runs the full
        # observe/decide/replan pipeline.
        kwargs.pop("reasoning", None)
        self._maximal_set(kwargs, model, "planning_config",
                          planning_config(agent_llm), "planning_config")
        self._maximal_set(kwargs, model, "max_reasoning_attempts",
                          AGENT_MAX_REASONING_ATTEMPTS, "max_reasoning_attempts")
        self._maximal_set(kwargs, model, "max_retry_limit",
                          AGENT_MAX_RETRY_LIMIT, "max_retry_limit")
        self._maximal_set(kwargs, model, "max_rpm", MAX_RPM, "agent.max_rpm")
        self._maximal_set(kwargs, model, "max_tokens",
                          DESIGN_MAX_TOKENS if key == "design" else DEFAULT_MAX_TOKENS,
                          "max_tokens")
        self._maximal_set(kwargs, model, "respect_context_window", True,
                          "respect_context_window")
        self._maximal_set(kwargs, model, "cache", True, "agent.cache")
        self._maximal_set(kwargs, model, "inject_date", True, "inject_date")
        self._maximal_set(kwargs, model, "use_system_prompt", True,
                          "use_system_prompt")
        self._maximal_set(kwargs, model, "multimodal", True, "multimodal")
        self._maximal_set(kwargs, model, "artifacts", True, "agent.artifacts")
        self._maximal_set(kwargs, model, "function_calling_llm", agent_llm,
                          "function_calling_llm")
        self._maximal_set(kwargs, model, "tool_failure_policy",
                          tool_failure_policy(), "agent.tool_failure_policy")
        if self.memory:
            self._maximal_set(kwargs, model, "memory", True, "agent.memory")
            self._maximal_set(kwargs, model, "embedder", dict(MEMORY_EMBEDDER),
                              "agent.embedder")
        knowledge = self._maximal_knowledge()
        if knowledge:
            self._maximal_set(kwargs, model, "knowledge_sources", knowledge,
                              "agent.knowledge_sources")
        skills = self._maximal_skills()
        if skills:
            self._maximal_set(kwargs, model, "skills", skills, "agent.skills")
        # The second judge. `Agent.guardrail` and `Task.guardrail` are
        # separate fields with separate budgets, so each artifact is validated
        # twice per attempt. The dearest thing in here, and applied because it
        # is a feature the native arm left unused.
        rail = agent_guardrail(key, agent_llm)
        if rail is not None:
            self._maximal_set(kwargs, model, "guardrail", rail,
                              "agent.guardrail")
            self._maximal_set(kwargs, model, "guardrail_max_retries",
                              GUARDRAIL_MAX_RETRIES,
                              "agent.guardrail_max_retries")
        self._maximal_set(kwargs, model, "step_callback", self._count_step,
                          "agent.step_callback")

    def _apply_maximal_task(self, kwargs: Dict[str, Any], key: str) -> Any:
        """Every Task-level capability, and the ConditionalTask class.

        Returns the class to construct: `ConditionalTask` for the one task
        named by `native_maximal.CONDITIONAL_TASK`, `Task` otherwise.
        """
        from agents.native_maximal import (ASYNC_TASKS, CONDITIONAL_TASK,
                                           conditional_condition,
                                           output_file_for)
        model = Task
        # `response_model` is read as `response_model or output_pydantic or
        # output_json` (agent/core.py:1476), so the same model goes in: the
        # feature is applied, and it cannot disagree with the enforced schema.
        # `output_pydantic` is NOT set -- task.py:639 raises when both output
        # types are present, and output_json is what every stored crew arm
        # uses.
        self._maximal_set(kwargs, model, "response_model",
                          kwargs.get("output_json"), "response_model")
        self._maximal_set(kwargs, model, "prompt_context",
                          "Return the artifact as a single JSON object.",
                          "prompt_context")
        self._maximal_set(kwargs, model, "artifact", True, "task.artifact")
        self._maximal_set(kwargs, model, "callback", self._count_task_callback,
                          "task.callback")
        # The framework writes the artifact itself. The path is RELATIVE, and
        # that is not a choice: `task.py:578` strips a leading "/" without
        # warning and rejects "..", so output_file cannot leave the working
        # directory. native_maximal.OUTPUT_FILE_DIR records it.
        self._maximal_set(kwargs, model, "output_file",
                          output_file_for(key, os.path.basename(
                              self.memory_dir or "")),
                          "output_file")
        self._maximal_set(kwargs, model, "create_directory", True,
                          "create_directory")
        if key in ASYNC_TASKS:
            # Legal because neither of the two reads the other, and the last
            # task is synchronous. It makes per-task token and latency
            # attribution approximate for these two, which `run()` records.
            self._maximal_set(kwargs, model, "async_execution", True,
                              "async_execution")
        if key == CONDITIONAL_TASK and key in self.keys:
            try:
                from crewai.tasks.conditional_task import ConditionalTask
            except Exception:  # noqa: BLE001
                return Task
            kwargs["condition"] = conditional_condition(key)
            if "ConditionalTask" not in self.maximal_applied:
                self.maximal_applied.append("ConditionalTask")
            return ConditionalTask
        return Task

    def _apply_maximal_crew(self, crew_kwargs: Dict[str, Any],
                            llm: Any) -> None:
        """Every Crew-level capability the installed crewai exposes."""
        from agents.native_maximal import (MAX_RPM, checkpoint_config,
                                           model_string, tool_failure_policy)
        model = Crew
        # Back on, against the full arm's deliberate False, and blind under
        # hierarchical. native_maximal.PLANNING_IS_BLIND says exactly how.
        self._maximal_set(crew_kwargs, model, "planning", True, "planning")
        self._maximal_set(crew_kwargs, model, "planning_llm", llm,
                          "planning_llm")
        self._maximal_set(crew_kwargs, model, "cache", True, "cache")
        self._maximal_set(crew_kwargs, model, "artifacts", True, "artifacts")
        # The string, not the object: this one field is typed on the concrete
        # `LLM` while the crew's other three LLM fields are typed on
        # `BaseLLM`, so it rejects the `AnthropicCompletion` that CrewAI's own
        # factory builds. native_maximal.model_string has the error text.
        self._maximal_set(crew_kwargs, model, "function_calling_llm",
                          model_string(), "function_calling_llm")
        self._maximal_set(crew_kwargs, model, "max_rpm", MAX_RPM, "max_rpm")
        self._maximal_set(crew_kwargs, model, "tool_failure_policy",
                          tool_failure_policy(), "tool_failure_policy")
        self._maximal_set(crew_kwargs, model, "stream", True, "stream")
        self._maximal_set(crew_kwargs, model, "step_callback",
                          self._count_step, "step_callback")
        self._maximal_set(crew_kwargs, model, "before_kickoff_callbacks",
                          [self._before_kickoff], "before_kickoff_callbacks")
        self._maximal_set(crew_kwargs, model, "after_kickoff_callbacks",
                          [self._after_kickoff], "after_kickoff_callbacks")
        knowledge = self._maximal_knowledge()
        if knowledge:
            self._maximal_set(crew_kwargs, model, "knowledge_sources",
                              knowledge, "knowledge_sources")
        skills = self._maximal_skills()
        if skills:
            self._maximal_set(crew_kwargs, model, "skills", skills, "skills")
        if self.memory_dir:
            self._maximal_set(crew_kwargs, model, "output_log_file",
                              os.path.join(self.memory_dir, "crew_log.json"),
                              "output_log_file")
            # Lossy where this arm is concerned: a callable guardrail is
            # dropped on serialization with a UserWarning
            # (utilities/guardrail.py:23), so the checkpoint cannot restore
            # the arm's defining feature. On anyway, and recorded.
            self._maximal_set(crew_kwargs, model, "checkpoint",
                              checkpoint_config(
                                  os.path.join(self.memory_dir, "checkpoints")),
                              "checkpoint")
        # share_crew and tracing stay off. They are the two features that
        # would send this project's prompts and artifacts to a third party,
        # and that is the user's decision rather than a default. See
        # native_maximal.FEATURE_INVENTORY, rows WITHHELD.

    def _maximal_report(self) -> Dict[str, Any]:
        """What the maximal arm turned on, and what that costs the numbers.

        `per_task_attribution` is the honest half. `usage_per_task` and
        `latency_s` are differences between consecutive `task_callback`
        firings, which is exact only while tasks run one at a time.
        `async_execution` puts two in flight, so for those two the figures
        describe one shared window. The run totals are unaffected, and
        anything built from this arm's per-task numbers has to say so.
        """
        from agents.native_maximal import ASYNC_TASKS
        async_here = [k for k in ASYNC_TASKS if k in self._task_order]
        return {
            "maximal_applied": list(self.maximal_applied),
            "crewai_hook_counts": dict(self.hook_counts),
            "per_task_attribution": ("degraded" if async_here else "exact"),
            "concurrent_tasks": async_here,
        }

    @contextmanager
    def _maximal_context(self) -> Iterator[None]:
        """Telemetry pinned off and CrewAI's hooks registered, for one run.

        Nothing at all for any other arm, which is why it is a context
        manager rather than a branch at the call site: the kickoff `with`
        statement stays one shape for every condition.
        """
        if not self.maximal:
            yield
            return
        from agents.native_maximal import guard_telemetry, maximal_hooks
        self.maximal_applied.append("telemetry_pinned_off")
        guard_telemetry()
        with maximal_hooks(self.hook_counts):
            yield

    # ------------------------------------------------------------------
    def _count_step(self, *_args: Any, **_kwargs: Any) -> None:
        """CrewAI's step callback, counting only.

        A callback that edited a step would be our instruction reaching the
        model through the framework's door, which is the opposite of what this
        arm measures.
        """
        self.hook_counts["steps"] = self.hook_counts.get("steps", 0) + 1

    def _count_task_callback(self, *_args: Any, **_kwargs: Any) -> None:
        """`Task.callback`, which is per task and separate from the crew's."""
        self.hook_counts["task_callbacks"] = (
            self.hook_counts.get("task_callbacks", 0) + 1)

    def _before_kickoff(self, inputs: Any) -> Any:
        """`before_kickoff_callbacks`: inputs in, inputs out, unchanged.

        Returning the inputs untouched is required, not lazy: the framework
        assigns the return value back (`crews/utils.py:304`), so a callback
        that returned None would erase the kickoff inputs.
        """
        self.hook_counts["before_kickoff"] = (
            self.hook_counts.get("before_kickoff", 0) + 1)
        return inputs

    def _after_kickoff(self, result: Any) -> Any:
        """`after_kickoff_callbacks`: CrewOutput in, CrewOutput out.

        Same contract in the other direction (`crew.py:1080`): the return
        value replaces the result, so this must hand back what it was given.
        """
        self.hook_counts["after_kickoff"] = (
            self.hook_counts.get("after_kickoff", 0) + 1)
        return result

    def _note_build_error(self, where: str, exc: BaseException) -> None:
        """Record the first construction failure, with its type and message.

        First rather than last: the ones after it are consequences. The text
        is truncated because it reaches `metrics.json`, and a 40 KB Pydantic
        validation error in a metrics file is not a diagnosis either.
        """
        if not self.build_error:
            self.build_error = f"{where}: {type(exc).__name__}: {exc}"[:2000]

    # ------------------------------------------------------------------
    @staticmethod
    def _build_manager() -> Optional[Any]:
        """The hierarchical manager, built here rather than by CrewAI.

        Passing ``manager_llm`` lets CrewAI build the manager itself, and the
        one it builds carries ``max_iter=25`` and ``max_execution_time=None``
        -- measured, not assumed. Since ``_get_agent_to_use`` hands every task
        to the manager under Process.hierarchical, that agent is the only one
        whose limits matter, and it had none. Supplying ``manager_agent``
        instead is the documented way to set them.

        The prompt is left exactly as CrewAI writes it: role, goal and
        backstory come from the framework's own i18n entry, the same strings
        the auto-created manager gets. Only the ceilings differ, so this stays
        a change to limits and not to behaviour.

        Two constraints from ``_create_manager_agent``: a manager with tools
        raises, and a manager listed in ``agents`` fails validation. Neither
        is violated here -- the delegation tools are injected by the crew at
        task time, and this agent is never added to the roster.
        """
        llm = get_llm("design")
        if llm is None:
            return None
        try:
            from crewai.utilities.i18n import get_i18n
            i18n = get_i18n()
            role = i18n.retrieve("hierarchical_manager_agent", "role")
            goal = i18n.retrieve("hierarchical_manager_agent", "goal")
            backstory = i18n.retrieve("hierarchical_manager_agent", "backstory")
        except Exception:
            # Never silently substitute a prompt of our own: a manager framed
            # in our words would be a second difference between the arms.
            return None

        kwargs: Dict[str, Any] = {
            "role": role,
            "goal": goal,
            "backstory": backstory,
            "llm": llm,
            "allow_delegation": True,
            "verbose": False,
            "max_iter": MANAGER_MAX_ITER,
            "max_execution_time": MANAGER_MAX_EXECUTION_TIME,
        }
        if MANAGER_MAX_RPM:
            kwargs["max_rpm"] = MANAGER_MAX_RPM
        try:
            with suppress_stderr():
                return Agent(**kwargs)
        except Exception:
            return None

    # ------------------------------------------------------------------
    @staticmethod
    def _artifact_from(task_output: Any) -> Dict[str, Any]:
        """Pull a dict out of a TaskOutput, preferring the validated form."""
        if task_output is None:
            return {"error": "no task output"}
        if isinstance(getattr(task_output, "json_dict", None), dict):
            return task_output.json_dict
        pyd = getattr(task_output, "pydantic", None)
        if pyd is not None and hasattr(pyd, "model_dump"):
            return pyd.model_dump()
        raw = getattr(task_output, "raw", "") or ""
        parsed = parse_json_from_text(raw) if raw else {}
        return parsed if isinstance(parsed, dict) else {"error": "unparseable task output"}

    def run(self, user_input: str, reset: bool = True) -> Dict[str, Any]:
        """Execute this crew's tasks in one kickoff.

        Returns a dict with ``artifacts`` (keyed by STEP_KEYS), ``latency_s``
        per task, ``total_latency_s``, ``tokens``, and ``error`` when the
        kickoff failed outright.
        """
        if not CREWAI_AVAILABLE or not self.crew:
            # Name the cause when there is one. "not initialized" is the
            # symptom, and a symptom is not something a sweep can act on.
            why = ("CrewAI import unavailable" if not CREWAI_AVAILABLE
                   else self.build_error or "crew not initialized")
            return {"error": f"CrewAI unavailable or crew not initialized: {why}",
                    "artifacts": {}, "latency_s": {}}

        latency: Dict[str, float] = {}
        marks: Dict[str, float] = {}
        # Artifacts captured as each task finishes, so an aborted run can
        # still return them.
        done: Dict[str, Any] = {}
        # Token cost per task, and the running totals it is differenced from.
        #
        # `seen` MUST start at the probe's current reading, not at zero. It
        # started at zero, and because the probe counts a whole run while this
        # method is entered once per kickoff, the first task to finish in
        # every kickoff after the first was charged everything the run had
        # spent before that kickoff began. The stored sweep shows it plainly:
        # in project 4 `support_package`, alone in the last kickoff, is
        # credited 242 calls and 693,409 tokens -- the run's entire total --
        # and the per-task figures across the five runs sum to 1.9-2.6x their
        # run totals. Per-task LATENCY was always right, because `start` below
        # is read per kickoff; only the token side was zeroed wrongly.
        per_task_usage: Dict[str, Dict[str, int]] = {}
        seen: Dict[str, int] = {}
        if self.usage_at is not None:
            try:
                seen = {k: int(v) for k, v in (self.usage_at() or {}).items()
                        if isinstance(v, int)}
            except Exception:  # noqa: BLE001 -- accounting must not fail a run
                seen = {}
        start = time.perf_counter()
        last = {"t": start}

        def _on_task_done(output: Any) -> None:
            # task_callback fires after each task; the gap since the previous
            # callback is that task's wall-clock cost. This is the only route to
            # per-agent latency when a single kickoff runs the whole chain.
            now = time.perf_counter()
            name = getattr(output, "name", None) or f"task_{len(latency) + 1}"
            index = len(latency)
            latency[name] = round(now - last["t"], 2)
            marks[name] = now

            # This task's own token cost: the counter's movement since the
            # previous callback, the same differencing the latency above uses.
            if self.usage_at is not None:
                try:
                    cur = self.usage_at() or {}
                    per_task_usage[name] = {
                        k: int(v) - int(seen.get(k, 0))
                        for k, v in cur.items() if isinstance(v, int)
                    }
                    seen.update({k: v for k, v in cur.items()
                                 if isinstance(v, int)})
                except Exception:  # noqa: BLE001 -- accounting must not fail a run
                    pass
            last["t"] = now

            # Keep every finished artifact as it lands, so a run that dies
            # mid-chain still hands back what it produced. The measuring run
            # finished requirements and database_schema and then failed on
            # design, and the error path returned artifacts: {} -- two
            # artifacts paid for and thrown away. Keyed by position, because a
            # task's own name is set by CrewAI and need not match our key.
            if index < len(self._task_order):
                got = self._artifact_from(output)
                if isinstance(got, dict) and "error" not in got:
                    done[self._task_order[index]] = got
                    # The store serves two readers: the full arm's
                    # read_artifact tool, and the guardrails below, which
                    # need an upstream artifact to check the current one
                    # against. Published in both arms for the second.
                    publish_artifact(self._task_order[index], got)

        # One run must not read another's artifacts. `reset=False` is for a
        # Flow that kicks off several crews in one run: the second crew's
        # tools and guardrails need what the first one produced, so clearing
        # the store between kickoffs would blind them. The caller then owns
        # the reset, once, at the start of the run.
        if reset:
            reset_artifacts()
        # Whatever this crew was handed from an earlier one is published too,
        # so `read_artifact` and the cross-checking guardrails see the whole
        # project and not just this crew's share of it.
        for _key, _value in self.seed.items():
            publish_artifact(_key, _value)
        self.crew.task_callback = _on_task_done

        try:
            # The same isolation around kickoff: LanceDB opens its store
            # lazily, so the variable has to still be pointing at this run's
            # directory while the crew actually reads and writes.
            #
            # `_maximal_context` is a no-op for every other arm. For the
            # maximal one it pins the telemetry environment off and registers
            # CrewAI's four interception hooks, unregistering them in a
            # `finally` -- they are process-global, and a sweep runs several
            # arms in one process.
            with self._maximal_context(), _isolated_memory(self.memory_dir), \
                    _wall_clock_cap(CREW_RUN_WALL_CLOCK_S), suppress_io():
                result = self.crew.kickoff(inputs=brace_identity_inputs(
                    (getattr(task, attr, "") or ""
                     for task in self.tasks.values()
                     for attr in ("description", "expected_output")),
                    {"user_input": user_input}))
                if self.maximal:
                    # stream=True returns a CrewStreamingOutput that has to be
                    # iterated before `.result` exists (crew.py:1032). Drained
                    # inside the cap, because the crew is still running on
                    # another thread until the stream ends.
                    from agents.native_maximal import drain_stream
                    result = drain_stream(result)
        except Exception as exc:
            return {
                "error": f"{type(exc).__name__}: {exc}"[:300],
                "artifacts": dict(done),
                "latency_s": latency,
                "total_latency_s": round(time.perf_counter() - start, 2),
                # Per-task cost matters most on the path where the run died:
                # it is what lets a half-finished run still report the cost of
                # each artifact that did finish.
                **({"usage_per_task": per_task_usage} if per_task_usage else {}),
                # The tool counters belong here most of all. A run that the
                # wall clock cut off is exactly the one whose tool use needs
                # explaining, and the first version of this reported them only
                # on the success path -- so the capped run that motivated the
                # budget came back with "tools": null.
                **({"tools": tool_counters()} if self.full else {}),
            }

        artifacts: Dict[str, Any] = {}
        outputs = list(getattr(result, "tasks_output", None) or [])
        for index, key in enumerate(self._task_order):
            artifacts[key] = self._artifact_from(outputs[index] if index < len(outputs) else None)
            if key == "design":
                # The design now names catalog entries instead of restating
                # each component's type, position, size and imagery, so the
                # entry's values are filled in here. The direct path does the
                # same in DesignGenerationAgent.generate_design; both have to,
                # because `ui/prototype_render.py` draws the preview from
                # those fields and does not know about the catalog.
                expand_catalog(artifacts[key])
            if key == "quality_report":
                # The same merge `QualityManagerAgent` performs on the direct
                # path. Both have to, or the arms would not be reviewed by
                # the same standard: the crew's quality task never goes
                # through that agent, so its report would be the only one
                # the plan's provable defects never reached.
                artifacts[key] = _with_plan_defects(
                    artifacts[key], artifacts.get("cycle_plan"),
                    artifacts.get("requirements"))

        usage = getattr(result, "token_usage", None)
        tokens = {}
        if usage is not None:
            for field in ("prompt_tokens", "completion_tokens", "total_tokens",
                          "cached_prompt_tokens", "successful_requests"):
                value = getattr(usage, field, None)
                if value is not None:
                    tokens[field] = value

        return {
            "artifacts": artifacts,
            "latency_s": latency,
            "total_latency_s": round(time.perf_counter() - start, 2),
            "tokens": tokens,
            **({"usage_per_task": per_task_usage} if per_task_usage else {}),
            # Present and true only when the manager fell back to CrewAI's
            # unbounded one; absent on a normal run so existing readers and
            # stored metrics are unaffected.
            **({"manager_degraded": True} if self.manager_degraded else {}),
            # The maximal arm's own report: which features actually took
            # effect on this crewai, what the framework's hooks and callbacks
            # counted, and -- the one that matters for reading the numbers --
            # that two tasks ran concurrently, so their per-task token and
            # latency figures are a shared window rather than two.
            **(self._maximal_report() if self.maximal else {}),
            # How hard the agents leaned on their tools, and whether any hit
            # the budget. A run that reports over_budget or
            # repeated_identical_input was shaped by the guard, not only by
            # the crew, and its cost figure has to be read that way.
            **({"tools": tool_counters()} if self.full else {}),
        }
