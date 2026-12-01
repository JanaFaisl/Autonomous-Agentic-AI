import json
from typing import Dict, Any, Optional

import requests as _requests

from core.constants import (
    DEFAULT_MODEL, model_for, MAX_ITERATIONS, MAX_EXECUTION_TIME, direct_call_kwargs, DIRECT_TIMEOUT_S,
    ERROR_NO_API_KEY, ERROR_PARSE_JSON, SOLUTION_ADD_API_KEY, SOLUTION_RETRY,
)
from core.models import PYDANTIC_AVAILABLE, QualityReportOutputModel
from core.direct_mode import extract as _tool_reply, payload_extras
from core.llm import CREWAI_AVAILABLE, Agent, Task, Crew, Process, get_llm
from core.utils import parse_json_from_text, extract_crewai_output, create_error_response
from core.prompts import build_quality_prompt
from utils.io_suppression import suppress_stderr, suppress_io

def _with_plan_defects(report: Dict[str, Any],
                       cycle_plan: Optional[Dict[str, Any]],
                       requirements: Optional[Dict[str, Any]] = None
                       ) -> Dict[str, Any]:
    """Add the plan's provable defects to the report's `required_fixes`.

    `required_fixes` and not `issues`, because that is the field
    `_gate_of` fails on and `targets_of` reads to decide which artifact a
    repair should regenerate -- and every note names a task, so the plan
    vocabulary routes it to `cycle_plan` without further work.

    Merged, never replaced: a fix the model already wrote stays, and a note
    it already made in the same words is not added twice. Only an exact
    match is treated as a duplicate, so two wordings of one defect can still
    both appear; that costs a line in a report, where dropping a real fix
    would cost the repair.
    """
    if not isinstance(report, dict) or not isinstance(cycle_plan, dict):
        return report
    try:
        from core.plan_checks import defect_notes
        notes = defect_notes(cycle_plan, requirements)
    except Exception:  # noqa: BLE001 -- a check must not fail a review
        return report
    if not notes:
        return report

    fixes = [f for f in (report.get("required_fixes") or [])
             if isinstance(f, str)]
    seen = {f.strip().casefold() for f in fixes}
    added = [n for n in notes if n.strip().casefold() not in seen]
    if not added:
        return report
    merged = dict(report)
    merged["required_fixes"] = fixes + added
    return merged


class QualityManagerAgent:
    """TSPi Quality Manager: inspects artifacts and produces a quality report."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self.agent = None
        self.crew = None
        self.task = None

        # Role framing is built above the CrewAI guard so the direct path can
        # send the same text in the API's `system` field (condition NOCREW). One
        # source for both paths, so they cannot drift apart.
        self.role_spec = {
            "role": "Quality Manager Agent",
            "goal": "Evaluate requirements, design, and database schema for completeness and consistency.",
            "backstory": "You are a quality assurance expert. You inspect artifacts and produce reports with clear issues and required fixes.",
        }

        if not CREWAI_AVAILABLE:
            return

        llm = get_llm("quality")
        agent_kwargs = {
            **self.role_spec,
            "verbose": False,
            "allow_delegation": False,
            "max_iter": MAX_ITERATIONS,
            "max_execution_time": MAX_EXECUTION_TIME,
        }
        if llm:
            agent_kwargs["llm"] = llm

        try:
            from utils.io_suppression import suppress_stderr
            with suppress_stderr():
                self.agent = Agent(**agent_kwargs)
        except Exception:
            self.agent = None
            return

        task_kwargs = {
            "description": "Evaluate the provided artifacts and produce a quality inspection report.",
            "agent": self.agent,
            "expected_output": "A quality inspection report with checklist results, issues, and required fixes.",
        }
        if PYDANTIC_AVAILABLE and QualityReportOutputModel is not None:
            task_kwargs["output_json"] = QualityReportOutputModel

        self.task = Task(**task_kwargs)

        try:
            from utils.io_suppression import suppress_stderr
            with suppress_stderr():
                self.crew = Crew(agents=[self.agent], tasks=[self.task], verbose=False, process=Process.sequential)
        except Exception:
            self.crew = None

    def _direct_api_call(self, prompt: str) -> Dict[str, Any]:
        """Fallback: call Anthropic Messages API directly when CrewAI is unavailable or fails."""
        try:
            resp = _requests.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model_for("quality"),
                    **direct_call_kwargs("quality"),
                    # NOCREW: role framing and/or a forced schema tool.
                    # Empty dict in every other condition.
                    **payload_extras(self.role_spec, QualityReportOutputModel, "emit_quality_report"),
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=DIRECT_TIMEOUT_S,
            )
            if resp.status_code != 200:
                return create_error_response(f"API error {resp.status_code}", SOLUTION_RETRY)
            data = resp.json()
            # NOCREW forces a tool call, so the artifact arrives structured.
            structured = _tool_reply(data)
            if structured is not None:
                return structured
            text = "\n".join(
                b.get("text", "") for b in (data.get("content") or [])
                if isinstance(b, dict) and b.get("type") == "text"
            ).strip()
            parsed = parse_json_from_text(text) if text else {}
            return parsed if isinstance(parsed, dict) and "error" not in parsed else create_error_response(ERROR_PARSE_JSON, SOLUTION_RETRY)
        except Exception as e:
            return create_error_response(str(e)[:200], SOLUTION_RETRY)

    def generate_quality_report(
        self,
        requirements: Dict[str, Any],
        design: Optional[Dict[str, Any]] = None,
        database_schema: Optional[Dict[str, Any]] = None,
        cycle_plan: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Quality report from the requirements, design, schema and plan.

        `cycle_plan` is read by `core.plan_checks`, not by the model: a plan
        whose tasks wait on each other in a circle, or on a task nobody wrote,
        is a defect that can be proved rather than judged. Those defects are
        appended to `required_fixes`, which is the field the gate reads, so
        the repair cycle aims at the plan exactly as it does at the design.

        This is a treatment change and is recorded as one. On the corpus as it
        stands it is inert for the arms being compared: across 205 stored
        plans, no CREW, CREWAI, NOCREW or ANTHROPIC plan has a cycle, a
        dangling dependency or an unknown assignee. It fires on the
        single-prompt and ablated arms, whose plans carry no estimates and no
        feature links at all.
        """
        if not self.api_key:
            return create_error_response(ERROR_NO_API_KEY, SOLUTION_ADD_API_KEY)

        req_json = json.dumps(requirements, indent=2)
        design_json = json.dumps(design, indent=2) if design else "No design."
        db_json = json.dumps(database_schema, indent=2) if database_schema else "No database schema."

        prompt = build_quality_prompt(req_json, design_json, db_json)

        # 1) Try CrewAI first — full orchestration with role, goal, and backstory context
        if CREWAI_AVAILABLE and self.crew:
            self.task.description = prompt
            try:
                from utils.io_suppression import suppress_io
                with suppress_io():
                    crew_result = self.crew.kickoff(inputs={"requirements": req_json, "design": design_json, "database": db_json})

                if hasattr(crew_result, "tasks_output") and crew_result.tasks_output:
                    task_out = crew_result.tasks_output[0]
                    if hasattr(task_out, "json_dict") and isinstance(task_out.json_dict, dict):
                        return _with_plan_defects(task_out.json_dict,
                                                  cycle_plan, requirements)
                    if hasattr(task_out, "json") and isinstance(task_out.json, dict):
                        return _with_plan_defects(task_out.json,
                                                  cycle_plan, requirements)

                raw = extract_crewai_output(crew_result)
                parsed = parse_json_from_text(raw) if raw else {}
                if isinstance(parsed, dict) and "error" not in parsed:
                    return _with_plan_defects(parsed, cycle_plan, requirements)
            except Exception:
                pass

        # 2) Fallback to direct Anthropic API if CrewAI unavailable or failed
        result = self._direct_api_call(prompt)
        if "error" not in result:
            return _with_plan_defects(result, cycle_plan, requirements)

        return result


# ----------------------------
# SUPPORT MANAGER AGENT (TSPi)
# ----------------------------
