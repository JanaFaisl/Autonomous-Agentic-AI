"""Tests for the pilot's readout.

The readout is how a person decides whether to pay for a twenty-run sweep, so
a number in it that looks authoritative and is not costs real money. All three
tests here are regressions against a readout that actually misled: a run whose
API credit ran out after two of six artifacts printed "artifacts 6/6" above
"completed False", projected a sweep from two artifacts' worth of work, and
told the reader to go and raise a ceiling that nothing had hit.
"""
import json

import pytest

from evaluation.pilot_crewai import report
from evaluation.pipeline_runner import ARTIFACT_FILES


def _pilot(tmp_path, *, errors=None, produced_files=(), latency=239.0):
    """A pilot directory, with whichever artifact files are on disk."""
    out = tmp_path / "CREWAI" / "run_pilot" / "project_1"
    out.mkdir(parents=True)
    (out / "metrics.json").write_text(json.dumps({
        "condition": "CREWAI/run_pilot", "project_id": 1,
        "domain": "E-commerce", "complexity": "Medium",
        "total_latency_s": latency, "completed": not errors,
        "errors": errors or {}, "manager_degraded": False,
        "crews": {"kickoffs": ["a"], "gate": "FAIL", "passes": 1,
                  "repaired": {}, "history": ["a: 1.0s, 1/1 artifacts"]},
        "latency_s": {}, "tool_usage": {},
    }), encoding="utf-8")
    (out / "usage.json").write_text(json.dumps({
        "calls": 66, "total_tokens": 184_059,
        "hosts": {"api.anthropic.com": 66},
    }), encoding="utf-8")
    for name in produced_files:
        (out / ARTIFACT_FILES[name]).write_text("{}", encoding="utf-8")
    return out


CREDIT = {"crewai": "artifacts missing -> design: missing; support_package: "
                    "RuntimeError: Error code: 400 - Your credit balance is "
                    "too low to access the Anthropic API."}


class TestTheArtifactCount:

    def test_it_counts_the_run_not_the_directory(self, tmp_path, capsys):
        """Four files from a previous pilot must not become this run's."""
        out = _pilot(tmp_path, errors=CREDIT,
                     produced_files=tuple(ARTIFACT_FILES))   # all six on disk
        report(out, produced={"requirements", "database_schema"})
        printed = capsys.readouterr().out
        assert "artifacts       2/6" in printed
        assert "INCOMPLETE" in printed

    def test_report_only_falls_back_but_says_so(self, tmp_path, capsys):
        """With no run to ask, the disk is all there is -- so caveat it."""
        out = _pilot(tmp_path, errors=CREDIT,
                     produced_files=tuple(ARTIFACT_FILES))
        report(out)
        printed = capsys.readouterr().out
        assert "6/6" in printed
        assert "may predate this run" in printed

    def test_a_clean_run_counts_six(self, tmp_path, capsys):
        out = _pilot(tmp_path, produced_files=tuple(ARTIFACT_FILES))
        report(out, produced=set(ARTIFACT_FILES))
        printed = capsys.readouterr().out
        assert "artifacts       6/6" in printed
        assert "INCOMPLETE" not in printed


class TestTheProjection:

    def test_an_incomplete_run_projects_nothing(self, tmp_path, capsys):
        out = _pilot(tmp_path, errors=CREDIT,
                     produced_files=("requirements", "database_schema"))
        report(out, produced={"requirements", "database_schema"})
        printed = capsys.readouterr().out
        assert "No projection" in printed
        assert "runs sequentially" not in printed
        assert "tokens for the sweep" not in printed

    def test_a_clean_run_does_project(self, tmp_path, capsys):
        out = _pilot(tmp_path, produced_files=tuple(ARTIFACT_FILES))
        report(out, produced=set(ARTIFACT_FILES))
        printed = capsys.readouterr().out
        assert "runs sequentially" in printed
        assert "tokens for the sweep" in printed


class TestTheVerdictNamesTheRealCause:

    def test_running_out_of_credit_is_not_a_ceiling_problem(self, tmp_path,
                                                            capsys):
        out = _pilot(tmp_path, errors=CREDIT,
                     produced_files=("requirements",))
        report(out, produced={"requirements"})
        printed = capsys.readouterr().out
        assert "out of credit" in printed
        # It may say the word while denying it ("not a ceiling problem"); what
        # must not appear is the timeout advice to go and change one.
        assert "that ceiling is what" not in printed

    def test_a_timeout_is(self, tmp_path, capsys):
        out = _pilot(tmp_path, produced_files=("requirements",),
                     errors={"crewai": "design: Task timed out after 1400s"})
        report(out, produced={"requirements"})
        printed = capsys.readouterr().out
        assert "that ceiling is what" in printed
        assert "out of credit" not in printed

    @pytest.mark.parametrize("text,expected", [
        ("Error code: 429 rate limit exceeded", "rate-limited"),
        ("authentication_error: invalid api key", "rejected the key"),
    ])
    def test_the_other_refusals_are_named(self, tmp_path, capsys, text,
                                          expected):
        out = _pilot(tmp_path, produced_files=("requirements",),
                     errors={"crewai": text})
        report(out, produced={"requirements"})
        assert expected in capsys.readouterr().out


class TestItNoLongerPromisesNocrewIsReady:

    def test_it_says_the_shared_layer_has_to_be_checked(self, tmp_path,
                                                        capsys):
        """Both arms share the design prompt, so stored runs can go stale."""
        out = _pilot(tmp_path, produced_files=tuple(ARTIFACT_FILES))
        report(out, produced=set(ARTIFACT_FILES))
        printed = capsys.readouterr().out
        assert "BOTH arms" in printed
        assert "needs nothing" not in printed
