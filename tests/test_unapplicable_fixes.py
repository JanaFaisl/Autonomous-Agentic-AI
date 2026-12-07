"""A pass must not be spent on a fix nothing in this run can carry out.

`requirements` is deliberately not a repair target: rewriting the
specification mid-run would leave the schema, design and plan describing a
different project. But the gate does review the requirements, and across two
paid sweeps every refused repair began with it asking, in these words, for a
feature to be ADDED to them:

    "Add an authentication feature to REQUIREMENTS (register, sign in, ...)"
    "Add an authentication feature F5 ... to REQUIREMENTS"
    "Add an authentication/account feature (for example F5 ...) to Requirements"
    "Add an F5 Sign In and Create Account feature ... to the Requirements"

The pilot's report carried two more fixes beside the first: one depending on it
("Update the Design feature_ids ... to reference the new authentication
feature") and one perfectly applicable ("Align due_date between Design and
Database"). Because the unapplicable pair named screens, the pass aimed at the
design, applied the dependent half, orphaned three screens -- and never
attempted the fix it could have made.

The texts below are the real ones, copied from
evaluation/runs_repair/CREWAI/run_1/project_2/quality_report_cycle0.json and
the equivalent in runs_repair_d32.
"""
from __future__ import annotations

from agents.org_flow import applicable_fixes, targets_of

ADD_TO_REQS = ("Add an authentication/account feature (for example F5 Sign In "
               "and Create Account) to Requirements with user stories and "
               "acceptance criteria, or explicitly state it as an assumption")
ADD_TO_REQS_CAPS = ("Add an authentication feature to REQUIREMENTS (register, "
                    "sign in, sign out) with user stories and acceptance criteria")
ADD_F5_TO_REQS = ("Add an authentication feature F5 (register, sign in, sign "
                  "out) with user stories and acceptance criteria to REQUIREMENTS")
DEPENDENT = ("Update the Design feature_ids for Sign In, Create Account and "
             "Profile to reference the new authentication feature instead of F4")
APPLICABLE = ("Align due_date between Design and Database: use a date type, or "
              "define how the time and timezone are handled.")
MENTIONS_REQS = "Align the design with the requirements for the cart screen"

ARTIFACTS = {
    "requirements": {"features": [{"id": "F1", "name": "Tasks"}]},
    "database_schema": {"tables": [{"name": "tasks", "columns": [
        {"name": "due_date", "type": "timestamp"}]}]},
    "design": {"screens": [{"name": "Task List", "key_components": []}]},
    "cycle_plan": {"tasks": []},
}


def _report(*fixes):
    return {"overall_assessment": "FAIL", "required_fixes": list(fixes)}


# ---------------------------------------------------------------------------
# What is dropped
# ---------------------------------------------------------------------------

def test_every_real_add_to_requirements_fix_is_dropped():
    for fix in (ADD_TO_REQS, ADD_TO_REQS_CAPS, ADD_F5_TO_REQS):
        kept, dropped = applicable_fixes(_report(fix))
        assert dropped == [fix], fix
        assert kept == []


def test_a_fix_that_only_mentions_the_requirements_is_kept():
    """The rule is narrow on purpose: this one asks for a design change."""
    kept, dropped = applicable_fixes(_report(MENTIONS_REQS))
    assert kept == [MENTIONS_REQS]
    assert dropped == []


def test_an_applicable_fix_beside_an_unapplicable_one_survives():
    """The pilot's loss: this fix was never attempted."""
    kept, dropped = applicable_fixes(_report(ADD_TO_REQS, DEPENDENT, APPLICABLE))
    assert ADD_TO_REQS in dropped
    assert APPLICABLE in kept
    assert DEPENDENT in kept, (
        "the dependent half is not detectable from its own text; the "
        "post-hoc guard in _refuse_regressive_repair is its backstop")


def test_the_pilots_whole_report_still_aims_somewhere_useful():
    targets = targets_of(_report(ADD_TO_REQS, DEPENDENT, APPLICABLE), ARTIFACTS)
    assert targets, "the applicable fixes must still aim the pass"
    assert "database_schema" in targets, (
        "due_date names a column, so the schema is in scope -- which it was "
        "not when the requirements fix dominated the aim")


# ---------------------------------------------------------------------------
# A pass is not spent when nothing can be done
# ---------------------------------------------------------------------------

def test_a_report_asking_only_for_a_requirements_change_aims_at_nothing():
    """runs_repair_d32 project 2, cycle 0: one fix, and it was this one.

    `targets_of` returning empty is what makes the loop hand over instead of
    repairing something at random -- so this saves the whole futile pass.
    """
    assert targets_of(_report(ADD_TO_REQS_CAPS), ARTIFACTS) == []
    assert targets_of(_report(ADD_F5_TO_REQS), ARTIFACTS) == []


def test_an_empty_or_malformed_report_aims_at_nothing():
    for report in (None, {}, [], "x", {"required_fixes": []},
                   {"required_fixes": [None, "   "]}):
        assert targets_of(report, ARTIFACTS) == []
        assert applicable_fixes(report) == ([], [])


def test_the_issue_text_is_still_the_fallback_and_is_filtered_too():
    report = {"issues": [{"severity": "Medium", "item": "Auth",
                          "message": ADD_TO_REQS_CAPS}]}
    kept, dropped = applicable_fixes(report)
    assert kept == []
    assert len(dropped) == 1
    assert targets_of(report, ARTIFACTS) == []


# ---------------------------------------------------------------------------
# Both arms, one rule
# ---------------------------------------------------------------------------

def test_both_loops_filter_with_the_same_function():
    """`targets_of` is imported by the direct arm, so aiming is shared; the
    repair instruction had to be filtered on both sides as well."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    direct = (root / "evaluation" / "pipeline_runner.py").read_text()
    assert "applicable_fixes" in direct
    assert "from agents.org_flow import applicable_fixes" in direct


def test_the_direct_arm_tells_the_agent_only_the_applicable_fixes(monkeypatch):
    """Driven for real: the feedback a repair agent receives must not contain a
    fix asking for the requirements to change."""
    from tests.test_repair_refusal_symmetry import (GOOD_DESIGN, PROJECT,
                                                    _install)
    from evaluation import pipeline_runner as pr

    seen: list = []
    calls: list = []
    # The applicable fix must NAME something in this fixture's artifacts, or
    # `targets_of` aims nowhere and no repair runs at all -- which is correct
    # behaviour, and not what this test is about.
    applicable = "Add a column status to table orders"
    _install(monkeypatch, calls,
             first_verdict=_report(ADD_TO_REQS_CAPS, applicable))

    import agents
    real_db = agents.DatabaseAgent

    class Db(real_db):  # type: ignore[misc, valid-type]
        def generate_schema(self, requirements, feedback=None, current=None):
            if feedback:
                seen.append(list(feedback))
            return real_db.generate_schema(self, requirements, feedback=feedback,
                                           current=current)

    monkeypatch.setattr(agents, "DatabaseAgent", Db, raising=True)
    pr.run_pipeline(PROJECT, "key", condition="NOCREW_CYCLES", repair_cycles=1)

    assert seen, "the schema repair never ran"
    for feedback in seen:
        assert applicable in feedback
        assert ADD_TO_REQS_CAPS not in feedback, (
            "the repair agent was told to change the requirements, which "
            "nothing in this run can do")


def test_the_record_says_why_there_was_no_target(monkeypatch):
    """`no target -> handover` alone is ambiguous.

    It reads the same whether the report named nothing or named exactly one
    thing that cannot be done. The measured case is the second: in
    runs_repair_filtered the gate's only fix was "Add an authentication
    feature, or a note, to the requirements", and the stored history said only
    that there was no target.
    """
    from tests.test_repair_refusal_symmetry import PROJECT, _install
    from evaluation import pipeline_runner as pr

    calls: list = []
    _install(monkeypatch, calls, first_verdict=_report(ADD_TO_REQS_CAPS))
    res = pr.run_pipeline(PROJECT, "key", condition="NOCREW_CYCLES",
                          repair_cycles=2)

    joined = " | ".join(res.cycles["history"])
    assert "unapplicable fix(es)" in joined, joined
    assert "requirements to change" in joined
    assert "no target -> handover" in joined
    assert res.cycles["passes"] == 0, "no pass may be spent"
