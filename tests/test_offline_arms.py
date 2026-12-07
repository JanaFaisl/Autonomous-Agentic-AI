"""Run whole arms against a local stand-in for the API, free of charge.

What this catches that no other test can: a request body that is only
assembled when a full arm runs. Three defects in this project's history were
of exactly that kind -- a forced `tool_choice` the current models reject, a
model id that had retired, a schema spelled the way an older beta spelled it
-- and all three were invisible until a paid call went out and failed.

So these tests are deliberately NOT marked `slow`. `slow` means "costs
money"; this costs nothing, and its whole value is being run before the
money is spent. It adds a few seconds to the suite.

The replies are the smallest values satisfying whatever schema the request
asked for, so nothing here says anything about output quality. Two arms
(CREW and FLOW) do not finish against such replies, because a minimal
instance does not satisfy this project's own validators -- checked to be
true with and without the repair-mode patch, so it is a property of the
stand-in, not of those arms. They are therefore held to the request-shape
invariants only, which is what this file is for.
"""
from __future__ import annotations

import json

import pytest

from tests.stub_api import StubServer, install_requests_stub

ALL_ARTIFACTS = {"requirements", "database_schema", "design",
                 "cycle_plan", "quality_report", "support_package"}


@pytest.fixture
def offline(monkeypatch, tmp_path):
    """One arm's worth of isolation: transports, env and global arm flags.

    Everything here is process-global, so it is all restored. A leaked
    `requests.post` or a leaked `SCHEMA_TOOL` would quietly change every
    test that runs after this one.
    """
    import core.direct_mode as dm
    from core.models import DesignOutputModel
    from evaluation.crew_vs_direct import set_arm

    # The shape to answer an unenforced request with. Only `design` goes out
    # unenforced -- its schema is over the limits the API's refusals named --
    # and the real model still returns JSON there because the prompt says to.
    design_shape = dm.schema_of(DesignOutputModel)

    with StubServer(default_schema=design_shape) as server:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "stub-key-not-real")
        monkeypatch.setenv("ANTHROPIC_BASE_URL", server.base_url)
        monkeypatch.setenv("CREWAI_DISABLE_TELEMETRY", "true")
        monkeypatch.setenv("OTEL_SDK_DISABLED", "true")

        direct = install_requests_stub(default_schema=design_shape)
        role_framing, schema_tool = dm.ROLE_FRAMING, dm.SCHEMA_TOOL
        try:
            from evaluation import usage_probe
            usage_probe.install()
            usage_probe.reset()

            def run(arm: str):
                from evaluation import pipeline_runner as pr
                from evaluation.projects import PROJECTS
                assert set_arm(arm), f"set_arm({arm}) refused"
                key = "stub-key-not-real"
                project = PROJECTS[0]
                if arm == "NOCREW":
                    result = pr.run_pipeline(project, key, skip_quality=False,
                                             condition=arm)
                elif arm == "NOCREW_CYCLES":
                    from agents.org_flow import MAX_REPAIR_CYCLES
                    result = pr.run_pipeline(project, key, skip_quality=False,
                                             condition=arm,
                                             repair_cycles=MAX_REPAIR_CYCLES)
                elif arm == "CREWAI":
                    result = pr.run_org_pipeline(project, key, condition=arm)
                elif arm == "CREW":
                    result = pr.run_crew_pipeline(project, key, condition=arm)
                else:
                    raise AssertionError(f"unknown arm {arm}")
                saved = result.save(tmp_path)
                return result, saved, usage_probe.snapshot()

            yield run, server, direct
        finally:
            direct.undo()
            dm.ROLE_FRAMING, dm.SCHEMA_TOOL = role_framing, schema_tool
            from evaluation import usage_probe
            usage_probe.reset()


def _assert_no_rejected_field(server):
    """No request may carry a field the current models answer with a 400.

    This is the invariant worth keeping whoever built the body -- our code,
    CrewAI, or a dependency of CrewAI. The forced `tool_choice` that broke
    the repair path came from `instructor`, three layers down, where no
    source scan of this repository would ever have looked.
    """
    forced = server.forced_tool_choices()
    assert forced == {}, f"forced tool_choice went out: {forced}"

    stats = server.stats()
    assert stats["temperature"] == 0, "the 5-series rejects temperature"
    assert stats["thinking"] == 0, (
        "neither arm may carry a thinking setting the other cannot express; "
        "see tests/test_thinking_symmetry.py")


def _assert_one_vendor_one_model(server, probe):
    stats = server.stats()
    from core.constants import DEFAULT_MODEL
    assert stats["models"] == [DEFAULT_MODEL], (
        f"the model was not held fixed: {stats['models']}")
    assert set(probe["hosts"]) <= {"127.0.0.1", "api.anthropic.com"}, (
        f"a third-party host served part of the run: {probe['hosts']}")


class TestNocrewRunsEndToEnd:
    """The direct arm, whose every request this repository builds itself."""

    def test_six_artifacts_six_files_and_a_clean_body(self, offline):
        run, server, direct = offline
        result, saved, probe = run("NOCREW")

        assert set(result.artifacts) == ALL_ARTIFACTS
        assert result.completed is True
        assert result.errors == {}

        written = {p.name for p in saved.iterdir()}
        assert written == {f"{name}.json" for name in ALL_ARTIFACTS} | {"metrics.json"}

        # Saving is part of the surface that fails only after paying.
        metrics = json.loads((saved / "metrics.json").read_text())
        assert metrics["completed"] is True
        assert metrics["default_model"]

        _assert_no_rejected_field(server)

        # A direct request either carries its schema or is recorded as
        # unenforced. Not "all of them carry it": `design` is over the limits
        # the API's refusals named, so sending it would be a 400 and a lost
        # artifact. What must never happen is going out unenforced silently.
        from core.direct_mode import SCHEMA_ENFORCED

        assert direct.calls, "the direct path made no call"
        unenforced = [name for name, ok in SCHEMA_ENFORCED.items() if not ok]
        assert unenforced == ["emit_design"], (
            f"the set of unenforced artifacts changed: {unenforced}")
        carried = sum(1 for call in direct.calls if call["has_schema"])
        assert carried == len(direct.calls) - 1, (
            f"{len(direct.calls) - carried} requests went out without a "
            f"schema; only design should")
        assert all(call["tool_choice"] is None for call in direct.calls)


class TestCrewaiRunsEndToEnd:
    """The framework arm, whose requests CrewAI and its dependencies build."""

    def test_nothing_rejected_goes_out_and_the_count_is_honest(self, offline):
        run, server, _ = offline
        result, saved, probe = run("CREWAI")

        assert result.artifacts, "the arm produced nothing at all"
        _assert_no_rejected_field(server)
        _assert_one_vendor_one_model(server, probe)

        # The probe's `calls` is the number the paper reports, so it has to
        # equal what the vendor was actually asked -- no more, no less.
        stats = server.stats()
        assert probe["calls"] == stats["messages"], (
            f"the probe counted {probe['calls']} model calls, the server was "
            f"asked {stats['messages']}")

        # The preflight 1.15.47 added is unbilled, so it must sit outside
        # `calls` and outside every token field, while still being visible.
        assert probe["count_tokens_calls"] == stats["count_tokens"]
        assert stats["count_tokens"] > 0, (
            "no count_tokens preflight was seen; if upstream removed it, the "
            "note in core/constants.py about wall clock is now wrong")

    def test_only_the_agents_own_tools_are_declared(self, offline):
        """A tool named after an output model means the repair path regressed."""
        run, server, _ = offline
        run("CREWAI")

        declared = set(server.stats()["tool_names"])
        assert not {name for name in declared if name.endswith("OutputModel")}, (
            f"an output model was declared as a tool: {sorted(declared)} -- "
            "instructor is back in ANTHROPIC_TOOLS mode, see "
            "core/instructor_json_mode.py")


class TestNocrewCyclesRunsEndToEnd:
    """NOCREW plus the repair pass, on the wire.

    What the stand-in can show is that the loop runs, stays bounded and does
    not cost the run its artifacts. It cannot show a repair improving
    anything: its quality report is a minimal schema instance, so the fixes
    it asks for name nothing real and the gate finds no target -- which is
    itself the branch worth exercising, since a repair aimed at nothing would
    otherwise spend a pass on every run. The repair path proper is covered
    with fakes in tests/test_nocrew_cycles.py.
    """

    def test_the_loop_runs_bounded_and_keeps_every_artifact(self, offline):
        run, server, direct = offline
        result, saved, probe = run("NOCREW_CYCLES")

        # Every required artifact, plus the `_cycleN` snapshots of the
        # versions the repair replaced -- which this arm now keeps, as the
        # crew arm has since cc4bd32. They are optional by design: a run the
        # gate passes never repairs and has none, and `completed` must not
        # depend on them. Nothing outside OPTIONAL_ARTIFACT_FILES may appear.
        from evaluation.pipeline_runner import OPTIONAL_ARTIFACT_FILES

        assert ALL_ARTIFACTS <= set(result.artifacts)
        assert set(result.artifacts) - ALL_ARTIFACTS <= set(OPTIONAL_ARTIFACT_FILES)
        assert result.completed is True
        assert result.errors == {}

        assert result.cycles, "an arm with a cycle must record what it did"
        assert result.cycles["budget"] >= 1
        assert result.cycles["passes"] <= result.cycles["budget"], (
            "the budget did not bind")
        assert result.cycles["history"], "the gate's decision must be readable"

        _assert_no_rejected_field(server)
        # As above: design is sent unenforced on purpose, and recorded.
        from core.direct_mode import SCHEMA_ENFORCED

        assert [n for n, ok in SCHEMA_ENFORCED.items() if not ok] == ["emit_design"]

    def test_the_repair_asks_for_an_edit_on_the_wire(self, offline):
        """The change-only instruction must reach the model, not just the builder.

        This arm regenerated its artifacts for four days while the suite was
        green, because the tests that claimed to assert repair parity grepped
        the source for a function name. The only place the claim can be
        checked is the request body. See evaluation/MEASURES.md section 8.
        """
        run, server, direct = offline
        result, saved, probe = run("NOCREW_CYCLES")

        if not (result.cycles or {}).get("passes"):
            pytest.skip("the stub's gate passed, so no repair went out")

        repairs = [c for c in direct.calls
                   if "### Required fixes" in (c.get("text") or "")]
        assert repairs, "a repair pass ran but no request carried the fixes"
        for call in repairs:
            text = call["text"]
            assert "Repair, not regeneration" in text, (
                "the repair asked for a regeneration, not an edit")
            assert "ONLY the required fixes applied" in text
            # And it must not call a schema or a plan a rejected design.
            assert "the previous design was rejected" not in text

    def test_the_only_difference_from_nocrew_is_the_passes(self, offline):
        """Same requests, and the extra ones are the repair's and bounded.

        Equality of counts was the first thing asserted here and it was
        wrong: against this stand-in the gate does find a target, so the
        extra calls are real. What has to hold instead is that nothing about
        the requests changed, and that the extra calls cannot exceed what the
        budget allows -- one regeneration per target plus one re-review, per
        pass. That ceiling is the arm's worst-case cost, so it is worth
        pinning rather than inferring.
        """
        from agents.org_flow import MAX_REPAIR_CYCLES, MAX_REPAIR_TARGETS

        run, server, direct = offline
        run("NOCREW")
        plain = list(direct.calls)
        direct.calls.clear()
        result, _, _ = run("NOCREW_CYCLES")
        cycled = list(direct.calls)

        # Nothing about an individual request may differ.
        assert {(c["model"], c["has_schema"], c["tool_choice"] is None)
                for c in cycled} == {(c["model"], c["has_schema"],
                                      c["tool_choice"] is None)
                                     for c in plain}

        extra = len(cycled) - len(plain)
        assert extra >= 0
        assert extra <= MAX_REPAIR_CYCLES * (MAX_REPAIR_TARGETS + 1), (
            f"{extra} extra calls is more than the budget allows")
        # And the run's own record has to agree with what went out.
        assert (result.cycles["passes"] > 0) == (extra > 0)
