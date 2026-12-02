"""One run must not take the whole sweep down with it.

A sweep is the expensive thing this project does: twenty runs, hours of wall
clock, real money. Every step inside the pipelines catches its own failures,
so an exception reaching the sweep loop means something broke around a run --
saving it, accounting for it, tracing it. Letting that propagate abandons
every run still to come, and loses the one in hand, because the artifacts are
written after the pipeline returns.
"""
import ast
import pathlib

import pytest


@pytest.fixture
def tree():
    src = (pathlib.Path(__file__).resolve().parents[1]
           / "evaluation" / "crew_vs_direct.py").read_text()
    return ast.parse(src), src


def _run_try(tree):
    """The try that wraps a single run, found by what it contains."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
            if "reset_usage" in names:
                return node
    return None


class TestOneRunCannotAbortTheSweep:

    def test_the_run_is_wrapped(self, tree):
        assert _run_try(tree[0]) is not None, \
            "the per-run block is unguarded: one exception ends the sweep"

    def test_the_handler_moves_on_to_the_next_run(self, tree):
        node = _run_try(tree[0])
        assert any(isinstance(s, ast.Continue)
                   for h in node.handlers for s in ast.walk(h))

    def test_it_catches_exception_not_bare(self, tree):
        """A bare except would swallow the operator's own Ctrl-C."""
        node = _run_try(tree[0])
        caught = [h.type.id for h in node.handlers
                  if isinstance(h.type, ast.Name)]
        assert caught == ["Exception"], caught

    def test_a_failed_run_is_written_to_the_order_log(self, tree):
        """Otherwise the gap in the data has no explanation beside it."""
        node, src = _run_try(tree[0]), tree[1]
        handler_src = ast.get_source_segment(src, node.handlers[0]) or ""
        assert "order_log" in handler_src
        assert "harness_error" in handler_src

    def test_the_deliberate_aborts_still_abort(self, tree):
        """Out of credit or bad credentials should stop, not continue.

        They return from inside the try, and a return is not an exception,
        so the guard does not turn a fatal condition into a long sequence of
        failing runs that each cost a request.
        """
        _, src = tree
        assert "Aborting; completed runs are kept" in src
        after = src[src.index("Aborting; completed runs are kept"):]
        assert "return 1" in after[:300]
