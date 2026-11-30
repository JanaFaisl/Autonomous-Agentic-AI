"""Tests for the acceptance-test generator.

Two layers are checked here. The first is the generator's logic -- dependency
order, which columns get values, what is skipped and why. The second, and the
one that matters, actually runs the generated suite with ``node --test``
against the generated application; it is skipped when Node is absent or the
dependencies are not installed, because a test that silently passes without
running the thing it claims to check is the exact failure this whole module
exists to remove.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from utils.acceptance_tests import (_base_type, _dependencies, order_tables,
                                    render_acceptance_tests)


def _table(name, columns, relationships=None):
    return {"name": name, "purpose": "p", "columns": columns,
            "relationships": relationships or []}


_PARENT = _table("users", [
    {"name": "id", "type": "uuid", "pk": True, "nullable": False},
    {"name": "email", "type": "varchar(200)", "nullable": False, "unique": True},
])
_CHILD = _table("notes", [
    {"name": "id", "type": "uuid", "pk": True, "nullable": False},
    {"name": "user_id", "type": "uuid", "nullable": False},
    {"name": "body", "type": "text", "nullable": True},
], [{"type": "many-to-one", "to_table": "users", "fk": "user_id"}])


# ---------------------------------------------------------------------------
# Logic
# ---------------------------------------------------------------------------

class TestTypes:

    @pytest.mark.parametrize("raw,expected", [
        ("varchar(200)", "varchar"), ("VARCHAR (50)", "varchar"),
        ("integer", "integer"), ("timestamp with time zone", "timestamp"),
        (None, "text"),
    ])
    def test_the_base_type_drops_length_and_case(self, raw, expected):
        assert _base_type(raw) == expected


class TestDependencies:

    def test_a_required_foreign_key_is_a_dependency(self):
        assert _dependencies(_CHILD) == {"users"}

    def test_a_nullable_foreign_key_is_not(self):
        """The row can be created without it, so it forces no order."""
        table = _table("notes", [
            {"name": "id", "type": "uuid", "pk": True},
            {"name": "user_id", "type": "uuid", "nullable": True},
        ], [{"to_table": "users", "fk": "user_id"}])
        assert _dependencies(table) == set()

    def test_an_unnamed_foreign_key_is_treated_as_required(self):
        """Guessing it optional is the guess that produces a failing test."""
        table = _table("notes", [{"name": "id", "type": "uuid", "pk": True}],
                       [{"to_table": "users"}])
        assert _dependencies(table) == {"users"}


class TestOrdering:

    def test_parents_come_before_children(self):
        ordered, unresolved = order_tables([_CHILD, _PARENT])
        assert ordered == ["users", "notes"]
        assert unresolved == {}

    def test_a_cycle_is_reported_not_ordered(self):
        a = _table("a", [{"name": "id", "type": "uuid", "pk": True},
                         {"name": "b_id", "type": "uuid", "nullable": False}],
                   [{"to_table": "b", "fk": "b_id"}])
        b = _table("b", [{"name": "id", "type": "uuid", "pk": True},
                         {"name": "a_id", "type": "uuid", "nullable": False}],
                   [{"to_table": "a", "fk": "a_id"}])
        ordered, unresolved = order_tables([a, b])
        assert ordered == []
        assert "cycle" in unresolved["a"]
        assert "cycle" in unresolved["b"]

    def test_a_reference_outside_the_schema_is_reported(self):
        ordered, unresolved = order_tables([_CHILD])
        assert ordered == []
        assert "does not define" in unresolved["notes"]

    def test_a_self_reference_does_not_deadlock(self):
        """topics.parent_topic_id points at topics; that must still order."""
        topics = _table("topics", [
            {"name": "id", "type": "uuid", "pk": True},
            {"name": "parent_topic_id", "type": "uuid", "nullable": False},
        ], [{"to_table": "topics", "fk": "parent_topic_id"}])
        ordered, unresolved = order_tables([topics])
        assert ordered == ["topics"]
        assert unresolved == {}


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

class TestRendering:

    def test_no_tables_renders_nothing(self):
        assert render_acceptance_tests({}, {"tables": []}) == ""
        assert render_acceptance_tests({}, None) == ""

    def test_there_are_no_todos_left(self):
        """The whole point: the suite must assert instead of listing."""
        out = render_acceptance_tests({"project_name": "X"},
                                      {"tables": [_PARENT, _CHILD]})
        assert "test.todo" not in out
        assert "assert.equal" in out

    def test_it_uses_a_throwaway_database(self):
        """A suite that wrote to app.db would fail the second time it ran."""
        out = render_acceptance_tests({"project_name": "X"}, {"tables": [_PARENT]})
        assert "process.env.DB_PATH" in out
        assert "mkdtempSync" in out
        # and sets it before importing the app, or db.js has already opened
        # the development database by then
        assert out.index("process.env.DB_PATH") < out.index('require("../server.js")')

    def test_a_foreign_key_is_filled_from_a_real_parent(self):
        """An invented id fails PRAGMA foreign_keys = ON."""
        out = render_acceptance_tests({}, {"tables": [_PARENT, _CHILD]})
        assert 'body["user_id"] = created["users"]' in out
        # and the fk column is not given a sample value of its own
        assert '"user_id": "t-user_id-1"' not in out

    def test_a_unique_column_gets_a_distinct_value_in_the_second_row(self):
        """Otherwise the delete step has nothing to delete."""
        out = render_acceptance_tests({}, {"tables": [_PARENT]})
        assert '{"email": "t-email-2"}' in out
        assert "DELETE" in out

    def test_a_unique_foreign_key_skips_the_delete_with_a_reason(self):
        """One row per parent is the schema's doing, not a defect."""
        child = _table("prefs", [
            {"name": "id", "type": "uuid", "pk": True},
            {"name": "user_id", "type": "uuid", "nullable": False, "unique": True},
            {"name": "theme", "type": "varchar(20)"},
        ], [{"to_table": "users", "fk": "user_id"}])
        out = render_acceptance_tests({}, {"tables": [_PARENT, child]})
        assert "prefs: delete not exercised" in out
        assert "second parent row" in out
        # and the test title must not promise a delete it does not do
        assert '"prefs: create, read, update"' in out

    def test_a_duplicate_is_checked_before_the_update(self):
        """The update changes the first text column, often the unique one, so
        checking afterwards collides with nothing."""
        out = render_acceptance_tests({}, {"tables": [_PARENT]})
        assert out.index("const dupe") < out.index("const put")

    def test_an_unresolved_table_still_gets_its_list_endpoint_checked(self):
        """No round trip is possible, but the route must still be mounted."""
        out = render_acceptance_tests({}, {"tables": [_CHILD]})
        assert "GET /api/notes lists notes as an array" in out
        assert "notes: no round trip" in out

    def test_every_table_is_checked_for_being_mounted(self):
        out = render_acceptance_tests({}, {"tables": [_PARENT, _CHILD]})
        assert "every table in the schema has a route" in out
        assert '["users", "notes"]' in out


# ---------------------------------------------------------------------------
# Actually running them
# ---------------------------------------------------------------------------

def _node() -> str:
    return shutil.which("node") or ""


def _express_modules() -> Path:
    """A node_modules holding express and cors, if one exists in the repo."""
    candidate = Path("generated_project/app/backend/node_modules")
    return candidate if (candidate / "express").is_dir() else Path()


@pytest.mark.skipif(not _node(), reason="node is not installed")
class TestTheGeneratedSuiteActuallyRuns:
    """The claim is that these tests assert. This is where that is checked."""

    @pytest.fixture
    def app(self, tmp_path):
        from utils.code_scaffold import build_scaffold_files
        requirements = {
            "project_name": "Round Trip",
            "features": [{"id": "F1", "name": "Notes", "description": "d",
                          "priority": "high"}],
            "technical_requirements": {"platform": ["web"]},
        }
        schema = {"tables": [_PARENT, _CHILD]}
        files = build_scaffold_files(requirements, {"screens": []}, schema)
        root = tmp_path / "app"
        for relative, content in files.items():
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        modules = _express_modules()
        if modules.name:
            # Symlink rather than copy: faster, and the test never writes here.
            (root / "backend" / "node_modules").symlink_to(modules.resolve())
        return root

    def test_every_generated_file_parses(self, app):
        backend = app / "backend"
        for path in backend.rglob("*.js"):
            if "node_modules" in path.parts:
                continue
            done = subprocess.run([_node(), "--check", str(path)],
                                  capture_output=True, text=True, timeout=60)
            assert done.returncode == 0, f"{path.name}: {done.stderr}"

    def test_the_suite_passes_against_the_generated_app(self, app):
        if not _express_modules().name:
            pytest.skip("express is not installed anywhere in the repo")
        done = subprocess.run([_node(), "--test"], cwd=app / "backend",
                              capture_output=True, text=True, timeout=300)
        output = done.stdout + done.stderr
        assert "# fail 0" in output.replace("ℹ ", "# "), output[-3000:]
        # and it must have run something: a suite of zero tests also has
        # zero failures, which is how the old stub file "passed".
        assert "# pass 0" not in output.replace("ℹ ", "# ")
        assert done.returncode == 0, output[-3000:]

    def test_the_suite_fails_when_the_app_is_broken(self, app):
        """A suite that cannot fail is not evidence.

        The route is broken on purpose -- its list endpoint is made to answer
        500 -- and the run must go red. Without this, every other assertion
        in this file could be vacuous.
        """
        if not _express_modules().name:
            pytest.skip("express is not installed anywhere in the repo")
        route = app / "backend" / "routes" / "users.js"
        source = route.read_text(encoding="utf-8")
        broken = source.replace(
            'router.get("/", (req, res) => {',
            'router.get("/", (req, res) => { return res.status(500).json({});',
            1)
        assert broken != source, "the list route was not where it was expected"
        route.write_text(broken, encoding="utf-8")
        done = subprocess.run([_node(), "--test"], cwd=app / "backend",
                              capture_output=True, text=True, timeout=300)
        assert done.returncode != 0, "a broken app must fail the suite"
