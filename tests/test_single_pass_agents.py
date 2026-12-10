"""Both paths generate once. Nothing judges an artifact's own content.

This is the study's central equalisation, and until the repairs were removed
nothing tested it in either direction -- the suite passed unchanged when they
came out, which is how a silent asymmetry got in and stayed for a week.

What is pinned here:

  * the two agents that used to repair now make exactly one generating call;
  * the crew arm has no guardrail chain, so it is single-pass too;
  * the checkers themselves still exist and still work, because the paper
    measures with them and the app repairs with them -- removing the call is
    not removing the capability;
  * transport and parse retries are untouched, because losing a paid call to
    a dropped connection is noise, not a result.

Every loop left in the study belongs to an arm that declares one: CREWAI's
gate and bounded cycle, or NOCREW_CYCLES'.
"""
from __future__ import annotations

import inspect
import textwrap
from typing import Any, Dict, List

import pytest


# ---------------------------------------------------------------------------
# One generating call per artifact
# ---------------------------------------------------------------------------

class TestTheDesignAgentGeneratesOnce:

    def test_one_call_even_when_the_design_is_demonstrably_faulty(self, monkeypatch):
        """A design with an uncovered feature used to be regenerated."""
        from agents.design_agent import DesignGenerationAgent

        agent = DesignGenerationAgent.__new__(DesignGenerationAgent)
        agent.api_key = "k"
        calls: List[Any] = []

        faulty = {"screens": [{"name": "Only", "components": [], "feature_ids": []}]}
        monkeypatch.setattr(
            DesignGenerationAgent, "_generate_design_once",
            lambda self, requirements, max_retries=2, feedback=None,
            current=None: (calls.append(feedback) or dict(faulty)))

        requirements = {"features": [{"id": "F1", "name": "Unimplemented",
                                      "description": "d"}]}
        out = DesignGenerationAgent.generate_design(agent, requirements)

        assert len(calls) == 1, f"the agent generated {len(calls)} times"
        assert calls == [None], "no feedback of the agent's own may be injected"
        assert out["screens"], "the faulty design is returned as it stands"

    def test_the_checker_still_reports_that_fault(self):
        """Removing the call must not remove the measurement."""
        from agents.design_agent import DesignGenerationAgent

        notes = DesignGenerationAgent._repair_notes(
            {"features": [{"id": "F1", "name": "Unimplemented", "description": "d"}]},
            {"screens": [{"name": "Only", "components": [], "feature_ids": []}]},
            None)
        assert notes, "_repair_notes is what the paper counts with; it must work"

    def test_generate_design_no_longer_takes_a_schema(self):
        """It existed only for the affordance check that has been removed."""
        params = inspect.signature(
            __import__("agents.design_agent", fromlist=["x"])
            .DesignGenerationAgent.generate_design).parameters
        assert "schema" not in params
        assert "feedback" in params, (
            "the gate-driven arms still need a way in; that loop is declared "
            "by the arm, not hidden in the agent")


class TestTheDatabaseAgentGeneratesOnce:

    def test_an_invalid_schema_is_not_sent_back_to_the_model(self):
        import ast

        from agents.database_agent import DatabaseAgent

        source = textwrap.dedent(inspect.getsource(DatabaseAgent.generate_schema))
        tree = ast.parse(source)
        called = {node.func.attr for node in ast.walk(tree)
                  if isinstance(node, ast.Call)
                  and isinstance(node.func, ast.Attribute)}
        assert "_fix_schema" not in called
        assert "_validate_schema" not in called

    def test_both_checkers_still_exist_and_still_work(self):
        """The app repairs with one and self_heal reads the other."""
        from agents.database_agent import DatabaseAgent

        agent = DatabaseAgent.__new__(DatabaseAgent)
        issues = DatabaseAgent._validate_schema(
            agent, {"tables": [{"name": "t", "columns": [
                {"name": "c", "type": "text"}]}]})
        assert any("primary key" in i for i in issues)
        assert callable(DatabaseAgent._fix_schema)


# ---------------------------------------------------------------------------
# The crew arm, equally single-pass
# ---------------------------------------------------------------------------

class TestTheCrewArmHasNoGuardrails:

    @pytest.mark.parametrize("key", ["requirements", "database_schema", "design",
                                     "cycle_plan", "quality_report",
                                     "support_package"])
    def test_every_task_has_an_empty_chain(self, key):
        from agents.crew_pipeline import _guardrails_for

        assert _guardrails_for(key) == [], (
            "a guardrail here is a repair the direct path no longer has, so "
            "it would invert the asymmetry it was once added to close")

    def test_the_pieces_a_future_guardrail_needs_are_kept(self):
        from agents import crew_pipeline

        assert callable(crew_pipeline._failsafe)
        assert callable(crew_pipeline._as_dict)
        assert callable(crew_pipeline._schema_guardrail)


# ---------------------------------------------------------------------------
# What must NOT have been removed
# ---------------------------------------------------------------------------

class TestTransportRetriesSurvive:
    """A dropped connection is noise. Losing a paid call to it is not a result."""

    def test_the_design_agent_still_retries_a_transport_failure(self):
        from agents.design_agent import DesignGenerationAgent, _retryable_transport_error

        assert callable(_retryable_transport_error)
        assert (inspect.signature(DesignGenerationAgent.generate_design)
                .parameters["max_retries"].default >= 1)

    def test_the_requirements_agent_still_retries(self):
        from agents.requirements_agent import RequirementsAnalystAgent

        assert (inspect.signature(RequirementsAnalystAgent.analyze_requirements)
                .parameters["max_retries"].default >= 1)


class TestCatalogExpansionSurvives:
    """A normalisation both arms apply is not a repair either one gets."""

    def test_both_paths_expand(self):
        import ast

        from agents import crew_pipeline, design_agent

        def names(module):
            tree = ast.parse(inspect.getsource(module))
            return {n.func.id for n in ast.walk(tree)
                    if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}

        assert "expand_catalog" in names(design_agent)
        assert "expand_catalog" in names(crew_pipeline)

    def test_expansion_makes_no_model_call(self):
        from core import design_catalog

        text = inspect.getsource(design_catalog)
        assert "requests" not in text and "anthropic" not in text
