"""Live pipeline execution for the paper's evaluation.

Every condition shares one artifact format so downstream analysis (scaffold
build rate, traceability coverage) runs identically over any of them:

    B0  run_baseline(...)                     single prompt, every artifact
    B1  run_pipeline(..., skip_quality=True)  bare pipeline, Quality removed
    B2  run_pipeline(...)                     bare pipeline, all six agents
    B3  run_crew_pipeline(...)                one crew, one kickoff
    NOCREW         run_pipeline(...)          matched pipeline
    NOCREW_CYCLES  run_pipeline(repair_cycles=N)  matched + the shared repair
    CREWAI         run_org_pipeline(...)      the framework arm
    CREWAI_NATIVE  run_crew_pipeline(native_guardrails=True)
                                              the framework arm with the
                                              framework's OWN quality
                                              mechanism and none of ours
    CREWAI_MAX     run_crew_pipeline(maximal=True)
                                              the same, plus every other
                                              CrewAI capability that can be
                                              on at once

"B2" read "full system, all six agents" until 2026-12-09. That was true when
B0-B3 were the whole study and is now the opposite of true: B2 is the POOREST
multi-agent arm here. It is the bare pipeline -- six agents and nothing else,
with `core.direct_mode`'s two switches off, so it has no role framing and no
schema enforcement.

The word that earns a comparison is "matched". NOCREW is the arm that may be
contrasted with CREWAI, because `core/direct_mode.py` restores to it the two
things that are NOT the framework -- the role/goal/backstory text, in the
`system` field, verbatim from the same `role_spec`, and schema enforcement,
from the same Pydantic model -- so what remains between the two arms is the
framework itself. B2 is a baseline, not a counterpart: a CREWAI/B2 difference
bundles four variables and can attribute nothing. See evaluation/MEASURES.md,
"Naming the arms".

The condition name is also the stored directory name
(``evaluation/runs/<condition>/project_<id>/``), so these labels are not
renamed even when a better word exists: renaming one orphans its stored runs.
The better words live in the paper's prose and in MEASURES.md.

Each run persists its artifacts and metrics under
``evaluation/runs/<condition>/project_<id>/`` so a run can be analysed, rebuilt,
or re-scored without re-spending API calls.

This module has no pytest dependency; it is importable from scripts and
notebooks. ``tests/test_integration_pipeline.py`` is a thin wrapper over it.

Instrumentation note
--------------------
Only the Requirements and Design agents record ``model_used`` internally, so the
execution path of the other four cannot be recovered from their output. We
therefore wrap each agent's fallback method before invoking it and count calls.

The two mechanisms are complementary, and neither covers all six agents on its
own. ``fallbacks`` covers the five agents that expose their fallback as a
method (database, design, planning, quality, support). The Requirements
Analyst's fallback is inline in ``analyze_requirements`` and so cannot be
wrapped: its count is always 0 and must not be read as "did not fall back".
Read that agent's path from ``requirements.json``'s ``model_used`` instead,
which is the literal ``"CrewAI"`` only on the orchestrated path.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import requests as _requests

# Make the project root importable when run as a script.
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.constants import (DEFAULT_MODEL, DEFAULT_TEMPERATURE,  # noqa: E402
                            BASELINE_TIMEOUT_S, direct_call_kwargs)

RUNS_DIR = Path(__file__).resolve().parent / "runs"
#: Fresh sweeps go here by default so they can never overwrite the saved
#: runs behind the paper's tables (evaluation/runs/, tracked in git).
NEW_RUNS_DIR = Path(__file__).resolve().parent / "runs_new"

#: Artifact key -> filename, in pipeline order.
ARTIFACT_FILES = {
    "requirements": "requirements.json",
    "database_schema": "database_schema.json",
    "design": "design.json",
    "cycle_plan": "cycle_plan.json",
    "quality_report": "quality_report.json",
    "support_package": "support_package.json",
}

# Records a run may produce, saved when present and never required. They are
# deliberately NOT in ARTIFACT_FILES: `run_org_pipeline` turns every missing
# key of that mapping into an error, and `completed` -- the sole basis for the
# Pipeline Completion Rate -- is false when there are errors. A run whose gate
# passed never repairs and so has no refused report at all, and listing these
# keys above would score it incomplete for doing nothing wrong.
#
# One per repair pass the gate authorises: each holds the verdict that pass
# was aimed at, so a run that still fails can be read against what it was
# asked to fix. Keep this in step with MAX_REPAIR_CYCLES in agents/org_flow.py.
OPTIONAL_ARTIFACT_FILES = {
    "quality_report_cycle0": "quality_report_cycle0.json",
    "quality_report_cycle1": "quality_report_cycle1.json",
    # And the artifact version each pass replaced, paired with the verdict
    # above it by the same cycle index: design_cycle0 is what the first repair
    # overwrote, quality_report_cycle0 is the verdict it was aimed at. Stored
    # because the reviewer's issue count cannot say whether a repair helped --
    # it is re-formed by a model on every pass -- while the deterministic
    # measures can, given both versions. One entry per repairable artifact per
    # cycle; keep in step with REPAIRABLE and MAX_REPAIR_CYCLES in
    # agents/org_flow.py.
    **{f"{key}_cycle{cycle}": f"{key}_cycle{cycle}.json"
       for key in ("database_schema", "design", "cycle_plan")
       for cycle in range(2)},
}


def _is_error(result: Any) -> bool:
    """Project-wide convention: a failed agent returns a dict containing 'error'."""
    return not isinstance(result, dict) or "error" in result


@dataclass
class PipelineResult:
    condition: str
    project_id: int
    domain: str
    complexity: str
    user_input: str
    artifacts: Dict[str, Any] = field(default_factory=dict)
    latency_s: Dict[str, float] = field(default_factory=dict)
    fallbacks: Dict[str, int] = field(default_factory=dict)
    # Token counts a condition reports about itself, kept apart from
    # ``fallbacks`` on purpose. They used to be written into that dict, which
    # mixed two unrelated quantities under a name that means neither: a crew
    # run's entry was CrewAI's own counter, which reports each call once per
    # agent and so read 1,909,278 tokens where the HTTP probe counted 272,754
    # -- exactly 7.0x, one count per specialist plus the manager. A reader that
    # summed ``fallbacks`` was therefore adding a million tokens to a count of
    # fallback activations. ``usage.json`` (evaluation/usage_probe.py) is the
    # authoritative figure for every arm; this field is provenance, not truth,
    # and nothing in the paper should be computed from it.
    token_counters: Dict[str, int] = field(default_factory=dict)
    # Tool call counts and budget flags for the orchestrated full arm, and
    # whether its manager was the bounded one we build or CrewAI's unbounded
    # fallback. Both reach metrics.json, so a run that a budget or a degraded
    # manager shaped says so in its own record instead of looking like a
    # straight measurement of the crew.
    tool_usage: Dict[str, Any] = field(default_factory=dict)
    # Token cost per task, differenced from the probe at each task callback.
    # usage.json is a whole-run total, which cannot be attributed when a run
    # ends mid-chain: one run spent 47% of its calls on a task that failed,
    # and dividing the total by the artifacts that finished charged them with
    # that failure. This is what makes a partial run measurable.
    usage_per_task: Dict[str, Any] = field(default_factory=dict)
    # What a repair cycle actually did -- passes, final verdict, which
    # artifacts were rewritten, and the step-by-step history. Recorded so a
    # run that repaired nothing is not read as evidence that repair does not
    # help. Empty for every arm that has no cycle.
    cycles: Dict[str, Any] = field(default_factory=dict)
    # Condition CREWAI only: which crews were kicked off, in order, and what
    # the gate did. In that arm the unit of work is the crew rather than the
    # task, so without this the metrics cannot show that the Flow orchestrated
    # several crews rather than wrapping one.
    crews: Dict[str, Any] = field(default_factory=dict)
    manager_degraded: bool = False
    # Condition CREWAI_MAX only: which CrewAI features actually took effect on
    # the installed version, what its hooks and callbacks counted, and whether
    # per-task attribution is exact. That last one is not decoration -- the
    # maximal arm runs two tasks concurrently, so `usage_per_task` and
    # `latency_s` describe one shared window for those two, and a figure built
    # from them has to say so. Empty for every other arm.
    maximal: Dict[str, Any] = field(default_factory=dict)
    errors: Dict[str, str] = field(default_factory=dict)
    total_latency_s: float = 0.0
    language: str = "en"

    @property
    def completed(self) -> bool:
        """True when every agent in this condition produced a non-error artifact.

        This is the sole basis for the Pipeline Completion Rate (PCR) reported in
        the paper. Do not compute PCR from any other source.
        """
        return not self.errors

    def save(self, runs_dir: Path = RUNS_DIR) -> Path:
        out = runs_dir / self.condition / f"project_{self.project_id}"
        out.mkdir(parents=True, exist_ok=True)
        for key, filename in {**ARTIFACT_FILES,
                              **OPTIONAL_ARTIFACT_FILES}.items():
            if key in self.artifacts and not _is_error(self.artifacts[key]):
                (out / filename).write_text(
                    json.dumps(self.artifacts[key], indent=2), encoding="utf-8"
                )
        meta = asdict(self)
        meta.pop("artifacts", None)
        meta["completed"] = self.completed
        meta["default_model"] = DEFAULT_MODEL
        # Provenance, so a stored run can be read years later without
        # reconstructing the environment it came from. `default_model` alone
        # was not enough on two counts: temperature is conditional (Claude 5
        # models reject it, so the harness omits it and the run is not at
        # T=0.2 whatever the constant says), and the crewai version is the
        # single biggest determinant of what the orchestrated arms could even
        # do -- 1.6.1 cannot run a tool-using agent at all, so CREW data from
        # it and CREW_FULL data from 1.15.22 are not one dataset.
        try:
            from core.constants import direct_call_kwargs
            meta["temperature_sent"] = direct_call_kwargs().get("temperature")
        except Exception:
            meta["temperature_sent"] = None
        # Which artifacts went out with their schema enforced by the API, and
        # which did not because the schema is over the limits the refusals
        # named. Only `design` is over, and it is the artifact the arms are
        # least alike on, so a stored run has to say it rather than leave a
        # reader to assume all six were policed.
        # The design token budget this run was made with. `metrics.json`
        # already guards against mixing models and crewai versions in one
        # directory; this is the third thing that makes runs incomparable and
        # the only one not yet recorded. A directory holding 16000-token and
        # 32000-token design runs would look like one dataset.
        try:
            from core.constants import DESIGN_MAX_TOKENS, DEFAULT_MAX_TOKENS
            meta["design_max_tokens"] = DESIGN_MAX_TOKENS
            meta["default_max_tokens"] = DEFAULT_MAX_TOKENS
        except Exception:
            pass
        try:
            from core.direct_mode import SCHEMA_ENFORCED
            meta["schema_enforced"] = dict(sorted(SCHEMA_ENFORCED.items()))
        except Exception:
            meta["schema_enforced"] = {}
        try:
            import crewai
            meta["crewai_version"] = str(crewai.__version__)
        except Exception:
            meta["crewai_version"] = None
        # Which code produced this run. The model, the crewai version and the
        # design budget were recorded because they make runs incomparable --
        # and so does a change to the apparatus itself. The repair loop changed
        # in 4c22db4 (a repair citing an undefined feature id is now refused),
        # which means runs taken either side of it are not one dataset and
        # nothing in the record said which side a run was on. `dirty` matters
        # as much as the hash: a run from a modified tree is not reproducible
        # from the commit it names.
        try:
            import subprocess
            here = Path(__file__).resolve().parent.parent
            meta["git_commit"] = subprocess.run(
                ["git", "rev-parse", "HEAD"], cwd=here, capture_output=True,
                text=True, timeout=10).stdout.strip() or None
            # `--untracked-files=no` is the whole point: a sweep writes its
            # own run directory, which is untracked, so a plain
            # `git status --porcelain` reported every run as dirty -- including
            # the five in runs_repair_post, whose trees were in fact clean.
            # What matters is whether the TRACKED apparatus differs from the
            # commit named above.
            meta["git_dirty"] = bool(subprocess.run(
                ["git", "status", "--porcelain", "--untracked-files=no"],
                cwd=here, capture_output=True, text=True,
                timeout=10).stdout.strip())
        except Exception:
            meta["git_commit"], meta["git_dirty"] = None, None
        (out / "metrics.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return out


def _instrument_fallback(agent: Any, label: str, counters: Dict[str, int]) -> None:
    """Count direct-API fallback invocations on a live agent instance.

    Wrapping the bound method is deliberate: it works without modifying agent
    source, and it captures fallbacks triggered deep inside retry loops that
    never surface in the returned artifact.

    It is also why this is a no-op for the Requirements Analyst, whose fallback
    is inline rather than a method (see the module's instrumentation note).
    """
    for attr in ("_direct_api_call", "_direct_design_fallback"):
        original: Optional[Callable] = getattr(agent, attr, None)
        if original is None:
            continue

        def make_wrapper(func: Callable, key: str) -> Callable:
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                counters[key] = counters.get(key, 0) + 1
                return func(*args, **kwargs)
            return wrapper

        setattr(agent, attr, make_wrapper(original, label))


def _timed(result_obj: PipelineResult, label: str, fn: Callable[[], Any]) -> Any:
    """Run ``fn``, recording wall-clock latency and any error under ``label``."""
    start = time.perf_counter()
    try:
        value = fn()
    except Exception as exc:  # an agent raising is itself a pipeline failure
        result_obj.latency_s[label] = round(time.perf_counter() - start, 2)
        result_obj.errors[label] = f"{type(exc).__name__}: {exc}"[:300]
        return {"error": str(exc)[:300]}
    result_obj.latency_s[label] = round(time.perf_counter() - start, 2)
    if _is_error(value):
        err = value.get("error") if isinstance(value, dict) else "non-dict result"
        result_obj.errors[label] = str(err)[:300]
    return value


def _repair_call(result_obj: PipelineResult, label: str,
                 fn: Callable[[], Any], history: List[str]) -> Any:
    """One regeneration inside a repair pass. Returns None if it did not land.

    Two differences from ``_timed``, both deliberate:

    Latency accumulates instead of overwriting, because a repaired artifact
    is produced more than once and the price of the repair is the quantity
    being measured. Overwriting would charge the run only for the last
    attempt and make a repair look free.

    A failure is not written to ``errors``. The previous version of the
    artifact still stands, so the run is as complete as it was; what failed
    is the attempt to improve it. Putting it in ``errors`` would make
    ``completed`` -- the sole basis for PCR -- report a repair's failure as
    the pipeline's, and an arm with a repair cycle would score lower than the
    same arm without one for trying.
    """
    start = time.perf_counter()
    try:
        value = fn()
    except Exception as exc:  # noqa: BLE001 -- a failed repair is not a failed run
        value = {"error": f"{type(exc).__name__}: {exc}"[:300]}
    result_obj.latency_s[label] = round(
        result_obj.latency_s.get(label, 0.0) + (time.perf_counter() - start), 2)
    if _is_error(value):
        err = value.get("error") if isinstance(value, dict) else "non-dict result"
        history.append(f"repair of {label} did not land: {str(err)[:120]}")
        return None
    return value


# ---------------------------------------------------------------------------
# B2 / B1 -- the agent pipeline
# ---------------------------------------------------------------------------

def run_pipeline(
    project: Dict[str, Any],
    api_key: str,
    skip_quality: bool = False,
    condition: Optional[str] = None,
    repair_cycles: int = 0,
) -> PipelineResult:
    """Drive all six pipeline agents end-to-end for one project input.

    Agents run in the canonical order declared by
    ``ProjectManagerAgent.DEFAULT_STEPS``: requirements, database, design,
    planning, quality, support. Execution continues after a failing agent so
    that one failure does not mask the others; downstream agents receive
    ``None`` for any artifact that failed, which is the same degradation the
    Streamlit UI applies.

    Set ``skip_quality=True`` for the B1 ablation.

    ``repair_cycles`` is 0 for NOCREW and every arm derived from it, and the
    block it controls is then never entered, so the sequence of calls is
    exactly what it was before the parameter existed. Above 0 it is condition
    NOCREW_CYCLES: the same six agents, plus the bounded repair loop the
    CREWAI arm runs, driven by the same gate and the same targeting function
    imported from ``agents.org_flow``. That import is the point -- a repair
    loop of our own invention would differ from the framework's in the
    criterion as well as the orchestration, and then the contrast would
    measure two things.
    """
    from agents import (
        RequirementsAnalystAgent,
        DatabaseAgent,
        DesignGenerationAgent,
        PlanningManagerAgent,
        QualityManagerAgent,
        SupportManagerAgent,
    )

    condition = condition or ("B1" if skip_quality else "B2")
    res = PipelineResult(
        condition=condition,
        project_id=project["id"],
        domain=project["domain"],
        complexity=project["complexity"],
        user_input=project["input"],
    )

    run_start = time.perf_counter()

    # 1. Requirements -- note this agent takes no api_key; it reads the environment.
    req_agent = RequirementsAnalystAgent()
    _instrument_fallback(req_agent, "requirements", res.fallbacks)
    requirements = _timed(res, "requirements", lambda: req_agent.analyze_requirements(project["input"]))
    res.artifacts["requirements"] = requirements

    if _is_error(requirements):
        # Every later agent consumes requirements; without them the run is over.
        res.total_latency_s = round(time.perf_counter() - run_start, 2)
        return res

    # 2. Database
    db_agent = DatabaseAgent(api_key)
    _instrument_fallback(db_agent, "database", res.fallbacks)
    schema = _timed(res, "database", lambda: db_agent.generate_schema(requirements))
    res.artifacts["database_schema"] = schema
    schema_ok = None if _is_error(schema) else schema

    # 3. Design
    design_agent = DesignGenerationAgent(api_key)
    _instrument_fallback(design_agent, "design", res.fallbacks)
    # No schema is passed any more. It went to the design agent's own checks,
    # which have been removed: both paths generate once now, so there is
    # nothing here for a schema to be compared against. It was never in the
    # prompt, so this changes what is checked, not what the model is told.
    design = _timed(res, "design",
                    lambda: design_agent.generate_design(requirements))
    res.artifacts["design"] = design
    design_ok = None if _is_error(design) else design

    # 4. Planning
    plan_agent = PlanningManagerAgent(api_key)
    _instrument_fallback(plan_agent, "planning", res.fallbacks)
    plan = _timed(res, "planning", lambda: plan_agent.generate_cycle_plan(requirements, design_ok))
    res.artifacts["cycle_plan"] = plan
    plan_ok = None if _is_error(plan) else plan

    # 5. Quality -- omitted entirely in the B1 ablation.
    quality_agent = None
    if not skip_quality:
        quality_agent = QualityManagerAgent(api_key)
        _instrument_fallback(quality_agent, "quality", res.fallbacks)
        quality = _timed(
            res, "quality",
            # The plan goes in too: its provable defects join required_fixes,
            # which is the field the gate reads. Planning runs before quality,
            # so `plan_ok` is settled by here.
            lambda: quality_agent.generate_quality_report(
                requirements, design_ok, schema_ok, plan_ok),
        )
        res.artifacts["quality_report"] = quality

    # 5b. The gate, acted on -- condition NOCREW_CYCLES only.
    #
    # This is the whole of what separates NOCREW_CYCLES from NOCREW. Nothing
    # above changes, nothing below moves, and with `repair_cycles=0` none of
    # it runs. `support_package` is already the last step in both, and it
    # does not read the quality report, so a run the gate passes makes the
    # same calls in the same order as NOCREW -- the contrast is the repair
    # and only the repair.
    if repair_cycles > 0 and quality_agent is not None:
        from agents.org_flow import (RUN_WALL_CLOCK_S, applicable_fixes,
                                     gate_accepted, gate_of, targets_of)
        # The same acceptance rule the crew arm's loop applies. Imported, not
        # repeated: if the two arms differed on which repairs they accept, the
        # measured gap between them would be ours and not the framework's.
        from core.traceability import (all_targets_refused,
                                       newly_unknown_feature_ids)

        history: List[str] = []
        refused: List[Dict[str, Any]] = []
        repaired: Dict[str, int] = {}
        rolled_back: List[Dict[str, Any]] = []

        def _accept(target: str, fresh: Any) -> bool:
            """Whether a regenerated artifact may replace the current one."""
            added = newly_unknown_feature_ids(
                target, res.artifacts.get(target), fresh, requirements)
            if not added:
                return True
            rolled_back.append({"cycle": cycle, "key": target, "ids": added})
            history.append(
                f"refused repair of {target} (cycle {cycle}): cites undefined "
                f"feature id(s) {', '.join(added)} -> kept previous")
            return False
        cycle = 0
        while cycle < repair_cycles:
            report = res.artifacts.get("quality_report")
            verdict = gate_of(report)
            history.append(f"cycle {cycle}: gate {verdict}")
            # The same predicate the crew arm's router and repair loop use,
            # imported rather than restated. UNKNOWN is accepted there for the
            # reason it was accepted here: a report the gate cannot read is
            # not a refusal, and repairing on it spends a pass on nothing.
            if gate_accepted(verdict):
                break
            # The ceiling the crew arm has had since it was written, and this
            # loop had not. Checked in the same place -- before a pass is
            # begun, never mid-call -- and against the same constant, so
            # neither arm may spend wall-clock the other may not. Nothing
            # stored ever reached it (this arm's worst case under the
            # per-call timeouts is about 4.1k s against a 4500 s ceiling), so
            # it corrects no reported number; it removes a difference in what
            # each arm is permitted. See evaluation/MEASURES.md section 9.
            if time.perf_counter() - run_start >= RUN_WALL_CLOCK_S:
                history.append("out of time -> handover")
                break
            targets = targets_of(report, res.artifacts)
            if not targets:
                # Same record as the crew arm: why, not just that.
                _kept, unapplicable = applicable_fixes(report)
                if unapplicable:
                    history.append(
                        f"{len(unapplicable)} unapplicable fix(es) (ask the "
                        f"requirements to change), nothing else to aim at: "
                        f"{unapplicable[0][:80]}")
                history.append("gate adverse, no target -> handover")
                break
            # Only the fixes this run can carry out, by the same rule the crew
            # arm applies -- `targets_of` already aims with it, and the repair
            # agent must be told the same subset or it would be asked to add a
            # feature to the requirements, which nothing here can do.
            fixes, unapplicable = applicable_fixes(report)
            if unapplicable:
                history.append(
                    f"dropped {len(unapplicable)} unapplicable fix(es) (ask the "
                    f"requirements to change): {unapplicable[0][:80]}")
            # Kept before the repair overwrites it: this is the verdict the
            # pass about to run was aimed at, which is what makes a remaining
            # FAIL readable afterwards.
            refused.append(dict(report or {}))
            cycle += 1
            # Also stored as an artifact, not only in `cycles`, because
            # `repair_eval._checklist_regressions` reads it from disk by this
            # name and `org_flow` has written it since cc4bd32. In `cycles` it
            # was readable by a human and invisible to the measure.
            res.artifacts[f"quality_report_cycle{cycle - 1}"] = dict(report or {})
            history.append(f"repair {'+'.join(targets)} (cycle {cycle})")
            # In STEP_KEYS order, as `targets_of` returns them, so an
            # artifact is regenerated before anything downstream reads it.
            for target in targets:
                # The version about to be replaced, handed to the agent so the
                # pass edits it rather than producing the artifact again, and
                # snapshotted under the same `_cycleN` key `org_flow` uses.
                #
                # Both halves were missing. Without `current=` this arm
                # regenerated design and schema side by side and they came
                # back inconsistent with each other, while the crew arm had
                # been asking for an edit since `cc4bd32` -- the asymmetry
                # that withdrew the defect claim (MEASURES.md section 8).
                # Without the snapshot, `repair_eval` could not score this arm
                # at all, so the one measure that detects divergence was
                # blind to the only arm that diverged.
                before = res.artifacts.get(target)
                res.artifacts[f"{target}_cycle{cycle - 1}"] = before
                if target == "database_schema":
                    fresh = _repair_call(res, "database", lambda: db_agent.generate_schema(
                        requirements, feedback=fixes, current=before), history)
                    if fresh is not None and _accept("database_schema", fresh):
                        res.artifacts["database_schema"] = fresh
                        schema_ok = fresh
                elif target == "design":
                    fresh = _repair_call(res, "design", lambda: design_agent.generate_design(
                        requirements, feedback=fixes, current=before), history)
                    if fresh is not None and _accept("design", fresh):
                        res.artifacts["design"] = fresh
                        design_ok = fresh
                elif target == "cycle_plan":
                    fresh = _repair_call(res, "planning", lambda: plan_agent.generate_cycle_plan(
                        requirements, design_ok, feedback=fixes, current=before), history)
                    if fresh is not None and _accept("cycle_plan", fresh):
                        res.artifacts["cycle_plan"] = fresh
                        plan_ok = fresh
                repaired[target] = repaired.get(target, 0) + 1
            # Still called, and still paid for, even when every target was
            # refused: the crew arm reviews inside the same kickoff whatever
            # happens, so dropping the call here would make the arms differ in
            # what they spend.
            re_review = _repair_call(res, "quality", lambda: quality_agent.generate_quality_report(
                requirements, design_ok, schema_ok, plan_ok), history)
            refused_now = [e["key"] for e in rolled_back if e["cycle"] == cycle]
            if all_targets_refused(targets, refused_now):
                # The store holds the pre-repair artifacts, so the verdict
                # beside them is the one the pass was aimed at -- the same
                # record the crew arm now keeps.
                history.append(
                    f"every target refused (cycle {cycle}): kept the verdict "
                    f"the pass was aimed at, not the review of the refused "
                    f"version")
            elif re_review is not None:
                res.artifacts["quality_report"] = re_review
            history.append(f"after repair {cycle}: gate "
                           f"{gate_of(res.artifacts.get('quality_report'))}")
        res.cycles = {
            "budget": repair_cycles,
            "passes": cycle,
            "gate": gate_of(res.artifacts.get("quality_report")),
            "repaired": repaired,
            # Passes whose output was refused by the shared acceptance rule.
            # A run with entries here repaired fewer artifacts than `repaired`
            # counts, exactly as in the crew arm's `crews.rolled_back`.
            "rolled_back": rolled_back,
            "history": history,
            # Each verdict a pass was aimed at, oldest first. `artifacts`
            # keeps only the newest version of the report, so without these a
            # FAIL after repair cannot be told from a FAIL the repair never
            # addressed.
            "refused_reports": refused,
        }

    # 6. Support
    support_agent = SupportManagerAgent(api_key)
    _instrument_fallback(support_agent, "support", res.fallbacks)
    support = _timed(
        res, "support",
        lambda: support_agent.generate_support_package(requirements, design_ok, schema_ok, plan_ok),
    )
    res.artifacts["support_package"] = support

    res.total_latency_s = round(time.perf_counter() - run_start, 2)
    return res


# ---------------------------------------------------------------------------
# B3 -- native CrewAI multi-agent crew
# ---------------------------------------------------------------------------

def run_flow_pipeline(project: Dict[str, Any], api_key: str,
                      condition: Optional[str] = None) -> PipelineResult:
    """Condition FLOW: the six artifacts as a CrewAI Flow of direct LLM calls.

    A single-variable contrast with NOCREW -- same prompts, same role framing
    in `system`, same schemas, same order -- where CrewAI's Flow owns the
    orchestration instead of plain Python. See agents/flow_pipeline.py for what
    it does and does not isolate.
    """
    from agents.flow_pipeline import FlowPipeline
    from evaluation.usage_probe import snapshot as usage_snapshot

    res = PipelineResult(
        condition=condition or "FLOW",
        project_id=project["id"],
        domain=project["domain"],
        complexity=project["complexity"],
        user_input=project["input"],
    )
    pipeline = FlowPipeline(api_key, usage_at=usage_snapshot)
    outcome = pipeline.run(project["input"])
    res.latency_s = outcome.get("latency_s", {})
    res.total_latency_s = outcome.get("total_latency_s", 0.0)
    if outcome.get("usage_per_task"):
        res.usage_per_task = outcome["usage_per_task"]
    for key, artifact in (outcome.get("artifacts") or {}).items():
        if not _is_error(artifact):
            res.artifacts[key] = artifact
    if outcome.get("error"):
        res.errors["flow"] = outcome["error"]
    return res


def run_flow_cycles_pipeline(project: Dict[str, Any], api_key: str,
                             condition: Optional[str] = None,
                             state_id: Optional[str] = None) -> PipelineResult:
    """Condition FLOW_CYCLES: FLOW plus a bounded repair cycle and @persist.

    NOT a single-variable contrast with FLOW -- it adds routing AND
    persistence at once, as CREW_FULL adds coordination and capability at
    once. What it can show is whether a bounded repair cycle changes the
    artifacts: the quality agent in every other arm writes findings that
    nothing acts on.
    """
    from agents.flow_pipeline import FlowCyclesPipeline
    from evaluation.usage_probe import snapshot as usage_snapshot

    res = PipelineResult(
        condition=condition or "FLOW_CYCLES",
        project_id=project["id"],
        domain=project["domain"],
        complexity=project["complexity"],
        user_input=project["input"],
    )
    pipeline = FlowCyclesPipeline(api_key, usage_at=usage_snapshot,
                                  state_id=state_id)
    outcome = pipeline.run(project["input"])
    res.latency_s = outcome.get("latency_s", {})
    res.total_latency_s = outcome.get("total_latency_s", 0.0)
    if outcome.get("usage_per_task"):
        res.usage_per_task = outcome["usage_per_task"]
    if outcome.get("cycles"):
        res.cycles = outcome["cycles"]
    for key, artifact in (outcome.get("artifacts") or {}).items():
        if not _is_error(artifact):
            res.artifacts[key] = artifact
    if outcome.get("error"):
        res.errors["flow_cycles"] = outcome["error"]
    return res


def run_crew_pipeline(project: Dict[str, Any], api_key: str,
                      allow_delegation: bool = False,
                      full: bool = False,
                      condition: Optional[str] = None,
                      memory: Optional[bool] = None,
                      native_guardrails: bool = False,
                      maximal: bool = False) -> PipelineResult:
    """Condition B3: one crew, six agents, context-chained tasks, one kickoff.

    Same agents and same role framing as B2; the only difference is who owns
    the sequencing -- CrewAI here, ordinary Python there. That isolation is the
    point: a B2 vs B3 comparison measures the coordination strategy alone.

    Unlike B2 there is no per-agent fallback, so a mid-chain failure loses the
    whole run. Token usage, which B2 cannot report, is captured here.

    `native_guardrails` is condition CREWAI_NATIVE: every CrewAI mechanism for
    quality and repair, and none of ours. It is run through here rather than
    through `run_org_pipeline` on purpose, and the reason is a finding rather
    than a convenience. Our gate is what the Flow's `@router` routes on, so
    removing it leaves the router nothing to decide and the orchestration layer
    collapses to a single kickoff. The Flow was hosting our decision; the
    decision was never the framework's. See agents/native_guardrails.py.

    `maximal` is condition CREWAI_MAX: the native arm plus every other CrewAI
    capability that can be on at the same time -- crew planning, knowledge,
    skills, the framework's own artifact store and RPM controller, its
    tool-failure policy, checkpointing, streaming, all four callback
    surfaces, per-agent `planning_config`, a second guardrail on the agent
    beside the task's, concurrent execution where the dependency graph allows
    it, and one `ConditionalTask`. It implies `native_guardrails`.
    `agents/native_maximal.py` holds the inventory, and the features that
    CANNOT be on with a source line each.
    """
    from agents.crew_pipeline import UnifiedCrewPipeline

    res = PipelineResult(
        condition=condition or ("CREWAI_MAX" if maximal
                                else "CREWAI_NATIVE" if native_guardrails
                                else "CREW_FULL" if full else "B3"),
        project_id=project["id"],
        domain=project["domain"],
        complexity=project["complexity"],
        user_input=project["input"],
    )

    # The probe is this module's, so it is handed in rather than imported by
    # agents/. Without it a run that dies mid-chain cannot say what each
    # finished artifact cost.
    from evaluation.usage_probe import snapshot as usage_snapshot
    pipeline = UnifiedCrewPipeline(api_key, allow_delegation=allow_delegation,
                                   full=full, usage_at=usage_snapshot,
                                   memory=memory,
                                   native_guardrails=native_guardrails,
                                   maximal=maximal)
    if not pipeline.crew:
        # With the reason, so a lost arm can be diagnosed from metrics.json
        # rather than by paying for the run again.
        why = getattr(pipeline, "build_error", "") or "no reason recorded"
        res.errors["crew"] = f"crew failed to initialize: {why}"
        return res

    outcome = pipeline.run(project["input"])
    res.latency_s = outcome.get("latency_s", {})
    res.total_latency_s = outcome.get("total_latency_s", 0.0)
    # CrewAI's own counter, 7x inflated. Recorded for provenance only; see the
    # field's definition. Never read it for a cost figure -- use usage.json.
    res.token_counters.update(outcome.get("tokens", {}))
    # Read BEFORE the error check, not after. These two say how the run was
    # shaped, and a run that failed is the one that most needs them: the tool
    # counters show whether a budget cut it short, and manager_degraded says
    # whether it ran under CrewAI's unbounded manager instead of ours. The
    # first version of this took them only on the success path, so the capped
    # run they were built for came back with neither.
    if outcome.get("tools") is not None:
        res.tool_usage = outcome["tools"]
    if outcome.get("usage_per_task"):
        res.usage_per_task = outcome["usage_per_task"]
    if outcome.get("manager_degraded"):
        res.manager_degraded = True
    # Before the error check, for the same reason the two above are: a
    # maximal run that died is the one whose feature list and hook counts
    # most need reading.
    if outcome.get("maximal_applied") is not None:
        res.maximal = {
            "applied": outcome.get("maximal_applied") or [],
            "hook_counts": outcome.get("crewai_hook_counts") or {},
            "per_task_attribution": outcome.get("per_task_attribution"),
            "concurrent_tasks": outcome.get("concurrent_tasks") or [],
        }

    if outcome.get("error"):
        res.errors["crew"] = outcome["error"]
        # Keep whatever finished before the failure. The pipeline now returns
        # the artifacts its task_callback captured, and dropping them here
        # would throw away work that was paid for -- the measuring run
        # completed requirements and database_schema and then failed on
        # design. `completed` still reads False, because `errors` is set, so
        # the run is excluded from statistics exactly as before.
        for key, artifact in (outcome.get("artifacts") or {}).items():
            if not _is_error(artifact):
                res.artifacts[key] = artifact
        return res

    for key, artifact in outcome.get("artifacts", {}).items():
        res.artifacts[key] = artifact
        if _is_error(artifact):
            err = artifact.get("error") if isinstance(artifact, dict) else "non-dict"
            res.errors[key] = str(err)[:300]

    missing = [k for k in ARTIFACT_FILES if k not in res.artifacts]
    for key in missing:
        res.errors[key] = "task produced no output"

    return res


def run_org_pipeline(project: Dict[str, Any], api_key: str,
                     condition: Optional[str] = None,
                     memory: bool = True,
                     state_id: Optional[str] = None) -> PipelineResult:
    """Condition CREWAI: the framework applied at both layers, as one system.

    A Flow orchestrates three hierarchical crews, a quality gate decides, a
    bounded repair cycle runs, state persists, and memory is on. This is the
    arm the thesis compares against NOCREW; the earlier CREW, CREW_FULL, FLOW
    and FLOW_CYCLES arms remain runnable, but each exercises only part of the
    framework and none of them is this composition. See agents/org_flow.py.
    """
    from agents.org_flow import OrgFlowPipeline
    from evaluation.usage_probe import snapshot as usage_snapshot

    res = PipelineResult(
        condition=condition or "CREWAI",
        project_id=project["id"],
        domain=project["domain"],
        complexity=project["complexity"],
        user_input=project["input"],
    )
    pipeline = OrgFlowPipeline(api_key, usage_at=usage_snapshot,
                              memory=memory, state_id=state_id)
    if not pipeline.available:
        res.errors["crewai"] = "CrewAI Flow unavailable"
        return res

    outcome = pipeline.run(project["input"])
    res.latency_s = outcome.get("latency_s", {})
    res.total_latency_s = outcome.get("total_latency_s", 0.0)
    res.token_counters.update(outcome.get("tokens", {}))
    # Read before the error check, as in run_crew_pipeline: a run that failed
    # is the one that most needs to say how it was shaped.
    if outcome.get("tools") is not None:
        res.tool_usage = outcome["tools"]
    if outcome.get("usage_per_task"):
        res.usage_per_task = outcome["usage_per_task"]
    if outcome.get("crews"):
        res.crews = outcome["crews"]
        # A kickoff that fell back to CrewAI's unbounded manager is not the
        # configuration this arm claims, so it is flagged the same way the
        # single-kickoff arm flags it.
        if any("MANAGER DEGRADED" in h
               for h in (outcome["crews"].get("history") or [])):
            res.manager_degraded = True

    for key, artifact in (outcome.get("artifacts") or {}).items():
        if not _is_error(artifact):
            res.artifacts[key] = artifact
    if outcome.get("error"):
        res.errors["crewai"] = outcome["error"]
        return res

    missing = [k for k in ARTIFACT_FILES if k not in res.artifacts]
    for key in missing:
        res.errors[key] = "no crew produced this artifact"
    return res


# ---------------------------------------------------------------------------
# B0 -- single-agent baseline
# ---------------------------------------------------------------------------

_BASELINE_PROMPT = """You are a software engineering assistant. From the project idea below, produce ALL of the following artifacts in a single JSON object. Output ONLY JSON, no markdown.

PROJECT IDEA:
{idea}

Output a JSON object with exactly these top-level keys:

"requirements": {{
  "project_name": string,
  "features": [{{"id": string, "name": string, "description": string, "priority": "High"|"Medium"|"Low",
                 "user_stories": [string], "acceptance_criteria": [string]}}],
  "constraints": [string],
  "non_functional_requirements": [string]
}}
"database_schema": {{
  "tables": [{{"name": string,
               "columns": [{{"name": string, "type": string, "pk": boolean, "nullable": boolean}}],
               "relationships": [string]}}]
}}
"design": {{
  "screens": [{{"name": string, "purpose": string,
                "key_components": [{{"name": string, "type": string, "interaction": string}}]}}],
  "color_scheme": {{"primary": "#RRGGBB", "secondary": "#RRGGBB", "background": "#RRGGBB",
                    "surface": "#RRGGBB", "text": "#RRGGBB"}},
  "typography": {{"heading_font": string, "body_font": string}}
}}
"cycle_plan": {{"tasks": [{{"name": string, "estimate_hours": number}}],
                "milestones": [string], "risks": [string]}}
"quality_report": {{"checklist": {{"requirements_complete": boolean, "design_consistent": boolean,
                                   "db_matches_requirements": boolean, "nfr_defined": boolean}},
                    "issues": [{{"severity": string, "item": string, "message": string}}],
                    "required_fixes": [string], "recommendations": [string]}}
"support_package": {{"documentation": [string], "baselines": [string],
                     "glossary": [{{"term": string, "definition": string}}]}}

Every table referenced by a screen must exist in database_schema. Every feature in requirements must be reachable from at least one screen."""


def run_baseline(
    project: Dict[str, Any],
    api_key: str,
    max_tokens: int = 16000,
    timeout: int = BASELINE_TIMEOUT_S,
) -> PipelineResult:
    """Condition B0: one LLM call asked to produce every artifact at once.

    Uses the same model, temperature, and token budget as the pipeline so that
    the only difference between B0 and B2 is decomposition. The output is split
    into the same six artifact keys and written in the same layout, so the SBR
    harness and traceability scorer treat it identically.
    """
    from core.utils import parse_json_from_text

    res = PipelineResult(
        condition="B0",
        project_id=project["id"],
        domain=project["domain"],
        complexity=project["complexity"],
        user_input=project["input"],
    )

    start = time.perf_counter()
    try:
        resp = _requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            json={
                "model": DEFAULT_MODEL,
                # Temperature through the shared rule, not hardcoded. The
                # Claude 5 models reject the field with a 400, which is why
                # `direct_call_kwargs()` and `get_llm()` both omit it for
                # them -- this call predated that rule and kept sending it,
                # so the baseline arm would have failed on every request with
                # today's DEFAULT_MODEL. Its own max_tokens still wins, since
                # the baseline writes all six artifacts in one reply.
                **{k: v for k, v in direct_call_kwargs().items()
                   if k != "max_tokens"},
                "max_tokens": max_tokens,
                "messages": [{"role": "user", "content": _BASELINE_PROMPT.format(idea=project["input"])}],
            },
            timeout=timeout,
        )
        elapsed = round(time.perf_counter() - start, 2)
        res.latency_s["baseline"] = elapsed
        res.total_latency_s = elapsed

        if resp.status_code != 200:
            # Keep the body: the status alone cannot distinguish an exhausted
            # credit balance from a malformed request, and the sweep driver
            # decides whether to abort by reading this string.
            detail = (resp.text or "")[:400].replace("\n", " ")
            res.errors["baseline"] = f"API error {resp.status_code}: {detail}"
            return res

        data = resp.json()
        usage = data.get("usage") or {}
        # The baseline's single reply, as the API reported it. Accurate but
        # partial: it predates prompt caching, so it omits the cache fields
        # that usage.json now counts. Same rule as above -- provenance, not
        # the cost figure.
        res.token_counters["input_tokens"] = usage.get("input_tokens", 0)
        res.token_counters["output_tokens"] = usage.get("output_tokens", 0)

        text = "\n".join(
            b.get("text", "") for b in (data.get("content") or [])
            if isinstance(b, dict) and b.get("type") == "text"
        ).strip()
        parsed = parse_json_from_text(text)
        if _is_error(parsed):
            res.errors["baseline"] = str(parsed.get("error"))[:300]
            return res

        for key in ARTIFACT_FILES:
            value = parsed.get(key)
            if isinstance(value, dict) and value:
                res.artifacts[key] = value
            else:
                res.errors[key] = "missing or empty in baseline output"
    except Exception as exc:
        res.latency_s["baseline"] = round(time.perf_counter() - start, 2)
        res.total_latency_s = res.latency_s["baseline"]
        res.errors["baseline"] = f"{type(exc).__name__}: {exc}"[:300]

    return res


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _load_dotenv() -> None:
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        os.environ.setdefault(key.strip(), val.strip())


#: Auth failures are environmental, never per-project. Repeating the sweep
#: cannot change the outcome, so we abort on the first one.
_AUTH_MARKERS = ("authentication", "401", "invalid x-api-key", "unauthorized")

#: Consecutive whole-run failures before the sweep gives up. Exhausted API
#: credits return HTTP 400 with the reason only in the response body, which the
#: agents discard -- so the status code alone cannot distinguish "out of credit"
#: from "bad prompt". Consecutive total failures are the reliable signal, and
#: aborting matters for correctness, not just cost: a sweep that runs to
#: completion through a billing outage silently reports a deflated completion
#: rate that looks like a property of the system.
_MAX_CONSECUTIVE_FAILURES = 2


def _key_problem(api_key: str) -> Optional[str]:
    """Reject an obviously unusable key before spending a sweep on it."""
    if not api_key:
        return "ANTHROPIC_API_KEY is not set (no shell value and none in .env)"
    if api_key == "test-api-key-12345":
        return "ANTHROPIC_API_KEY is the conftest stub, not a real key"
    if "..." in api_key or api_key.endswith("-"):
        return (
            f"ANTHROPIC_API_KEY looks like a placeholder, not a key: {api_key!r}\n"
            "  A literal 'sk-ant-...' from a copied example overrides .env, because\n"
            "  shell environment wins over the dotenv fallback. Unset it and let .env\n"
            "  supply the key:  unset ANTHROPIC_API_KEY"
        )
    if not api_key.startswith("sk-ant-") or len(api_key) < 40:
        return f"ANTHROPIC_API_KEY does not look like an Anthropic key (length {len(api_key)})"
    return None


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Run the evaluation pipeline over the paper's project inputs.")
    parser.add_argument("--condition", choices=["B0", "B1", "B2", "B3"], default="B2",
                        help="B0 single prompt; B1 pipeline without Quality; "
                             "B2 orchestrated pipeline; B3 native CrewAI multi-agent crew")
    parser.add_argument("--delegation", action="store_true",
                        help="B3 only: give agents CrewAI's delegate/ask tools. Makes "
                             "execution order emergent; expect lower reliability.")
    parser.add_argument("--projects", type=int, nargs="*", help="Project ids to run (default: all)")
    parser.add_argument("--runs-dir", type=Path, default=NEW_RUNS_DIR,
                        help="Where to save runs (default: evaluation/runs_new, not the "
                             "paper's evaluation/runs). Pass evaluation/runs only to "
                             "deliberately reproduce the paper's data.")
    parser.add_argument("--language", choices=["en", "ar"], default="en",
                        help="Output language of the agents. 'ar' also feeds each project's Arabic input.")
    parser.add_argument("--repeats", type=int, default=1,
                        help="Runs per project. Use >=3 for the mean+/-SD the paper needs.")
    args = parser.parse_args()

    _load_dotenv()
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    problem = _key_problem(api_key)
    if problem:
        print(f"error: {problem}")
        return 1

    from evaluation.projects import PROJECTS
    from core.language import set_language
    set_language(args.language)

    selected = [p for p in PROJECTS if not args.projects or p["id"] in args.projects]
    completed = 0
    total = 0
    consecutive_failures = 0

    for repeat in range(args.repeats):
        for project in selected:
            total += 1
            if args.language == "ar":
                project = {**project, "input": project["input_ar"]}
            label = f"{args.condition} project_{project['id']}"
            if args.repeats > 1:
                label += f" run_{repeat + 1}"
            print(f"\n=== {label}: {project['domain']} ===")

            if args.condition == "B0":
                result = run_baseline(project, api_key)
            elif args.condition == "B3":
                result = run_crew_pipeline(project, api_key, allow_delegation=args.delegation)
            else:
                result = run_pipeline(project, api_key, skip_quality=(args.condition == "B1"))

            if args.repeats > 1:
                result.condition = f"{args.condition}/run_{repeat + 1}"
            result.language = args.language
            out = result.save(args.runs_dir)

            status = "COMPLETE" if result.completed else "INCOMPLETE"
            completed += int(result.completed)
            print(f"  {status}  {result.total_latency_s}s  -> {out}")
            for agent, seconds in result.latency_s.items():
                fb = result.fallbacks.get(agent, 0)
                note = f"  [fallback x{fb}]" if fb else ""
                print(f"    {agent:<14} {seconds:>7.1f}s{note}")
            for agent, err in result.errors.items():
                print(f"    FAILED {agent}: {err}")

            if any(m in err.lower() for err in result.errors.values() for m in _AUTH_MARKERS):
                print("\nerror: the API rejected the credentials. Aborting -- this is an\n"
                      "environment problem, so the remaining runs would fail identically.\n"
                      "Check that ANTHROPIC_API_KEY is a real key, then delete the partial\n"
                      f"results under {args.runs_dir}/{args.condition}/ before re-running.")
                return 1

            consecutive_failures = 0 if result.completed else consecutive_failures + 1
            if consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
                print(f"\nerror: {consecutive_failures} runs failed back to back. Aborting.\n"
                      "Back-to-back total failures are almost always environmental --\n"
                      "exhausted API credits (HTTP 400), rate limiting, or a network fault --\n"
                      "not a property of the system under test. Verify with:\n"
                      "  curl -s https://api.anthropic.com/v1/messages -H \"x-api-key: $ANTHROPIC_API_KEY\" \\\n"
                      "    -H 'anthropic-version: 2023-06-01' -H 'content-type: application/json' \\\n"
                      "    -d '{\"model\":\"claude-sonnet-4-5\",\"max_tokens\":1,\"messages\":[{\"role\":\"user\",\"content\":\"hi\"}]}'\n"
                      f"Then DELETE the affected runs under {args.runs_dir}/{args.condition}/\n"
                      "before re-running -- keeping them would deflate the completion rate.")
                return 1

    print(f"\nPipeline Completion Rate ({args.condition}): "
          f"{completed}/{total} = {100.0 * completed / total:.1f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
