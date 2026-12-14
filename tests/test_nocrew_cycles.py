"""The arm that isolates the repair pass from the framework.

The two default arms separated on one measure: mechanical design defects,
1.00 against 4.00 over four paired projects. That is also the one place the
CREWAI arm does something NOCREW does not -- a gate-driven repair pass over
the design. So "CrewAI produces better designs" and "a second pass produces
better designs" were the same observation, and NOCREW_CYCLES is what tells
them apart: NOCREW plus that pass, same gate, same targeting, no framework.

An arm only isolates if it differs in exactly one thing, so most of what is
pinned here is what must NOT have changed.
"""
from __future__ import annotations

from typing import Any, Dict, List

import pytest

from evaluation import crew_vs_direct as cvd
from evaluation import pipeline_runner as pr


class TestItIsRegisteredWithoutDisturbingTheSweep:

    def test_it_is_now_the_default_control(self):
        """This test asserted `(CREWAI, NOCREW)` until 2026-12-14.

        It was right about the cost of a third default arm and wrong about
        which control belongs in the pair. CREWAI has a gate and a bounded
        repair cycle, so against plain `NOCREW` the contrast differs by two
        variables and "CrewAI produces better designs" cannot be separated
        from "a second pass produces better designs". Every reported framework
        number was in fact run as CREWAI against NOCREW_CYCLES, so the default
        was stale against its own data.

        The adopted design is now stated in one place, `evaluation/ARMS.md`,
        and pinned by `tests/test_adopted_arms.py`; this test asserts only
        that this arm is in it, rather than keeping a second copy of the
        tuple -- two copies is how the staleness survived.

        On the cost this test used to guard: the third default arm is B0, one
        API call per project against CREWAI's 168.8, so the sweep's cost moves
        by well under a percent.
        """
        assert cvd.NOCREW_CYCLES in cvd.ALL_CONDITIONS
        assert cvd.NOCREW_CYCLES in cvd.DEFAULT_CONDITIONS
        assert cvd.NOCREW not in cvd.DEFAULT_CONDITIONS

    def test_it_carries_nocrews_switches_exactly(self):
        import core.direct_mode as dm

        before = (dm.ROLE_FRAMING, dm.SCHEMA_TOOL)
        try:
            cvd.set_arm(cvd.NOCREW)
            as_nocrew = (dm.ROLE_FRAMING, dm.SCHEMA_TOOL)
            cvd.set_arm(cvd.NOCREW_CYCLES)
            assert (dm.ROLE_FRAMING, dm.SCHEMA_TOOL) == as_nocrew == (True, True)
        finally:
            dm.ROLE_FRAMING, dm.SCHEMA_TOOL = before

    def test_the_budget_is_the_crewai_arms_own(self):
        """Imported, not repeated, so the two arms cannot drift apart."""
        import inspect

        from agents.org_flow import MAX_REPAIR_CYCLES

        source = inspect.getsource(cvd.main)
        assert "MAX_REPAIR_CYCLES" in source
        assert MAX_REPAIR_CYCLES >= 1


class TestTheGateIsTheSameGate:
    """A repair loop of our own criterion would measure two things at once."""

    def test_run_pipeline_uses_org_flows_gate_and_targeting(self):
        import ast
        import inspect

        tree = ast.parse(inspect.getsource(pr.run_pipeline).lstrip())
        imported: Dict[str, List[str]] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                imported.setdefault(node.module or "", []).extend(
                    n.name for n in node.names)
        assert set(imported.get("agents.org_flow", [])) >= {"gate_of", "targets_of"}


class TestRepairCyclesZeroChangesNothing:
    """NOCREW's 40 stored runs stay valid only if this holds."""

    def test_the_default_is_zero(self):
        import inspect

        assert (inspect.signature(pr.run_pipeline)
                .parameters["repair_cycles"].default == 0)

    def test_no_repair_block_runs_and_no_extra_call_is_made(self, monkeypatch):
        """The same agents, the same number of calls, in the same order."""
        calls: List[str] = []
        _install_fake_agents(monkeypatch, calls, verdict="FAIL",
                             fixes=["add a table orders"])

        res = pr.run_pipeline(_PROJECT, "key", condition="NOCREW")

        assert calls == ["requirements", "database", "design", "planning",
                         "quality", "support"]
        assert res.cycles == {}, "an arm with no cycle must record none"
        assert res.completed is True


class TestRepairCyclesAboveZero:

    def test_an_adverse_gate_repairs_then_re_reviews(self, monkeypatch):
        calls: List[str] = []
        _install_fake_agents(monkeypatch, calls, verdict="FAIL",
                             fixes=["add a column status to table orders"])

        res = pr.run_pipeline(_PROJECT, "key", condition="NOCREW_CYCLES",
                              repair_cycles=1)

        # The schema is what that fix names, so the pass must aim there.
        assert "database" in calls[5:], f"no repair happened: {calls}"
        assert calls.count("quality") == 2, "the repair was not re-reviewed"
        assert calls[-1] == "support", (
            "support must be written after the repair, or it documents "
            "artifacts the repair then changed")
        assert res.cycles["passes"] == 1
        assert res.cycles["budget"] == 1
        assert res.cycles["repaired"]
        assert res.cycles["refused_reports"], (
            "the verdict the pass was aimed at must be kept, or a FAIL after "
            "repair cannot be told from one the repair never addressed")

    def test_a_passing_gate_spends_no_pass(self, monkeypatch):
        calls: List[str] = []
        _install_fake_agents(monkeypatch, calls, verdict="PASS", fixes=[])

        res = pr.run_pipeline(_PROJECT, "key", condition="NOCREW_CYCLES",
                              repair_cycles=2)

        assert calls == ["requirements", "database", "design", "planning",
                         "quality", "support"]
        assert res.cycles["passes"] == 0

    def test_an_adverse_gate_naming_nothing_spends_no_pass(self, monkeypatch):
        """A repair aimed at nothing costs a call and teaches nothing.

        The fix has to be present but unactionable. An empty
        ``required_fixes`` is not an adverse gate at all -- that is the field
        `gate_of` keys on, so a report that says FAIL and asks for nothing
        reads as PASS, which this test learned the hard way.
        """
        calls: List[str] = []
        _install_fake_agents(monkeypatch, calls, verdict="FAIL",
                             fixes=["make it feel more premium"])

        res = pr.run_pipeline(_PROJECT, "key", condition="NOCREW_CYCLES",
                              repair_cycles=2)

        assert res.cycles["passes"] == 0
        assert "no target" in " ".join(res.cycles["history"])

    def test_the_budget_binds(self, monkeypatch):
        calls: List[str] = []
        _install_fake_agents(monkeypatch, calls, verdict="FAIL",
                             fixes=["add a column status to table orders"])

        res = pr.run_pipeline(_PROJECT, "key", condition="NOCREW_CYCLES",
                              repair_cycles=2)

        assert res.cycles["passes"] == 2, "a FAIL that never clears must stop"
        assert calls.count("quality") == 3   # one review, two re-reviews

    def test_a_failed_repair_does_not_fail_the_run(self, monkeypatch):
        """PCR must not punish an arm for attempting an improvement."""
        calls: List[str] = []
        _install_fake_agents(monkeypatch, calls, verdict="FAIL",
                             fixes=["add a column status to table orders"],
                             break_repair=True)

        res = pr.run_pipeline(_PROJECT, "key", condition="NOCREW_CYCLES",
                              repair_cycles=1)

        assert res.completed is True, f"errors leaked: {res.errors}"
        assert any("did not land" in line for line in res.cycles["history"])
        # The artifact the failed repair tried to replace must still be there.
        assert res.artifacts["database_schema"].get("tables")

    def test_the_repairs_cost_accumulates_rather_than_overwriting(self, monkeypatch):
        calls: List[str] = []
        _install_fake_agents(monkeypatch, calls, verdict="FAIL",
                             fixes=["add a column status to table orders"])

        once = pr.run_pipeline(_PROJECT, "key", repair_cycles=0)
        twice = pr.run_pipeline(_PROJECT, "key", repair_cycles=2)

        assert twice.latency_s["quality"] >= once.latency_s["quality"], (
            "a repaired artifact is produced more than once; overwriting its "
            "latency would make the repair look free")


# ---------------------------------------------------------------------------
# A pipeline of fakes: no network, no model, no cost.
# ---------------------------------------------------------------------------

_PROJECT = {"id": 1, "domain": "Test", "complexity": "Low",
            "input": "a small app"}

_SCHEMA = {"tables": [{"name": "orders",
                       "columns": [{"name": "id", "type": "uuid"}]}]}
_REQS = {"features": [{"id": "F1", "name": "Order", "description": "d"}],
         "screens": [], "tables": [], "tasks": []}
_DESIGN = {"screens": [{"name": "Orders", "components": [], "feature_ids": ["F1"]}]}
_PLAN = {"cycles": [{"name": "C1", "tasks": []}]}
_SUPPORT = {"app_documentation": "x", "baseline_artifacts": ["a", "b", "c"],
            "glossary": {}}


def _install_fake_agents(monkeypatch, calls: List[str], verdict: str,
                         fixes: List[str], issues: Any = None,
                         break_repair: bool = False) -> None:
    """Replace the six agents with recorders. Only the gate's answer varies."""

    report = {"overall_assessment": verdict, "required_fixes": list(fixes)}
    if issues is not None:
        report["issues"] = issues

    class Req:
        def analyze_requirements(self, _):
            calls.append("requirements")
            return dict(_REQS)

    class Db:
        def __init__(self, *a, **k): pass

        def generate_schema(self, requirements, feedback=None, current=None):
            calls.append("database")
            if feedback and break_repair:
                return {"error": "the model refused"}
            return dict(_SCHEMA)

    class Design:
        def __init__(self, *a, **k): pass

        def generate_design(self, requirements, feedback=None, schema=None, **k):
            calls.append("design")
            return dict(_DESIGN)

    class Plan:
        def __init__(self, *a, **k): pass

        def generate_cycle_plan(self, requirements, design=None, feedback=None,
                                current=None):
            calls.append("planning")
            return dict(_PLAN)

    class Quality:
        def __init__(self, *a, **k): pass

        def generate_quality_report(self, *a, **k):
            calls.append("quality")
            return dict(report)

    class Support:
        def __init__(self, *a, **k): pass

        def generate_support_package(self, *a, **k):
            calls.append("support")
            return dict(_SUPPORT)

    import agents
    for name, fake in (("RequirementsAnalystAgent", Req),
                       ("DatabaseAgent", Db),
                       ("DesignGenerationAgent", Design),
                       ("PlanningManagerAgent", Plan),
                       ("QualityManagerAgent", Quality),
                       ("SupportManagerAgent", Support)):
        monkeypatch.setattr(agents, name, fake, raising=True)


class TestTheDirectoryGuardCoversTheTokenBudget:
    """Three things make stored runs incomparable, not two.

    A 16000-token design run and a 32000-token one differ in whether the
    largest artifact survives: measured on 2 Dec 2026, the same project and
    arm lost its design at 16000 and produced 65,250 characters of it at
    32000. Mixing them in one directory would look like one dataset.
    """

    def test_all_three_fields_are_checked(self):
        import inspect

        from evaluation import crew_vs_direct as cvd

        source = inspect.getsource(cvd.main)
        for field in ("default_model", "crewai_version", "design_max_tokens"):
            assert f'"{field}"' in source, f"{field} is not guarded"

    def test_a_run_records_the_budget_it_used(self):
        import inspect

        from evaluation.pipeline_runner import PipelineResult

        source = inspect.getsource(PipelineResult.save)
        assert "design_max_tokens" in source
        assert "default_max_tokens" in source
