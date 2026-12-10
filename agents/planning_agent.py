import json
from typing import Dict, Any, List, Optional

import requests as _requests

from core.constants import (
    DEFAULT_MODEL, model_for, MAX_ITERATIONS, MAX_EXECUTION_TIME, direct_call_kwargs, DIRECT_TIMEOUT_S,
    ERROR_NO_API_KEY, ERROR_PARSE_JSON, SOLUTION_ADD_API_KEY, SOLUTION_RETRY,
)
from core.models import PYDANTIC_AVAILABLE, CyclePlanOutputModel
from core.direct_mode import extract as _tool_reply, payload_extras
from core.llm import CREWAI_AVAILABLE, Agent, Task, Crew, Process, get_llm
from core.utils import parse_json_from_text, extract_crewai_output, create_error_response
from core.prompts import build_planning_prompt, with_review_feedback
from utils.io_suppression import suppress_stderr, suppress_io

class PlanningManagerAgent:
    """TSPi Planning Manager: translates requirements/design into executable cycle plan."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self.agent = None
        self.crew = None
        self.task = None

        # Role framing is built above the CrewAI guard so the direct path can
        # send the same text in the API's `system` field (condition NOCREW). One
        # source for both paths, so they cannot drift apart.
        self.role_spec = {
            "role": "Planning Manager Agent",
            "goal": "Create a short-term MVP execution plan suitable for rapid development.",
            "backstory": "You are an experienced project planner. You produce lightweight, immediately executable plans for single-developer or small-team MVP scenarios with fast delivery.",
        }

        if not CREWAI_AVAILABLE:
            return

        llm = get_llm("planning")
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
            "description": "Create a short-term MVP execution plan from the provided requirements and design.",
            "agent": self.agent,
            "expected_output": "A single concise MVP execution plan including tasks and risks.",
        }
        if PYDANTIC_AVAILABLE and CyclePlanOutputModel is not None:
            task_kwargs["output_json"] = CyclePlanOutputModel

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
                    "model": model_for("planning"),
                    **direct_call_kwargs("planning"),
                    # NOCREW: role framing and/or a forced schema tool.
                    # Empty dict in every other condition.
                    **payload_extras(self.role_spec, CyclePlanOutputModel, "emit_cycle_plan"),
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

    def generate_cycle_plan(self, requirements: Dict[str, Any],
                            design: Optional[Dict[str, Any]] = None,
                            feedback: Optional[List[str]] = None,
                            current: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Generate development cycle plan from requirements and optional design.

        ``feedback`` carries a quality review's required fixes when this is a
        repair pass. Empty or absent leaves the prompt exactly as it was
        before the parameter existed.

        ``current`` is the plan being replaced, passed only on a repair pass,
        so the pass edits it instead of producing a new one. MEASURES.md
        section 8.
        """
        if not self.api_key:
            return create_error_response(ERROR_NO_API_KEY, SOLUTION_ADD_API_KEY)

        req_json = with_review_feedback(json.dumps(requirements, indent=2),
                                        feedback, current, "cycle_plan")
        design_json = json.dumps(design, indent=2) if design else "No design provided."

        prompt = build_planning_prompt(req_json, design_json)

        # 1) Try CrewAI first — full orchestration with role, goal, and backstory context
        if CREWAI_AVAILABLE and self.crew:
            self.task.description = prompt
            try:
                from utils.io_suppression import suppress_io
                with suppress_io():
                    crew_result = self.crew.kickoff(inputs={"requirements": req_json, "design": design_json})

                if hasattr(crew_result, "tasks_output") and crew_result.tasks_output:
                    task_out = crew_result.tasks_output[0]
                    if hasattr(task_out, "json_dict") and isinstance(task_out.json_dict, dict):
                        return task_out.json_dict
                    if hasattr(task_out, "json") and isinstance(task_out.json, dict):
                        return task_out.json

                raw = extract_crewai_output(crew_result)
                parsed = parse_json_from_text(raw) if raw else {}
                if isinstance(parsed, dict) and "error" not in parsed:
                    return parsed
            except Exception:
                pass

        # 2) Fallback to direct Anthropic API if CrewAI unavailable or failed
        result = self._direct_api_call(prompt)
        if "error" not in result:
            return result

        return result


# ----------------------------
# QUALITY MANAGER AGENT (TSPi)
# ----------------------------
