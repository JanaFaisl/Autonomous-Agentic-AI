"""`orphan_tables`: the other direction of design/schema inconsistency.

A candidate measure, not a wired check. These tests pin its behaviour and,
just as importantly, pin that it stays out of `defect_notes` and `summary` --
both of which reach the agents' prompts on both arms, so a check added there
would change what the experiment measures.
"""
import json

from core import design_checks as dc


def _design(*screens):
    return {"screens": [{"name": n, "key_components": [{"name": c}]}
                        for n, c in screens]}


def test_a_table_the_design_never_mentions_is_orphaned():
    design = _design(("Home", "Welcome banner"))
    schema = {"tables": [{"name": "audit_log"}]}
    assert dc.orphan_tables(design, schema) == ["audit_log"]


def test_tokens_may_be_apart_and_pluralised():
    """`note_comments` is used by a design saying "Comments" on "Note Detail"."""
    design = _design(("Note Detail", "Comments list"))
    schema = {"tables": [{"name": "note_comments"}]}
    assert dc.orphan_tables(design, schema) == []


def test_substring_matching_would_have_been_wrong():
    """The regression this measure was rewritten to avoid.

    Matching the full table name would orphan every compound-named table in a
    design that covers it, measuring naming convention instead of coverage.
    """
    design = _design(("Group Detail", "Manage Members"))
    schema = {"tables": [{"name": "group_members"}]}
    blob = json.dumps(design).lower()
    assert "group_members" not in blob          # a substring test fails here
    assert dc.orphan_tables(design, schema) == []   # the token test does not


def test_a_missing_token_still_orphans():
    """Both tokens are required: a Group screen alone does not use invitations."""
    design = _design(("Group Detail", "Manage Members"))
    schema = {"tables": [{"name": "group_invitations"}]}
    assert dc.orphan_tables(design, schema) == ["group_invitations"]


def test_malformed_inputs_are_tolerated():
    schema = {"tables": [{"name": "t_one"}]}
    assert dc.orphan_tables(None, schema) == []
    assert dc.orphan_tables(_design(("A", "b")), None) == []
    assert dc.orphan_tables(_design(("A", "b")), {"tables": "not a list"}) == []
    assert dc.orphan_tables(_design(("A", "b")), {"tables": [None, 7, {}]}) == []


def test_it_is_not_wired_into_what_the_agents_are_told():
    """Both arms read defect_notes; this measure must not reach it yet."""
    design = _design(("Home", "Welcome banner"))
    schema = {"tables": [{"name": "audit_log"}]}
    assert dc.orphan_tables(design, schema)          # there IS an orphan
    assert dc.defect_notes(design, schema) == []     # and nobody is told
    assert "orphan_tables" not in dc.summary(design, schema)
