"""The two repair loops must be permitted the same things.

Four differences were found by an arm-parity review and closed together. Each
was confirmed in the code and shown to be inert in the stored data, so none of
them corrects a reported number -- they are removed because "it has not fired
yet" is not a property of an experiment, it is a property of the data so far.

  * the continuation condition: the crew loop tested `!= "FAIL"`, the router
    and the direct loop tested an allowlist. They disagree on every verdict a
    model volunteers outside PASS/FAIL.
  * the wall-clock ceiling: the crew arm has had one since it was written and
    the direct loop had none at all.
  * partial refusal: the crew arm reviews inside the same kickoff, so its
    verdict could describe artifacts that were rolled back.
  * a default repair target `or ["design"]` in the crew loop, where the direct
    loop hands over instead.

See evaluation/MEASURES.md section 9. Everything here is offline and free.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _code_lines(path: Path):
    """(line number, whitespace-free code) per line: no comments, no docstrings.

    Two mistakes are already recorded in this helper, both found by mutation
    rather than by reading it:

    1. The first version scanned raw lines and failed on its own caller's
       docstring, which quotes the form it forbids.
    2. The second skipped every STRING token to fix that -- and so deleted
       `"FAIL"` and `"design"`, the literals the bans are looking for. Both
       bans then passed against the mutated code. A ban that cannot fail is
       worse than no ban, because it reads as coverage.

    So: comments go by token type, docstrings go by AST position, and every
    other string stays. Whitespace is stripped from the result so a match
    cannot be evaded by reformatting.
    """
    import ast
    import io
    import tokenize

    source = path.read_text(encoding="utf-8")
    docstring_lines: set[int] = set()
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            docstring_lines.update(
                range(node.lineno, (node.end_lineno or node.lineno) + 1))

    lines: dict[int, str] = {}
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            continue
        if token.type == tokenize.STRING and token.start[0] in docstring_lines:
            continue
        if not token.string.strip():
            continue
        lines[token.start[0]] = lines.get(token.start[0], "") + token.string
    return [(n, "".join(text.split())) for n, text in sorted(lines.items())
            if text.strip()]


# ---------------------------------------------------------------------------
# the ceiling: behavioural, and it fails if the check is removed
# ---------------------------------------------------------------------------

def test_the_direct_loop_stops_when_the_run_ceiling_is_reached(monkeypatch):
    """A zero ceiling must end the loop before it spends a pass.

    The import inside `run_pipeline` is resolved per call, so patching the
    constant on `agents.org_flow` is what a sweep's own override would do.
    """
    import agents.org_flow as org
    from evaluation import pipeline_runner as pr
    from tests.test_repair_refusal_symmetry import PROJECT, _install

    monkeypatch.setattr(org, "RUN_WALL_CLOCK_S", 0, raising=True)
    calls: list = []
    _install(monkeypatch, calls)
    result = pr.run_pipeline(PROJECT, "key", condition="NOCREW_CYCLES",
                             repair_cycles=2)

    cycles = result.cycles or {}
    history = " | ".join(cycles.get("history") or [])
    assert "out of time -> handover" in history, history
    assert not cycles.get("repaired"), (
        "a pass was spent after the ceiling was reached")
    # The run still finishes and still produces every artifact: the ceiling
    # ends the repair, it does not abandon the run.
    assert result.artifacts.get("support_package")
    assert result.completed is True


def test_the_ceiling_is_the_same_constant_for_both_arms(monkeypatch):
    """One constant, not a copy per loop."""
    import agents.org_flow as org
    import inspect
    from evaluation import pipeline_runner as pr

    source = inspect.getsource(pr.run_pipeline)
    assert "RUN_WALL_CLOCK_S" in source
    assert org.RUN_WALL_CLOCK_S > 0
    # And it is read from the module, so an override reaches both arms.
    monkeypatch.setattr(org, "RUN_WALL_CLOCK_S", 123, raising=True)
    from agents.org_flow import RUN_WALL_CLOCK_S as reread
    assert reread == 123


def test_a_generous_ceiling_does_not_stop_anything(monkeypatch):
    """The guard must not fire on an ordinary run -- the inverse mutation."""
    import agents.org_flow as org
    from evaluation import pipeline_runner as pr
    from tests.test_repair_refusal_symmetry import PROJECT, _install

    monkeypatch.setattr(org, "RUN_WALL_CLOCK_S", 10_000, raising=True)
    calls: list = []
    _install(monkeypatch, calls)
    result = pr.run_pipeline(PROJECT, "key", condition="NOCREW_CYCLES",
                             repair_cycles=1)
    history = " | ".join((result.cycles or {}).get("history") or [])
    assert "out of time" not in history, history
    assert (result.cycles or {}).get("repaired")


# ---------------------------------------------------------------------------
# the continuation condition
# ---------------------------------------------------------------------------

def test_one_predicate_decides_when_either_loop_stops():
    from agents.org_flow import GATE_ACCEPTED, gate_accepted

    assert set(GATE_ACCEPTED) == {"PASS", "APPROVED", "OK", "UNKNOWN"}
    for verdict in GATE_ACCEPTED:
        assert gate_accepted(verdict)
    for verdict in ("FAIL", "NEEDS_REVISION", "REJECTED", "BLOCKED",
                    "CONDITIONAL_PASS", "REVISE", "", None):
        assert not gate_accepted(verdict), verdict


def test_neither_loop_decides_by_comparing_against_fail(monkeypatch):
    """A pattern ban, and it is honestly a pattern ban.

    The crew arm's continuation test sits inside a method of a Flow subclass
    defined in a closure inside `OrgFlowPipeline.run`, so it cannot be called
    without building the flow and a crew. Until it is lifted out, the
    assertion available is that the discouraged form does not reappear
    anywhere in either loop's module.

    This is a weaker kind of test than the rest of this file and it is here
    for one reason: a positive grep for a shared helper's NAME passes while an
    arm does something else with it, which is how the repair-prompt asymmetry
    survived 777 green tests. A ban on the superseded form cannot pass for
    that wrong reason -- reintroducing it fails, however it is spelled.
    """
    for module in ("agents/org_flow.py", "evaluation/pipeline_runner.py"):
        for line_no, code in _code_lines(ROOT / module):
            assert '!="FAIL"' not in code, f"{module}:{line_no}: {code}"
            assert "!='FAIL'" not in code, f"{module}:{line_no}: {code}"
            # The allowlist belongs in `gate_accepted` alone; a second copy is
            # how the two drifted in the first place.
            if "GATE_ACCEPTED" not in code:
                assert "APPROVED" not in code, (
                    f"{module}:{line_no} restates the allowlist: {code}")


def test_the_crew_loop_has_no_default_repair_target():
    """`or ["design"]` aimed a paid pass at the design on no evidence."""
    for line_no, code in _code_lines(ROOT / "agents" / "org_flow.py"):
        assert 'or["design"]' not in code, f"org_flow.py:{line_no}: {code}"
        assert "or['design']" not in code, f"org_flow.py:{line_no}: {code}"


# ---------------------------------------------------------------------------
# partial refusal
# ---------------------------------------------------------------------------

def test_the_two_refusal_questions_are_different_and_both_exist():
    """`any_` for the crew arm, `all_` for the direct arm, and not by accident.

    The arms ask different questions here because the review happens at
    different points: the crew reviews inside the kickoff that produced the
    refused version, the direct arm accepts or rolls back before it reviews.
    The property equalised is "the stored verdict describes the stored
    artifacts", which is why the tests differ in shape.
    """
    from core.traceability import all_targets_refused, any_target_refused

    targets = ["design", "cycle_plan"]
    assert any_target_refused(targets, ["design"]) is True
    assert all_targets_refused(targets, ["design"]) is False
    assert any_target_refused(targets, targets) is True
    assert all_targets_refused(targets, targets) is True
    for refused in ([], None, ["requirements"]):
        assert any_target_refused(targets, refused) is False
        assert all_targets_refused(targets, refused) is False
    # No targets means no pass, so neither question is true.
    for empty in ([], None):
        assert any_target_refused(empty, ["design"]) is False
        assert all_targets_refused(empty, ["design"]) is False


def test_the_direct_arm_still_keeps_its_re_review_on_a_partial_refusal():
    """Its `_accept` runs first, so its verdict is exact and must stand.

    Equalising by degrading this arm would have been the wrong fix: it would
    make both arms' verdicts wrong instead of both right.
    """
    import inspect
    from evaluation import pipeline_runner as pr

    source = inspect.getsource(pr.run_pipeline)
    assert "all_targets_refused(targets, refused_now)" in source
    assert "any_target_refused" not in source
