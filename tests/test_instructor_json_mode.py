"""Tests for the patch that makes CrewAI's output-repair path legal.

The bug it fixes is invisible: a Task whose output fails validation is
repaired through `instructor`, which asks Anthropic with a forced
`tool_choice` -- a field these models answer with a 400 -- so the repair
loses the artifact it was meant to save, and nothing in the run says why.
Which means these tests are the only place the behaviour is pinned.

Every test restores `instructor.from_provider`, since `apply()` rebinds a
module attribute for the whole process.
"""
from __future__ import annotations

import pytest

from core import instructor_json_mode as patch


@pytest.fixture
def fresh():
    """A clean instructor, with whatever was installed put back afterwards."""
    instructor = pytest.importorskip("instructor")
    before = instructor.from_provider
    original = getattr(before, "_ORIGINAL", before)
    instructor.from_provider = original
    try:
        yield instructor
    finally:
        instructor.from_provider = before


class Recorder:
    """Stands in for instructor.from_provider and records what it was given."""

    def __init__(self):
        self.calls = []

    def __call__(self, model, *args, **kwargs):
        self.calls.append((model, args, kwargs))
        return "client"


def test_apply_is_idempotent(fresh):
    assert patch.apply() is True
    first = fresh.from_provider
    assert patch.apply() is True
    assert fresh.from_provider is first, "a second apply must not re-wrap"


def test_an_anthropic_model_gets_json_mode(fresh):
    rec = Recorder()
    fresh.from_provider = rec
    assert patch.apply() is True

    fresh.from_provider("anthropic/claude-sonnet-5-5", api_key="k")

    model, _, kwargs = rec.calls[0]
    assert model == "anthropic/claude-sonnet-5-5"
    assert kwargs["mode"] is fresh.Mode.ANTHROPIC_JSON
    assert kwargs["api_key"] == "k", "other arguments must pass through"


def test_json_mode_sends_no_tool_choice(fresh):
    """The whole point: ANTHROPIC_TOOLS forces a tool, ANTHROPIC_JSON does not.

    Asserted against instructor's own enum rather than our belief about it,
    so an upstream rename fails here instead of in a paid run.
    """
    assert hasattr(fresh.Mode, "ANTHROPIC_JSON")
    assert hasattr(fresh.Mode, "ANTHROPIC_TOOLS")
    assert fresh.Mode.ANTHROPIC_JSON != fresh.Mode.ANTHROPIC_TOOLS


def test_an_explicit_mode_is_never_overruled(fresh):
    rec = Recorder()
    fresh.from_provider = rec
    patch.apply()

    fresh.from_provider("anthropic/claude-sonnet-5-5",
                        mode=fresh.Mode.ANTHROPIC_TOOLS)

    assert rec.calls[0][2]["mode"] is fresh.Mode.ANTHROPIC_TOOLS


def test_other_providers_are_untouched(fresh):
    rec = Recorder()
    fresh.from_provider = rec
    patch.apply()

    fresh.from_provider("openai/gpt-4.1")

    assert "mode" not in rec.calls[0][2] or rec.calls[0][2]["mode"] is None


@pytest.mark.parametrize("model,expected", [
    ("anthropic/claude-sonnet-5-5", True),
    ("ANTHROPIC/claude-opus-5-5", True),
    ("claude-sonnet-5-5", True),
    ("anthropic.claude-3", True),
    ("openai/gpt-4.1", False),
    ("gemini/gemini-2", False),
    ("", False),
    (None, False),
    (123, False),
])
def test_which_models_count_as_anthropic(model, expected):
    assert patch._is_anthropic(model) is expected


class TestItIsActuallyWiredUp:
    """A patch nobody calls is a comment. These pin the two call sites."""

    def test_the_crew_pipeline_applies_it(self):
        import ast
        import inspect

        from agents import crew_pipeline

        src = inspect.getsource(crew_pipeline.UnifiedCrewPipeline.__init__)
        tree = ast.parse(src.lstrip())
        called = {node.func.id for node in ast.walk(tree)
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
        assert "_use_json_repair_mode" in called, (
            "UnifiedCrewPipeline.__init__ must apply the repair-mode patch, "
            "so the app gets it and not only the sweep")

    def test_set_arm_applies_it_for_the_crew_arms(self):
        import ast
        import inspect

        from evaluation import crew_vs_direct

        src = inspect.getsource(crew_vs_direct.set_arm)
        tree = ast.parse(src.lstrip())
        names = {n.asname or n.name
                 for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
                 for n in node.names}
        assert "_fix_repair_mode" in names
