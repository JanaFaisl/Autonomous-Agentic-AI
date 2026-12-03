"""The repair cycle: a targeted edit, and the evidence to judge it by.

Two changes are pinned here, and both exist because of what the stored runs
showed. In `runs_sonnet55_d32/CREWAI/run_1` every project entered repair with
one Medium issue and four of five left it with more, because a repair pass
regenerated each target artifact wholesale with the fixes merely appended to the
ordinary generation prompt.

1. A repair pass is now handed the current version and told to change only what
   the fixes name.
2. The version each pass replaced is stored, so the deterministic measures can
   be computed before and after instead of trusting the reviewer's issue count,
   which a model re-forms on every pass.

The criterion these will be judged against is pre-registered in
`evaluation/MEASURES.md` entry 11 and must not be edited after the sweep.
"""
from __future__ import annotations

import json

import pytest

from agents.crew_pipeline import UnifiedCrewPipeline
from agents.org_flow import _snapshot
from evaluation.pipeline_runner import (
    ARTIFACT_FILES,
    OPTIONAL_ARTIFACT_FILES,
    PipelineResult,
)

CURRENT_DESIGN = {"screens": [{"id": "S1", "name": "Home"}], "keep": "this"}


class _State:
    """The fields `_snapshot` touches, and nothing else."""

    def __init__(self, artifacts=None, cycle=0):
        self.artifacts = artifacts if artifacts is not None else {}
        self.cycle = cycle
        self.replaced = []


# ---------------------------------------------------------------------------
# A repair pass edits; it does not regenerate
# ---------------------------------------------------------------------------

@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-not-a-real-key")
    return "sk-ant-not-a-real-key"


def _description(env, key, **kwargs):
    crew = UnifiedCrewPipeline(env, full=True, **kwargs)
    return crew.tasks[key].description


def test_a_repair_target_is_told_to_change_only_what_the_fixes_name(env):
    text = _description(
        env, "design", keys=["design", "quality_report"],
        seed={"design": CURRENT_DESIGN},
        extra_instruction="- add a confirmation screen",
        instruction_for=["design"])
    assert "Repair, not regeneration" in text
    assert "ONLY the required fixes applied" in text
    assert "### Required fixes" in text


def test_the_repair_target_is_shown_its_current_version(env):
    """Without the current artifact, "change only this" is unactionable."""
    text = _description(
        env, "design", keys=["design", "quality_report"],
        seed={"design": CURRENT_DESIGN},
        extra_instruction="- add a confirmation screen",
        instruction_for=["design"])
    assert "### Current design" in text
    assert json.dumps(CURRENT_DESIGN, ensure_ascii=False)[:40] in text


def test_a_task_that_is_not_a_repair_target_gets_no_repair_block(env):
    """The reviewer must not be told to preserve what it is reviewing."""
    text = _description(
        env, "quality_report", keys=["design", "quality_report"],
        seed={"design": CURRENT_DESIGN},
        extra_instruction="- add a confirmation screen",
        instruction_for=["design"])
    assert "Repair, not regeneration" not in text
    assert "### Required fixes" not in text


def test_a_first_generation_gets_no_repair_block(env):
    """No extra_instruction means no repair pass, so nothing is preserved."""
    text = _description(env, "design", keys=["design"])
    assert "Repair, not regeneration" not in text


def test_a_target_with_no_stored_version_still_receives_the_fixes(env):
    """Degrades to the old behaviour rather than losing the instruction."""
    text = _description(
        env, "design", keys=["design"],
        extra_instruction="- add a confirmation screen",
        instruction_for=["design"])
    assert "Repair, not regeneration" not in text
    assert "### Required fixes" in text


# ---------------------------------------------------------------------------
# The replaced version is kept, and kept out of the way
# ---------------------------------------------------------------------------

def test_snapshot_records_the_version_about_to_be_replaced():
    state = _State({"design": CURRENT_DESIGN}, cycle=0)
    _snapshot(state, ["design"])
    assert state.replaced == [
        {"cycle": 0, "key": "design", "artifact": CURRENT_DESIGN}]


def test_the_cycle_index_pairs_the_artifact_with_the_verdict_it_was_aimed_at():
    state = _State({"design": CURRENT_DESIGN}, cycle=1)
    _snapshot(state, ["design"])
    assert state.replaced[0]["cycle"] == 1


def test_snapshot_deep_copies_so_a_later_mutation_cannot_reach_it():
    artifact = {"screens": [{"id": "S1"}]}
    state = _State({"design": artifact})
    _snapshot(state, ["design"])
    artifact["screens"][0]["id"] = "CHANGED"
    assert state.replaced[0]["artifact"]["screens"][0]["id"] == "S1"


def test_snapshot_skips_an_artifact_that_does_not_exist_yet():
    state = _State({})
    _snapshot(state, ["design", "database_schema"])
    assert state.replaced == []


def test_snapshot_skips_an_empty_artifact():
    state = _State({"design": {}})
    _snapshot(state, ["design"])
    assert state.replaced == []


def test_snapshot_does_not_touch_the_artifact_store():
    """A crew is seeded from state.artifacts; a pre-repair version there would
    be handed to the agent whose output it is."""
    state = _State({"design": CURRENT_DESIGN})
    _snapshot(state, ["design"])
    assert list(state.artifacts) == ["design"]


# ---------------------------------------------------------------------------
# The snapshots reach the run directory
# ---------------------------------------------------------------------------

def test_the_snapshots_are_registered_as_optional_artifacts():
    for key in ("database_schema", "design", "cycle_plan"):
        for cycle in range(2):
            name = f"{key}_cycle{cycle}"
            assert OPTIONAL_ARTIFACT_FILES[name] == f"{name}.json"


def test_snapshots_are_optional_and_never_required():
    """`completed` is the paper's PCR: a run that never repaired is complete."""
    assert not set(OPTIONAL_ARTIFACT_FILES) & set(ARTIFACT_FILES)
    result = PipelineResult(condition="CREWAI", project_id=1, domain="d",
                            complexity="Medium", user_input="x",
                            artifacts={k: {"ok": True} for k in ARTIFACT_FILES})
    assert result.completed


def test_save_writes_a_snapshot_beside_the_verdict_it_was_aimed_at(tmp_path):
    artifacts = {k: {"ok": True} for k in ARTIFACT_FILES}
    artifacts["design_cycle0"] = CURRENT_DESIGN
    artifacts["quality_report_cycle0"] = {"issues": ["the verdict"]}
    out = PipelineResult(condition="CREWAI", project_id=1, domain="d",
                         complexity="Medium", user_input="x",
                         artifacts=artifacts).save(tmp_path)
    assert json.loads((out / "design_cycle0.json").read_text()) == CURRENT_DESIGN
    assert (out / "quality_report_cycle0.json").is_file()


# ---------------------------------------------------------------------------
# A repair pass must see the WHOLE artifact
# ---------------------------------------------------------------------------
# The first version of the block above embedded `json.dumps(current)[:20000]`.
# Every stored design is larger than that -- 20.9k to 47.4k characters in
# runs_sonnet55_d32/CREWAI/run_1 -- so all five would have reached the agent cut
# mid-structure, under an instruction to return the artifact intact. The sweep
# would have measured truncation.

def _real_sized_design(chars: int) -> dict:
    """A design whose compact JSON is at least `chars` long, with a last key
    that can be looked for to prove nothing was cut."""
    design = {"screens": [], "last_key": "SENTINEL_AT_THE_END"}
    i = 0
    while len(json.dumps(design, ensure_ascii=False)) < chars:
        design["screens"].append(
            {"id": f"S{i}", "name": f"Screen {i}",
             "components": [{"type": "list", "label": f"Items {i}",
                             "notes": "x" * 200}]})
        i += 1
    return design


def test_a_real_sized_design_is_embedded_whole(env):
    design = _real_sized_design(48_000)
    dump = json.dumps(design, ensure_ascii=False)
    assert len(dump) > 20_000, "fixture must exceed the old cap"
    text = _description(
        env, "design", keys=["design"], seed={"design": design},
        extra_instruction="- fix one thing", instruction_for=["design"])
    assert dump in text, "the artifact was clipped"
    assert "SENTINEL_AT_THE_END" in text, "the tail of the artifact is missing"


def test_an_artifact_past_the_guard_is_omitted_not_truncated(env, monkeypatch):
    """Degrade to the earlier behaviour rather than hand over a cut artifact."""
    monkeypatch.setattr("agents.crew_pipeline.REPAIR_ARTIFACT_MAX_CHARS", 500)
    design = _real_sized_design(2_000)
    text = _description(
        env, "design", keys=["design"], seed={"design": design},
        extra_instruction="- fix one thing", instruction_for=["design"])
    assert "Repair, not regeneration" not in text
    assert "### Current design" not in text
    assert "### Required fixes" in text, "the fixes must still reach the agent"
    assert "SENTINEL_AT_THE_END" not in text


def test_the_guard_sits_far_above_any_observed_artifact():
    """Pinned: lowering this below real artifact sizes re-creates the defect."""
    from agents.crew_pipeline import REPAIR_ARTIFACT_MAX_CHARS
    assert REPAIR_ARTIFACT_MAX_CHARS >= 120_000
