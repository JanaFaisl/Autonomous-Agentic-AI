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
    from evaluation.crew_vs_direct import set_arm

    with StubServer() as server:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "stub-key-not-real")
        monkeypatch.setenv("ANTHROPIC_BASE_URL", server.base_url)
        monkeypatch.setenv("CREWAI_DISABLE_TELEMETRY", "true")
        monkeypatch.setenv("OTEL_SDK_DISABLED", "true")

        direct = install_requests_stub()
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

        # Every direct request must carry its schema: that is the arm.
        assert direct.calls, "the direct path made no call"
        assert all(call["has_schema"] for call in direct.calls), (
            "a NOCREW request went out with no schema, so nothing enforced "
            "the artifact's shape")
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
