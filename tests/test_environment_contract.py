"""What `requirements.txt` promises must be what the configured arms need.

This file exists because of one CI run -- the first one. `pytest` had been
passing on the development machine for the whole study while a fresh install
of this repository produced a CREWAI arm that could not initialize:

    Crew: ImportError: ONNXMiniLM_L6_V2 requires chromadb.
                       Install it with: pip install crewai[chromadb]

`core/constants.MEMORY_EMBEDDER` is `{"provider": "onnx"}`, chromadb is an
*extra* of crewai (in 1.15.47 and 1.15.51 alike, so never a regression), and
`requirements.txt` did not ask for it. The machine happened to carry chromadb
1.1.1 from some earlier install -- not even the `~=1.5.9` crewai asks for --
so nothing local ever failed.

Two lessons, one test each.

A dependency that only the environment supplies is not a dependency of the
project, it is an accident, and an experiment whose arm depends on an accident
is not reproducible. So: the arm must actually build here, and the file that
declares the dependency must agree with the constant that creates the need.

Offline and free. No API call is made; the pipeline is constructed, not run.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

pytest.importorskip("crewai")

from core.constants import MEMORY_EMBEDDER  # noqa: E402


def test_the_declared_requirements_cover_the_configured_embedder():
    """`requirements.txt` must ask for whatever `MEMORY_EMBEDDER` needs.

    A source assertion, and deliberately so: the point is that the two files
    agree, which no amount of runtime behaviour on this machine can show.
    """
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    lines = [l.strip() for l in text.splitlines()
             if l.strip() and not l.lstrip().startswith("#")]
    crewai_lines = [l for l in lines if l.startswith("crewai")]
    assert crewai_lines, "requirements.txt no longer requires crewai"

    if MEMORY_EMBEDDER.get("provider") == "onnx":
        assert any("[chromadb]" in l or "chromadb" in l for l in lines), (
            "MEMORY_EMBEDDER is the onnx provider, which crewai answers with "
            "'ONNXMiniLM_L6_V2 requires chromadb'. requirements.txt must ask "
            "for crewai[chromadb] (or chromadb outright), or every arm with "
            "memory on cannot initialize on a fresh install.")


def test_a_crew_with_memory_on_actually_builds(monkeypatch):
    """The behavioural half: build the thing the CREWAI arm builds.

    `memory=True` is what CREWAI and CREWAI_NATIVE run with
    (`OrgFlowPipeline`'s own default), and it is the switch that reaches the
    embedder. Construction is where the ImportError landed, so construction is
    what this asserts -- and `build_error` is read rather than ignored, because
    "crew is None" names the symptom and the study needs the cause.
    """
    monkeypatch.setenv("ANTHROPIC_API_KEY", "stub-key-not-real")
    monkeypatch.setenv("CREWAI_DISABLE_TELEMETRY", "true")
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")

    from agents.crew_pipeline import UnifiedCrewPipeline

    pipeline = UnifiedCrewPipeline("stub-key-not-real", full=True, memory=True)
    assert not pipeline.build_error, pipeline.build_error
    assert pipeline.agents, "no agents were built"
    assert pipeline.tasks, "no tasks were built"
    assert pipeline.crew, "the crew did not build with memory on"


def test_a_failure_to_build_says_why(monkeypatch):
    """`build_error` must carry the reason, not stay empty.

    Without this the only thing a lost arm could report was "CrewAI
    unavailable or crew not initialized", which is what made the CI failure
    above take a reproduction to diagnose. The mutation that matters here is
    removing the `_note_build_error` call: then this test fails instead of a
    future sweep going dark.
    """
    monkeypatch.setenv("ANTHROPIC_API_KEY", "stub-key-not-real")

    import agents.crew_pipeline as cp

    def boom(*_args, **_kwargs):
        raise RuntimeError("planted: the embedder is missing")

    monkeypatch.setattr(cp, "Crew", boom, raising=True)
    pipeline = cp.UnifiedCrewPipeline("stub-key-not-real", memory=False)

    assert pipeline.crew is None
    assert "Crew:" in pipeline.build_error
    assert "RuntimeError" in pipeline.build_error
    assert "planted: the embedder is missing" in pipeline.build_error
    # And the reason reaches the caller's report rather than dying here.
    out = pipeline.run("anything")
    assert "planted: the embedder is missing" in out.get("error", "")
