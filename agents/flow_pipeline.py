"""Condition FLOW: the six artifacts as a CrewAI Flow of six direct LLM calls.

What this arm is for
--------------------
The study had a gap it could not see until the Flows documentation was read.
``CREW`` and ``CREW_FULL`` are both built on ``Crew``, where every task runs
through an agent executor: the hierarchical arm spent 20 to 52 model calls per
artifact, and neither arm carries state between runs. So the measured choice
was between an arm that is cheap and has no cycles, and an arm whose cycles
cost twenty times more and never finished a run.

``Flow`` is the layer in between, and CrewAI's own guide says so: a step may
call the model directly with ``llm.call(messages=...)``, and "This is more
efficient than using a crew when you need a specific, structured output" --
which describes this pipeline exactly, six Pydantic schemas in a fixed order.
Measured against a stubbed transport, six steps cost six HTTP requests: one
per artifact, against 20-52 for the hierarchical crew.

What it isolates
----------------
Deliberately a single-variable contrast with ``NOCREW``, which is the same six
prompts, the same role framing in ``system``, the same schema enforcement and
the same fixed order, orchestrated by ordinary Python. The only difference
here is that CrewAI's ``Flow`` owns the orchestration: steps wired
declaratively with ``@start`` and ``@listen``, and a typed ``Flow[State]``
carrying artifacts between them.

So:

* ``CREW``   vs ``NOCREW``  -> what ``Crew`` and its agent loop contribute
* ``FLOW``   vs ``NOCREW``  -> what ``Flow`` orchestration contributes
* ``FLOW``   vs ``CREW_FULL`` -> a direct call against an agent loop, both
  inside CrewAI

What it is NOT
--------------
Not a demonstration of cycles. ``@router`` (conditional branching) and
``@persist`` (state across kickoffs, SQLite, no embedder) are what would make
this an iterating organization, and neither is used here: this arm is a fixed
forward chain, so it stays comparable with the other four. They are the next
arm, not this one.

Nor is it cheaper *thinking*. One call per step is the framework's cost, not
the model's; a real run may need a retry when a schema is violated, and the
guide shows no retry inside a Flow.
"""
from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from pydantic import BaseModel

from core.constants import DEFAULT_MODEL, call_timeout_s, direct_call_kwargs, model_for
from core.direct_mode import role_system
from core.models import (
    PYDANTIC_AVAILABLE,
    CyclePlanOutputModel,
    DatabaseSchemaModel,
    DesignOutputModel,
    QualityReportOutputModel,
    RequirementsOutputModel,
    SupportGovernanceOutputModel,
)
from core.utils import parse_json_from_text

try:
    from crewai import LLM
    from crewai.flow.flow import Flow, listen, start

    FLOW_AVAILABLE = True
except Exception:  # noqa: BLE001 -- crewai absent is a supported state
    FLOW_AVAILABLE = False
    Flow = object  # type: ignore[assignment,misc]

    def start(*_a: Any, **_k: Any):  # type: ignore[misc]
        def deco(f):
            return f
        return deco

    def listen(*_a: Any, **_k: Any):  # type: ignore[misc]
        def deco(f):
            return f
        return deco


STEPS: List[str] = ["requirements", "database_schema", "design",
                    "cycle_plan", "quality_report", "support_package"]

_MODELS = {
    "requirements": RequirementsOutputModel,
    "database_schema": DatabaseSchemaModel,
    "design": DesignOutputModel,
    "cycle_plan": CyclePlanOutputModel,
    "quality_report": QualityReportOutputModel,
    "support_package": SupportGovernanceOutputModel,
}

# The agent key each step's generation settings and role framing come from, so
# FLOW sends what the other arms send rather than a paraphrase.
_AGENT_KEY = {
    "requirements": "requirements",
    "database_schema": "database",
    "design": "design",
    "cycle_plan": "planning",
    "quality_report": "quality",
    "support_package": "support",
}


class OrgState(BaseModel):
    """The state a Flow carries between steps, typed rather than a dict.

    This is the thing ``Crew`` does not have: ``context=[...]`` passes a prior
    task's output into a prompt, but nothing survives the kickoff. Here the
    artifacts are a field, which is also what ``@persist`` would store if this
    arm were extended to cycles.
    """

    user_input: str = ""
    artifacts: Dict[str, Any] = {}
    errors: Dict[str, str] = {}
    latency_s: Dict[str, float] = {}


class FlowPipeline:
    """Six steps, one direct model call each, wired by CrewAI's Flow.

    Mirrors ``UnifiedCrewPipeline``'s interface -- ``run(user_input)`` returning
    artifacts, latency, tokens and an error -- so the harness drives this arm
    exactly like the others.
    """

    def __init__(self, api_key: str,
                 usage_at: Optional[Any] = None) -> None:
        self.api_key = api_key
        self.usage_at = usage_at
        self.available = FLOW_AVAILABLE and PYDANTIC_AVAILABLE and bool(api_key)

    # ------------------------------------------------------------------
    def _llm(self, step: str) -> Any:
        """One LLM per step, with the settings every other arm uses.

        Built from ``core.constants`` like ``get_llm`` and the direct call
        sites, so max_tokens, the read timeout and the attempt count match --
        the equalisation the whole comparison rests on. A bare model string
        would not: CrewAI would then supply its own max_tokens (measured at
        128000 against our 16000) and no timeout at all.
        """
        agent = _AGENT_KEY[step]
        kwargs = direct_call_kwargs(agent)          # max_tokens, temperature
        chosen = model_for(agent) or DEFAULT_MODEL
        return LLM(
            model=chosen if chosen.startswith("anthropic/") else f"anthropic/{chosen}",
            api_key=self.api_key,
            timeout=call_timeout_s(agent),
            max_retries=0,
            **kwargs,
        )

    def _prompt(self, step: str, state: OrgState) -> List[Dict[str, str]]:
        """The step's messages: the same task text the other arms send.

        Role framing goes in ``system``, as ``NOCREW`` does it, because a Flow
        step has no Agent to carry role/goal/backstory. Upstream artifacts are
        interpolated from the typed state.
        """
        from agents.crew_pipeline import _agent_specs, _task_specs
        specs = {s["key"]: s for s in _agent_specs()}
        text = _task_specs()[step]["description"]
        if "{user_input}" in text:
            text = text.replace("{user_input}", state.user_input)
        upstream = {k: v for k, v in state.artifacts.items() if k != step}
        if upstream:
            text += ("\n\nUpstream artifacts, as JSON:\n"
                     + json.dumps(upstream, ensure_ascii=False)[:60000])
        messages = []
        system = role_system(specs.get(step))
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": text})
        return messages

    def _step(self, state: OrgState, step: str) -> None:
        """Run one step: a single ``llm.call``, then validate and store."""
        t0 = time.perf_counter()
        try:
            raw = self._llm(step).call(messages=self._prompt(step, state))
            got = parse_json_from_text(raw) if isinstance(raw, str) else raw
            if not isinstance(got, dict):
                state.errors[step] = "output was not a JSON object"
                return
            model = _MODELS.get(step)
            if model is not None:
                model(**got)                      # raises if the schema fails
            state.artifacts[step] = got
        except Exception as exc:  # noqa: BLE001 -- recorded, like the other arms
            state.errors[step] = f"{type(exc).__name__}: {exc}"[:300]
        finally:
            state.latency_s[step] = round(time.perf_counter() - t0, 2)

    # ------------------------------------------------------------------
    def run(self, user_input: str) -> Dict[str, Any]:
        """Execute the chain. Same return shape as the crew pipeline."""
        if not self.available:
            return {"error": "CrewAI Flow unavailable", "artifacts": {},
                    "latency_s": {}}

        pipeline = self
        usage_seen: Dict[str, int] = {}
        per_task: Dict[str, Dict[str, int]] = {}

        def mark(step: str) -> None:
            """Per-step token cost, differenced like the crew pipeline's."""
            if pipeline.usage_at is None:
                return
            try:
                cur = pipeline.usage_at() or {}
                per_task[step] = {k: int(v) - int(usage_seen.get(k, 0))
                                  for k, v in cur.items() if isinstance(v, int)}
                usage_seen.update({k: v for k, v in cur.items()
                                   if isinstance(v, int)})
            except Exception:  # noqa: BLE001 -- accounting must not fail a run
                pass

        class OrgFlow(Flow[OrgState]):  # type: ignore[misc,valid-type]
            """The six steps, declared in dependency order."""

            @start()
            def requirements(self):
                pipeline._step(self.state, "requirements")
                mark("requirements")
                return "requirements"

            @listen(requirements)
            def database_schema(self, _):
                pipeline._step(self.state, "database_schema")
                mark("database_schema")
                return "database_schema"

            @listen(database_schema)
            def design(self, _):
                pipeline._step(self.state, "design")
                mark("design")
                return "design"

            @listen(design)
            def cycle_plan(self, _):
                pipeline._step(self.state, "cycle_plan")
                mark("cycle_plan")
                return "cycle_plan"

            @listen(cycle_plan)
            def quality_report(self, _):
                pipeline._step(self.state, "quality_report")
                mark("quality_report")
                return "quality_report"

            @listen(quality_report)
            def support_package(self, _):
                pipeline._step(self.state, "support_package")
                mark("support_package")
                return "support_package"

        start_t = time.perf_counter()
        flow = OrgFlow()
        try:
            flow.kickoff(inputs={"user_input": user_input})
        except Exception as exc:  # noqa: BLE001
            return {
                "error": f"{type(exc).__name__}: {exc}"[:300],
                "artifacts": dict(getattr(flow.state, "artifacts", {}) or {}),
                "latency_s": dict(getattr(flow.state, "latency_s", {}) or {}),
                "total_latency_s": round(time.perf_counter() - start_t, 2),
                **({"usage_per_task": per_task} if per_task else {}),
            }

        state = flow.state
        out: Dict[str, Any] = {
            "artifacts": dict(state.artifacts),
            "latency_s": dict(state.latency_s),
            "total_latency_s": round(time.perf_counter() - start_t, 2),
            "tokens": {},
            **({"usage_per_task": per_task} if per_task else {}),
        }
        missing = [s for s in STEPS if s not in state.artifacts]
        if missing:
            detail = "; ".join(f"{s}: {state.errors.get(s, 'missing')}"
                               for s in missing)
            out["error"] = f"steps did not produce an artifact -> {detail}"[:300]
        return out


# ---------------------------------------------------------------------------
# Condition FLOW_CYCLES: the same six steps, with a bounded repair cycle and
# state that survives the kickoff.
# ---------------------------------------------------------------------------
# This is the arm the paper's title needs. "Organization" implies something
# that persists and iterates, and nothing measured so far does either: every
# other arm is one forward pass that forgets everything when it ends, so the
# study has been testing artifact generation and calling it an organization.
#
# Two CrewAI features make the difference, and neither is available on Crew:
#
#   @router   a step whose return value picks what runs next, so the quality
#             gate can send work back instead of only reporting on it
#   @persist  flow state written to SQLite after each persisted step, so a
#             later kickoff can be seeded from an earlier one's artifacts and
#             findings. Seeded with `kickoff(restore_from_state_id=...)`, NOT
#             with `inputs={"id": ...}`: the docs deprecate that -- "Passing
#             `id` inside `inputs` to hydrate a `@persist` flow is deprecated
#             and scheduled for removal" -- and the two are not the same
#             operation. `inputs.id` RESUMES, writing under the supplied id and
#             extending one history; `restore_from_state_id` FORKS, hydrating
#             from the snapshot and then writing under a fresh `state.id`.
#             Fork is what this arm wants and what the docs recommend for
#             "re-running a flow seeded from a previous state": each cycle
#             leaves its own record instead of overwriting the one before, so
#             the cycles are separately measurable.
#
# The vendor objection that justified `memory=False` does not reach this:
# persistence here is a local SQLite file with no embedder (verified: no
# embedding reference anywhere under crewai/flow/persistence/).
#
# NOT a single-variable contrast with FLOW. It adds routing AND persistence at
# once, exactly as CREW_FULL adds coordination and capability at once, and it
# must be reported that way. What FLOW vs FLOW_CYCLES can show is whether a
# bounded repair cycle changes the artifacts at all -- the quality agent in
# every other arm writes a gate decision that nothing acts on.
#
# Cost is bounded by construction: MAX_REPAIR_CYCLES repair passes, each one
# re-running the offending artifact and the quality gate, so the worst case is
# the six steps plus four calls rather than the open-ended loop the
# hierarchical crew produced.

MAX_REPAIR_CYCLES = 2


class CycleState(OrgState):
    """Flow state that outlives the kickoff.

    Adds what a repair cycle needs: which pass we are on, what the gate
    objected to, and which artifacts have already been rewritten -- the last
    one so a second cycle can tell a fresh failure from one it already tried
    and failed to fix.
    """

    cycle: int = 0
    gate: str = ""
    repaired: Dict[str, int] = {}
    history: List[str] = []


class FlowCyclesPipeline(FlowPipeline):
    """FLOW plus a bounded quality-driven repair cycle and persisted state."""

    def __init__(self, api_key: str, usage_at: Optional[Any] = None,
                 state_id: Optional[str] = None) -> None:
        super().__init__(api_key, usage_at=usage_at)
        # The snapshot a later cycle is seeded FROM, via
        # `kickoff(restore_from_state_id=...)`. None makes the run independent,
        # which is what a sweep wants unless it is explicitly measuring
        # accumulation across cycles. Available since crewai v1.14.5, so our
        # 1.15.47 has it.
        self.state_id = state_id

    # ------------------------------------------------------------------
    @staticmethod
    def _gate_of(report: Any) -> str:
        """The quality verdict, read from fields the schema actually has.

        The obvious implementation -- look for `gate_decision` -- was wrong,
        and finding out why turned up a pre-existing mismatch worth recording.
        The quality task's `expected_output` asks for "a quality inspection
        report with gate decision (PASS/FAIL)", but
        `QualityReportOutputModel` has no field for one: its fields are
        artifact_reviewed, checklist, issues, required_fixes and
        recommendations. So the verdict the prompt asks for has nowhere to go,
        and none of the stored quality reports carries it. A router keyed on
        `gate_decision` would read UNKNOWN forever and never repair anything.

        So the verdict is derived from what the schema guarantees: a run is
        adverse if it names required fixes, or raises an issue of high
        severity. An explicit gate field is still honoured when a model
        volunteers one, since FLOW stores the raw dict and extras survive.
        """
        if not isinstance(report, dict):
            return "UNKNOWN"
        for key in ("gate_decision", "gate", "decision", "status"):
            value = report.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip().upper()
        fixes = report.get("required_fixes")
        if isinstance(fixes, list) and fixes:
            return "FAIL"
        issues = report.get("issues")
        if isinstance(issues, list):
            for issue in issues:
                severity = (issue.get("severity") if isinstance(issue, dict)
                            else None)
                if isinstance(severity, str) and severity.strip().upper() in (
                        "HIGH", "CRITICAL", "BLOCKER"):
                    return "FAIL"
        return "PASS"

    @staticmethod
    def _target_of(report: Any) -> Optional[str]:
        """Which artifact the gate's complaints point at.

        Chosen by counting mentions across the issue text, because the schema
        does not carry a field naming the artifact at fault. A tie or no
        mention returns None, and the caller then treats the run as unfixable
        rather than guessing -- a repair aimed at the wrong artifact costs a
        call and teaches nothing.
        """
        if not isinstance(report, dict):
            return None
        # `artifact_reviewed` is a real field and names the artifacts the
        # report looked at, so it is weighted first; the issue text only
        # breaks ties.
        named = report.get("artifact_reviewed")
        blob = json.dumps(report, ensure_ascii=False).lower()
        if isinstance(named, list):
            blob += " " + " ".join(str(x).lower() for x in named) * 3
        scores = {step: blob.count(step.split("_")[0])
                  for step in ("database_schema", "design", "cycle_plan",
                               "requirements")}
        best = max(scores, key=lambda k: scores[k])
        return best if scores[best] > 0 else None

    # ------------------------------------------------------------------
    def run(self, user_input: str) -> Dict[str, Any]:
        """Execute the chain with a bounded repair cycle. Same return shape."""
        if not self.available:
            return {"error": "CrewAI Flow unavailable", "artifacts": {},
                    "latency_s": {}}
        try:
            from crewai.flow import or_, persist, router
        except Exception as exc:  # noqa: BLE001
            return {"error": f"router/persist unavailable: {exc}"[:200],
                    "artifacts": {}, "latency_s": {}}

        pipeline = self
        usage_seen: Dict[str, int] = {}
        per_task: Dict[str, Dict[str, int]] = {}

        def mark(step: str) -> None:
            if pipeline.usage_at is None:
                return
            try:
                cur = pipeline.usage_at() or {}
                delta = {k: int(v) - int(usage_seen.get(k, 0))
                         for k, v in cur.items() if isinstance(v, int)}
                # A repaired step is visited twice; accumulate rather than
                # overwrite, or the cost of the repair disappears from the
                # record that exists to show what the cycle cost.
                prior = per_task.get(step) or {}
                per_task[step] = {k: prior.get(k, 0) + v for k, v in delta.items()}
                usage_seen.update({k: v for k, v in cur.items()
                                   if isinstance(v, int)})
            except Exception:  # noqa: BLE001
                pass

        @persist()
        class OrgCycleFlow(Flow[CycleState]):  # type: ignore[misc,valid-type]
            """Six steps, then a gate that can send work back."""

            @start()
            def requirements(self):
                pipeline._step(self.state, "requirements")
                mark("requirements")
                return "requirements"

            @listen(requirements)
            def database_schema(self, _):
                pipeline._step(self.state, "database_schema")
                mark("database_schema")
                return "database_schema"

            @listen(database_schema)
            def design(self, _):
                pipeline._step(self.state, "design")
                mark("design")
                return "design"

            @listen(design)
            def cycle_plan(self, _):
                pipeline._step(self.state, "cycle_plan")
                mark("cycle_plan")
                return "cycle_plan"

            @listen(cycle_plan)
            def quality(self, _):
                pipeline._step(self.state, "quality_report")
                mark("quality_report")
                self.state.gate = pipeline._gate_of(
                    self.state.artifacts.get("quality_report"))
                self.state.history.append(
                    f"cycle {self.state.cycle}: gate {self.state.gate}")
                return "quality"

            @router(quality)
            def gate(self, _=None):
                """The decision the other arms never act on.

                Every arm writes a quality report; this is the only one where
                the verdict changes what happens next. Repair only while there
                is budget, a verdict that is actually adverse, and an artifact
                the complaints identify -- otherwise finish, because a repair
                aimed at nothing costs a call and teaches nothing.
                """
                if self.state.cycle >= MAX_REPAIR_CYCLES:
                    self.state.history.append("cycle budget spent -> finish")
                    return "gate_passed"
                if self.state.gate in ("PASS", "APPROVED", "OK", "UNKNOWN"):
                    return "gate_passed"
                target = pipeline._target_of(
                    self.state.artifacts.get("quality_report"))
                if target is None:
                    self.state.history.append("gate adverse but no target -> finish")
                    return "gate_passed"
                self.state.cycle += 1
                self.state.repaired[target] = self.state.repaired.get(target, 0) + 1
                self.state.history.append(f"repair {target} (cycle {self.state.cycle})")
                return "needs_repair"

            # The emitted label differs from the handler name on purpose:
            # crewai's flow validator rejects a listener triggered by its own
            # name ("A listener triggered by its own completion creates an
            # infinite loop"), and it was right to -- the first version of this
            # emitted "repair" into a handler called repair.
            @listen("needs_repair")
            def repair(self):
                """Regenerate what the gate objected to, re-gate, repeat.

                The loop is a plain Python `while` inside one step, not a
                router that re-enters itself. Two attempts at the DSL form did
                not re-trigger the router after a repair -- `repair` emitting a
                label the router listened for left the flow dead-ended with 5
                of 6 artifacts, both with a bare label and with
                `or_(quality, "repaired")`. Rather than claim a mechanism I
                could not make fire, the cycle is procedural and bounded here.
                The guide's own framing allows it: Flows "combine ... the
                precision and flexibility of procedural programming", and the
                router still makes the decision to enter this step at all.
                """
                while True:
                    target = pipeline._target_of(
                        self.state.artifacts.get("quality_report")) or "design"
                    # The gate's findings are already in state.artifacts, so
                    # the regenerated step sees them through the usual upstream
                    # interpolation -- no separate feedback channel is needed.
                    pipeline._step(self.state, target)
                    mark(target)
                    pipeline._step(self.state, "quality_report")
                    mark("quality_report")
                    self.state.gate = pipeline._gate_of(
                        self.state.artifacts.get("quality_report"))
                    self.state.history.append(
                        f"after repair {self.state.cycle}: gate {self.state.gate}")
                    if self.state.gate != "FAIL":
                        break
                    if self.state.cycle >= MAX_REPAIR_CYCLES:
                        self.state.history.append("cycle budget spent -> finish")
                        break
                    nxt = pipeline._target_of(
                        self.state.artifacts.get("quality_report"))
                    if nxt is None:
                        self.state.history.append("no target -> finish")
                        break
                    self.state.cycle += 1
                    self.state.repaired[nxt] = self.state.repaired.get(nxt, 0) + 1
                    self.state.history.append(
                        f"repair {nxt} (cycle {self.state.cycle})")
                return "gate_passed"

            # Fires on either path: the gate passing outright, or a repair
            # finishing. Listening only to the label left support_package
            # unrun after every repair -- 5 of 6 artifacts.
            @listen(or_("gate_passed", repair))
            def support_package(self):
                pipeline._step(self.state, "support_package")
                mark("support_package")
                return "done"

        start_t = time.perf_counter()
        flow = OrgCycleFlow()
        kick: Dict[str, Any] = {"inputs": {"user_input": user_input}}
        if self.state_id:
            # Fork, not resume. A missing snapshot falls back silently to
            # default behaviour, per the docs, so a first cycle needs no
            # special case.
            kick["restore_from_state_id"] = self.state_id
        try:
            flow.kickoff(**kick)
        except Exception as exc:  # noqa: BLE001
            return {
                "error": f"{type(exc).__name__}: {exc}"[:300],
                "artifacts": dict(getattr(flow.state, "artifacts", {}) or {}),
                "latency_s": dict(getattr(flow.state, "latency_s", {}) or {}),
                "total_latency_s": round(time.perf_counter() - start_t, 2),
                **({"usage_per_task": per_task} if per_task else {}),
            }

        state = flow.state
        out: Dict[str, Any] = {
            "artifacts": dict(state.artifacts),
            "latency_s": dict(state.latency_s),
            "total_latency_s": round(time.perf_counter() - start_t, 2),
            "tokens": {},
            # What the cycle actually did, so a run that repaired nothing is
            # not read as evidence that repair does not help.
            "cycles": {"passes": state.cycle, "gate": state.gate,
                       "repaired": dict(state.repaired),
                       "history": list(state.history)},
            **({"usage_per_task": per_task} if per_task else {}),
        }
        missing = [s for s in STEPS if s not in state.artifacts]
        if missing:
            detail = "; ".join(f"{s}: {state.errors.get(s, 'missing')}"
                               for s in missing)
            out["error"] = f"steps did not produce an artifact -> {detail}"[:300]
        return out
