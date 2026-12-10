"""A repair must not cite a feature id the specification does not define.

From the first paid run of the repair loop. The gate asked for a two-part fix:
add an authentication feature to the REQUIREMENTS (its own example named it F5),
then point the Sign In, Create Account and Profile screens at it instead of F4.
`requirements` is deliberately not repairable -- rewriting the specification
mid-run would leave the schema, design and plan describing a different project
-- so the loop applied the half it could reach. Three screens then cited F5
against a specification defining F1 to F4, and deterministic traceability was
measurably worse than before the repair: composite 0.959 -> 0.945, attributable
to the design alone.

Half of a cross-artifact fix is worse than none of it. These tests pin the
guard that refuses one.
"""
from __future__ import annotations

import json
import types

from agents.org_flow import _refuse_regressive_repair, unknown_feature_ids

REQUIREMENTS = {"features": [{"id": f"F{i}", "name": f"Feature {i}"}
                             for i in range(1, 5)]}


def _design(*feature_ids_per_screen):
    return {"screens": [{"name": f"S{i}", "feature_ids": list(ids)}
                        for i, ids in enumerate(feature_ids_per_screen)]}


def _plan(*feature_ids_per_task):
    return {"tasks": [{"id": f"T{i}", "feature_ids": list(ids)}
                      for i, ids in enumerate(feature_ids_per_task)]}


def _state(key, before, after, requirements=REQUIREMENTS):
    return types.SimpleNamespace(
        artifacts={"requirements": requirements, key: after},
        cycle=1,
        replaced=[{"cycle": 0, "key": key, "artifact": before}],
        rolled_back=[], history=[])


# ---------------------------------------------------------------------------
# What the ids check sees
# ---------------------------------------------------------------------------

def test_unknown_ids_are_those_the_requirements_do_not_declare():
    assert unknown_feature_ids("design", _design(["F1"]), REQUIREMENTS) == set()
    assert unknown_feature_ids("design", _design(["F5"]), REQUIREMENTS) == {"F5"}
    assert unknown_feature_ids("cycle_plan", _plan(["F9"]), REQUIREMENTS) == {"F9"}


def test_an_artifact_with_no_feature_references_is_never_unknown():
    assert unknown_feature_ids("database_schema", {"tables": []}, REQUIREMENTS) == set()
    assert unknown_feature_ids("design", {"screens": []}, REQUIREMENTS) == set()


def test_junk_shapes_do_not_raise():
    for artifact in ({"screens": ["Home", None, 42]}, {"screens": None},
                     {"screens": [{"feature_ids": None}]}, None, [], "x"):
        assert unknown_feature_ids("design", artifact, REQUIREMENTS) == set()


# ---------------------------------------------------------------------------
# The real failure
# ---------------------------------------------------------------------------

def test_the_f4_to_f5_repair_is_refused_and_rolled_back():
    before = _design(["F4"], ["F4"], ["F4"])
    after = _design(["F5"], ["F5"], ["F5"])
    state = _state("design", before, after)

    assert _refuse_regressive_repair(state, ["design"]) == ["design"]
    assert state.artifacts["design"] == before
    assert state.rolled_back == [{"cycle": 1, "key": "design",
                                  "unknown_before": 0, "unknown_after": 1,
                                  "ids": ["F5"]}]
    assert "refused repair of design" in state.history[0]
    assert "F5" in state.history[0]


def test_the_restored_version_is_a_copy_not_the_snapshot_itself():
    """A shared list would let the next kickoff mutate the stored snapshot."""
    before = _design(["F4"])
    state = _state("design", before, _design(["F5"]))
    _refuse_regressive_repair(state, ["design"])
    state.artifacts["design"]["screens"][0]["feature_ids"].append("F2")
    assert before["screens"][0]["feature_ids"] == ["F4"]


def test_a_plan_that_cites_an_undefined_feature_is_refused_too():
    before, after = _plan(["F1"]), _plan(["F1"], ["F7"])
    state = _state("cycle_plan", before, after)
    assert _refuse_regressive_repair(state, ["cycle_plan"]) == ["cycle_plan"]
    assert state.artifacts["cycle_plan"] == before


# ---------------------------------------------------------------------------
# What must still be accepted
# ---------------------------------------------------------------------------

def test_a_repair_citing_only_declared_ids_is_accepted():
    after = _design(["F1"], ["F2", "F3"])
    state = _state("design", _design(["F4"]), after)
    assert _refuse_regressive_repair(state, ["design"]) == []
    assert state.artifacts["design"] == after
    assert state.rolled_back == []


def test_a_repair_that_reduces_unknown_ids_is_accepted():
    """The guard refuses regression, not pre-existing damage."""
    before, after = _design(["F8"], ["F9"]), _design(["F8"], ["F2"])
    state = _state("design", before, after)
    assert _refuse_regressive_repair(state, ["design"]) == []
    assert state.artifacts["design"] == after


def test_an_equal_number_of_unknown_ids_is_accepted():
    before, after = _design(["F8"]), _design(["F9"])
    state = _state("design", before, after)
    assert _refuse_regressive_repair(state, ["design"]) == []


def test_a_specification_with_no_feature_ids_disables_the_guard():
    """Otherwise every citation is 'unknown' and no repair could ever land."""
    state = _state("design", _design(["F1"]), _design(["F5"]),
                   requirements={"features": []})
    assert _refuse_regressive_repair(state, ["design"]) == []


def test_a_target_with_no_snapshot_is_left_alone():
    state = types.SimpleNamespace(
        artifacts={"requirements": REQUIREMENTS, "design": _design(["F5"])},
        cycle=1, replaced=[], rolled_back=[], history=[])
    assert _refuse_regressive_repair(state, ["design"]) == []


def test_the_schema_is_not_subject_to_the_feature_id_check():
    """It cites no feature ids, so it can neither regress nor be refused here."""
    state = _state("database_schema", {"tables": [{"name": "a"}]},
                   {"tables": [{"name": "b"}]})
    assert _refuse_regressive_repair(state, ["database_schema"]) == []
    assert state.artifacts["database_schema"] == {"tables": [{"name": "b"}]}


# ---------------------------------------------------------------------------
# Both arms must apply the identical rule
# ---------------------------------------------------------------------------

def test_both_repair_loops_use_the_one_shared_rule():
    """A guard on one arm only would be an asymmetry, not a fix.

    The crew arm repairs inside `agents/org_flow`; the direct arm repairs in
    the cycle block of `evaluation/pipeline_runner`. If they disagreed on which
    repairs are acceptable, the measured difference between the arms would be
    ours rather than CrewAI's.
    """
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    org = (root / "agents" / "org_flow.py").read_text()
    direct = (root / "evaluation" / "pipeline_runner.py").read_text()

    for name, source in (("org_flow", org), ("pipeline_runner", direct)):
        assert "newly_unknown_feature_ids" in source, name
        assert "from core.traceability import" in source, name
        # The reference path table belongs to core.traceability alone; a local
        # copy is how the two arms would drift apart.
        assert "_FEATURE_REF_PATH = {" not in source, name


def test_the_shared_rule_lives_in_one_place():
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent
    hits = [p.name for p in (root / "core").glob("*.py")
            if "_FEATURE_REF_PATH = {" in p.read_text()]
    assert hits == ["traceability.py"], hits


def test_the_direct_arm_refuses_the_same_repair_the_crew_arm_does():
    """Same inputs, same decision, through the shared function."""
    from core.traceability import newly_unknown_feature_ids

    before, after = _design(["F4"], ["F4"]), _design(["F5"], ["F5"])
    assert newly_unknown_feature_ids("design", before, after, REQUIREMENTS) == ["F5"]

    state = _state("design", before, after)
    assert _refuse_regressive_repair(state, ["design"]) == ["design"]
