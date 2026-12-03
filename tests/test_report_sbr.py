"""The Scaffold Build Rate must come from the directory the report was asked about.

Two defects motivated these tests, and both had already reached a stored
artifact: `results_summary_runs_three_way.json` claimed
`generated_from: evaluation/runs_three_way` while its B0 scaffold rate had been
read from `evaluation/runs/B0` -- a different dataset with the same condition
name -- and conditions whose reports lived only under the requested directory
came out `null`. The second defect took `sbr_paths[0]`, so with `--repeats 2`
the second repeat was dropped without a word.

A figure attributed to a dataset that did not produce it is worse than a
missing figure, which is why these are tests and not a comment.
"""
from __future__ import annotations

import json

from evaluation.report import collect_sbr, summary_dict


def _write(path, passed, total, **extra):
    path.parent.mkdir(parents=True, exist_ok=True)
    report = {"passed": passed, "total": total,
              "sbr_percent": round(100.0 * passed / total, 1) if total else 0.0}
    report.update(extra)
    path.write_text(json.dumps(report))


def test_reads_the_directory_it_was_given_not_the_default(tmp_path):
    asked = tmp_path / "runs_three_way"
    other = tmp_path / "runs"
    _write(asked / "CREW" / "run_1" / "sbr_report.json", 5, 5)
    _write(other / "CREW" / "run_1" / "sbr_report.json", 1, 5)

    sbr = collect_sbr("CREW", asked)
    assert (sbr["passed"], sbr["total"]) == (5, 5)
    assert collect_sbr("CREW", other)["passed"] == 1


def test_a_condition_present_only_in_the_requested_directory_is_found(tmp_path):
    """The old code looked elsewhere and returned None for a report that exists."""
    asked = tmp_path / "runs_three_way"
    _write(asked / "NOCREW" / "run_1" / "sbr_report.json", 5, 5)
    (tmp_path / "runs").mkdir()
    assert collect_sbr("NOCREW", asked) is not None


def test_repeats_are_summed_not_truncated_to_the_first(tmp_path):
    runs = tmp_path / "runs_x"
    _write(runs / "B0" / "run_1" / "sbr_report.json", 5, 5)
    _write(runs / "B0" / "run_2" / "sbr_report.json", 4, 4)

    sbr = collect_sbr("B0", runs)
    assert (sbr["passed"], sbr["total"], sbr["n_reports"]) == (9, 9, 2)
    assert {r["run"] for r in sbr["reports"]} == {"run_1", "run_2"}
    assert sbr["sbr_percent"] == 100.0


def test_a_rate_is_n_weighted_across_repeats(tmp_path):
    runs = tmp_path / "runs_x"
    _write(runs / "CREW" / "run_1" / "sbr_report.json", 1, 5)
    _write(runs / "CREW" / "run_2" / "sbr_report.json", 5, 5)
    sbr = collect_sbr("CREW", runs)
    assert (sbr["passed"], sbr["total"]) == (6, 10)
    assert sbr["sbr_percent"] == 60.0


def test_one_partial_report_makes_the_aggregate_partial(tmp_path):
    """A mixed set must never be quotable as a full build rate."""
    runs = tmp_path / "runs_x"
    _write(runs / "CREW" / "run_1" / "sbr_report.json", 5, 5)
    _write(runs / "CREW" / "run_2" / "sbr_report.json", 5, 5, partial=True,
           stages_verified=["backend"])
    sbr = collect_sbr("CREW", runs)
    assert sbr["partial"] is True
    assert sbr["stages_verified"] == ["backend"]


def test_failure_causes_and_exclusions_are_added_up(tmp_path):
    runs = tmp_path / "runs_x"
    _write(runs / "CREW" / "run_1" / "sbr_report.json", 3, 5,
           failure_causes={"backend": 2}, excluded_environmental=1)
    _write(runs / "CREW" / "run_2" / "sbr_report.json", 4, 5,
           failure_causes={"backend": 1, "frontend": 1})
    sbr = collect_sbr("CREW", runs)
    assert sbr["failure_causes"] == {"backend": 3, "frontend": 1}
    assert sbr["excluded_environmental"] == 1


def test_no_reports_means_none(tmp_path):
    (tmp_path / "runs_x" / "CREW").mkdir(parents=True)
    assert collect_sbr("CREW", tmp_path / "runs_x") is None


def _minimal_condition(name="CREW"):
    row = {"project_id": 1, "domain": "d", "complexity": "Medium",
           "total_latency_s": 10.0}
    return {"condition": name, "n_complete": 1, "n_incomplete": 0,
            "totals": [10.0], "per_agent": {"requirements": [10.0]},
            "complete": [row], "fallbacks": 0, "tokens": None,
            "token_source": "usage_probe"}


def test_summary_dict_attributes_the_rate_to_the_directory_it_names(tmp_path):
    """`generated_from` and `scaffold_build_rate` must describe the same data."""
    asked = tmp_path / "runs_three_way"
    other = tmp_path / "runs"
    _write(asked / "CREW" / "run_1" / "sbr_report.json", 5, 5)
    _write(other / "CREW" / "run_1" / "sbr_report.json", 1, 5)

    out = summary_dict([_minimal_condition("CREW")], asked)
    assert out["generated_from"] == str(asked)
    rate = out["conditions"]["CREW"]["scaffold_build_rate"]
    assert (rate["passed"], rate["total"]) == (5, 5)
    assert rate["n_reports"] == 1
    assert rate["reports"][0]["run"] == "run_1"


def test_a_malformed_report_is_skipped_not_fatal(tmp_path):
    runs = tmp_path / "runs_x"
    _write(runs / "CREW" / "run_1" / "sbr_report.json", 3, 5)
    bad = runs / "CREW" / "run_2" / "sbr_report.json"
    bad.parent.mkdir(parents=True)
    bad.write_text('{"passed": 2, "tot')          # truncated mid-write
    sbr = collect_sbr("CREW", runs)
    assert (sbr["passed"], sbr["total"], sbr["n_reports"]) == (3, 5, 1)


def test_only_malformed_reports_means_none(tmp_path):
    runs = tmp_path / "runs_x"
    bad = runs / "CREW" / "run_1" / "sbr_report.json"
    bad.parent.mkdir(parents=True)
    bad.write_text("not json")
    assert collect_sbr("CREW", runs) is None


def test_a_zero_total_report_gives_zero_percent_without_dividing(tmp_path):
    runs = tmp_path / "runs_x"
    _write(runs / "CREW" / "run_1" / "sbr_report.json", 0, 0)
    sbr = collect_sbr("CREW", runs)
    assert (sbr["passed"], sbr["total"], sbr["sbr_percent"]) == (0, 0, 0.0)
    assert sbr["n_reports"] == 1


def test_a_zero_total_report_does_not_dilute_a_real_one(tmp_path):
    runs = tmp_path / "runs_x"
    _write(runs / "CREW" / "run_1" / "sbr_report.json", 0, 0)
    _write(runs / "CREW" / "run_2" / "sbr_report.json", 4, 5)
    assert collect_sbr("CREW", runs)["sbr_percent"] == 80.0


def test_null_optional_fields_are_tolerated(tmp_path):
    runs = tmp_path / "runs_x"
    _write(runs / "CREW" / "run_1" / "sbr_report.json", 1, 3,
           failure_causes=None, stages_verified=None, excluded_environmental=None)
    sbr = collect_sbr("CREW", runs)
    assert sbr["failure_causes"] == {} and sbr["excluded_environmental"] == 0
