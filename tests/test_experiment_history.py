"""Tests for reading the harness's runs back off disk.

Written against a temporary directory shaped like `evaluation/`, so they
exercise the path parsing and the three shapes of `metrics.json` the harness
has written over its life without depending on which runs happen to be stored
on this machine today.
"""
import json

import pytest

from ui.experiment_history import (error_messages, group, hours, overview,
                                   read_run, runs, usage_of)


def _write(root, relative, payload):
    path = root / relative / "metrics.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload))
    return path


def _metrics(**over):
    base = {"completed": True, "project_id": 3, "domain": "Healthcare",
            "complexity": "High", "language": "en", "total_latency_s": 120.0,
            "errors": {}, "fallbacks": {}}
    base.update(over)
    return base


@pytest.fixture
def root(tmp_path):
    return tmp_path


class TestPathParsing:
    """The layout is not one fixed depth, and the parsing has to follow."""

    def test_experiment_arm_run(self, root):
        path = _write(root, "runs_three_way/CREW/run_1/project_3", _metrics())
        got = read_run(path, root)
        assert (got["experiment"], got["arm"], got["run"]) == \
            ("runs_three_way", "CREW", "run_1")
        assert got["project"] == 3

    def test_an_extra_level_belongs_to_the_experiment(self, root):
        """`runs_lang/ar/B2/run_1` is one experiment, not an arm called ar."""
        path = _write(root, "runs_lang/ar/B2/run_2/project_5", _metrics())
        got = read_run(path, root)
        assert (got["experiment"], got["arm"], got["run"]) == \
            ("runs_lang/ar", "B2", "run_2")
        assert got["project"] == 5

    def test_a_parked_run_has_no_arm_and_is_still_a_run(self, root):
        path = _write(root, "_parked/project_2", _metrics(project_id=2))
        got = read_run(path, root)
        assert got["experiment"] == "_parked"
        assert got["arm"] == "" and got["run"] == ""
        assert got["project"] == 2

    def test_the_project_comes_from_the_directory_not_the_file(self, root):
        """The directory is where the harness actually put the run."""
        path = _write(root, "runs_x/A/run_1/project_4",
                      _metrics(project_id=99))
        assert read_run(path, root)["project"] == 4


class TestUsage:

    def test_tokens_are_summed_over_the_tasks(self):
        got = usage_of({"usage_per_task": {
            "requirements": {"calls": 3, "input_tokens": 100,
                             "output_tokens": 10,
                             "cache_creation_input_tokens": 5,
                             "cache_read_input_tokens": 1},
            "design": {"calls": 2, "input_tokens": 200, "output_tokens": 20},
        }})
        assert got["calls"] == 5
        assert got["input_tokens"] == 300
        assert got["output_tokens"] == 30
        assert got["cache_creation_input_tokens"] == 5

    def test_a_run_from_before_token_accounting_is_unknown_not_zero(self):
        """Two of the three stored metrics shapes have no usage at all."""
        assert usage_of({}) is None
        assert usage_of({"usage_per_task": {}}) is None
        assert usage_of({"usage_per_task": "nonsense"}) is None

    def test_an_unmetered_run_reports_no_tokens_and_no_cost(self, root):
        path = _write(root, "runs_x/A/run_1/project_1",
                      _metrics(default_model="claude-opus-5-5"))
        got = read_run(path, root)
        assert got["metered"] is False
        assert got["tokens"] == 0 and got["cost_usd"] is None

    def test_a_metered_run_is_priced_from_its_own_model(self, root):
        path = _write(root, "runs_x/A/run_1/project_1", _metrics(
            default_model="claude-opus-5-5",
            usage_per_task={"design": {"calls": 1,
                                       "input_tokens": 1_000_000,
                                       "output_tokens": 100_000}}))
        got = read_run(path, root)
        assert got["metered"] is True
        assert got["tokens"] == 1_100_000
        assert got["cost_usd"] == pytest.approx(4.00 + 2.00)
        assert got["unpriced_model"] == ""

    def test_a_metered_run_on_a_model_off_the_card_names_it(self, root):
        """A retired model's rates are not known, and must not be invented."""
        path = _write(root, "runs_x/A/run_1/project_1", _metrics(
            default_model="claude-sonnet-4-5",
            usage_per_task={"design": {"calls": 1, "input_tokens": 500}}))
        got = read_run(path, root)
        assert got["metered"] is True
        assert got["tokens"] == 500
        assert got["cost_usd"] is None
        assert got["unpriced_model"] == "claude-sonnet-4-5"


class TestErrors:

    def test_errors_are_read_in_each_shape_the_harness_wrote(self):
        assert error_messages({"errors": {"design": "missing"}}) == \
            ["design: missing"]
        assert error_messages({"errors": ["boom"]}) == ["boom"]
        assert error_messages({"errors": "boom"}) == ["boom"]
        assert error_messages({"errors": {}}) == []
        assert error_messages({}) == []


class TestReadingTheTree:

    def test_only_run_directories_are_walked(self, root):
        _write(root, "runs_a/A/run_1/project_1", _metrics())
        _write(root, "_parked/project_1", _metrics())
        _write(root, "gold/project_1", _metrics())        # not a run directory
        (root / "builds").mkdir(exist_ok=True)
        found = runs(root)
        assert sorted({r["experiment"] for r in found}) == ["_parked", "runs_a"]

    def test_a_broken_metrics_file_is_one_missing_run_not_a_crash(self, root):
        _write(root, "runs_a/A/run_1/project_1", _metrics())
        bad = root / "runs_a/A/run_1/project_2"
        bad.mkdir(parents=True)
        (bad / "metrics.json").write_text("{not json")
        assert len(runs(root)) == 1

    def test_a_missing_evaluation_directory_is_no_runs(self, tmp_path):
        assert runs(tmp_path / "nothing here") == []


class TestGrouping:

    @pytest.fixture
    def three(self, root):
        _write(root, "runs_a/CREW/run_1/project_1",
               _metrics(total_latency_s=100.0, default_model="claude-opus-5-5",
                        usage_per_task={"d": {"calls": 1,
                                              "input_tokens": 1_000_000}}))
        _write(root, "runs_a/NOCREW/run_1/project_1",
               _metrics(total_latency_s=50.0))
        _write(root, "runs_b/CREW/run_1/project_2",
               _metrics(completed=False, total_latency_s=25.0,
                        errors={"design": "timed out"}))
        return runs(root)

    def test_the_last_run_reaches_the_group(self):
        """It was computed and dropped: the row never carried the timestamp.

        pyflakes found it as an assigned-but-unused local, which on this page
        meant the experiments table had no date in it at all.
        """
        rows = [{"experiment": "e", "arm": "", "run": "", "project": 1,
                 "model": "", "completed": True, "latency_s": 1.0,
                 "metered": False, "calls": 0, "tokens": 0, "cost_usd": None,
                 "errors": [], "when": when}
                for when in ("2026-01-02 10:00", "2026-11-30 14:42",
                             "2026-06-01 09:00")]
        assert group(rows, "experiment")["e"]["last_run"] == "2026-11-30 14:42"

    def test_a_run_whose_file_has_no_timestamp_does_not_win(self):
        rows = [{"experiment": "e", "arm": "", "run": "", "project": 1,
                 "model": "", "completed": True, "latency_s": 0.0,
                 "metered": False, "calls": 0, "tokens": 0, "cost_usd": None,
                 "errors": [], "when": w} for w in ("", "2026-03-03 03:03")]
        assert group(rows, "experiment")["e"]["last_run"] == "2026-03-03 03:03"

    def test_by_experiment(self, three):
        got = group(three, "experiment")
        assert got["runs_a"]["runs"] == 2
        assert got["runs_a"]["completed"] == 2
        assert got["runs_a"]["latency_s"] == 150.0
        assert got["runs_a"]["arms"] == ["CREW", "NOCREW"]
        assert got["runs_b"]["errors"] == 1

    def test_by_arm_crosses_experiments(self, three):
        got = group(three, "arm")
        assert got["CREW"]["runs"] == 2          # one from each experiment
        assert got["NOCREW"]["runs"] == 1

    def test_spend_covers_only_the_metered_runs(self, three):
        got = group(three, "experiment")
        assert got["runs_a"]["metered"] == 1
        assert got["runs_a"]["tokens"] == 1_000_000
        assert got["runs_a"]["cost_usd"] == pytest.approx(4.00)
        # nothing metered here, so no total rather than a zero
        assert got["runs_b"]["cost_usd"] is None

    def test_overview(self, three):
        got = overview(three)
        assert got["runs"] == 3
        assert got["experiments"] == 2
        assert got["completed"] == 2 and got["failed"] == 1
        assert got["projects"] == [1, 2]
        assert got["metered"] == 1
        assert got["latency_s"] == 175.0
        assert got["cost_usd"] == pytest.approx(4.00)

    def test_an_empty_sweep_summarises_to_zeroes(self):
        got = overview([])
        assert got["runs"] == 0 and got["cost_usd"] is None
        assert got["projects"] == []


class TestWallClock:

    def test_seconds_minutes_hours(self):
        assert hours(0) == "—"
        assert hours(45) == "45s"
        assert hours(125) == "2m 5s"
        assert hours(3725) == "62m 5s"
        assert hours(7325) == "2h 2m"

    def test_a_run_that_recorded_no_time_is_a_dash(self):
        assert hours(None) == "—"
