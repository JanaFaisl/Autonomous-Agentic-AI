"""What `repair_eval` must say about a repair, not just whether a score moved.

The first real run of this measure reported `composite FELL` and nothing else,
and the cause could only be found by reconstructing the version pairing by hand.
It turned out that one artifact's repair accounted for the whole move while
another's changed nothing, and that one recorded pass had replaced every
artifact with an identical copy. These tests pin the four things that make such
a verdict checkable: provenance, per-pass change detection, per-artifact
attribution, and the delta with the sub-scores that moved.
"""
from __future__ import annotations

import json

from evaluation.repair_eval import (
    FINAL_FILE,
    _source_at,
    score_run,
    snapshot_sources,
    snapshots,
)

REQ = {"project_name": "P", "features": [
    {"id": "F1", "name": "A", "description": "d", "priority": "High",
     "user_stories": ["As a user, I can a so that b."],
     "acceptance_criteria": ["Given x, When y, Then z."]}],
    # Present so `deterministic_quality` emits its nfr_* sub-scores: a fixture
    # without them exercises nine of the eleven and hides two.
    "non_functional_requirements": [
        {"category": "Performance",
         "requirement": "pages load in under 2 seconds at 100 concurrent users"}],
    "user_roles": ["user"]}
SCHEMA = {"tables": [{"name": "users", "purpose": "p", "columns": [
    {"name": "id", "type": "uuid", "pk": True}], "relationships": []}]}


def _design(feature_ids):
    return {"screens": [{"name": "Home", "purpose": "p",
                         "feature_ids": feature_ids, "key_components": []}]}


def _run_dir(tmp_path, *, design_versions, schema_versions=None):
    """A run directory with the snapshots a repair pass would have left."""
    d = tmp_path / "CREWAI" / "run_1" / "project_1"
    d.mkdir(parents=True)
    (d / "metrics.json").write_text(json.dumps({"completed": True}))
    (d / "requirements.json").write_text(json.dumps(REQ))
    (d / "cycle_plan.json").write_text(json.dumps({"plan_name": "MVP", "tasks": []}))
    for cycle, design in enumerate(design_versions[:-1]):
        (d / f"design_cycle{cycle}.json").write_text(json.dumps(design))
    (d / "design.json").write_text(json.dumps(design_versions[-1]))
    schema_versions = schema_versions or [SCHEMA]
    for cycle, schema in enumerate(schema_versions[:-1]):
        (d / f"database_schema_cycle{cycle}.json").write_text(json.dumps(schema))
    (d / "database_schema.json").write_text(json.dumps(schema_versions[-1]))
    return d


# ---------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------

def test_snapshot_sources_names_the_file_each_version_came_from(tmp_path):
    d = _run_dir(tmp_path, design_versions=[_design(["F1"]), _design(["F9"])])
    assert snapshot_sources(d)["design"] == {0: "design_cycle0.json"}
    assert set(snapshots(d)) == {"design"}


def test_source_at_follows_the_same_fallback_as_the_version_lookup():
    sources = {"design": {1: "design_cycle1.json"}}
    # No snapshot for pass 0: the next later snapshot is the version in force.
    assert _source_at("design", 0, sources) == "design_cycle1.json"
    assert _source_at("design", 1, sources) == "design_cycle1.json"
    # Nothing at or after pass 2: the final file.
    assert _source_at("design", 2, sources) == FINAL_FILE["design"]
    assert _source_at("cycle_plan", 0, sources) == FINAL_FILE["cycle_plan"]


def test_every_state_reports_which_files_produced_it(tmp_path):
    d = _run_dir(tmp_path, design_versions=[_design(["F1"]), _design(["F9"])])
    row = score_run(d)
    for state in row["series"]:
        assert set(state["sources"]) == {"database_schema", "design", "cycle_plan"}
    assert row["series"][0]["sources"]["design"] == "design_cycle0.json"
    assert row["series"][-1]["sources"]["design"] == "design.json"


# ---------------------------------------------------------------------------
# A pass that changed nothing repaired nothing
# ---------------------------------------------------------------------------

def test_an_identical_replacement_is_reported_as_no_change(tmp_path):
    same = _design(["F1"])
    d = _run_dir(tmp_path, design_versions=[same, dict(same)])
    row = score_run(d)
    assert row["changed"]["design"] == {0: False}
    assert row["no_op_passes"] == [0]


def test_a_real_replacement_is_reported_as_changed(tmp_path):
    d = _run_dir(tmp_path, design_versions=[_design(["F1"]), _design(["F9"])])
    row = score_run(d)
    assert row["changed"]["design"] == {0: True}
    assert row["no_op_passes"] == []


def test_same_length_different_content_counts_as_changed(tmp_path):
    """The real run's design versions had identical byte length and different
    content -- comparing sizes would have called a real repair a no-op."""
    before, after = _design(["F4"]), _design(["F5"])
    assert len(json.dumps(before)) == len(json.dumps(after))
    d = _run_dir(tmp_path, design_versions=[before, after])
    assert score_run(d)["changed"]["design"] == {0: True}


# ---------------------------------------------------------------------------
# Attribution
# ---------------------------------------------------------------------------

def test_attribution_separates_the_artifact_that_moved_the_score(tmp_path):
    """One pass repairing two artifacts gives one composite move; without
    attribution there is no way to say which one caused it."""
    d = _run_dir(tmp_path,
                 design_versions=[_design(["F1"]), _design(["F9"])],
                 schema_versions=[SCHEMA, dict(SCHEMA)])
    row = score_run(d)
    assert set(row["attribution"]) == {"design", "database_schema"}
    assert row["attribution"]["database_schema"]["delta"] == 0.0
    assert row["attribution"]["design"]["delta"] != 0.0
    assert row["attribution"]["database_schema"]["changed_any_pass"] is False
    assert row["attribution"]["design"]["changed_any_pass"] is True


# ---------------------------------------------------------------------------
# Magnitude and which sub-scores moved
# ---------------------------------------------------------------------------

def test_each_state_after_the_first_carries_its_delta_and_what_moved(tmp_path):
    d = _run_dir(tmp_path, design_versions=[_design(["F1"]), _design(["F9"])])
    row = score_run(d)
    assert "composite_delta" not in row["series"][0]
    later = row["series"][1]
    assert isinstance(later["composite_delta"], float)
    assert "not_orphaned" in later["moved"]


def test_the_series_reports_every_sub_score_not_only_four(tmp_path):
    d = _run_dir(tmp_path, design_versions=[_design(["F1"]), _design(["F9"])])
    state = score_run(d)["series"][0]
    for key in ("feature_fields", "req_has_screen", "req_has_table",
                "req_has_task", "not_orphaned", "fk_checkable", "fk_integrity",
                "criteria_structured", "nfr_quantified", "composite"):
        assert key in state, key


def test_the_pre_registered_criterion_is_untouched(tmp_path):
    """These changes are reporting only: the verdict rule must not move."""
    from evaluation.repair_eval import MIN_NONDECREASING_SHARE, verdict

    assert MIN_NONDECREASING_SHARE == 0.8
    rows = [{"composite_nondecreasing": True, "fk_integrity_never_falls": True,
             "checklist_regressions": []}]
    assert verdict(rows)["converged"] is True
    rows[0]["composite_nondecreasing"] = False
    assert verdict(rows)["converged"] is False


# ---------------------------------------------------------------------------
# A refused repair must not read as a successful one
# ---------------------------------------------------------------------------

def test_a_run_whose_only_pass_changed_nothing_is_marked_vacuous(tmp_path):
    """Since 4c22db4 a repair can be refused, and a refusal still writes its
    `*_cycleN` snapshot -- so the pair it leaves is identical before and after,
    trivially non-decreasing, and satisfies all three criteria with no repair
    having happened."""
    from evaluation.repair_eval import verdict

    same = _design(["F1"])
    d = _run_dir(tmp_path, design_versions=[same, dict(same)])
    row = score_run(d)
    assert row["has_real_change"] is False
    assert row["composite_nondecreasing"] is True, "vacuously, which is the point"

    v = verdict([row])
    assert v["n_runs"] == 1
    assert v["n_vacuous"] == 1
    assert v["n_with_real_change"] == 0
    assert v["composite_nondecreasing_among_changed"] == "0/0"
    assert v["share_among_changed"] is None


def test_a_run_that_really_changed_something_is_not_vacuous(tmp_path):
    from evaluation.repair_eval import verdict

    d = _run_dir(tmp_path, design_versions=[_design(["F1"]), _design(["F9"])])
    row = score_run(d)
    assert row["has_real_change"] is True
    v = verdict([row])
    assert (v["n_with_real_change"], v["n_vacuous"]) == (1, 0)


def test_vacuity_is_reported_but_never_folded_into_the_verdict(tmp_path):
    """The criterion is pre-registered: a vacuous run still counts toward it,
    and that is exactly why the count must be printed beside it."""
    from evaluation.repair_eval import verdict

    same = _design(["F1"])
    vacuous = score_run(_run_dir(tmp_path / "a", design_versions=[same, dict(same)]))
    v = verdict([vacuous])
    # Criterion 1 is satisfied by the vacuous run, unchanged.
    assert v["criterion_1_share_met"] is True
    assert v["converged"] is True
    # And the reader is told that nothing was repaired.
    assert v["n_vacuous"] == 1


def test_the_report_warns_when_a_verdict_rests_on_vacuous_runs(tmp_path, capsys):
    from evaluation.repair_eval import collect, report

    same = _design(["F1"])
    _run_dir(tmp_path, design_versions=[same, dict(same)])
    report(collect(tmp_path), tmp_path)
    out = capsys.readouterr().out
    assert "vacuous" in out
    assert "do not quote" in out
