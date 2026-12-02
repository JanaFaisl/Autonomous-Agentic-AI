"""Tests for the model-free checks on a cycle plan.

The plan already carries estimates, dependencies, assignments and feature
links; until now nothing read them for sense. These tests pin what "read for
sense" means, and several of them exist because the defect they describe is
one a language model actually produces: a dependency on a task it forgot to
write, an estimate off the scale it was given, a role nobody employs.
"""
import pytest

from core.plan_checks import (FIBONACCI, KNOWN_AGENTS, bad_estimates,
                              critical_path, dangling_dependencies,
                              defect_notes, dependency_cycles, summary,
                              unknown_agents, unplanned_features)


def _plan(*tasks, risks=("a risk",)):
    return {"plan_name": "Cycle 1", "tasks": list(tasks), "risks": list(risks)}


def _task(tid, **over):
    task = {"id": tid, "title": f"Do {tid}", "assigned_agent": "Developer",
            "priority": "high", "feature_ids": [], "estimate": 3,
            "depends_on": []}
    task.update(over)
    return task


class TestDependencies:

    def test_a_dependency_on_a_task_that_was_never_written(self):
        plan = _plan(_task("T1", depends_on=["T9"]), _task("T2"))
        assert dangling_dependencies(plan) == [{"task": "T1", "missing": "T9"}]

    def test_a_plain_chain_is_not_a_cycle(self):
        plan = _plan(_task("T1"), _task("T2", depends_on=["T1"]),
                     _task("T3", depends_on=["T2"]))
        assert dependency_cycles(plan) == []
        assert dangling_dependencies(plan) == []

    def test_a_two_task_circle(self):
        plan = _plan(_task("T1", depends_on=["T2"]),
                     _task("T2", depends_on=["T1"]))
        cycles = dependency_cycles(plan)
        assert len(cycles) == 1
        assert sorted(cycles[0]) == ["T1", "T2"]

    def test_a_task_that_waits_for_itself(self):
        """A cycle of one: it can never start either."""
        plan = _plan(_task("T1", depends_on=["T1"]))
        assert dependency_cycles(plan) == [["T1"]]

    def test_a_longer_ring_is_found_once(self):
        plan = _plan(_task("T1", depends_on=["T3"]),
                     _task("T2", depends_on=["T1"]),
                     _task("T3", depends_on=["T2"]))
        cycles = dependency_cycles(plan)
        assert len(cycles) == 1
        assert sorted(cycles[0]) == ["T1", "T2", "T3"]

    def test_a_dangling_dependency_is_not_also_a_cycle(self):
        """Each defect is reported once, by the check that owns it."""
        plan = _plan(_task("T1", depends_on=["T9"]))
        assert dangling_dependencies(plan)
        assert dependency_cycles(plan) == []

    def test_a_diamond_is_fine(self):
        plan = _plan(_task("T1"), _task("T2", depends_on=["T1"]),
                     _task("T3", depends_on=["T1"]),
                     _task("T4", depends_on=["T2", "T3"]))
        assert dependency_cycles(plan) == []


class TestAssignmentAndSizing:

    def test_a_role_the_organization_does_not_have(self):
        plan = _plan(_task("T1", assigned_agent="Marketer"), _task("T2"))
        assert unknown_agents(plan) == [{"task": "T1",
                                         "assigned_agent": "Marketer"}]

    def test_every_known_role_passes(self):
        plan = _plan(*[_task(f"T{i}", assigned_agent=a)
                       for i, a in enumerate(KNOWN_AGENTS)])
        assert unknown_agents(plan) == []

    def test_an_unassigned_task_is_not_a_wrong_assignment(self):
        """Absent and wrong are different defects; only one is reported here."""
        assert unknown_agents(_plan(_task("T1", assigned_agent=None))) == []

    def test_estimates_off_the_scale_and_absent_are_told_apart(self):
        plan = _plan(_task("T1", estimate=None), _task("T2", estimate=4),
                     _task("T3", estimate="big"), _task("T4", estimate=0),
                     _task("T5", estimate=8))
        reasons = {d["task"]: d["reason"] for d in bad_estimates(plan)}
        assert reasons["T1"] == "missing"
        assert reasons["T2"] == "off the scale the plan asks for"
        assert reasons["T3"] == "not a number"
        assert reasons["T4"] == "not positive"
        assert "T5" not in reasons

    def test_a_boolean_is_not_an_estimate(self):
        """`True` is an int in Python and would have scored as a 1 point."""
        assert bad_estimates(_plan(_task("T1", estimate=True)))[0]["reason"] \
            == "not a number"

    def test_the_scale_is_the_one_the_prompt_asks_for(self):
        assert FIBONACCI == (1, 2, 3, 5, 8)


class TestFeatureCoverage:

    def test_a_feature_no_task_claims(self):
        req = {"features": [{"id": "F1"}, {"id": "F2"}, {"id": "F3"}]}
        plan = _plan(_task("T1", feature_ids=["F1"]),
                     _task("T2", feature_ids=["F3"]))
        assert unplanned_features(req, plan) == ["F2"]

    def test_no_requirements_is_nothing_to_check(self):
        assert unplanned_features(None, _plan(_task("T1"))) == []


class TestCriticalPath:

    def test_the_longest_chain_not_the_sum(self):
        """Three tasks of 3 points: two in parallel, so the path is 6 not 9."""
        plan = _plan(_task("T1", estimate=3),
                     _task("T2", estimate=3),               # parallel to T1
                     _task("T3", estimate=3, depends_on=["T1"]))
        got = critical_path(plan)
        assert got["points"] == 6
        assert got["path"] == ["T1", "T3"]
        assert got["tasks"] == 3

    def test_the_heavier_branch_wins(self):
        plan = _plan(_task("T1", estimate=1), _task("T2", estimate=8),
                     _task("T3", estimate=1, depends_on=["T1", "T2"]))
        assert critical_path(plan)["path"] == ["T2", "T3"]

    def test_a_circular_plan_has_no_finite_path(self):
        plan = _plan(_task("T1", depends_on=["T2"]),
                     _task("T2", depends_on=["T1"]))
        assert critical_path(plan) == {"path": [], "points": 0, "tasks": 2}

    def test_an_empty_plan(self):
        assert critical_path({})["tasks"] == 0


class TestSummaryAndNotes:

    def test_a_clean_plan_is_executable(self):
        plan = _plan(_task("T1", feature_ids=["F1"]),
                     _task("T2", depends_on=["T1"], feature_ids=["F2"]))
        got = summary(plan, {"features": [{"id": "F1"}, {"id": "F2"}]})
        assert got["executable"] is True
        assert got["tasks"] == 2 and got["risks"] == 1
        assert got["dependency_cycles"] == 0
        assert got["unplanned_features"] == 0
        assert defect_notes(plan, {"features": [{"id": "F1"}, {"id": "F2"}]}) == []

    def test_a_circle_or_a_dangling_link_makes_it_unexecutable(self):
        assert summary(_plan(_task("T1", depends_on=["T1"])))["executable"] is False
        assert summary(_plan(_task("T1", depends_on=["T9"])))["executable"] is False

    def test_every_defect_produces_a_note_that_says_what_to_do(self):
        plan = _plan(_task("T1", estimate=None, depends_on=["T9"]),
                     _task("T2", assigned_agent="Marketer"))
        notes = defect_notes(plan, {"features": [{"id": "F1"}]})
        assert any("not a task in this plan" in n for n in notes)
        assert any("Reassign it" in n for n in notes)
        assert any("estimate that is missing" in n for n in notes)
        assert any("Feature F1 has no task" in n for n in notes)

    def test_rubbish_in_place_of_a_plan_does_not_raise(self):
        for junk in (None, {}, [], "a plan", {"tasks": "many"},
                     {"tasks": [None, "T1", 7]}):
            assert summary(junk)["tasks"] == 0
            assert defect_notes(junk) == []


# ---------------------------------------------------------------------------
# Feeding the gate
#
# `required_fixes` is the field `_gate_of` fails on and `targets_of` reads to
# pick the artifact a repair regenerates. Putting the plan's provable defects
# there is what makes the gate act on them.
# ---------------------------------------------------------------------------

class TestTheGateIsFed:

    def _merge(self, report, plan, req=None):
        from agents.quality_agent import _with_plan_defects
        return _with_plan_defects(report, plan, req)

    def test_a_circular_plan_becomes_a_required_fix(self):
        report = {"checklist": {"traceable": True}, "issues": [],
                  "required_fixes": []}
        plan = _plan(_task("T1", depends_on=["T2"]),
                     _task("T2", depends_on=["T1"]))
        got = self._merge(report, plan)
        assert len(got["required_fixes"]) == 1
        assert "circle" in got["required_fixes"][0]

    def test_a_clean_plan_leaves_the_report_untouched(self):
        report = {"required_fixes": []}
        plan = _plan(_task("T1"), _task("T2", depends_on=["T1"]))
        assert self._merge(report, plan) is report

    def test_the_model_s_own_fixes_are_kept(self):
        report = {"required_fixes": ["Rename the orders table"]}
        plan = _plan(_task("T1", depends_on=["T9"]))
        got = self._merge(report, plan)
        assert got["required_fixes"][0] == "Rename the orders table"
        assert len(got["required_fixes"]) == 2

    def test_the_same_note_is_not_added_twice(self):
        plan = _plan(_task("T1", depends_on=["T9"]))
        from core.plan_checks import defect_notes
        note = defect_notes(plan)[0]
        report = {"required_fixes": [note]}
        assert self._merge(report, plan)["required_fixes"] == [note]

    def test_the_original_report_is_not_mutated(self):
        """The run stores the pre-repair report; it must stay as it was."""
        report = {"required_fixes": []}
        plan = _plan(_task("T1", depends_on=["T9"]))
        self._merge(report, plan)
        assert report["required_fixes"] == []

    def test_no_plan_is_nothing_to_add(self):
        report = {"required_fixes": []}
        assert self._merge(report, None) is report
        assert self._merge(report, "not a plan") is report

    def test_a_failed_review_is_passed_through(self):
        assert self._merge({"error": "boom"}, _plan(_task("T1", depends_on=["T9"])))

    def test_the_note_routes_the_repair_to_the_plan(self):
        """`targets_of` picks the artifact from the words in the fix."""
        from agents.org_flow import targets_of
        plan = _plan(_task("T1", depends_on=["T9"]))
        report = self._merge({"required_fixes": []}, plan)
        artifacts = {"cycle_plan": plan, "design": {}, "database_schema": {}}
        assert "cycle_plan" in targets_of(report, artifacts)


class TestBothArmsAreReviewedAlike:
    """The crew never calls QualityManagerAgent, so it needs the same merge."""

    def _source(self, relative):
        import pathlib
        return (pathlib.Path(__file__).resolve().parents[1]
                / relative).read_text()

    def test_the_direct_path_merges(self):
        src = self._source("agents/quality_agent.py")
        assert src.count("_with_plan_defects(") >= 5     # helper + 4 exits

    def test_the_crew_path_merges(self):
        src = self._source("agents/crew_pipeline.py")
        assert "_with_plan_defects(" in src
        assert 'if key == "quality_report":' in src

    def test_every_caller_passes_the_plan(self):
        for relative in ("ui/main_ui.py", "evaluation/pipeline_runner.py"):
            src = self._source(relative)
            calls = src.count("generate_quality_report(")
            passed = src.count("cycle_plan") + src.count("plan_ok)")
            assert calls and passed >= calls, relative


# ---------------------------------------------------------------------------
# The project corpus
# ---------------------------------------------------------------------------

class TestTheProjectCorpus:

    def test_every_project_has_a_gold_entry(self):
        """A project without one scores no recall, silently."""
        import json
        import pathlib

        from evaluation.projects import PROJECTS
        root = pathlib.Path(__file__).resolve().parents[1]
        gold = json.loads((root / "evaluation" / "gold"
                           / "gold_reference.json").read_text())
        missing = [p["id"] for p in PROJECTS
                   if str(p["id"]) not in gold["projects"]]
        assert missing == [], f"projects with no gold reference: {missing}"

    def test_a_gold_entry_quotes_its_project_s_own_sentence(self):
        """The reference is written from the input; a mismatch means drift."""
        import json
        import pathlib

        from evaluation.projects import PROJECTS
        root = pathlib.Path(__file__).resolve().parents[1]
        gold = json.loads((root / "evaluation" / "gold"
                           / "gold_reference.json").read_text())
        for project in PROJECTS:
            entry = gold["projects"].get(str(project["id"]))
            if entry and entry.get("input"):
                assert entry["input"].strip() == project["input"].strip(), \
                    f"project {project['id']}'s gold input does not match"

    def test_the_live_api_suite_uses_the_one_project_list(self):
        """It used to keep a copy, and the copy had gone stale.

        `evaluation/projects.py` calls itself the single source of truth and
        asked for this in its docstring; a sixth project was added and the
        duplicate still held five, so the live suite would have skipped it.
        """
        import pathlib
        src = (pathlib.Path(__file__).resolve().parents[1]
               / "tests" / "test_integration_real_llm.py").read_text()
        assert "from evaluation.projects import PROJECTS" in src
        assert "PROJECTS = [" not in src
