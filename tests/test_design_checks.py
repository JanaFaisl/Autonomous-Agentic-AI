"""Tests for the design defects found without a model call.

Nine issues were raised by the quality gate across the five stored CREWAI
designs, and finding them cost a quality crew and a repair kickoff. Four are
reproduced here mechanically, and the fixtures are the real ones so a
regression is a regression against evidence.

The false-positive tests matter as much as the rest. An earlier draft of the
affordance patterns matched the submit button on a form ("Save Task"), the
word "review" in prose, and the middle of "following" -- so it reported two
defects in the one design the gate passed on its own merits. A check that
cries wolf is a check somebody switches off.
"""
import pytest

from core import design_checks as dc


class TestReachability:

    def design(self, screens, nav=None):
        d = {"screens": screens}
        if nav is not None:
            d["navigation"] = {"items": nav}
        return d

    def test_the_real_case_from_project_4(self):
        """The gate charged a repair cycle to find exactly this."""
        d = self.design([
            {"name": "Home", "key_components": [
                {"name": "Profile Link", "interaction": "Opens Profile"}]},
            {"name": "Profile", "key_components": [
                {"name": "Settings Rows", "styling": "Notifications, "
                 "Privacy and data, Delete account, Log out"}]},
            {"name": "Moderation Queue", "key_components": [
                {"name": "Reported Notes List"}]},
        ])
        assert dc.unreachable_screens(d) == ["Moderation Queue"]

    def test_a_screen_another_screen_opens_is_reachable(self):
        d = self.design([
            {"name": "Home", "key_components": [
                {"name": "Row", "interaction": "Opens Order Detail"}]},
            {"name": "Order Detail", "key_components": []},
        ])
        assert dc.unreachable_screens(d) == []

    def test_the_global_navigation_counts_as_a_way_in(self):
        d = self.design([{"name": "Home", "key_components": []},
                         {"name": "Search", "key_components": []}],
                        nav=["Home", "Search"])
        assert dc.unreachable_screens(d) == []

    def test_the_entry_screen_needs_nobody_to_point_at_it(self):
        d = self.design([{"name": "Splash", "key_components": []}])
        assert dc.unreachable_screens(d) == []

    def test_a_design_with_one_screen_has_nothing_to_check(self):
        assert dc.unreachable_screens(self.design(
            [{"name": "Only", "key_components": []}])) == []

    def test_rubbish_does_not_raise(self):
        for value in (None, "no", 4, [], {}, {"screens": None},
                      {"screens": ["x"]}, {"screens": [{"name": ""}]}):
            assert dc.unreachable_screens(value) == []


class TestAffordanceBacking:

    SCHEMA_WITHOUT = {"tables": [
        {"name": "products", "columns": [{"name": "id"}, {"name": "title"}]}]}
    SCHEMA_WITH = {"tables": [
        {"name": "products", "columns": [{"name": "id"}]},
        {"name": "favorites", "columns": [{"name": "product_id"}]}]}

    def catalogue(self):
        """Project 1's real defect: a heart with no table behind it."""
        return {"screens": [{"name": "Catalogue", "key_components": [
            {"name": "Flower Grid", "ref": "Entity List",
             "styling": "Cards with a heart save action"}]}]}

    def test_the_real_case_from_project_1(self):
        found = dc.unbacked_affordances(self.catalogue(), self.SCHEMA_WITHOUT)
        assert [d["affordance"] for d in found] == ["save / wishlist / favourite"]
        assert found[0]["screen"] == "Catalogue"

    def test_a_table_that_backs_it_settles_the_matter(self):
        assert dc.unbacked_affordances(self.catalogue(), self.SCHEMA_WITH) == []

    def test_the_popular_sort_from_project_1(self):
        d = {"screens": [{"name": "Catalogue", "key_components": [
            {"name": "Sort Selector",
             "styling": "Options: Newest, Price, Popular"}]}]}
        assert [x["affordance"] for x in
                dc.unbacked_affordances(d, self.SCHEMA_WITHOUT)] == [
            "sort or rank by popularity"]

    def test_the_password_reset_from_project_3(self):
        d = {"screens": [{"name": "Login", "key_components": [
            {"name": "Forgot Password Link",
             "interaction": "Opens the forgot password flow"}]}]}
        schema = {"tables": [{"name": "email_verification_tokens",
                              "columns": [{"name": "token"}]}]}
        assert [x["affordance"] for x in
                dc.unbacked_affordances(d, schema)] == ["password reset"]

    def test_without_a_schema_it_reports_nothing(self):
        """It compares two artifacts and cannot invent the second."""
        assert dc.unbacked_affordances(self.catalogue(), None) == []
        assert dc.unbacked_affordances(self.catalogue(), {}) == []

    def test_one_affordance_is_reported_once_however_often_it_appears(self):
        d = {"screens": [{"name": "A", "key_components": [
                {"name": "Heart", "styling": "wishlist heart"}]},
             {"name": "B", "key_components": [
                {"name": "Saved", "styling": "favourite icon"}]}]}
        assert len(dc.unbacked_affordances(d, self.SCHEMA_WITHOUT)) == 1


class TestItDoesNotCryWolf:
    """The design the gate passed on its own merits must come back clean."""

    SCHEMA = {"tables": [{"name": "stock_movements",
                          "columns": [{"name": "reason"}]}]}

    def test_a_save_button_on_a_form_is_not_a_wishlist(self):
        d = {"screens": [{"name": "Settings", "key_components": [
            {"name": "Save Task Button", "ref": "Primary Button",
             "interaction": "Saves the task and returns"}]}]}
        assert dc.unbacked_affordances(d, self.SCHEMA) == []

    def test_review_as_a_verb_is_not_a_review_feature(self):
        d = {"screens": [{"name": "Alerts", "key_components": [
            {"name": "Low Stock Banner",
             "styling": "Prompts the user to review items below threshold"}]}]}
        assert dc.unbacked_affordances(d, self.SCHEMA) == []

    def test_following_in_prose_is_not_a_follow_feature(self):
        d = {"screens": [{"name": "Form", "key_components": [
            {"name": "Reason Input",
             "interaction": "Choose one of the following reasons"}]}]}
        assert dc.unbacked_affordances(d, self.SCHEMA) == []

    def test_like_as_a_preposition_is_not_a_like_button(self):
        d = {"screens": [{"name": "Home", "key_components": [
            {"name": "Tile", "styling": "Styled like a card, rounded"}]}]}
        assert dc.unbacked_affordances(d, self.SCHEMA) == []


class TestSchemaVocabulary:

    def test_it_sees_tables_columns_and_both_together(self):
        v = dc.schema_vocabulary({"tables": [
            {"name": "carts", "columns": [{"name": "user_id"}]}]})
        assert {"carts", "user_id", "carts.user_id"} <= v

    def test_a_column_given_as_a_bare_string_still_counts(self):
        assert "title" in dc.schema_vocabulary(
            {"tables": [{"name": "notes", "columns": ["title"]}]})

    def test_nothing_sensible_gives_an_empty_vocabulary(self):
        for value in (None, "x", 1, [], {}, {"tables": None},
                      {"tables": ["x"]}):
            assert dc.schema_vocabulary(value) == set()


class TestTheNotesAreInstructions:

    def test_an_unreachable_screen_is_named_with_what_to_do(self):
        d = {"screens": [{"name": "Home", "key_components": []},
                         {"name": "Admin Console", "key_components": []}]}
        notes = dc.defect_notes(d)
        assert len(notes) == 1
        assert "Admin Console" in notes[0]
        assert "remove it" in notes[0]

    def test_a_clean_design_produces_no_notes(self):
        d = {"screens": [{"name": "Home", "key_components": []}]}
        assert dc.defect_notes(d, {"tables": []}) == []

    def test_they_reach_the_design_agent_s_retry(self):
        from agents.design_agent import DesignGenerationAgent
        d = {"screens": [{"name": "Home", "key_components": []},
                         {"name": "Orphan", "key_components": []}]}
        notes = DesignGenerationAgent._repair_notes({"features": []}, d, None)
        assert any("Orphan" in n for n in notes)

    def test_summary_counts_both_kinds(self):
        d = {"screens": [{"name": "Home", "key_components": [
                {"name": "Heart", "styling": "wishlist heart"}]},
             {"name": "Orphan", "key_components": []}]}
        s = dc.summary(d, {"tables": [{"name": "t", "columns": [{"name": "c"}]}]})
        assert s["screens"] == 2
        assert s["unreachable_screens"] == ["Orphan"]
        assert s["unbacked_affordances"] == ["save / wishlist / favourite"]


class TestTheCrewArmsSeeTheSameThing:
    """Otherwise the checks would help the direct arm and not the crews."""

    def test_the_tool_reports_an_unreachable_screen(self):
        import json

        from agents.crew_tools import check_traceability
        fn = getattr(check_traceability, "func", check_traceability)
        out = fn(
            json.dumps({"features": [{"id": "F1", "name": "Browse"}]}),
            json.dumps({"screens": [
                {"name": "Home", "feature_ids": ["F1"], "key_components": []},
                {"name": "Moderation Queue", "feature_ids": ["F1"],
                 "key_components": []}]}),
            "",
            json.dumps({"tables": []}),
        )
        assert "Moderation Queue" in out


# ---------------------------------------------------------------------------
# The direct design fallback's error path
# ---------------------------------------------------------------------------

def test_an_unparseable_direct_design_returns_an_error_not_a_nameerror():
    """The 200-but-unparseable branch referred to a variable never assigned.

    `_direct_design_fallback` has no `content`, so reaching this branch
    raised NameError. The harness catches any exception from an agent and
    records it as that step's error, so a design the model phrased badly
    was filed as a crash in our own code, and the raw reply the error dict
    exists to carry was lost.
    """
    from unittest.mock import patch

    from agents.design_agent import DesignGenerationAgent

    class _Resp:
        status_code = 200
        text = "I'd be happy to help with that design!"

        @staticmethod
        def json():
            return {"content": [{"type": "text", "text": "not json at all"}]}

    agent = DesignGenerationAgent.__new__(DesignGenerationAgent)
    agent.api_key = "test-key"
    agent.api_base = "https://api.anthropic.com/v1"
    agent.headers = {}
    agent.role_spec = None

    with patch("agents.design_agent.requests.post", return_value=_Resp()):
        got = agent._direct_design_fallback("a shop app")

    assert got["error"] == "Could not parse UI design JSON"
    assert got["raw_response"].startswith("I'd be happy")


class TestKnownWeaknesses:
    """These document what the heuristics get WRONG today. They are not
    desired behaviour: when a check is tightened, update the expectation."""

    @staticmethod
    def _affordance(component, table, columns):
        design = {"screens": [{"name": "S", "key_components": [component]}]}
        schema = {"tables": [{"name": table,
                              "columns": [{"name": c} for c in columns]}]}
        return dc.unbacked_affordances(design, schema)

    def test_substring_match_lets_a_reviews_table_satisfy_the_views_need(self):
        # "Popular" needs a popularity column; `need in word` accepts
        # "views" inside "reviews".
        assert self._affordance({"name": "Popular sort"}, "reviews", ["id"]) == []

    def test_the_same_popular_sort_is_flagged_when_nothing_resembles_it(self):
        found = self._affordance({"name": "Popular sort"}, "items", ["id"])
        assert [d["affordance"] for d in found] == ["sort or rank by popularity"]

    def test_substring_match_lets_postal_code_satisfy_the_post_need(self):
        # "comment" accepts "post"; "postal_code" contains it.
        assert self._affordance({"name": "Leave a comment"},
                                "addresses", ["postal_code"]) == []

    def test_a_screen_named_profile_counts_as_reachable_via_edit_profile(self):
        design = {"screens": [
            {"name": "Home", "key_components": [
                {"name": "Edit button", "interaction": "Opens Edit Profile"}]},
            {"name": "Edit Profile", "key_components": []},
            {"name": "Profile", "key_components": []},
        ]}
        # Nothing opens "Profile"; "Edit Profile" hides that.
        assert dc.unreachable_screens(design) == []

    def test_without_the_longer_name_the_same_screen_is_reported(self):
        design = {"screens": [{"name": "Home", "key_components": []},
                              {"name": "Profile", "key_components": []}]}
        assert dc.unreachable_screens(design) == ["Profile"]

    def test_navigation_given_as_a_dict_of_items_is_read(self):
        design = {"screens": [{"name": "Home"}, {"name": "Profile"}],
                  "navigation": {"items": ["Home", "Profile"]}}
        assert dc.unreachable_screens(design) == []
