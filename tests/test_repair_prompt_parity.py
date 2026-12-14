"""The two arms' repair passes must ask for the same operation.

Why this file exists
--------------------
`cc4bd32` fixed a real defect: a repair pass that regenerates the artifact at
temperature returns a *different* artifact, and the design and schema
regenerated beside each other in one pass come back inconsistent. The fix --
hand the agent the current version and tell it to change only what the fixes
name -- was applied to `agents/crew_pipeline.py` and `agents/org_flow.py`, and
not to the direct loop in `evaluation/pipeline_runner.py`.

Nothing failed. The suite had 777 passing tests, two of which asserted that the
arms "use the one shared rule" by grepping the source for a function name. The
arms then ran a sweep in which:

  * all five repairing NOCREW_CYCLES runs regenerated design AND schema, twice;
  * four of their five mechanical defects were `unbacked_affordances`, i.e.
    exactly the design/schema divergence regeneration causes;
  * CREWAI delivered 0.00 defects and NOCREW_CYCLES 0.83, which was reported as
    a property of the framework.

That claim is withdrawn in `evaluation/MEASURES.md` section 8. These tests pin
the thing the grep tests could not: that both arms build their repair addendum
from the same text, for the same artifact kinds, and that neither one asks for
an edit while the other asks for a regeneration.

Everything here is offline and free.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.prompts import (REPAIR_ARTIFACT_MAX_CHARS, repair_preamble,
                          required_fixes_block, with_review_feedback)

REPAIRABLE = ("database_schema", "design", "cycle_plan")

FIXES = ["Add the favorites table the wishlist heart writes to",
         "Screen 'Moderation Queue' is unreachable"]

CURRENT = {"screens": [{"name": "Home", "key_components": [{"name": "Hero"}]}],
           "navigation": {"items": ["Home"]}}


def _crew_description(key, current, instruction):
    """The repair addendum the crew arm appends, built the way it builds it.

    Mirrors `UnifiedCrewPipeline._build` at the repair site: preamble, then the
    fixes block, both imported from `core.prompts`.
    """
    return (repair_preamble(key, current, REPAIR_ARTIFACT_MAX_CHARS)
            + required_fixes_block(instruction))


def _direct_payload(key, current, fixes):
    """What the direct arm's agents send, minus the payload they prepend."""
    payload = "REQUIREMENTS"
    return with_review_feedback(payload, fixes, current, key)[len(payload):]


# ---------------------------------------------------------------------------
# the assertion the regression needed
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", REPAIRABLE)
def test_both_arms_send_the_same_change_only_instruction(key):
    """Byte-identical preamble, for every repairable artifact kind."""
    crew = repair_preamble(key, CURRENT, REPAIR_ARTIFACT_MAX_CHARS)
    direct = repair_preamble(key, CURRENT)
    assert crew == direct != ""
    assert "ONLY the required fixes applied" in crew
    assert f"### Current {key}" in crew


@pytest.mark.parametrize("key", REPAIRABLE)
def test_both_arms_embed_the_version_being_replaced(key):
    """A repair pass means an edit in both arms, not a regeneration in one."""
    direct = _direct_payload(key, CURRENT, FIXES)
    crew = _crew_description(key, CURRENT, "- " + "\n- ".join(FIXES))
    for text in (direct, crew):
        assert "Repair, not regeneration" in text
        assert json.dumps(CURRENT, ensure_ascii=False) in text
        assert "### Required fixes" in text


@pytest.mark.parametrize("key", REPAIRABLE)
def test_the_two_addenda_differ_only_in_how_the_fixes_are_listed(key):
    """The instruction is shared; only the fixes' own formatting may differ.

    `applicable_fixes` decides the CONTENT of the list for both arms. This
    asserts that nothing else about the addendum diverges -- the failure mode
    was an entire instruction present on one side and absent on the other.
    """
    fixes_text = "- " + "\n- ".join(FIXES)
    direct = _direct_payload(key, CURRENT, FIXES)
    crew = _crew_description(key, CURRENT, fixes_text)
    assert (direct.split("### Required fixes")[0]
            == crew.split("### Required fixes")[0])


@pytest.mark.parametrize("key", REPAIRABLE)
def test_no_arm_is_told_it_is_repairing_a_design_when_it_is_not(key):
    """The feedback channel used to say "design" to all three agents.

    `core/prompts.with_review_feedback` carried design-specific prose -- "the
    previous design was rejected ... add the missing screens/components" --
    and `database_agent` and `planning_agent` both send through it. Every one
    of the ten stored NOCREW_CYCLES repair passes included `database_schema`,
    so every stored schema repair was told it was a rejected design.
    """
    text = _direct_payload(key, CURRENT, FIXES).lower()
    for design_specific in ("previous design was rejected",
                            "produce a corrected design",
                            "missing screens/components"):
        assert design_specific not in text
    if key != "design":
        # The artifact kind it names is its own, not another agent's.
        assert f"an existing {key}" in text
        assert "an existing design" not in text


# ---------------------------------------------------------------------------
# the fall-backs, which must also be symmetric
# ---------------------------------------------------------------------------

def test_no_fixes_leaves_the_prompt_exactly_as_it_was():
    """The arms with no repair cycle must be untouched by all of this."""
    for feedback in (None, [], ["  "], "not a list"):
        assert with_review_feedback("PAYLOAD", feedback) == "PAYLOAD"
        assert with_review_feedback("PAYLOAD", feedback, CURRENT,
                                    "design") == "PAYLOAD"


def test_an_oversized_artifact_degrades_to_regeneration_in_both_arms():
    """Past the cap the block is omitted, not truncated -- on both sides.

    The cap lives in `core.prompts` for this reason: when only
    `agents/crew_pipeline` held it, only that arm embedded the artifact at all,
    so there was no size at which the two behaved alike.
    """
    huge = {"blob": "x" * (REPAIR_ARTIFACT_MAX_CHARS + 10)}
    assert repair_preamble("design", huge) == ""
    assert repair_preamble("design", huge, REPAIR_ARTIFACT_MAX_CHARS) == ""
    text = _direct_payload("design", huge, FIXES)
    assert "Repair, not regeneration" not in text
    # It still has to say what was wrong, and it may not call a schema a design.
    assert "the previous version was rejected" in text
    assert "### Required fixes" in text


def test_a_missing_artifact_does_not_claim_to_hand_one_back():
    """The app's own repair button has no snapshot; it must not pretend to."""
    for current in (None, {}, []):
        assert repair_preamble("design", current) == ""
        text = _direct_payload("design", current, FIXES)
        assert "whose current version is below" not in text
        assert "### Required fixes" in text


# ---------------------------------------------------------------------------
# the call sites, so the shared text actually reaches the model
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("module,method", [
    ("agents.database_agent", "generate_schema"),
    ("agents.planning_agent", "generate_cycle_plan"),
    ("agents.design_agent", "generate_design"),
])
def test_every_repairable_agent_accepts_the_version_it_replaces(module, method):
    """`current=` has to exist on all three, or the loop cannot pass it."""
    import importlib
    import inspect
    mod = importlib.import_module(module)
    cls = next(obj for _, obj in vars(mod).items()
               if inspect.isclass(obj) and hasattr(obj, method)
               and obj.__module__ == module)
    assert "current" in inspect.signature(getattr(cls, method)).parameters


def test_the_direct_loop_hands_each_agent_the_version_it_replaces(monkeypatch):
    """Driven for real, not reimplemented.

    The three repair call sites in `run_pipeline` are separate lambdas, so a
    `current=` added to one and forgotten on another is invisible to a test
    that rebuilds the loop instead of running it. This runs the loop.
    """
    from tests.test_repair_refusal_symmetry import PROJECT, _install
    from evaluation import pipeline_runner as pr

    calls: list = []
    seen: dict = {}
    # Must NAME something in the fixture's artifacts or `targets_of` aims
    # nowhere and no repair runs -- correct behaviour, but not this test.
    _install(monkeypatch, calls, first_verdict={
        "overall_assessment": "FAIL",
        "required_fixes": ["Add a column status to table orders"]})

    import agents
    real_db, real_design = agents.DatabaseAgent, agents.DesignGenerationAgent

    class Db(real_db):  # type: ignore[misc, valid-type]
        def generate_schema(self, requirements, feedback=None, current=None):
            if feedback:
                seen.setdefault("database_schema", []).append(current)
            return real_db.generate_schema(self, requirements,
                                           feedback=feedback, current=current)

    class Design(real_design):  # type: ignore[misc, valid-type]
        def generate_design(self, requirements, max_retries=2, feedback=None,
                            current=None):
            if feedback:
                seen.setdefault("design", []).append(current)
            return real_design.generate_design(self, requirements, max_retries,
                                               feedback=feedback,
                                               current=current)

    monkeypatch.setattr(agents, "DatabaseAgent", Db, raising=True)
    monkeypatch.setattr(agents, "DesignGenerationAgent", Design, raising=True)

    result = pr.run_pipeline(PROJECT, "key", condition="NOCREW_CYCLES",
                             repair_cycles=1)

    assert seen, "no repair ran, so the test asserted nothing"
    for key, currents in seen.items():
        for current in currents:
            assert current, (
                f"{key} was regenerated, not repaired: the agent was given no "
                f"version to edit")
        # And the snapshot the convergence measure reads is in the store.
        assert result.artifacts.get(f"{key}_cycle0") == currents[0]


def test_a_repair_that_does_not_land_is_never_silent(monkeypatch):
    """`_repair_call` swallows the agent's exception, by design.

    That is right for a transport failure mid-sweep, and it is how a stub
    whose signature lagged the agent's turned every repair in three test
    files into a no-op while the suite reported 797 passing. So: a run whose
    `repaired` counter moved must not also carry "did not land" in its
    history for that artifact.
    """
    from tests.test_repair_refusal_symmetry import PROJECT, _install
    from evaluation import pipeline_runner as pr

    calls: list = []
    _install(monkeypatch, calls)
    result = pr.run_pipeline(PROJECT, "key", condition="NOCREW_CYCLES",
                             repair_cycles=1)
    cycles = result.cycles or {}
    history = " | ".join(cycles.get("history") or [])
    assert cycles.get("repaired"), "no repair ran, so this asserted nothing"
    assert "did not land" not in history, history
    # Belt and braces: the refusal guard has its own vocabulary ("refused
    # repair of"), which is a decision and not a failure. Only the swallowed
    # exception path says "did not land".
    assert "TypeError" not in history and "AssertionError" not in history


def test_the_snapshots_cannot_change_what_the_next_pass_aims_at():
    """The snapshot keys share the dict `targets_of` is given.

    `org_flow` keeps its snapshots out of `state.artifacts` so no crew is
    seeded with a pre-repair version of its own output. The direct arm has no
    crew to seed, but it does pass the whole artifact dict to the shared
    targeting function, so a snapshot that shifted the aim would be a new
    asymmetry in place of the one being fixed.
    """
    from agents.org_flow import targets_of

    artifacts = {
        "requirements": {"features": [{"id": "F1", "name": "Orders"}]},
        "database_schema": {"tables": [{"name": "orders", "columns": [
            {"name": "status"}]}]},
        "design": {"screens": [{"name": "Order List", "key_components": []}]},
        "cycle_plan": {"tasks": []},
    }
    report = {"overall_assessment": "FAIL",
              "required_fixes": ["Add a column total to table orders"]}
    bare = targets_of(report, artifacts)

    stale = {"tables": [{"name": "legacy_audit", "columns": [
        {"name": "wishlist_id"}]}]}
    with_snapshots = dict(artifacts)
    with_snapshots.update({
        "database_schema_cycle0": stale,
        "design_cycle0": {"screens": [{"name": "Removed Screen"}]},
        "cycle_plan_cycle0": {"tasks": [{"name": "dropped"}]},
        "quality_report_cycle0": report,
    })
    assert targets_of(report, with_snapshots) == bare


def test_the_snapshot_keys_are_the_ones_the_measure_reads():
    """`repair_eval` finds a run only through `OPTIONAL_ARTIFACT_FILES`."""
    from evaluation.pipeline_runner import OPTIONAL_ARTIFACT_FILES
    for key in REPAIRABLE:
        assert f"{key}_cycle0" in OPTIONAL_ARTIFACT_FILES
    assert "quality_report_cycle0" in OPTIONAL_ARTIFACT_FILES
