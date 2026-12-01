"""
Unit tests for db/db_service.py

Uses an in-memory SQLite database so no files are created on disk.
"""
import pytest
from unittest.mock import patch, MagicMock
import json


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def use_memory_db(monkeypatch):
    """Provide a fresh in-memory SQLite database for every test.

    We pre-create the connection and inject it so that _init_sqlite_fallback's
    hardcoded 'app.db' path is never reached.
    """
    import sqlite3 as _sqlite3
    import db.db_service as db_mod

    conn = _sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = _sqlite3.Row
    conn.executescript("""
        PRAGMA foreign_keys = ON;
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            type TEXT NOT NULL,
            screen TEXT,
            field TEXT,
            value TEXT,
            button TEXT,
            nav_from TEXT,
            nav_to TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS artifacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            payload_json TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS ix_events_session_time ON events(session_id, created_at DESC);
        CREATE INDEX IF NOT EXISTS ix_events_session_type ON events(session_id, type);
        CREATE INDEX IF NOT EXISTS ix_artifacts_session_kind_version ON artifacts(session_id, kind, version DESC);
    """)
    conn.commit()

    monkeypatch.setattr(db_mod, "SQLALCHEMY_AVAILABLE", False, raising=False)
    monkeypatch.setattr(db_mod, "sqlite3", _sqlite3, raising=False)
    monkeypatch.setattr(db_mod, "_sqlite_conn", conn, raising=False)
    # The portfolio tables are created once per process and remembered in a
    # module global. The database here is fresh per test, so that memory has
    # to be cleared too or the second test finds no tables.
    monkeypatch.setattr(db_mod, "_portfolio_ready", False, raising=False)
    monkeypatch.setattr(db_mod, "_usage_ready", False, raising=False)
    monkeypatch.setattr(db_mod, "_owner_column_ready", False, raising=False)
    monkeypatch.setattr(db_mod, "_CURRENT_OWNER", None, raising=False)

    yield

    conn.close()
    db_mod._sqlite_conn = None
    db_mod._portfolio_ready = False
    db_mod._usage_ready = False
    db_mod._owner_column_ready = False
    db_mod._CURRENT_OWNER = None


@pytest.fixture
def session_id():
    return "test-session-001"


# ---------------------------------------------------------------------------
# init_db
# ---------------------------------------------------------------------------

class TestInitDb:

    def test_init_db_runs_without_error(self):
        from db.db_service import init_db
        init_db()  # should not raise

    def test_init_db_is_idempotent(self):
        from db.db_service import init_db
        init_db()
        init_db()  # calling twice must not fail


# ---------------------------------------------------------------------------
# save_artifact / get_latest_artifact
# ---------------------------------------------------------------------------

class TestArtifactPersistence:

    def test_save_and_retrieve_requirements_artifact(self, session_id):
        from db.db_service import init_db, save_artifact, get_latest_artifact
        init_db()
        payload = {"project_name": "Flower App", "features": []}
        save_artifact(session_id, "requirements", payload)
        result = get_latest_artifact(session_id, "requirements")
        assert result is not None
        assert result.get("project_name") == "Flower App"

    def test_save_and_retrieve_design_artifact(self, session_id):
        from db.db_service import init_db, save_artifact, get_latest_artifact
        init_db()
        payload = {"design_overview": "Modern UI"}
        save_artifact(session_id, "design", payload)
        result = get_latest_artifact(session_id, "design")
        assert result is not None
        assert result.get("design_overview") == "Modern UI"

    def test_get_latest_returns_most_recent(self, session_id):
        from db.db_service import init_db, save_artifact, get_latest_artifact
        init_db()
        save_artifact(session_id, "requirements", {"version": 1})
        save_artifact(session_id, "requirements", {"version": 2})
        result = get_latest_artifact(session_id, "requirements")
        assert result["version"] == 2

    def test_get_latest_returns_none_when_no_artifact(self, session_id):
        from db.db_service import init_db, get_latest_artifact
        init_db()
        result = get_latest_artifact(session_id, "nonexistent_kind")
        assert result is None

    def test_artifacts_isolated_by_session(self, session_id):
        from db.db_service import init_db, save_artifact, get_latest_artifact
        init_db()
        save_artifact("session-A", "requirements", {"owner": "A"})
        save_artifact("session-B", "requirements", {"owner": "B"})
        result_a = get_latest_artifact("session-A", "requirements")
        result_b = get_latest_artifact("session-B", "requirements")
        assert result_a["owner"] == "A"
        assert result_b["owner"] == "B"


# ---------------------------------------------------------------------------
# save_input / get_screen_state
# ---------------------------------------------------------------------------

class TestInputPersistence:

    def test_save_and_retrieve_input(self, session_id):
        from db.db_service import init_db, save_input, get_screen_state
        init_db()
        save_input(session_id, "discovery", "project_name", "Flower App")
        state = get_screen_state(session_id)
        assert "discovery" in state
        assert state["discovery"].get("project_name") == "Flower App"

    def test_multiple_fields_on_same_screen(self, session_id):
        from db.db_service import init_db, save_input, get_screen_state
        init_db()
        save_input(session_id, "discovery", "project_name", "Flower App")
        save_input(session_id, "discovery", "audience", "Individual customers")
        state = get_screen_state(session_id)
        assert state["discovery"]["project_name"] == "Flower App"
        assert state["discovery"]["audience"] == "Individual customers"


# ---------------------------------------------------------------------------
# clear_session
# ---------------------------------------------------------------------------

class TestClearSession:

    def test_clear_session_removes_artifacts(self, session_id):
        from db.db_service import init_db, save_artifact, get_latest_artifact, clear_session
        init_db()
        save_artifact(session_id, "requirements", {"project_name": "Test"})
        clear_session(session_id)
        result = get_latest_artifact(session_id, "requirements")
        assert result is None

    def test_clear_session_only_affects_target_session(self):
        from db.db_service import init_db, save_artifact, get_latest_artifact, clear_session
        init_db()
        save_artifact("keep-session", "requirements", {"project_name": "Keep"})
        save_artifact("clear-session", "requirements", {"project_name": "Clear"})
        clear_session("clear-session")
        assert get_latest_artifact("keep-session", "requirements") is not None
        assert get_latest_artifact("clear-session", "requirements") is None


# ---------------------------------------------------------------------------
# create_table_from_schema
# ---------------------------------------------------------------------------

class TestCreateTableFromSchema:

    def test_create_valid_table(self):
        from db.db_service import init_db, create_table_from_schema, table_exists
        init_db()
        columns = [
            {"name": "id", "type": "integer", "pk": True, "nullable": False},
            {"name": "name", "type": "varchar", "pk": False, "nullable": True},
        ]
        success, message = create_table_from_schema("flowers", columns)
        assert success is True
        assert table_exists("flowers")

    def test_create_table_is_idempotent(self):
        from db.db_service import init_db, create_table_from_schema
        init_db()
        columns = [{"name": "id", "type": "integer", "pk": True, "nullable": False}]
        success1, _ = create_table_from_schema("idempotent_table", columns)
        success2, _ = create_table_from_schema("idempotent_table", columns)
        assert success1 is True
        # Second call should not raise (IF NOT EXISTS semantics)
        assert isinstance(success2, bool)

    def test_table_exists_returns_false_for_missing_table(self):
        from db.db_service import init_db, table_exists
        init_db()
        assert table_exists("this_table_does_not_exist_xyz") is False


def test_current_timestamp_default_is_a_keyword_not_a_string(use_memory_db):
    from db.db_service import create_table_from_schema, insert_object, fetch_objects
    ok, _ = create_table_from_schema("Stamped", [
        {"name": "id", "type": "INTEGER", "pk": True},
        {"name": "label", "type": "TEXT"},
        {"name": "created_at", "type": "TIMESTAMP", "default": "CURRENT_TIMESTAMP"},
    ])
    assert ok
    insert_object("Stamped", {"label": "x"})
    assert fetch_objects("Stamped")[0]["created_at"] != "CURRENT_TIMESTAMP"


def test_postgres_style_defaults_become_sqlite_expressions(use_memory_db):
    from db.db_service import create_table_from_schema, insert_object, fetch_objects
    ok, _ = create_table_from_schema("Pg", [
        {"name": "id", "type": "UUID", "pk": True, "default": "gen_random_uuid()"},
        {"name": "label", "type": "TEXT"},
        {"name": "created_at", "type": "TIMESTAMP", "default": "now()"},
    ])
    assert ok
    insert_object("Pg", {"label": "x"})
    row = fetch_objects("Pg")[0]
    assert len(row["id"]) == 32 and row["created_at"] != "now()"


def test_artifacts_round_trip_on_sqlite(use_memory_db):
    from db.db_service import save_artifact, get_latest_artifact
    save_artifact("s1", "quality_report", {"checklist": {"a": True}, "issues": []})
    assert get_latest_artifact("s1", "quality_report") == {"checklist": {"a": True}, "issues": []}


def test_drop_domain_tables_never_drops_system_tables():
    import db.db_service as db_mod
    db_mod.create_table_from_schema("old_stuff", [{"name": "id", "type": "INTEGER", "pk": True}])
    assert "old_stuff" in db_mod.list_domain_tables()
    assert db_mod.drop_domain_tables(["old_stuff", "sessions", "artifacts", "no_such_table"]) == 1
    assert "old_stuff" not in db_mod.list_domain_tables()
    assert db_mod.list_project_tables("anything") == []


# ---------------------------------------------------------------------------
# Portfolio: customers, projects, and the sessions attached to them
# ---------------------------------------------------------------------------

class TestPortfolio:
    """A session is not a customer.

    These cover the part that turns a reachable session history into a
    portfolio: who the work is for, which project it belongs to, and what the
    project's current state is across all of its sessions.
    """

    def test_customer_requires_a_name(self):
        from db.db_service import add_customer, list_customers
        assert add_customer("") is None
        assert add_customer("   ") is None
        assert list_customers() == []

    def test_customer_counts_its_projects(self):
        from db.db_service import add_customer, add_project, list_customers
        cid = add_customer("Nadeen Clinics", "ops@example.test")
        assert cid
        add_project(cid, "Booking portal")
        add_project(cid, "Website refresh")
        rows = list_customers()
        assert len(rows) == 1
        assert rows[0]["name"] == "Nadeen Clinics"
        assert rows[0]["project_count"] == 2

    def test_project_needs_a_customer_and_a_name(self):
        from db.db_service import add_customer, add_project
        cid = add_customer("Acme")
        assert add_project(cid, "") is None
        assert add_project("", "Portal") is None

    def test_unknown_status_falls_back_on_create_and_is_rejected_on_update(self):
        from db.db_service import (add_customer, add_project, list_projects,
                                   set_project_status)
        cid = add_customer("Acme")
        pid = add_project(cid, "Portal", status="banana")
        assert list_projects()[0]["status"] == "enquiry"
        assert set_project_status(pid, "banana") is False
        assert set_project_status(pid, "delivered") is True
        assert list_projects()[0]["status"] == "delivered"

    def test_linking_a_session_is_idempotent(self):
        from db.db_service import (add_customer, add_project, list_projects,
                                   link_session_to_project, project_sessions)
        cid = add_customer("Acme")
        pid = add_project(cid, "Portal")
        assert link_session_to_project(pid, "sess-A") is True
        assert link_session_to_project(pid, "sess-A") is True
        assert project_sessions(pid) == ["sess-A"]
        assert list_projects()[0]["session_count"] == 1

    def test_link_rejects_empty_ids(self):
        from db.db_service import link_session_to_project
        assert link_session_to_project("", "sess-A") is False
        assert link_session_to_project("prj_x", "") is False

    def test_project_state_is_the_newest_artifact_of_each_kind(self):
        """Across sessions, and regardless of the order they were attached in.

        Link order is not work order: a session attached later may hold older
        work, so recency comes from the artifact rows themselves.
        """
        from db.db_service import (add_customer, add_project, save_artifact,
                                   link_session_to_project,
                                   project_latest_artifacts)
        cid = add_customer("Acme")
        pid = add_project(cid, "Portal")
        save_artifact("sess-old", "requirements", {"project_name": "old"})
        save_artifact("sess-old", "design", {"design_overview": "only here"})
        save_artifact("sess-new", "requirements", {"project_name": "new"})
        # the session holding the newer work is attached FIRST
        link_session_to_project(pid, "sess-new")
        link_session_to_project(pid, "sess-old")

        latest = project_latest_artifacts(pid)
        assert latest["requirements"]["project_name"] == "new"
        # a kind only one session has is still part of the project's state
        assert latest["design"]["design_overview"] == "only here"

    def test_project_state_resolves_the_plan_alias(self):
        from db.db_service import (add_customer, add_project, save_artifact,
                                   link_session_to_project,
                                   project_latest_artifacts)
        cid = add_customer("Acme")
        pid = add_project(cid, "Portal")
        save_artifact("sess-A", "plan", {"plan_name": "sprint 1"})
        link_session_to_project(pid, "sess-A")
        latest = project_latest_artifacts(pid)
        assert latest["cycle_plan"]["plan_name"] == "sprint 1"

    def test_unknown_project_is_empty_not_an_error(self):
        from db.db_service import project_latest_artifacts, project_sessions
        assert project_latest_artifacts("prj_nosuch") == {}
        assert project_sessions("prj_nosuch") == []

    def test_projects_can_be_filtered_by_customer(self):
        from db.db_service import add_customer, add_project, list_projects
        a = add_customer("Acme")
        b = add_customer("Globex")
        add_project(a, "Portal")
        add_project(b, "Shop")
        assert [p["name"] for p in list_projects(a)] == ["Portal"]
        assert [p["name"] for p in list_projects(b)] == ["Shop"]
        assert len(list_projects()) == 2
        assert list_projects(a)[0]["customer_name"] == "Acme"


# ---------------------------------------------------------------------------
# The "cycle_plan" / "plan" split
#
# The same artifact was saved under two kinds from two call sites. The write
# side now uses one name; these tests hold the read side, which still has to
# serve every session already stored under the other one.
# ---------------------------------------------------------------------------

class TestPlanAlias:

    def test_newer_plan_wins_over_older_cycle_plan(self):
        from db.db_service import save_artifact, load_session_artifacts
        save_artifact("sess", "cycle_plan", {"which": "older"})
        save_artifact("sess", "plan", {"which": "newer"})
        assert load_session_artifacts("sess")["cycle_plan"]["which"] == "newer"

    def test_newer_cycle_plan_wins_over_older_plan(self):
        from db.db_service import save_artifact, load_session_artifacts
        save_artifact("sess", "plan", {"which": "older"})
        save_artifact("sess", "cycle_plan", {"which": "newer"})
        assert load_session_artifacts("sess")["cycle_plan"]["which"] == "newer"

    def test_version_numbers_do_not_decide_across_kinds(self):
        """`version` counts per (session, kind), so it cannot order two kinds.

        This is a stored session, not a hypothetical: one held cycle_plan v2
        and a later plan v1, and reading by version handed back the older of
        the two.
        """
        from db.db_service import save_artifact, load_session_artifacts
        save_artifact("sess", "cycle_plan", {"which": "older v1"})
        save_artifact("sess", "cycle_plan", {"which": "older v2"})
        save_artifact("sess", "plan", {"which": "newer v1"})
        assert load_session_artifacts("sess")["cycle_plan"]["which"] == "newer v1"

    def test_alias_order_does_not_decide_either(self):
        """The old reader took the first alias that existed, which is this."""
        from db.db_service import ARTIFACT_KIND_ALIASES, save_artifact
        from db.db_service import load_session_artifacts
        assert ARTIFACT_KIND_ALIASES["cycle_plan"][0] == "cycle_plan"
        save_artifact("sess", "cycle_plan", {"which": "first alias"})
        save_artifact("sess", "plan", {"which": "second alias, newer"})
        got = load_session_artifacts("sess")["cycle_plan"]
        assert got["which"] == "second alias, newer"

    def test_a_session_saved_only_the_legacy_way_still_loads(self):
        from db.db_service import save_artifact, load_session_artifacts
        save_artifact("sess", "plan", {"plan_name": "sprint 1"})
        assert load_session_artifacts("sess")["cycle_plan"]["plan_name"] == "sprint 1"

    def test_session_label_names_the_one_plan_that_will_load(self):
        """Two stored kinds, one canonical name -- the label must not claim two."""
        from db.db_service import save_artifact, list_sessions
        save_artifact("sess", "cycle_plan", {"which": "older"})
        save_artifact("sess", "plan", {"which": "newer"})
        kinds = next(s for s in list_sessions() if s["id"] == "sess")["kinds"]
        assert kinds == ["cycle_plan"]

    def test_canonical_kind_passes_an_unknown_kind_through(self):
        from db.db_service import canonical_kind
        assert canonical_kind("plan") == "cycle_plan"
        assert canonical_kind("cycle_plan") == "cycle_plan"
        assert canonical_kind("something_new") == "something_new"

    def test_the_app_writes_only_the_canonical_plan_kind(self):
        """The defect was on the write side; this is what keeps it fixed.

        Two call sites saved the same plan under two names, so whichever ran
        decided whether the work could be found again under the name the
        resume list and the portfolio read.
        """
        import pathlib
        import re
        src = pathlib.Path(__file__).resolve().parents[1] / "ui" / "main_ui.py"
        written = set(re.findall(r'save_artifact\(\s*[^,]+,\s*"([a-z_]+)"',
                                src.read_text()))
        assert "plan" not in written
        assert "cycle_plan" in written


# ---------------------------------------------------------------------------
# What the resume picker is allowed to offer
# ---------------------------------------------------------------------------

class TestResumableOnly:

    def test_a_chat_only_session_is_not_offered_for_resume(self):
        """Saving transcripts gave sessions an artifact nothing can reopen.

        Before the flag, a visitor who only talked would appear in the
        client's picker and resume to nothing, because "chat" is outside the
        canonical map that `load_session_artifacts` reads.
        """
        from db.db_service import save_artifact, list_sessions
        save_artifact("talker", "chat", {"messages": [{"role": "user",
                                                       "content": "hi"}]})
        assert [s["id"] for s in list_sessions()] == []

    def test_the_owner_console_sees_it_anyway(self):
        from db.db_service import save_artifact, list_sessions
        save_artifact("talker", "chat", {"messages": [{"role": "user",
                                                       "content": "hi"}]})
        rows = list_sessions(resumable_only=False)
        assert [s["id"] for s in rows] == ["talker"]
        assert rows[0]["kinds"] == ["chat"]

    def test_a_transcript_is_not_named_among_resumable_kinds(self):
        from db.db_service import save_artifact, list_sessions
        save_artifact("worker", "requirements", {"project_name": "X"})
        save_artifact("worker", "chat", {"messages": [{"role": "user",
                                                       "content": "hi"}]})
        offered = next(s for s in list_sessions() if s["id"] == "worker")
        assert offered["kinds"] == ["requirements"]
        # but the row still counts every artifact the session holds
        assert offered["artifact_count"] == 2



# ---------------------------------------------------------------------------
# Token usage per session
# ---------------------------------------------------------------------------

class TestUsageRecording:

    def test_a_call_is_stored_and_grouped_by_model(self):
        from db.db_service import record_usage, usage_by_session
        assert record_usage("s1", "claude-opus-5-5", {
            "input_tokens": 100, "output_tokens": 20,
            "cache_creation_input_tokens": 5, "cache_read_input_tokens": 7}) is True
        assert record_usage("s1", "claude-opus-5-5",
                            {"input_tokens": 50, "output_tokens": 10}) is True
        assert record_usage("s1", "claude-sonnet-5-5",
                            {"input_tokens": 1, "output_tokens": 1}) is True

        rows = usage_by_session()["s1"]
        by_model = {r["model"]: r for r in rows}
        assert by_model["claude-opus-5-5"]["calls"] == 2
        assert by_model["claude-opus-5-5"]["input_tokens"] == 150
        assert by_model["claude-opus-5-5"]["output_tokens"] == 30
        assert by_model["claude-opus-5-5"]["cache_creation_input_tokens"] == 5
        assert by_model["claude-opus-5-5"]["cache_read_input_tokens"] == 7
        assert by_model["claude-sonnet-5-5"]["calls"] == 1

    def test_sessions_do_not_borrow_each_other_s_spend(self):
        from db.db_service import record_usage, usage_by_session
        record_usage("s1", "claude-opus-5-5", {"input_tokens": 100})
        record_usage("s2", "claude-opus-5-5", {"input_tokens": 7})
        spend = usage_by_session()
        assert spend["s1"][0]["input_tokens"] == 100
        assert spend["s2"][0]["input_tokens"] == 7

    def test_a_reply_with_no_tokens_is_not_a_call_to_bill(self):
        from db.db_service import record_usage, usage_by_session
        assert record_usage("s1", "claude-opus-5-5", {}) is False
        assert record_usage("s1", "claude-opus-5-5",
                            {"input_tokens": 0, "output_tokens": 0}) is False
        assert usage_by_session() == {}

    def test_a_call_with_no_session_is_dropped_not_misfiled(self):
        """Attributing a call to "" would pool every unattributed call."""
        from db.db_service import record_usage, usage_by_session
        assert record_usage("", "claude-opus-5-5", {"input_tokens": 10}) is False
        assert record_usage("s1", "", {"input_tokens": 10}) is False
        assert usage_by_session() == {}

    def test_rubbish_counts_do_not_raise(self):
        from db.db_service import record_usage, usage_by_session
        assert record_usage("s1", "m", {"input_tokens": "lots",
                                        "output_tokens": None,
                                        "cache_read_input_tokens": -5}) is False
        record_usage("s1", "m", {"input_tokens": "lots", "output_tokens": 3})
        assert usage_by_session()["s1"][0]["output_tokens"] == 3

    def test_no_usage_recorded_is_an_empty_map_not_an_error(self):
        from db.db_service import usage_by_session
        assert usage_by_session() == {}


# ---------------------------------------------------------------------------
# The sqlite fallback's double-checked lock
# ---------------------------------------------------------------------------

def test_only_one_connection_is_made_when_threads_race():
    """The lock used to guard the re-check and nothing else.

    `with _sqlite_init_lock:` held only the second `if`, so the connect and
    the CREATE TABLEs ran outside it. Two threads could both find the global
    empty, both connect, and the second assignment would replace a connection
    the first was already writing through — a lost write, with nothing raised.
    Streamlit serves script runs on threads, so this was reachable.
    """
    import threading
    import time

    import db.db_service as db_mod

    made = []
    real_connect = db_mod.sqlite3.connect

    def slow_connect(*args, **kwargs):
        time.sleep(0.05)          # widen the window the old code left open
        conn = real_connect(":memory:", check_same_thread=False)
        made.append(conn)
        return conn

    saved_conn, saved_connect = db_mod._sqlite_conn, db_mod.sqlite3.connect
    db_mod._sqlite_conn = None
    db_mod.sqlite3.connect = slow_connect
    try:
        threads = [threading.Thread(target=db_mod._init_sqlite_fallback)
                   for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(made) == 1, f"{len(made)} connections were opened, not 1"
        assert db_mod._sqlite_conn is made[0]
    finally:
        for conn in made:
            conn.close()
        db_mod.sqlite3.connect = saved_connect
        db_mod._sqlite_conn = saved_conn


def test_artifact_count_means_artifacts_not_kinds(use_memory_db):
    """The owner console shows this as "Revisions".

    The two backends disagreed: SQLite counted artifact rows, SQLAlchemy
    counted distinct kinds, which capped the figure at five however many
    times a session had been redone. Only the SQLite branch runs here, so
    this pins the meaning the other one was made to match.
    """
    from db.db_service import list_sessions, save_artifact
    for version in range(7):
        save_artifact("busy", "requirements", {"v": version})
    save_artifact("busy", "design", {"v": 1})
    row = next(s for s in list_sessions() if s["id"] == "busy")
    assert row["kinds"] == ["design", "requirements"]     # two kinds
    assert row["artifact_count"] == 8                     # eight artifacts



# ---------------------------------------------------------------------------
# Whose work a session is
#
# There is no sign-in, so there is no user to key on. What the app has is a
# browser token it keeps in the page URL. These tests hold the one thing that
# has to be true of it: the resume picker must never offer one visitor the
# work of another.
# ---------------------------------------------------------------------------

class TestSessionOwnership:

    def test_each_browser_sees_only_its_own_work(self):
        from db.db_service import list_sessions, save_artifact, set_current_owner
        set_current_owner("alice")
        save_artifact("s-alice", "requirements", {"project_name": "Alice"})
        set_current_owner("bob")
        save_artifact("s-bob", "requirements", {"project_name": "Bob"})

        assert [s["id"] for s in list_sessions(owner="alice")] == ["s-alice"]
        assert [s["id"] for s in list_sessions(owner="bob")] == ["s-bob"]

    def test_a_stranger_sees_nothing(self):
        from db.db_service import list_sessions, save_artifact, set_current_owner
        set_current_owner("alice")
        save_artifact("s-alice", "requirements", {"project_name": "Alice"})
        assert list_sessions(owner="carol") == []

    def test_work_stored_before_owners_existed_belongs_to_nobody(self):
        """The safe direction to fail in: unknown owner is not "mine"."""
        from db.db_service import list_sessions, save_artifact, set_current_owner
        set_current_owner(None)
        save_artifact("s-old", "requirements", {"project_name": "Old"})
        assert list_sessions(owner="alice") == []
        assert list_sessions(owner="anyone-at-all") == []

    def test_the_owner_console_still_sees_every_session(self):
        """Passing no owner is not a filter, and that is what the console wants."""
        from db.db_service import list_sessions, save_artifact, set_current_owner
        set_current_owner("alice")
        save_artifact("s-alice", "requirements", {"project_name": "Alice"})
        set_current_owner(None)
        save_artifact("s-old", "requirements", {"project_name": "Old"})
        assert len(list_sessions(resumable_only=False)) == 2

    def test_the_first_browser_to_work_in_a_session_keeps_it(self):
        from db.db_service import list_sessions, save_artifact, set_current_owner
        set_current_owner("alice")
        save_artifact("shared", "requirements", {"v": 1})
        set_current_owner("bob")
        save_artifact("shared", "requirements", {"v": 2})
        assert [s["id"] for s in list_sessions(owner="alice")] == ["shared"]
        assert list_sessions(owner="bob") == []

    def test_an_unowned_session_is_claimed_by_the_first_browser_to_write(self):
        from db.db_service import list_sessions, save_artifact, set_current_owner
        set_current_owner(None)
        save_artifact("drifting", "requirements", {"v": 1})
        set_current_owner("alice")
        save_artifact("drifting", "requirements", {"v": 2})
        assert [s["id"] for s in list_sessions(owner="alice")] == ["drifting"]


def test_the_app_never_lists_sessions_without_an_owner():
    """A missing `owner=` here is how one visitor sees another's projects.

    The default is no filter, because the owner console needs it; so the
    client app has to pass a token at every call, and only a reading of the
    source can say whether it does.
    """
    import pathlib
    import re
    src = (pathlib.Path(__file__).resolve().parents[1]
           / "ui" / "main_ui.py").read_text()
    calls = re.findall(r"list_sessions\(([^)]*)\)", src, re.S)
    real = [c for c in calls if "*args" not in c]
    assert real, "no call found -- has the resume picker moved?"
    for call in real:
        assert "owner=" in call, f"list_sessions called without an owner: {call}"
