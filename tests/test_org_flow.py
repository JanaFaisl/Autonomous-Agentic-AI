"""Tests for condition CREWAI: a Flow orchestrating hierarchical crews.

The parts worth testing here are the ones that are new and could silently do
the wrong thing: splitting the six tasks across several crews, handing an
earlier crew's artifact to a later one, carrying the gate's required fixes
into a repair, and assembling a result from a run that died partway. The
framework's own behaviour is not retested.

Building real CrewAI Agents needs an API key in the environment, so the tests
that construct a crew set a dummy one -- nothing here makes a request.
"""
import os

import pytest

from agents import org_flow
from agents.crew_pipeline import STEP_KEYS, UnifiedCrewPipeline

DUMMY_KEY = "sk-ant-test" + "x" * 80


@pytest.fixture
def anthropic_env(monkeypatch):
    """A key that is well-formed enough for get_llm, and never used."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", DUMMY_KEY)
    for name in [k for k in os.environ if k.startswith("MODEL_")]:
        monkeypatch.setenv(name, "")
    return DUMMY_KEY


# ---------------------------------------------------------------------------
# The crew split
# ---------------------------------------------------------------------------

class TestCrewSplit:

    def test_the_three_crews_cover_every_artifact_exactly_once(self):
        """No artifact is produced twice, and none is left to no crew."""
        owned = org_flow.SPEC_KEYS + org_flow.REVIEW_KEYS + org_flow.HANDOVER_KEYS
        assert sorted(owned) == sorted(STEP_KEYS)
        assert len(owned) == len(set(owned))

    def test_the_handover_comes_after_the_gate(self):
        """support_package must not be written before the verdict exists.

        In every other arm it is, so it documents artifacts a repair may then
        have changed. Here it is the last crew, which is the whole reason the
        split is three crews and not two.
        """
        assert org_flow.HANDOVER_KEYS == ["support_package"]
        assert "support_package" not in org_flow.REVIEW_KEYS
        assert "quality_report" in org_flow.REVIEW_KEYS


class TestSubsetting:
    """`keys` and `seed` on UnifiedCrewPipeline, which the Flow depends on."""

    def test_a_subset_builds_only_its_own_tasks(self, anthropic_env):
        crew = UnifiedCrewPipeline(anthropic_env, full=True,
                                   keys=["requirements", "design"])
        if not crew.crew:
            pytest.skip("CrewAI could not build a crew in this environment")
        assert sorted(crew.tasks) == ["design", "requirements"]
        assert sorted(crew.agents) == ["design", "requirements"]

    def test_the_default_is_still_every_task(self, anthropic_env):
        """The single-kickoff arms must be untouched by the new parameters."""
        crew = UnifiedCrewPipeline(anthropic_env, full=True)
        if not crew.crew:
            pytest.skip("CrewAI could not build a crew in this environment")
        assert crew.keys == list(STEP_KEYS)
        assert crew._task_order == list(STEP_KEYS)

    def test_a_dependency_outside_the_crew_arrives_as_text(self, anthropic_env):
        """The seeded artifact must reach the prompt.

        A dependency inside the crew travels through CrewAI's `context`; one
        owned by an earlier crew cannot, because its Task object belongs to a
        kickoff that has finished. If the seed did not reach the description,
        the later crew would be working blind and nothing would say so.
        """
        seed = {"requirements": {"project_name": "SEEDED-MARKER"}}
        crew = UnifiedCrewPipeline(anthropic_env, full=True,
                                   keys=["database_schema"], seed=seed)
        if not crew.crew:
            pytest.skip("CrewAI could not build a crew in this environment")
        description = crew.tasks["database_schema"].description
        assert "SEEDED-MARKER" in description
        # and it is labelled as given, not as something to produce
        assert "requirements" in description
        # a dependency that is absent from both tasks and seed adds nothing
        assert crew.tasks["database_schema"].context == []

    def test_an_in_crew_dependency_still_uses_context(self, anthropic_env):
        crew = UnifiedCrewPipeline(anthropic_env, full=True,
                                   keys=["requirements", "database_schema"])
        if not crew.crew:
            pytest.skip("CrewAI could not build a crew in this environment")
        context = crew.tasks["database_schema"].context
        assert context and context[0] is crew.tasks["requirements"]

    def test_required_fixes_reach_the_repaired_task(self, anthropic_env):
        """A crew re-running one artifact has to be told what was wrong."""
        crew = UnifiedCrewPipeline(
            anthropic_env, full=True, keys=["design"],
            seed={"requirements": {"project_name": "p"}},
            extra_instruction="- design: add a confirmation screen")
        if not crew.crew:
            pytest.skip("CrewAI could not build a crew in this environment")
        description = crew.tasks["design"].description
        assert "Required fixes" in description
        assert "add a confirmation screen" in description


# ---------------------------------------------------------------------------
# Result assembly
# ---------------------------------------------------------------------------

class _State:
    """The fields of OrgFlowState that _finish reads."""

    def __init__(self, **kw):
        self.artifacts = kw.get("artifacts", {})
        self.latency_s = kw.get("latency_s", {})
        self.errors = kw.get("errors", {})
        self.kickoffs = kw.get("kickoffs", [])
        self.cycle = kw.get("cycle", 0)
        self.gate = kw.get("gate", "")
        self.repaired = kw.get("repaired", {})
        self.history = kw.get("history", [])
        self.refused_reports = kw.get("refused_reports", [])


class TestResultAssembly:

    def test_a_complete_run_reports_no_error(self):
        pipeline = org_flow.OrgFlowPipeline("k", memory=False)
        state = _State(artifacts={k: {"ok": True} for k in STEP_KEYS},
                       kickoffs=["a", "b", "c"], gate="PASS")
        out = pipeline._finish(state, 0.0, None)
        assert "error" not in out
        assert out["crews"]["kickoffs"] == ["a", "b", "c"]
        assert out["crews"]["gate"] == "PASS"

    def test_a_partial_run_keeps_what_it_produced(self):
        """A crew that died must not throw away the artifacts already paid for."""
        pipeline = org_flow.OrgFlowPipeline("k", memory=False)
        state = _State(artifacts={"requirements": {"ok": True}},
                       errors={"design": "timed out"})
        out = pipeline._finish(state, 0.0, None)
        assert out["artifacts"] == {"requirements": {"ok": True}}
        assert "error" in out
        assert "design: timed out" in out["error"]

    def test_a_crashed_run_still_returns_its_state(self):
        pipeline = org_flow.OrgFlowPipeline("k", memory=False)
        state = _State(artifacts={"requirements": {"ok": True}},
                       kickoffs=["spec"])
        out = pipeline._finish(state, 0.0, "RuntimeError: boom")
        assert out["error"] == "RuntimeError: boom"
        assert out["artifacts"] == {"requirements": {"ok": True}}
        assert out["crews"]["kickoffs"] == ["spec"]

    def test_a_missing_state_does_not_raise(self):
        """kickoff() can fail before the state object exists."""
        pipeline = org_flow.OrgFlowPipeline("k", memory=False)
        out = pipeline._finish(None, 0.0, "ValueError: early")
        assert out["artifacts"] == {}
        assert out["error"] == "ValueError: early"


class TestAccounting:

    def test_a_repaired_artifact_accumulates_cost(self):
        """The repair's price must not overwrite the first attempt's.

        The cycle exists to be measured; if the second pass replaced the first
        in the record, the cost of repairing would disappear from the very
        figure meant to show it.
        """
        pipeline = org_flow.OrgFlowPipeline("k", memory=False)
        pipeline._mark(["design"], {"usage_per_task": {
            "design": {"input_tokens": 100, "output_tokens": 10}}})
        pipeline._mark(["design"], {"usage_per_task": {
            "design": {"input_tokens": 300, "output_tokens": 30}}})
        assert pipeline._per_task["design"] == {"input_tokens": 400,
                                               "output_tokens": 40}

    def test_a_crew_without_per_task_figures_is_named_as_a_crew(self):
        """No pretending to a precision we do not have."""
        counter = {"n": 0}

        def probe():
            counter["n"] += 1
            return {"input_tokens": 500 * counter["n"]}

        pipeline = org_flow.OrgFlowPipeline("k", memory=False, usage_at=probe)
        pipeline._mark(["cycle_plan", "quality_report"], {})
        assert "crew:cycle_plan+quality_report" in pipeline._per_task

    def test_accounting_failure_never_fails_a_run(self):
        def probe():
            raise RuntimeError("probe down")

        pipeline = org_flow.OrgFlowPipeline("k", memory=False, usage_at=probe)
        pipeline._mark(["design"], {})          # must not raise
        assert pipeline._per_task == {}


class TestMemoryIsolation:

    def test_each_run_gets_its_own_store_and_cleans_up(self):
        """One store per run, shared by its crews, gone afterwards.

        Shared, because a fresh pipeline per kickoff would mint a fresh store
        per kickoff and the crews could not remember each other. Per run,
        because repeats in a sweep have to stay independent.
        """
        a = org_flow.OrgFlowPipeline("k", memory=True)
        b = org_flow.OrgFlowPipeline("k", memory=True)
        assert a.memory_dir and b.memory_dir
        assert a.memory_dir != b.memory_dir
        assert os.path.isdir(a.memory_dir)
        directory = a.memory_dir
        a._cleanup()
        assert not os.path.exists(directory)
        b._cleanup()

    def test_a_caller_supplied_store_is_kept(self, tmp_path):
        """For an experiment deliberately measuring accumulation across runs."""
        given = str(tmp_path / "store")
        pipeline = org_flow.OrgFlowPipeline("k", memory=True, memory_dir=given)
        assert pipeline.memory_dir == given
        pipeline._cleanup()
        assert pipeline.memory_dir == given      # not ours to delete

    def test_memory_off_means_no_store(self):
        pipeline = org_flow.OrgFlowPipeline("k", memory=False)
        assert pipeline.memory_dir is None


class TestDeadline:

    def test_the_run_deadline_is_checked_not_signalled(self):
        """A second SIGALRM would cancel the per-crew one, so this is a clock."""
        pipeline = org_flow.OrgFlowPipeline("k", memory=False)
        assert pipeline._out_of_time() is False      # no deadline set yet
        pipeline._deadline = 1.0                     # long past
        assert pipeline._out_of_time() is True

    def test_a_kickoff_past_the_deadline_is_skipped_not_attempted(self):
        pipeline = org_flow.OrgFlowPipeline("k", memory=False)
        pipeline._deadline = 1.0
        state = _State()
        result = pipeline._kickoff(state, ["design"])
        assert result.get("error") == "out of time"
        assert state.kickoffs == []
        assert "run wall clock reached" in state.errors.get("_run", "")
        assert "out of time" in " ".join(state.history)


class TestRepairIsOneKickoff:
    """A repair pass rewrites and re-reviews in one crew, not two.

    Two kickoffs meant two managers for one decision. With the repair budget
    at one pass that makes the worst case four kickoffs rather than five, and
    nothing is given up: `keys` is ordered by STEP_KEYS, so the target is
    produced before the reviewer reads it.
    """

    def test_the_target_is_always_built_before_the_reviewer(self, anthropic_env):
        for target in ["requirements", "database_schema", "design", "cycle_plan"]:
            crew = UnifiedCrewPipeline(anthropic_env, full=True,
                                       keys=[target, "quality_report"])
            if not crew.crew:
                pytest.skip("CrewAI could not build a crew in this environment")
            assert crew._task_order == [target, "quality_report"], target

    def test_the_reviewer_reads_the_rewrite_through_context(self, anthropic_env):
        """Not through a seed: the fresh version must be the one reviewed."""
        crew = UnifiedCrewPipeline(
            anthropic_env, full=True, keys=["design", "quality_report"],
            seed={"requirements": {"project_name": "p"},
                  "design": {"design_overview": "THE STALE ONE"}})
        if not crew.crew:
            pytest.skip("CrewAI could not build a crew in this environment")
        context = crew.tasks["quality_report"].context
        assert crew.tasks["design"] in context
        # the stale design must not also be pasted into the reviewer's prompt
        assert "THE STALE ONE" not in crew.tasks["quality_report"].description

    def test_the_fixes_do_not_reach_the_reviewer(self, anthropic_env):
        """Or its second verdict would be reached differently from its first."""
        crew = UnifiedCrewPipeline(
            anthropic_env, full=True, keys=["design", "quality_report"],
            seed={"requirements": {"project_name": "p"}},
            extra_instruction="- add a confirmation screen",
            instruction_for="design")
        if not crew.crew:
            pytest.skip("CrewAI could not build a crew in this environment")
        assert "add a confirmation screen" in crew.tasks["design"].description
        assert "Required fixes" not in crew.tasks["quality_report"].description

    def test_without_instruction_for_every_task_gets_it(self, anthropic_env):
        """The single-task repair case, unchanged."""
        crew = UnifiedCrewPipeline(
            anthropic_env, full=True, keys=["design"],
            seed={"requirements": {"project_name": "p"}},
            extra_instruction="- a fix")
        if not crew.crew:
            pytest.skip("CrewAI could not build a crew in this environment")
        assert "Required fixes" in crew.tasks["design"].description


class TestRepairTargeting:
    """Where a repair aims.

    The first real CREWAI run is the reason this exists. The gate returned
    three required fixes -- all of them schema changes -- and the inherited
    targeting, which counts how often each artifact's NAME appears in the
    report, read "design" six times against "database" once and sent the
    repair to the design. The gate refused again, and a sweep run that way
    would have produced ten observations reading "the repair cycle does not
    help" when what they showed was "aiming by word-count does not work".
    """

    # The real fixes from that run, kept verbatim: a regression here is a
    # regression against evidence rather than against a guess.
    PILOT_REPORT = {
        "artifact_reviewed": ["Requirements", "Design", "Database"],
        "required_fixes": [
            "Make orders.user_id nullable with ON DELETE SET NULL (or document "
            "an equivalent anonymisation approach) so the 30-day purge in the "
            "design works.",
            "Either remove the promo code input and favorite hearts from the "
            "design, or add schema support for them (promo_codes with a "
            "discount on orders, and a favorites table).",
            "Add driver location storage (for example latitude, longitude and "
            "location_updated_at on deliveries) or change the tracking map to "
            "show only the destination.",
        ],
        "issues": [{"severity": "medium", "item": "design", "message": "m"}],
    }
    ARTIFACTS = {
        "database_schema": {"tables": [
            {"name": "orders", "columns": [{"name": "user_id"}]},
            {"name": "deliveries", "columns": [{"name": "latitude"},
                                               {"name": "longitude"}]},
        ]},
        "design": {"screens": [{"name": "Tracking map", "key_components": [
            {"name": "promo code input"}]}]},
        "cycle_plan": {"tasks": [{"title": "Build checkout"}]},
    }

    def test_it_aims_at_the_schema_the_fixes_actually_name(self):
        from agents.org_flow import targets_of
        assert targets_of(self.PILOT_REPORT, self.ARTIFACTS) == [
            "database_schema", "design"]

    def test_the_old_word_count_got_this_wrong(self):
        """Kept as a record of what changed and why."""
        from agents.flow_pipeline import FlowCyclesPipeline
        assert FlowCyclesPipeline._target_of(self.PILOT_REPORT) == "design"

    def test_a_concrete_name_outweighs_prose(self):
        """A fix naming a real table is a schema fix however it is worded."""
        from agents.org_flow import targets_of
        report = {"required_fixes": [
            "The design, the design, the design: add a column to orders"]}
        assert "database_schema" in targets_of(report, self.ARTIFACTS)

    def test_requirements_is_never_a_repair_target(self):
        """Rewriting the specification mid-run changes what is being built."""
        from agents.org_flow import REPAIRABLE, targets_of
        assert "requirements" not in REPAIRABLE
        report = {"required_fixes": [
            "The requirements are incomplete: add acceptance criteria to "
            "every feature and define the user roles."]}
        assert "requirements" not in targets_of(report, self.ARTIFACTS)

    def test_a_report_naming_nothing_actionable_is_not_repaired(self):
        """Better to finish than to regenerate something at random."""
        from agents.org_flow import targets_of
        assert targets_of({"required_fixes": []}, self.ARTIFACTS) == []
        assert targets_of({"required_fixes": ["Looks fine overall."]},
                          self.ARTIFACTS) == []
        assert targets_of(None, self.ARTIFACTS) == []
        assert targets_of("not a dict", self.ARTIFACTS) == []

    def test_it_falls_back_to_the_issue_text(self):
        """A report with issues but no required_fixes still says what is wrong."""
        from agents.org_flow import targets_of
        report = {"issues": [{"severity": "high", "item": "schema",
                              "message": "orders needs an index"}]}
        assert "database_schema" in targets_of(report, self.ARTIFACTS)

    def test_the_number_of_targets_is_bounded(self):
        """A bounded cycle that regenerates everything is not bounded."""
        from agents.org_flow import MAX_REPAIR_TARGETS, targets_of
        report = {"required_fixes": [
            "add a column to orders", "change the Tracking map screen",
            "re-estimate Build checkout and add a risk"]}
        got = targets_of(report, self.ARTIFACTS)
        assert len(got) <= MAX_REPAIR_TARGETS

    def test_targets_come_back_in_pipeline_order(self):
        """So an artifact is rebuilt before anything downstream reads it."""
        from agents.org_flow import targets_of
        from agents.crew_pipeline import STEP_KEYS
        got = targets_of(self.PILOT_REPORT, self.ARTIFACTS)
        assert got == [k for k in STEP_KEYS if k in set(got)]

    def test_short_names_do_not_match_prose(self):
        """A two-letter column would otherwise match almost any sentence."""
        from agents.org_flow import _vocabulary
        vocabulary = _vocabulary({"database_schema": {"tables": [
            {"name": "ab", "columns": [{"name": "id"}, {"name": "status"}]}]}})
        assert "ab" not in vocabulary["database_schema"]
        assert "id" not in vocabulary["database_schema"]
        assert "status" in vocabulary["database_schema"]

    def test_a_missing_artifact_does_not_raise(self):
        """The gate can fail before the design exists."""
        from agents.org_flow import targets_of
        assert targets_of(self.PILOT_REPORT, {}) != []       # words still fire
        assert targets_of(self.PILOT_REPORT, {"design": None}) != []


class TestTheInstructionReachesEveryTarget:

    def test_several_targets_each_get_the_fixes(self, anthropic_env):
        crew = UnifiedCrewPipeline(
            anthropic_env, full=True,
            keys=["database_schema", "design", "quality_report"],
            seed={"requirements": {"project_name": "p"}},
            extra_instruction="- add a promo_codes table",
            instruction_for=["database_schema", "design"])
        if not crew.crew:
            pytest.skip("CrewAI could not build a crew in this environment")
        assert "promo_codes" in crew.tasks["database_schema"].description
        assert "promo_codes" in crew.tasks["design"].description
        # and the reviewer is still excluded, or its second verdict would be
        # reached differently from its first
        assert "Required fixes" not in crew.tasks["quality_report"].description


# ---------------------------------------------------------------------------
# The gate's verdict
# ---------------------------------------------------------------------------

class TestTheGateVerdict:
    """What counts as a refusal, and why it keys on `required_fixes`.

    These tests exist because the rule was changed and the change was wrong.
    The first measured sweep refused four of five runs, every one of them with
    an all-true checklist and nothing rated above Medium, so the rule was
    briefly rewritten to key on the checklist and High-severity issues
    instead. A measured run then passed a project whose reviewer had found
    three genuine cross-artifact contradictions, and `core/prompts.py` says
    why: a mismatch between artifacts is REQUIRED to be Medium, and the
    checklist cannot be false unless a High issue already exists. The reports
    below are kept verbatim from those runs.
    """

    # project_1, under the rule that passed it. Three Medium issues, three
    # required fixes naming real defects, every checklist item true.
    REFUSED_AND_SHOULD_BE = {
        "artifact_reviewed": ["Requirements", "Design", "Database"],
        "checklist": {"requirements_complete": True, "design_consistent": True,
                      "db_matches_requirements": True, "nfr_defined": True},
        "issues": [
            {"severity": "Medium", "item": "Guest browsing vs carts schema",
             "message": "The design lets guests use Quick Add, but "
                        "carts.user_id is NOT NULL."},
            {"severity": "Medium", "item": "Wishlist heart and Popular sort",
             "message": "The design has a heart save action and a Popular "
                        "sort, but the schema has no favorites table."},
            {"severity": "Medium", "item": "Checkout step indicator",
             "message": "Checkout is described as one screen but the header "
                        "shows 'Step 2 of 3'."},
        ],
        "required_fixes": [
            "Define guest cart behavior: keep it client-side and merge on "
            "login, or allow a nullable user_id on carts.",
            "Either add a favorites table and a popularity field, or remove "
            "the heart-save action and the 'Popular' sort from the design.",
            "Align the Checkout header progress text with the single-screen "
            "checkout description.",
        ],
        "recommendations": ["Store the privacy settings explicitly."],
    }

    # project_5, the one run of the sweep that was genuinely clean: its three
    # remarks are nice-to-haves, which the prompt sends to `recommendations`.
    GENUINELY_CLEAN = {
        "artifact_reviewed": ["Requirements", "Design", "Database"],
        "checklist": {"requirements_complete": True, "design_consistent": True,
                      "db_matches_requirements": True, "nfr_defined": True},
        "issues": [],
        "required_fixes": [],
        "recommendations": [
            "Store the Adjust Stock reason in a defined way.",
            "Show or hide actions by user role in the UI.",
            "Add a short plan for the daily backup and restore test.",
        ],
    }

    def test_medium_mismatches_are_refused(self):
        """The class of defect the gate exists to catch is rated Medium."""
        assert org_flow.gate_of(self.REFUSED_AND_SHOULD_BE) == "FAIL"

    def test_a_clean_run_passes(self):
        assert org_flow.gate_of(self.GENUINELY_CLEAN) == "PASS"

    def test_a_gate_keyed_on_severity_alone_would_pass_real_defects(self):
        """Kept as the record of what was tried and why it was reverted.

        Neither signal a severity-keyed gate can read is present in a report
        that names three real contradictions, so such a gate cannot tell this
        report from a clean one.
        """
        report = self.REFUSED_AND_SHOULD_BE
        assert all(v is True for v in report["checklist"].values())
        assert not [i for i in report["issues"]
                    if str(i["severity"]).upper() in ("HIGH", "CRITICAL")]

    def test_a_high_issue_refuses_even_with_no_fixes_listed(self):
        report = dict(self.GENUINELY_CLEAN,
                      issues=[{"severity": "High", "item": "db",
                               "message": "orders has no primary key"}])
        assert org_flow.gate_of(report) == "FAIL"

    def test_an_explicit_verdict_is_honoured(self):
        report = dict(self.GENUINELY_CLEAN, gate_decision="FAIL")
        assert org_flow.gate_of(report) == "FAIL"

    def test_a_missing_report_is_not_evidence_of_a_defect(self):
        assert org_flow.gate_of(None) == "UNKNOWN"
        assert org_flow.gate_of("not a dict") == "UNKNOWN"

    def test_the_arm_shares_one_rule_rather_than_keeping_its_own(self):
        """Two copies would drift, and the two arms' verdicts must compare."""
        from agents.flow_pipeline import FlowCyclesPipeline
        for report in (self.REFUSED_AND_SHOULD_BE, self.GENUINELY_CLEAN):
            assert (org_flow.gate_of(report)
                    == FlowCyclesPipeline._gate_of(report))


class TestTheRepairBudget:

    def test_it_allows_a_second_attempt(self):
        """One pass left four of five runs stopping on the ceiling itself."""
        assert org_flow.MAX_REPAIR_CYCLES == 2

    def test_a_refused_report_is_kept_for_each_pass_the_budget_allows(self):
        from evaluation.pipeline_runner import OPTIONAL_ARTIFACT_FILES
        for cycle in range(org_flow.MAX_REPAIR_CYCLES):
            assert f"quality_report_cycle{cycle}" in OPTIONAL_ARTIFACT_FILES


# ---------------------------------------------------------------------------
# What the repair was aimed at
# ---------------------------------------------------------------------------

class TestThePreRepairReportSurvives:
    """A FAIL after repair is unreadable without the verdict it replaced.

    `state.artifacts` keeps one version per artifact, so the re-review
    overwrites the complaint that caused the repair. The run then records what
    the gate objected to afterwards and nothing about what it objected to
    before -- and "the repair did not help" cannot be told apart from "the
    repair worked and a fresh review found something else".
    """

    def test_each_refusal_is_carried_out_with_the_artifacts(self):
        pipeline = org_flow.OrgFlowPipeline("k", memory=False)
        state = _State(artifacts={k: {"ok": True} for k in STEP_KEYS},
                       refused_reports=[{"required_fixes": ["add a table"]},
                                        {"required_fixes": ["add a screen"]}],
                       cycle=2, gate="FAIL")
        out = pipeline._finish(state, 0.0, None)
        assert out["artifacts"]["quality_report_cycle0"] == {
            "required_fixes": ["add a table"]}
        assert out["artifacts"]["quality_report_cycle1"] == {
            "required_fixes": ["add a screen"]}
        assert "error" not in out

    def test_an_empty_verdict_is_not_written(self):
        """A refusal with no report behind it would be a misleading file."""
        pipeline = org_flow.OrgFlowPipeline("k", memory=False)
        state = _State(artifacts={k: {"ok": True} for k in STEP_KEYS},
                       refused_reports=[{}], cycle=1, gate="FAIL")
        out = pipeline._finish(state, 0.0, None)
        assert "quality_report_cycle0" not in out["artifacts"]

    def test_a_run_that_never_repaired_carries_no_such_key(self):
        pipeline = org_flow.OrgFlowPipeline("k", memory=False)
        state = _State(artifacts={k: {"ok": True} for k in STEP_KEYS},
                       gate="PASS")
        out = pipeline._finish(state, 0.0, None)
        assert "quality_report_cycle0" not in out["artifacts"]

    def test_it_is_optional_so_it_cannot_change_the_completion_rate(self):
        """PCR keys off ARTIFACT_FILES; a run with no repair must still count."""
        from evaluation.pipeline_runner import (ARTIFACT_FILES,
                                                OPTIONAL_ARTIFACT_FILES)
        assert "quality_report_cycle0" in OPTIONAL_ARTIFACT_FILES
        assert "quality_report_cycle0" not in ARTIFACT_FILES

    def test_it_is_written_beside_the_final_report(self, tmp_path):
        from evaluation.pipeline_runner import PipelineResult
        result = PipelineResult(condition="CREWAI/run_t", project_id=9,
                                domain="d", complexity="Low", user_input="u")
        result.artifacts = {"quality_report": {"issues": []},
                            "quality_report_cycle0": {"issues": ["before"]}}
        out = result.save(tmp_path)
        assert (out / "quality_report.json").is_file()
        assert (out / "quality_report_cycle0.json").is_file()

