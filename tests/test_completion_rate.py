"""The completion row is recomputed from the runs, not quoted from the log.

CREWAI's 83% is the only measure in the study where the *list* of failing runs
carries as much weight as the number: it is what licenses the sentence that one
of the five is CrewAI's own and the other four are a token budget the arm
outgrew. That list was wrong in the log for eight days. It named
``runs_pilot_crewai``, whose failure is a credit-balance 400 that the very
sentence above the table excludes from the denominator, and it omitted
``runs_sonnet55`` p1, a fourth truncation. The rate survived the error because
the denominator was built on the stated exclusion and not on the list, which is
exactly why the list needed a test and the rate alone did not.

So nothing here trusts prose. The five are recomputed from ``metrics.json``
under the exclusions MEASURES.md states, and both documents are then checked
against that recomputation.

Offline and free: reads stored run metadata and two markdown files. The one
exception is the post-fix test, which asks git whether a recorded apparatus
commit contains the fix, because "post-fix" is a property of a commit and
hard-coding the answer is the failure mode this file exists to catch.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "evaluation"

# agents/crew_pipeline.brace_identity_inputs, the commit that ends the crash.
BRACE_FIX = "a20595b"


def _crewai_runs():
    """Every stored CREWAI run: (directory, project path, metrics dict)."""
    out = []
    for m in sorted(EVAL.glob("runs*/CREWAI/**/metrics.json")):
        rel = m.relative_to(EVAL)
        out.append((rel.parts[0], str(rel.parent), json.loads(m.read_text())))
    return out


def _has_the_fix(apparatus: str) -> bool:
    """Does this apparatus commit's own tree carry the fix?

    Asked of the commit rather than of a hard-coded directory list, so a run
    recorded under a new apparatus is classified rather than silently treated
    as pre-fix.
    """
    try:
        blob = subprocess.run(
            ["git", "show", f"{apparatus}:agents/crew_pipeline.py"],
            cwd=ROOT, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):  # pragma: no cover
        pytest.skip("git unavailable")
    if blob.returncode != 0:
        pytest.fail(f"apparatus {apparatus[:7]} is cited by a stored run and "
                    f"is not in this repository: {blob.stderr.strip()[:200]}")
    return "brace_identity_inputs" in blob.stdout


def _apparatus(metrics):
    """The commit a run records. The field is named `git_commit` on disk."""
    return metrics.get("git_commit") or metrics.get("apparatus")


def _is_credit_balance(metrics) -> bool:
    return "credit balance" in json.dumps(metrics.get("errors"))


def _pre_fix_admissible():
    """The 29, derived from the exclusions MEASURES.md states.

    A run with no ``git_commit`` field pre-dates the field, which was recorded
    from 2026-12-03 (`runs_repair_post`); the fix is 2026-12-06, so such a run
    is necessarily pre-fix.
    """
    rows = []
    for directory, path, metrics in _crewai_runs():
        apparatus = _apparatus(metrics)
        if apparatus and _has_the_fix(apparatus):
            continue                       # post-fix apparatus
        if _is_credit_balance(metrics):
            continue                       # credit-balance outage
        rows.append((directory, path, metrics))
    return rows


class TestTheRateIsWhatTheRunsSay:

    def test_the_denominator_is_twenty_nine_and_the_numerator_twenty_four(self):
        rows = _pre_fix_admissible()
        complete = [r for r in rows if r[2].get("completed") is True]
        assert len(rows) == 29, [r[1] for r in rows]
        assert len(complete) == 24
        assert round(len(complete) / len(rows), 3) == 0.828

    def test_every_excluded_run_is_excluded_for_one_of_the_two_stated_reasons(self):
        """The 29 is a partition, and it has to stay one as runs land.

        This asserted the excluded set by name until 2026-12-14, when
        `runs_postfix_16k` added six runs -- three post-fix completions and
        three credit-balance outages -- and the names went stale the same day.
        The invariant worth holding is not which directories are excluded but
        that no run is excluded for a third, unstated reason, which is how a
        failure would get quietly dropped out of the denominator.
        """
        kept = {path for _d, path, _m in _pre_fix_admissible()}
        third_reason = []
        for _directory, path, metrics in _crewai_runs():
            if path in kept:
                continue
            apparatus = _apparatus(metrics)
            if apparatus and _has_the_fix(apparatus):
                continue
            if _is_credit_balance(metrics):
                continue
            third_reason.append(path)
        assert not third_reason, f"excluded for no stated reason: {third_reason}"
        assert len(kept) == 29, sorted(kept)

    def test_the_paired_sweeps_control_directory_is_the_pre_fix_half(self):
        """ARMS.md says the n=6 pair straddles the fix, so that is checked."""
        apparatus = {}
        for directory, _path, metrics in _crewai_runs():
            if directory in ("runs_pass_vs_framework", "runs_p6"):
                apparatus[directory] = _apparatus(metrics)
        assert not _has_the_fix(apparatus["runs_pass_vs_framework"])
        assert _has_the_fix(apparatus["runs_p6"])


class TestTheFiveFailuresAreTheFiveNamed:

    def test_exactly_these_five_runs_are_incomplete(self):
        failures = sorted(r[1] for r in _pre_fix_admissible()
                          if r[2].get("completed") is not True)
        assert failures == [
            "runs_p3_diagnostic/CREWAI/run_1/project_3",
            "runs_repair_post/CREWAI/run_1/project_1",
            "runs_repair_post/CREWAI/run_1/project_3",
            "runs_repair_post/CREWAI/run_1/project_4",
            "runs_sonnet55/CREWAI/run_1/project_1",
        ], failures

    def test_four_are_truncation_and_one_is_the_framework(self):
        """The split the log got wrong, asserted against the error strings."""
        truncated, brace = [], []
        for directory, path, metrics in _pre_fix_admissible():
            if metrics.get("completed") is True:
                continue
            blob = json.dumps(metrics.get("errors"))
            if "JSON parsing error" in blob:
                truncated.append(directory)
            elif "Template variable" in blob:
                brace.append(directory)
            else:
                pytest.fail(f"{path}: unclassified failure {blob[:200]}")
        assert len(truncated) == 4, truncated
        assert brace == ["runs_p3_diagnostic"], brace

    def test_every_truncation_is_at_the_sixteen_thousand_budget(self):
        """The claim that four of five are a budget, not the framework.

        `runs_sonnet55` pre-dates the `design_max_tokens` field; it is the
        2 Dec sweep the 32000 redo (`runs_sonnet55_d32`) replaced, so its
        budget is the old default and not a third value.
        """
        for directory, path, metrics in _pre_fix_admissible():
            if "JSON parsing error" not in json.dumps(metrics.get("errors")):
                continue
            budget = metrics.get("design_max_tokens")
            assert budget in (16000, None), f"{path}: budget {budget}"
            if budget is None:
                assert directory == "runs_sonnet55", directory
                assert (EVAL / "runs_sonnet55_d32").is_dir(), (
                    "the 32000 redo is what dates this run's budget")

    def test_the_budget_not_the_arm_is_what_the_two_rates_show(self):
        """3/6 at 16000 against 19/20 at 32000, recomputed."""
        by_budget = {}
        for _directory, _path, metrics in _crewai_runs():
            if _is_credit_balance(metrics):
                continue
            budget = metrics.get("design_max_tokens")
            ok, total = by_budget.get(budget, (0, 0))
            by_budget[budget] = (ok + (metrics.get("completed") is True),
                                 total + 1)
        # Recounted 2026-12-14, when `runs_postfix_16k` ran three more at
        # 16000 and reproduced the truncation: 3/6 became 4/9.
        assert by_budget[16000] == (4, 9), by_budget
        at16 = by_budget[16000][0] / by_budget[16000][1]
        at32 = by_budget[32000][0] / by_budget[32000][1]
        assert at32 - at16 > 0.4, (at16, at32)

    def test_the_only_failure_at_32000_is_the_brace_crash(self):
        """The durable form of the claim, which a new sweep does not move.

        Counting completions at 32000 goes stale every time runs land -- it
        has been (19, 20) and is now larger. What does not go stale is that
        every failure at that budget is the one the fix removed, so a new
        failure mode appearing there fails this test rather than passing
        unnoticed into a count nobody reread.
        """
        failures = []
        for _directory, path, metrics in _crewai_runs():
            if _is_credit_balance(metrics) or metrics.get("completed") is True:
                continue
            if metrics.get("design_max_tokens") == 32000:
                failures.append((path, json.dumps(metrics.get("errors"))))
        assert len(failures) == 1, [f[0] for f in failures]
        assert "Template variable" in failures[0][1], failures[0]


class TestTheDocumentsAgreeWithTheRuns:

    def test_measures_md_states_the_recomputed_rate(self):
        text = (EVAL / "MEASURES.md").read_text(encoding="utf-8")
        row = re.search(r"^\|\s*CREWAI\s*\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*"
                        r"\*\*(\d+)%\*\*\s*\|", text, re.M)
        assert row, "the completion table's CREWAI row is gone"
        rows = _pre_fix_admissible()
        complete = sum(r[2].get("completed") is True for r in rows)
        assert int(row.group(1)) == complete
        assert int(row.group(2)) == len(rows) - complete
        assert int(row.group(3)) == round(100 * complete / len(rows))

    def test_measures_md_names_each_failing_run(self):
        """The list, not just the count -- this is the assertion that was false."""
        text = (EVAL / "MEASURES.md").read_text(encoding="utf-8")
        start = text.index("The five, each recomputed from the stored runs")
        # The table's own rows, not the paragraph after it -- that paragraph
        # names the pilot on purpose, as the run the exclusion removes.
        rows = []
        for line in text[start:].splitlines()[1:]:
            if line.startswith("|"):
                rows.append(line)
            elif rows:
                break
        # Header, rule, and three data rows, the first covering p1/p3/p4.
        assert len(rows) == 5, rows
        table = "\n".join(rows)
        for directory in ("runs_repair_post", "runs_sonnet55",
                          "runs_p3_diagnostic"):
            assert f"`{directory}`" in table, f"{directory} is not in the table"
        assert "runs_pilot_crewai" not in table, (
            "the pilot is excluded from the 29 and must not be named among "
            "the five; naming it is the error this test exists for")

    def test_arms_md_states_the_same_fraction_everywhere_it_states_one(self):
        """Both forms, because ARMS.md says it twice.

        The table row writes `24/29 = 83%` and the paragraph under it writes
        `24 of 29 pre-fix`. A test that checked only the first would let the
        second go stale, which is the shape of staleness this repository keeps
        producing -- two copies of one number, one of them unchecked.
        """
        text = (EVAL / "ARMS.md").read_text(encoding="utf-8")
        rows = _pre_fix_admissible()
        complete = sum(r[2].get("completed") is True for r in rows)
        expected = (complete, len(rows))

        fractions = [(int(a), int(b)) for a, b, _pct
                     in re.findall(r"(\d+)/(\d+)\s*=\s*(\d+)%", text)]
        prose = [(int(a), int(b)) for a, b
                 in re.findall(r"(\d+) of (\d+) \*pre-fix\*", text)]
        assert fractions, "ARMS.md no longer states the completion fraction"
        assert prose, "ARMS.md no longer states it in prose"
        for found in fractions + prose:
            assert found == expected, f"{found} should be {expected}"

        percents = {int(pct) for _a, _b, pct
                    in re.findall(r"(\d+)/(\d+)\s*=\s*(\d+)%", text)}
        assert percents == {round(100 * complete / len(rows))}, percents

    def test_arms_md_says_the_pair_straddles_the_fix(self):
        """Stated because it is true of the apparatus, and checked above."""
        text = (EVAL / "ARMS.md").read_text(encoding="utf-8")
        assert "straddles the brace fix" in text
        assert "runs_p6" in text and "33cc37f" in text
