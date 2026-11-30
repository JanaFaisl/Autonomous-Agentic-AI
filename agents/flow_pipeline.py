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
