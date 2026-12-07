"""When a repair is refused, both arms must record the same thing.

An audit of the refusal guard found that they did not. The crew arm
regenerates the artifacts AND the re-review in one crew, so after a refusal the
reviewer had already read the version that was discarded -- and with that
reviewer approving it, the arm recorded PASS, left the loop after one pass
instead of two, and paid for one repair instead of two. Every one of those fell
in CrewAI's favour against the direct arm, whose `_accept` runs before the
re-review. Measured, with identical scripted model behaviour:

    reviewer shown     CREWAI: the refused design   NOCREW_CYCLES: the kept one
    recorded gate      CREWAI: PASS                 NOCREW_CYCLES: FAIL
    passes             CREWAI: 1                    NOCREW_CYCLES: 2

So a pass whose every target was refused now keeps the verdict it was AIMED at,
on both sides, and the direct arm still makes (and pays for) its re-review so
the call counts stay equal. These tests drive the real loop rather than reading
the source: the audit's criticism of the tests this replaces was that a grep
passes even when the wrapper is wired wrongly.
"""
from __future__ import annotations

import types
from typing import Any, Dict, List

from core.traceability import all_targets_refused
from evaluation import pipeline_runner as pr

PROJECT = {"id": 1, "domain": "Test", "complexity": "Low", "input": "a small app"}
REQS = {"features": [{"id": "F1", "name": "Order", "description": "d"}],
        "screens": [], "tables": [], "tasks": []}
SCHEMA = {"tables": [{"name": "orders",
                      "columns": [{"name": "id", "type": "uuid"}]}]}
GOOD_DESIGN = {"screens": [{"name": "Dashboard", "components": [],
                            "feature_ids": ["F1"]}]}
# What the repair returns: it does what the gate asked and cites a feature the
# specification does not define. This is the pilot's failure, in miniature.
BAD_DESIGN = {"screens": [{"name": "Dashboard", "components": [],
                           "feature_ids": ["F5"]}]}
PLAN = {"cycles": [{"name": "C1", "tasks": []}]}
SUPPORT = {"app_documentation": "x", "baseline_artifacts": ["a", "b", "c"],
           "glossary": {}}

#: Names only the design, so the pass has a single target and refusing it
#: refuses the whole pass. `targets_of` aims at the artifacts a fix NAMES, and
#: "Orders" is both a screen and a table -- which is why the screen here is
#: called Dashboard.
AIMED_VERDICT = {"overall_assessment": "FAIL",
                 "required_fixes": ["Update the Dashboard screen feature_ids "
                                    "to cite the authentication feature, "
                                    "not F1"]}
#: Names a table as well, so the pass aims at the schema AND the design. The
#: schema's repair is accepted (it cites no feature ids), so the pass is only
#: partially refused.
PARTIAL_VERDICT = {"overall_assessment": "FAIL",
                   "required_fixes": ["Update the Dashboard screen feature_ids "
                                      "to cite the authentication feature",
                                      "Add a column status to table orders"]}
# The re-review the refused version would have earned. If this ever reaches the
# store, the arm is recording a verdict about an artifact it discarded.
REVIEW_OF_REFUSED = {"overall_assessment": "PASS", "required_fixes": []}


def _install(monkeypatch, calls: List[str], first_verdict=None) -> None:
    class Req:
        def analyze_requirements(self, _):
            calls.append("requirements")
            return dict(REQS)

    class Db:
        def __init__(self, *a, **k): pass

        def generate_schema(self, requirements, feedback=None, current=None):
            calls.append("database")
            if feedback:
                # A repair pass must arrive with the version it replaces. A
                # stub that silently tolerated its absence is how the arms
                # drifted apart unnoticed -- MEASURES.md section 8 -- and a
                # stub whose signature lags the agent's turns the repair into
                # a swallowed TypeError while the suite stays green.
                assert current, "the schema repair was given nothing to edit"
            return dict(SCHEMA)

    class Design:
        def __init__(self, *a, **k): pass

        def generate_design(self, requirements, feedback=None, schema=None,
                            current=None, **k):
            calls.append("design")
            if feedback:
                assert current, "the design repair was given nothing to edit"
            # The repair pass is the one that arrives with feedback.
            return dict(BAD_DESIGN) if feedback else dict(GOOD_DESIGN)

    class Plan:
        def __init__(self, *a, **k): pass

        def generate_cycle_plan(self, requirements, design=None, feedback=None,
                                current=None):
            calls.append("planning")
            if feedback:
                assert current, "the plan repair was given nothing to edit"
            return dict(PLAN)

    class Quality:
        def __init__(self, *a, **k): pass

        def generate_quality_report(self, *a, **k):
            calls.append("quality")
            # First the verdict a pass is aimed at; then the review of the
            # version that was refused.
            return dict((first_verdict or AIMED_VERDICT)
                        if calls.count("quality") == 1 else REVIEW_OF_REFUSED)

    class Support:
        def __init__(self, *a, **k): pass

        def generate_support_package(self, *a, **k):
            calls.append("support")
            return dict(SUPPORT)

    import agents
    for name, fake in (("RequirementsAnalystAgent", Req), ("DatabaseAgent", Db),
                       ("DesignGenerationAgent", Design),
                       ("PlanningManagerAgent", Plan),
                       ("QualityManagerAgent", Quality),
                       ("SupportManagerAgent", Support)):
        monkeypatch.setattr(agents, name, fake, raising=True)


def _run(monkeypatch, cycles=1, first_verdict=None):
    calls: List[str] = []
    _install(monkeypatch, calls, first_verdict)
    res = pr.run_pipeline(PROJECT, "key", condition="NOCREW_CYCLES",
                          repair_cycles=cycles)
    return res, calls


# ---------------------------------------------------------------------------
# The direct arm, driven for real
# ---------------------------------------------------------------------------

def test_the_direct_arm_refuses_the_repair_that_cites_an_undefined_feature(monkeypatch):
    res, calls = _run(monkeypatch)
    assert res.cycles["rolled_back"], f"nothing was refused: {res.cycles}"
    assert res.cycles["rolled_back"][0]["key"] == "design"
    assert res.cycles["rolled_back"][0]["ids"] == ["F5"]
    assert "design" in calls[5:], f"no repair was attempted: {calls}"


def test_the_refused_version_does_not_reach_the_store(monkeypatch):
    res, _calls = _run(monkeypatch)
    assert res.artifacts["design"] == GOOD_DESIGN
    assert res.artifacts["design"] != BAD_DESIGN


def test_the_re_review_is_still_made_so_the_arms_pay_the_same(monkeypatch):
    """The crew arm reviews inside the same kickoff whatever happens; dropping
    the call here would make the arms differ in what they spend."""
    _res, calls = _run(monkeypatch)
    assert calls.count("quality") == 2, calls


def test_the_stored_verdict_is_the_one_the_pass_was_aimed_at(monkeypatch):
    """Not the review of the version that was refused.

    This is the assertion the audit asked for: the stored report must describe
    the artifacts that are actually in the store.
    """
    res, _calls = _run(monkeypatch)
    assert res.artifacts["quality_report"] == AIMED_VERDICT
    assert res.artifacts["quality_report"] != REVIEW_OF_REFUSED


def test_a_wholly_refused_pass_does_not_end_the_loop_early(monkeypatch):
    """With the aimed verdict kept, the gate is still adverse and the budget
    is spent -- which is what the crew arm now does too."""
    res, _calls = _run(monkeypatch, cycles=2)
    assert res.cycles["passes"] == 2, res.cycles
    assert len(res.cycles["rolled_back"]) == 2


def test_the_history_says_the_verdict_was_kept(monkeypatch):
    res, _calls = _run(monkeypatch)
    joined = " | ".join(res.cycles["history"])
    assert "every target refused" in joined, joined
    assert "aimed at" in joined


# ---------------------------------------------------------------------------
# The crew arm's half of the same rule
# ---------------------------------------------------------------------------

def test_the_crew_arm_restores_the_aimed_verdict_when_all_targets_refused():
    from agents.org_flow import restore_aimed_verdict

    state = types.SimpleNamespace(
        artifacts={"quality_report": dict(REVIEW_OF_REFUSED)}, cycle=1,
        refused_reports=[dict(AIMED_VERDICT)], history=[])
    assert restore_aimed_verdict(state, ["design"], ["design"]) is True
    assert state.artifacts["quality_report"] == AIMED_VERDICT
    assert "every target refused" in state.history[0]


def test_the_crew_arm_restores_the_aimed_verdict_on_a_partial_refusal_too():
    """One refusal is enough in this arm, and this test used to assert the opposite.

    It read: "a partially accepted pass produced a real artifact, so its
    review stands". That is true of the DIRECT arm, whose `_accept` runs
    before its separate re-review. It is false here: this arm rewrites and
    re-reviews in one kickoff, so the reviewer read the refused version as
    well, and a reviewer approving an artifact nobody kept ends the loop early
    and pays for fewer passes -- in this arm's own favour. See
    `core.traceability.any_target_refused` and MEASURES.md section 9.
    """
    from agents.org_flow import restore_aimed_verdict

    state = types.SimpleNamespace(
        artifacts={"quality_report": dict(REVIEW_OF_REFUSED)}, cycle=1,
        refused_reports=[dict(AIMED_VERDICT)], history=[])
    assert restore_aimed_verdict(state, ["design", "cycle_plan"], ["design"]) is True
    assert state.artifacts["quality_report"] == AIMED_VERDICT
    # And the record distinguishes the two cases, since they are not the same
    # event: on a partial refusal the aimed verdict is stale for the target
    # that WAS accepted, and keeping it can only cost this arm a pass.
    assert "a target refused" in state.history[0]
    assert "every target refused" not in state.history[0]


def test_nothing_is_restored_when_no_target_was_refused():
    """The guard must not fire on a pass that landed everything."""
    from agents.org_flow import restore_aimed_verdict

    state = types.SimpleNamespace(
        artifacts={"quality_report": dict(REVIEW_OF_REFUSED)}, cycle=1,
        refused_reports=[dict(AIMED_VERDICT)], history=[])
    assert restore_aimed_verdict(state, ["design", "cycle_plan"], []) is False
    assert state.artifacts["quality_report"] == REVIEW_OF_REFUSED
    assert state.history == []


def test_the_crew_arm_restores_nothing_without_an_aimed_verdict():
    from agents.org_flow import restore_aimed_verdict

    state = types.SimpleNamespace(
        artifacts={"quality_report": dict(REVIEW_OF_REFUSED)}, cycle=1,
        refused_reports=[], history=[])
    assert restore_aimed_verdict(state, ["design"], ["design"]) is False


# ---------------------------------------------------------------------------
# The predicate both arms share
# ---------------------------------------------------------------------------

def test_all_targets_refused_needs_every_target():
    assert all_targets_refused(["design"], ["design"]) is True
    assert all_targets_refused(["design", "cycle_plan"], ["design"]) is False
    assert all_targets_refused(["design", "cycle_plan"],
                               ["design", "cycle_plan"]) is True
    assert all_targets_refused([], []) is False, "no targets is not a refusal"
    assert all_targets_refused(["design"], []) is False


def test_a_partially_refused_pass_keeps_its_re_review(monkeypatch):
    """One target refused and another accepted is NOT a wholly refused pass.

    The accepted artifact is new, so the review that read it describes the
    store correctly and must stand. Found while writing the test above: a fix
    naming both a screen and a table aims at two artifacts, and only the design
    can be refused by the feature-id rule.
    """
    res, calls = _run(monkeypatch, first_verdict=PARTIAL_VERDICT)
    assert len(res.cycles["rolled_back"]) == 1
    assert res.cycles["rolled_back"][0]["key"] == "design"
    assert res.artifacts["design"] == GOOD_DESIGN, "the refusal still held"
    assert res.artifacts["quality_report"] == REVIEW_OF_REFUSED, (
        "a pass that produced a real artifact keeps the review of it")
    joined = " | ".join(res.cycles["history"])
    assert "every target refused" not in joined
