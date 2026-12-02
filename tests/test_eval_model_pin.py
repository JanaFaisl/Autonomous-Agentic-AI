"""Which model a sweep actually runs, and where that is decided.

`evaluation/interleaved_runner` pins the model before `core.constants` is
imported, because `get_llm()` closes over that constant. The pinning is
right. The hardcoded fallback was not: it overwrote DEFAULT_MODEL with
"claude-sonnet-4-5" whatever `.env` said, so editing `.env` changed the
application and left every sweep on a model that retired on 30 November
2026. A sweep started after that would have failed on its first call, with
the credit already bought.
"""
import importlib
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _resolved(env):
    """The model a fresh process would pin, under this environment."""
    code = ("import evaluation.interleaved_runner as r;"
            "print(r._EVAL_MODEL)")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                         capture_output=True, text=True,
                         env={**os.environ, **env, "PYTHONPATH": ROOT})
    assert out.returncode == 0, out.stderr[-400:]
    return out.stdout.strip().splitlines()[-1]


class TestThePin:

    def test_eval_model_wins_when_set(self):
        """The experiment can still pin a model of its own."""
        assert _resolved({"EVAL_MODEL": "claude-opus-5-5"}) == "claude-opus-5-5"

    def test_otherwise_the_project_default_runs(self):
        """`.env` must be able to reach a sweep; it could not before."""
        got = _resolved({"EVAL_MODEL": "", "DEFAULT_MODEL": "claude-haiku-5-5"})
        assert got == "claude-haiku-5-5"

    def test_the_fallback_is_not_a_retired_model(self):
        """Whatever it is, it must be callable on the day someone runs it.

        Read from the assignment itself, not from the file's text: the
        comment above it names the retired model it used to fall back to,
        and a string search would find that and fail on the explanation.
        """
        import ast
        import pathlib
        src = (pathlib.Path(ROOT) / "evaluation"
               / "interleaved_runner.py").read_text()
        literals = []
        for node in ast.walk(ast.parse(src)):
            if (isinstance(node, ast.Assign)
                    and any(getattr(t, "id", "") == "_EVAL_MODEL"
                            for t in node.targets)):
                literals = [n.value for n in ast.walk(node.value)
                            if isinstance(n, ast.Constant)
                            and isinstance(n.value, str)]
        assert literals, "no string fallback found in the _EVAL_MODEL assignment"
        retired = {"claude-sonnet-4-5", "claude-opus-4-1", "claude-sonnet-4",
                   "claude-opus-4", "claude-3-5-sonnet", "claude-3-7-sonnet"}
        bad = [v for v in literals if v in retired]
        assert bad == [], f"the pin falls back to {bad}, which is retired"

    def test_the_arms_cannot_diverge(self):
        """Per-agent overrides are blanked, so one model serves every agent."""
        code = ("import evaluation.interleaved_runner as r;"
                "import core.constants as C;"
                "print(','.join(C.model_for(a) for a in "
                "('requirements','database','design','planning','quality','support')))")
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                             capture_output=True, text=True,
                             env={**os.environ, "PYTHONPATH": ROOT})
        assert out.returncode == 0, out.stderr[-400:]
        models = set(out.stdout.strip().splitlines()[-1].split(","))
        assert len(models) == 1, f"the agents would run on {models}"
