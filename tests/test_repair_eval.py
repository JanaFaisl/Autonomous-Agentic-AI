"""The repair-delta scorer, and the pre-registered criterion applied as written.

The point of these tests is that the verdict cannot drift. The criterion in
`evaluation/MEASURES.md` entry 11 was fixed before the sweep that will answer
it, so the code that applies it has to be pinned: a later edit that quietly
relaxes "non-decreasing" or the 4-of-5 share would turn a pre-registered
measure back into a post-hoc one.
"""
from __future__ import annotations

import json

import pytest

from evaluation import repair_eval
from evaluation.repair_eval import (
    MIN_NONDECREASING_SHARE,
    _version_at,
    score_run,
    snapshots,
    verdict,
)

REQUIREMENTS = {
    "project_name": "P",
    "features": [{"id": "F1", "name": "Browse", "description": "d",
                  "priority": "High", "user_stories": ["s"],
                  "acceptance_criteria": ["Given a, When b, Then c"]}],
}
DESIGN = {"screens": [{"name": "Home", "feature_ids": ["F1"],
                       "components": [{"type": "list", "label": "Items"}]}]}
PLAN = {"tasks": [{"id": "T1", "title": "Build", "feature_ids": ["F1"]}]}
#: A relationship pointing at a table that does not exist: fk_integrity < 1.
SCHEMA_BROKEN = {"tables": [
    {"name": "items", "columns": [{"name": "id", "pk": True}],
     "relationships": [{"type": "many-to-one", "to_table": "missing",
                        "fk": "missing_id", "ref": "id"}]}]}
#: The same schema with the target present: fk_integrity == 1.
SCHEMA_FIXED = {"tables": [
    {"name": "items", "columns": [{"name": "id", "pk": True},
                                  {"name": "owner_id"}],
     "relationships": [{"type": "many-to-one", "to_table": "owners",
                        "fk": "owner_id", "ref": "id"}]},
    {"name": "owners", "columns": [{"name": "id", "pk": True}]}]}


def _run_dir(tmp_path, final, snaps=(), quality=None, cycle_reports=()):
    d = tmp_path / "CREWAI" / "run_1" / "project_1"
    d.mkdir(parents=True)
    (d / "metrics.json").write_text(json.dumps({"project_id": 1}))
    for name, payload in final.items():
        (d / name).write_text(json.dumps(payload))
    for name, payload in snaps:
        (d / name).write_text(json.dumps(payload))
    if quality is not None:
        (d / "quality_report.json").write_text(json.dumps(quality))
    for name, payload in cycle_reports:
        (d / name).write_text(json.dumps(payload))
    return d


FINAL_OK = {"requirements.json": REQUIREMENTS, "design.json": DESIGN,
            "cycle_plan.json": PLAN, "database_schema.json": SCHEMA_FIXED}


# ---------------------------------------------------------------------------
# Reading the snapshots
# ---------------------------------------------------------------------------

def test_snapshots_are_keyed_by_artifact_and_cycle(tmp_path):
    d = _run_dir(tmp_path, FINAL_OK, snaps=[
        ("design_cycle0.json", DESIGN),
        ("database_schema_cycle1.json", SCHEMA_BROKEN)])
    found = snapshots(d)
    assert sorted(found) == ["database_schema", "design"]
    assert list(found["design"]) == [0]
    assert list(found["database_schema"]) == [1]


def test_a_file_that_is_not_a_snapshot_is_ignored(tmp_path):
    d = _run_dir(tmp_path, FINAL_OK,
                 cycle_reports=[("quality_report_cycle0.json", {"issues": []})])
    assert snapshots(d) == {}


# ---------------------------------------------------------------------------
# The reconstruction rule -- exact, not approximate
# ---------------------------------------------------------------------------

def test_a_snapshot_at_the_pass_is_the_version_that_pass_replaced():
    snaps = {"design": {0: {"v": "replaced-by-pass-0"}}}
    assert _version_at("design", 0, snaps, {"design": {"v": "final"}}) == {
        "v": "replaced-by-pass-0"}


def test_a_later_snapshot_is_the_version_still_in_force_earlier():
    """Not repaired at pass 0, repaired at pass 1: pass 1's snapshot is what it
    had at pass 0."""
    snaps = {"design": {1: {"v": "replaced-by-pass-1"}}}
    assert _version_at("design", 0, snaps, {"design": {"v": "final"}}) == {
        "v": "replaced-by-pass-1"}


def test_with_no_later_snapshot_the_final_version_was_in_force():
    assert _version_at("design", 0, {"design": {}},
                       {"design": {"v": "final"}}) == {"v": "final"}


# ---------------------------------------------------------------------------
# End to end: a repair that genuinely fixes a dangling foreign key
# ---------------------------------------------------------------------------

def test_a_real_improvement_is_measured_as_one(tmp_path):
    d = _run_dir(tmp_path, FINAL_OK,
                 snaps=[("database_schema_cycle0.json", SCHEMA_BROKEN)])
    row = score_run(d)
    assert row["passes"] == [0]
    assert [s["label"] for s in row["series"]] == ["before pass 0",
                                                   "after all passes"]
    before, after = row["series"]
    assert before["fk_integrity"] == 0.0, before
    assert after["fk_integrity"] == 1.0, after
    assert row["fk_integrity_never_falls"] is True
    assert row["composite_nondecreasing"] is True


def test_a_real_regression_is_measured_as_one(tmp_path):
    """The repair broke the foreign key instead of fixing it."""
    final = dict(FINAL_OK, **{"database_schema.json": SCHEMA_BROKEN})
    d = _run_dir(tmp_path, final,
                 snaps=[("database_schema_cycle0.json", SCHEMA_FIXED)])
    row = score_run(d)
    assert row["fk_integrity_never_falls"] is False
    assert row["composite_nondecreasing"] is False


def test_a_run_without_snapshots_is_not_scored(tmp_path):
    assert score_run(_run_dir(tmp_path, FINAL_OK)) is None


# ---------------------------------------------------------------------------
# Criterion 3: a checklist field turned from true to false
# ---------------------------------------------------------------------------

def test_a_checklist_field_turned_false_is_recorded(tmp_path):
    d = _run_dir(
        tmp_path, FINAL_OK,
        snaps=[("design_cycle0.json", DESIGN)],
        cycle_reports=[("quality_report_cycle0.json",
                        {"checklist": {"requirements_complete": True}})],
        quality={"checklist": {"requirements_complete": False}})
    assert score_run(d)["checklist_regressions"] == [
        "requirements_complete: cycle0 -> final"]


def test_a_checklist_field_that_stays_true_is_not_a_regression(tmp_path):
    d = _run_dir(
        tmp_path, FINAL_OK,
        snaps=[("design_cycle0.json", DESIGN)],
        cycle_reports=[("quality_report_cycle0.json",
                        {"checklist": {"requirements_complete": True}})],
        quality={"checklist": {"requirements_complete": True}})
    assert score_run(d)["checklist_regressions"] == []


def test_a_field_going_false_to_true_is_not_a_regression(tmp_path):
    """Repair fixing something is the outcome we are testing for, not a fault."""
    d = _run_dir(
        tmp_path, FINAL_OK,
        snaps=[("design_cycle0.json", DESIGN)],
        cycle_reports=[("quality_report_cycle0.json",
                        {"checklist": {"requirements_complete": False}})],
        quality={"checklist": {"requirements_complete": True}})
    assert score_run(d)["checklist_regressions"] == []


# ---------------------------------------------------------------------------
# The criterion, applied exactly as pre-registered
# ---------------------------------------------------------------------------

def _row(nondecreasing=True, fk=True, checklist=()):
    return {"composite_nondecreasing": nondecreasing,
            "fk_integrity_never_falls": fk,
            "checklist_regressions": list(checklist)}


def test_four_of_five_meets_the_share_and_converges():
    rows = [_row()] * 4 + [_row(nondecreasing=False)]
    v = verdict(rows)
    assert v["composite_nondecreasing"] == "4/5"
    assert v["criterion_1_share_met"] is True
    assert v["converged"] is True


def test_three_of_five_does_not_converge():
    rows = [_row()] * 3 + [_row(nondecreasing=False)] * 2
    assert verdict(rows)["converged"] is False


def test_one_fk_integrity_fall_anywhere_fails_the_whole_criterion():
    """Criterion 2 has no tolerance, by design."""
    rows = [_row()] * 4 + [_row(fk=False)]
    v = verdict(rows)
    assert v["criterion_1_share_met"] is True
    assert v["criterion_2_fk_integrity_never_falls"] is False
    assert v["converged"] is False


def test_one_checklist_regression_anywhere_fails_the_whole_criterion():
    rows = [_row()] * 4 + [_row(checklist=["nfr_defined: cycle0 -> final"])]
    assert verdict(rows)["converged"] is False


def test_no_repair_data_is_not_a_verdict():
    """Absence of evidence must not read as convergence."""
    v = verdict([])
    assert v["converged"] is None
    assert "no run recorded a repair pass" in v["reason"]


def test_the_pre_registered_share_is_four_in_five():
    """Pinned: relaxing this silently would un-register the criterion."""
    assert MIN_NONDECREASING_SHARE == 0.8
