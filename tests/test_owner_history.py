"""Tests for the owner console's reading of the session store.

The page itself is Streamlit and untestable without a browser; everything that
decides *what* it shows lives in `ui.owner_history` and is tested here. Two of
these tests are not about summarising at all -- they hold the two claims the
console makes about privacy, which are claims about the file layout.
"""
import pathlib

from ui.owner_history import (PASSCODE_ENV, CHAT_KIND, corpus_summary,
                              failing_checks, feature_names, matches,
                              passcode_configured, passcode_ok, reached,
                              role_names, script_of, summarise_session,
                              table_count, transcript)


# ---------------------------------------------------------------------------
# The lock
# ---------------------------------------------------------------------------

class TestPasscode:

    def test_nothing_configured_means_nothing_matches(self, monkeypatch):
        """An unset passcode must not make every guess correct."""
        monkeypatch.delenv(PASSCODE_ENV, raising=False)
        assert passcode_configured() is False
        assert passcode_ok("") is False
        assert passcode_ok("anything") is False
        assert passcode_ok(None) is False

    def test_a_blank_passcode_counts_as_unset(self, monkeypatch):
        monkeypatch.setenv(PASSCODE_ENV, "   ")
        assert passcode_configured() is False
        assert passcode_ok("   ") is False

    def test_the_right_passcode_opens_it_and_others_do_not(self, monkeypatch):
        monkeypatch.setenv(PASSCODE_ENV, "s3kret")
        assert passcode_configured() is True
        assert passcode_ok("s3kret") is True
        assert passcode_ok("  s3kret  ") is True      # typed with a stray space
        assert passcode_ok("s3kreT") is False
        assert passcode_ok("") is False


# ---------------------------------------------------------------------------
# What a visitor asked for
# ---------------------------------------------------------------------------

class TestReadingRequirements:

    def test_features_are_read_under_any_of_the_keys_a_model_uses(self):
        req = {"features": [
            {"name": "Booking"},
            {"title": "Payments"},
            {"feature": "Reviews"},
            "Search",
            {"description": "no name at all"},
            42,
            {"name": "   "},
        ]}
        assert feature_names(req) == ["Booking", "Payments", "Reviews", "Search"]

    def test_no_requirements_is_no_features_not_a_crash(self):
        assert feature_names(None) == []
        assert feature_names({}) == []
        assert feature_names({"features": "not a list"}) == []

    def test_roles_are_read_the_same_way(self):
        assert role_names({"user_roles": [{"role": "Admin"}, "Buyer",
                                          {"name": "Seller"}, {}]}) == \
            ["Admin", "Buyer", "Seller"]

    def test_tables_are_counted_whichever_shape_the_schema_took(self):
        assert table_count({"database_schema": {"tables": [1, 2, 3]}}) == 3
        assert table_count({"database_schema": [1, 2]}) == 2
        assert table_count({"database_schema": {"users": {}, "orders": {}}}) == 2
        assert table_count({}) == 0
        assert table_count(None) == 0

    def test_the_language_of_the_request_is_visible_in_its_name(self):
        assert script_of("برنامج تصميم المنازل") == "ar"
        assert script_of("Home design app") == "en"
        assert script_of("") == ""
        assert script_of("12345") == ""


class TestHowFarItGot:

    def test_the_furthest_stage_wins_even_with_a_gap(self):
        """A session that skipped the plan still reached the review."""
        assert reached({"requirements": {"a": 1}, "quality_report": {"b": 2}}) \
            == "quality_report"

    def test_an_empty_payload_is_not_a_stage_reached(self):
        assert reached({"requirements": {}, "design": None}) == ""
        assert reached({}) == ""

    def test_failing_checks_are_the_false_ones(self):
        assert failing_checks({"checklist": {"a": True, "b": False, "c": False}}) \
            == ["b", "c"]
        assert failing_checks({"checklist": "not a dict"}) == []
        assert failing_checks(None) == []


class TestTranscript:

    def test_blank_and_malformed_messages_are_dropped(self):
        assert transcript({"messages": [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": ""},
            {"role": "user", "content": "   "},
            "not a dict",
            {"role": "assistant", "content": "hello"},
        ]}) == [{"role": "user", "content": "hi"},
                {"role": "assistant", "content": "hello"}]

    def test_an_unknown_role_is_the_visitor(self):
        assert transcript({"messages": [{"role": "system", "content": "x"}]}) \
            == [{"role": "user", "content": "x"}]

    def test_no_stored_chat_is_an_empty_transcript(self):
        assert transcript(None) == []
        assert transcript({}) == []


# ---------------------------------------------------------------------------
# One row, and the totals
# ---------------------------------------------------------------------------

def _session(sid="s1", count=3):
    return {"id": sid, "created_at": "2026-11-30 10:00:00",
            "updated_at": "2026-12-01 12:30:45", "artifact_count": count}


class TestSummariseSession:

    def test_a_session_that_went_all_the_way(self):
        artifacts = {k: {"x": 1} for k in
                     ("requirements", "design", "cycle_plan",
                      "quality_report", "support_governance")}
        artifacts["requirements"] = {
            "project_name": "Bloom Nearby",
            "features": [{"name": "Search"}, {"name": "Checkout"}],
            "user_roles": [{"role": "Buyer"}],
            "database_schema": {"tables": [1, 2, 3, 4]},
        }
        artifacts["quality_report"] = {"checklist": {"traceable": True},
                                       "issues": [1, 2], "required_fixes": [1]}
        row = summarise_session(_session(), artifacts,
                                {"messages": [{"role": "user", "content": "hi"}]})
        assert row["app_name"] == "Bloom Nearby"
        assert row["features"] == ["Search", "Checkout"]
        assert row["feature_count"] == 2
        assert row["tables"] == 4
        assert row["complete"] is True
        assert row["reached"] == "support_governance"
        assert row["failing_checks"] == []
        assert row["reviewed"] is True
        assert row["issue_count"] == 2
        assert row["turns"] == 1
        assert row["language"] == "en"
        assert row["last_seen"] == "2026-12-01 12:30:45"

    def test_a_session_that_never_left_the_chat(self):
        row = summarise_session(_session("s2", 0), {}, None)
        assert row["app_name"] == ""
        assert row["features"] == []
        assert row["reached"] == ""
        assert row["complete"] is False
        assert row["reviewed"] is False
        assert row["turns"] == 0

    def test_a_refused_review_is_recorded_as_refused(self):
        row = summarise_session(
            _session(),
            {"requirements": {"project_name": "X"},
             "quality_report": {"checklist": {"traceable": False},
                                "issues": [1], "required_fixes": [1, 2]}},
            None)
        assert row["failing_checks"] == ["traceable"]
        assert row["required_fixes"] == 2


class TestCorpusSummary:

    def test_totals_describe_the_rows_given(self):
        full = {k: {"x": 1} for k in
                ("requirements", "design", "cycle_plan",
                 "quality_report", "support_governance")}
        full["requirements"] = {"project_name": "عربي",
                                "features": [{"name": "a"}, {"name": "b"}]}
        full["quality_report"] = {"checklist": {"ok": True}}
        rows = [
            summarise_session(_session("s1"), full,
                              {"messages": [{"role": "user", "content": "hi"}]}),
            summarise_session(_session("s2"),
                              {"requirements": {"project_name": "English app",
                                                "features": [{"name": "c"}]},
                               "quality_report": {"checklist": {"ok": False}}},
                              None),
            summarise_session(_session("s3"), {}, None),
        ]
        t = corpus_summary(rows)
        assert t["sessions"] == 3
        assert t["named_apps"] == 2
        assert t["complete"] == 1
        assert t["abandoned_at_chat"] == 1
        assert t["features_requested"] == 3
        assert t["reviewed"] == 2
        assert t["clean_reviews"] == 1
        assert t["arabic"] == 1 and t["english"] == 1
        assert t["with_transcript"] == 1
        assert t["first_day"] == "2026-11-30"

    def test_no_rows_is_zeroes_not_an_error(self):
        t = corpus_summary([])
        assert t["sessions"] == 0 and t["first_day"] == ""


class TestSearch:

    def test_search_covers_the_fields_a_person_would_type(self):
        row = summarise_session(
            _session("session_17714"),
            {"requirements": {"project_name": "Bloom Nearby",
                              "features": [{"name": "Checkout"}],
                              "user_roles": [{"role": "Florist"}]}}, None)
        assert matches(row, "") is True
        assert matches(row, "bloom") is True          # case-insensitive
        assert matches(row, "checkout") is True       # a feature
        assert matches(row, "florist") is True        # a role
        assert matches(row, "17714") is True          # the session id
        assert matches(row, "nothing like it") is False


# ---------------------------------------------------------------------------
# The two privacy claims, which are claims about the file layout
# ---------------------------------------------------------------------------

class TestTheClientCannotReachIt:

    def test_the_console_is_not_a_page_of_the_client_app(self):
        """Streamlit serves `pages/*` from the client app's own sidebar.

        The console's whole access control is that it is a separate entry
        point. Moving it under `pages/` -- or importing it from the client
        app -- would publish it to every visitor, and nothing else in this
        system would stop that, since there is no authentication module.
        """
        root = pathlib.Path(__file__).resolve().parents[1]
        assert not (root / "pages").exists()
        assert (root / "owner_console.py").exists()
        client = (root / "ui" / "main_ui.py").read_text()
        assert "owner_console" not in client
        assert "owner_history" not in client
        assert "owner" not in (root / "app.py").read_text()

    def test_a_transcript_is_never_offered_as_project_work(self):
        """The chat kind stays outside the canonical map on purpose.

        `load_session_artifacts` and `project_latest_artifacts` only return
        kinds in that map, so a transcript cannot surface in the client-facing
        resume list or in the Clients tab's view of a project.
        """
        from db.db_service import ARTIFACT_KIND_ALIASES
        assert CHAT_KIND not in ARTIFACT_KIND_ALIASES
        assert all(CHAT_KIND not in aliases
                   for aliases in ARTIFACT_KIND_ALIASES.values())


def test_prose_where_a_list_was_expected_is_not_forty_one_letter_features():
    """A model that answers "features" in prose must not become 40 features.

    Found by the test above: iterating a string yields its characters, so the
    console would have reported a sentence as dozens of one-letter features
    and a feature count to match.
    """
    assert feature_names({"features": "booking and payments"}) == []
    assert role_names({"user_roles": "admins only"}) == []
    assert transcript({"messages": "hello"}) == []


class TestThePageIsNavigable:
    """Both halves must be reachable, and neither may halt the other.

    The experiment was appended below the sessions at first: present on the
    page, under fifty-five expanders and an artifact browser, and so not
    findable. Tabs fixed that, and tabs bring their own trap -- `st.stop()`
    inside one halts the whole script and takes the other with it.
    """

    def _console(self):
        import pathlib as _p
        return (_p.Path(__file__).resolve().parents[1]
                / "owner_console.py").read_text()

    def test_each_half_has_its_own_tab(self):
        src = self._console()
        assert "st.tabs(" in src
        assert "with tab_sessions:" in src
        assert "with tab_experiments:" in src
        assert "render_sessions()" in src
        assert "render_experiments()" in src

    def _code_lines(self):
        """Source lines that are code, so a comment quoting the rule is not it."""
        return [line for line in self._console().splitlines()
                if line.strip() and not line.strip().startswith("#")]

    def test_only_the_locked_door_stops_the_script(self):
        """Inside a tab, a stop would take the other tab down with it."""
        stops = [i for i, line in enumerate(self._code_lines())
                 if "st.stop()" in line]
        assert len(stops) == 1
        lines = self._code_lines()
        # and it is in the gate, above both tab bodies
        assert stops[0] < next(i for i, l in enumerate(lines)
                               if l.startswith("def render_sessions"))

    def test_an_empty_store_returns_from_the_sessions_tab(self):
        """It used to stop the script, which would now hide the experiments."""
        lines = self._console().splitlines()
        at = next(i for i, l in enumerate(lines)
                  if "No session has produced anything yet" in l)
        assert lines[at + 1].strip() == "return"
