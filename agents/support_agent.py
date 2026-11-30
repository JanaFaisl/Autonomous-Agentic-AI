import json
from typing import Dict, Any, Optional

import requests as _requests

from core.constants import (
    DEFAULT_MODEL, model_for, MAX_ITERATIONS, MAX_EXECUTION_TIME, direct_call_kwargs, DIRECT_TIMEOUT_S,
    ERROR_NO_API_KEY, ERROR_PARSE_JSON, SOLUTION_ADD_API_KEY, SOLUTION_RETRY,
)
from core.models import PYDANTIC_AVAILABLE, SupportGovernanceOutputModel
from core.direct_mode import extract as _tool_reply, payload_extras
from core.llm import CREWAI_AVAILABLE, Agent, Task, Crew, Process, get_llm
from core.utils import parse_json_from_text, extract_crewai_output, create_error_response
from core.prompts import build_support_prompt
from utils.io_suppression import suppress_stderr, suppress_io

class SupportManagerAgent:
    """TSPi Support Manager: baselines, app documentation, glossary."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self.agent = None
        self.crew = None
        self.task = None

        # Role framing is built above the CrewAI guard so the direct path can
        # send the same text in the API's `system` field (condition NOCREW). One
        # source for both paths, so they cannot drift apart.
        self.role_spec = {
            "role": "Support Manager Agent",
            "goal": "Produce support governance artifacts from project state.",
            "backstory": "You manage baselines, app documentation, and glossary for software projects.",
        }

        if not CREWAI_AVAILABLE:
            return

        llm = get_llm("support")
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
            "description": "Produce a support governance package from the project artifacts.",
            "agent": self.agent,
            "expected_output": "A support governance package including documentation of the user's app, baseline artifacts, and glossary.",
        }
        if PYDANTIC_AVAILABLE and SupportGovernanceOutputModel is not None:
            task_kwargs["output_json"] = SupportGovernanceOutputModel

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
                    "model": model_for("support"),
                    **direct_call_kwargs("support"),
                    # NOCREW: role framing and/or a forced schema tool.
                    # Empty dict in every other condition.
                    **payload_extras(self.role_spec, SupportGovernanceOutputModel, "emit_support_package"),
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

    def generate_support_package(
        self,
        requirements: Dict[str, Any],
        design: Optional[Dict[str, Any]] = None,
        database_schema: Optional[Dict[str, Any]] = None,
        cycle_plan: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Generate support governance package from project artifacts."""
        if not self.api_key:
            return create_error_response(ERROR_NO_API_KEY, SOLUTION_ADD_API_KEY)

        req_json = json.dumps(requirements, indent=2)
        design_json = json.dumps(design, indent=2) if design else "No design."
        db_json = json.dumps(database_schema, indent=2) if database_schema else "No schema."
        plan_json = json.dumps(cycle_plan, indent=2) if cycle_plan else "No cycle plan."

        prompt = build_support_prompt(req_json, design_json, db_json, plan_json)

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
# DATABASE AGENT (TSPi)
# ----------------------------
