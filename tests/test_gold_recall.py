"""Where the schema is stored must not change what the gold recall says.

`_haystacks` read the tables out of `requirements["database_schema"]` only.
CREW embeds the schema there; NOCREW and CREWAI write it as its own artifact.
So entity recall was zero by construction for the two arms the thesis
compares, every one of their runs scored exactly 0.500, every CREW run scored
1.000, and the whole of that two-to-one gap was the storage location.
"""
import json
import pathlib

import pytest

from evaluation.quality_eval import gold_recall


@pytest.fixture
def gold():
    root = pathlib.Path(__file__).resolve().parents[1]
    return json.loads((root / "evaluation" / "gold"
                       / "gold_reference.json").read_text())


def _requirements():
    return {
        "project_name": "Task manager",
        "features": [
            {"name": "Create task",
             "description": "users can create a task",
             "user_stories": ["As a user I can create a task"]},
            {"name": "Complete task",
             "description": "mark a task complete",
             "user_stories": ["As a user I can complete a task"]},
            {"name": "Delete task",
             "description": "delete a task",
             "user_stories": ["As a user I can delete a task"]},
        ],
    }


def _schema():
    return {"tables": [{"name": "tasks", "purpose": "stores each task"},
                       {"name": "users", "purpose": "the account of a user"}]}


class TestStorageLocationDoesNotChangeTheScore:

    def test_schema_as_its_own_artifact_scores_like_an_embedded_one(self, gold):
        embedded = dict(_requirements(), database_schema=_schema())
        a = gold_recall({"project_id": 2, "requirements": embedded,
                         "schema": None, "design": None, "plan": None}, gold)
        b = gold_recall({"project_id": 2, "requirements": _requirements(),
                         "schema": _schema(), "design": None, "plan": None}, gold)
        assert a["entities_recall_required"] == b["entities_recall_required"]
        assert a["recall_required"] == b["recall_required"]

    def test_a_separate_schema_is_not_scored_zero(self, gold):
        """The exact failure: entity recall 0.0 whatever the tables held."""
        got = gold_recall({"project_id": 2, "requirements": _requirements(),
                           "schema": _schema(), "design": None, "plan": None},
                          gold)
        assert got["entities_recall_required"] > 0.0

    def test_the_artifact_wins_when_both_are_present(self, gold):
        """The run's own schema artifact is the one it was scored on."""
        stale = {"tables": [{"name": "nothing", "purpose": "unrelated"}]}
        got = gold_recall({"project_id": 2,
                           "requirements": dict(_requirements(),
                                                database_schema=stale),
                           "schema": _schema(), "design": None, "plan": None},
                          gold)
        assert got["entities_recall_required"] > 0.0

    def test_no_schema_anywhere_is_zero_not_a_crash(self, gold):
        got = gold_recall({"project_id": 2, "requirements": _requirements(),
                           "schema": None, "design": None, "plan": None}, gold)
        assert got["entities_recall_required"] == 0.0

    def test_rubbish_in_place_of_a_schema_does_not_raise(self, gold):
        for junk in ("not a dict", [], 7):
            got = gold_recall({"project_id": 2, "requirements": _requirements(),
                               "schema": junk, "design": None, "plan": None},
                              gold)
            assert got["entities_recall_required"] == 0.0


class TestTheSixthProjectsKeywords:
    """Pins the narrowing, and why it was needed.

    A keyword is matched as a substring, so a common word scores an item
    "found" in a specification that never addressed it. Bare "decision"
    appeared in 50 of the 205 stored specifications from other projects and
    bare "rating" in 38, which makes neither evidence of anything. They are
    phrases now. The list can only match less than it did, which is the safe
    direction for a number that will be quoted.
    """

    def _required(self, gold, kind, item_id):
        for item in gold["projects"]["6"][kind]["required"]:
            if item["id"] == item_id:
                return item["any_of"]
        raise AssertionError(f"{item_id} is not a required {kind[:-1]}")

    def test_bare_decision_is_gone(self, gold):
        assert "decision" not in self._required(gold, "features", "decision")

    def test_bare_rating_is_gone(self, gold):
        assert "rating" not in self._required(gold, "features",
                                              "score_submission")

    def test_the_concepts_are_still_reachable(self, gold):
        """Narrowing must not make the item impossible to satisfy."""
        decision = self._required(gold, "features", "decision")
        scoring = self._required(gold, "features", "score_submission")
        assert any("accept" in k for k in decision)
        assert any("score" in k for k in scoring)
        assert len(decision) >= 5 and len(scoring) >= 5

    def test_the_draft_still_says_it_is_a_draft(self, gold):
        """It carries the author's judgement only once she has read it."""
        assert "NOT yet reviewed" in gold["projects"]["6"]["_note"]


class TestKeywordsThatCarriedNothing:
    """Four keywords matched most of the corpus and carried no item.

    "user" appeared in 97% of the 205 stored specifications, "account" in
    69%, "item" in 32%. A substring that common scores its item found
    whatever the specification says. These four were also the only ones that
    could be removed without changing a single stored score, which is what
    made them free to remove: the items they sat under were already found by
    a specific keyword in every run of their own project.
    """

    def _entity(self, gold, pid, item_id):
        for item in gold["projects"][pid]["entities"]["required"]:
            if item["id"] == item_id:
                return item["any_of"]
        raise AssertionError(f"{item_id} is not a required entity of {pid}")

    def test_the_four_are_gone(self, gold):
        assert "user" not in self._entity(gold, "3", "patient")
        assert "account" not in self._entity(gold, "3", "patient")
        assert "account" not in self._entity(gold, "4", "student")
        assert "item" not in self._entity(gold, "2", "task")

    def test_each_item_still_has_a_specific_keyword(self, gold):
        """Removing the generic one must not leave the item unreachable."""
        assert "patient" in self._entity(gold, "3", "patient")
        assert "student" in self._entity(gold, "4", "student")
        assert "task" in self._entity(gold, "2", "task")

    def test_the_entries_that_were_left_alone_still_have_their_keywords(self, gold):
        """Projects 1, 2, 4 and 5 keep "user"/"store" where it carries the item.

        Those are loose too, but the item leans on them: dropping "store"
        from project 5 loses 37 of 38 runs. That is the author's call, and
        this test records that it has not been made silently.
        """
        assert "user" in self._entity(gold, "1", "customer")
        assert "user" in self._entity(gold, "2", "user")
        assert "store" in self._entity(gold, "5", "store")
