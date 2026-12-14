"""Regression guards for defects a review found, reproduced, and this change fixed.

Each test was written while the bug was still live and failed for the reason its
name states; none was weakened, skipped or xfailed to pass. They are green now
because the production code was fixed, and each one is here so it cannot come
back quietly:

* `db/db_service.py` -- the SQLAlchemy branch of `_ensure_session` stamped no
  `owner`, never ran the `owner` column migration, and never advanced
  `updated_at`. Every visitor's resume picker was empty, and on a database older
  than the column every write failed silently and returned 0.
* `core/design_checks.py` -- `navigation` given as a list or a string raised
  AttributeError and took the whole design check down.
* `utils/code_scaffold.py` / `utils/acceptance_tests.py` -- two copies of the
  "is this primary key autoincrement" rule disagreed for `tinyint`, `mediumint`
  and the `unsigned` variants, so a generated test suite contradicted the
  generated routes it tests.
* `utils/self_heal.py` -- an empty or table-less replacement counted as a
  repair, emptying the schema while reporting success.
* `evaluation/report.py` -- a valid JSON report of the wrong shape raised
  instead of being skipped, losing a whole condition's figure.

The file this replaces was named for the defects being open. If one of these
tests goes red again, the bug in its docstring is back.
"""
import copy
import json

from tests.sa_fixture import sa_db, raw  # noqa: F401  (fixture)
from tests.conftest import SAMPLE_REQUIREMENTS, SAMPLE_DB_SCHEMA


# --- Finding 1: db/db_service.py:288-291 (SQLAlchemy branch) ----------------

def test_sqlalchemy_path_stamps_owner_on_new_sessions(sa_db):
    """F1: _ensure_session adds Session(id=sid) without owner."""
    db, path = sa_db
    db.set_current_owner("tok-a")
    assert db.save_artifact("s1", "requirements", SAMPLE_REQUIREMENTS) == 1
    assert raw(path, "select owner from sessions where id='s1'") == [("tok-a",)]


def test_sqlalchemy_path_lists_a_browsers_own_session_by_owner(sa_db):
    """F1: the resume picker, which always passes owner, sees nothing."""
    db, _ = sa_db
    db.set_current_owner("tok-a")
    db.save_artifact("s1", "requirements", SAMPLE_REQUIREMENTS)
    assert [s["id"] for s in db.list_sessions(owner="tok-a")] == ["s1"]


def test_sqlalchemy_path_never_offers_one_browser_the_others_session(sa_db):
    """F1 companion: isolation must hold alongside the stamping fix."""
    db, _ = sa_db
    db.set_current_owner("tok-a")
    db.save_artifact("s1", "requirements", SAMPLE_REQUIREMENTS)
    db.set_current_owner("tok-b")
    db.save_artifact("s2", "requirements", SAMPLE_REQUIREMENTS)
    assert [s["id"] for s in db.list_sessions(owner="tok-a")] == ["s1"]
    assert [s["id"] for s in db.list_sessions(owner="tok-b")] == ["s2"]


def _make_legacy_db(path):
    """An app.db from before `sessions.owner` existed."""
    raw(path, "create table sessions (id varchar(64) primary key, "
              "created_at datetime not null, updated_at datetime not null)")
    raw(path, "insert into sessions values ('old', '2026-01-01 00:00:00', "
              "'2026-01-01 00:00:00')")


def test_legacy_database_without_owner_column_still_saves_artifacts(sa_db):
    """F1: no migration on the SQLAlchemy path; the INSERT/SELECT on
    sessions raises (no such column: sessions.owner) and save_artifact
    swallows it and returns 0."""
    db, path = sa_db
    _make_legacy_db(path)
    db.set_current_owner("tok-a")
    assert db.save_artifact("s_new", "requirements", SAMPLE_REQUIREMENTS) == 1


def test_legacy_database_keeps_its_old_session_after_upgrade(sa_db):
    """F1: a session created before the owner column existed stays usable."""
    db, path = sa_db
    _make_legacy_db(path)
    assert db.save_artifact("old", "requirements", SAMPLE_REQUIREMENTS) == 1
    assert [s["id"] for s in db.list_sessions()] == ["old"]


def test_resuming_and_extending_a_session_advances_updated_at(sa_db):
    """F1: nothing ever UPDATEs sessions, so updated_at stays at creation,
    although the picker sorts and displays by it."""
    db, path = sa_db
    db.save_artifact("s1", "requirements", SAMPLE_REQUIREMENTS)
    raw(path, "update sessions set updated_at='2020-01-01 00:00:00' where id='s1'")
    db.save_artifact("s1", "design", {"screens": []})
    (stamp,), = raw(path, "select updated_at from sessions where id='s1'")
    assert stamp > "2020-01-01 00:00:00"


# --- Finding 3: evaluation/report.py collect_sbr ----------------------------

def test_collect_sbr_skips_a_valid_json_report_that_lacks_required_keys(tmp_path):
    """F3: _load tolerates malformed JSON but not a wrong-shaped report;
    {"total": 3} raises KeyError('passed') and takes the whole summary down.
    (Judgement call: arguably a report without 'passed' should be skipped.)"""
    from evaluation.report import collect_sbr
    good = tmp_path / "runs" / "C" / "r1" / "sbr_report.json"
    bad = tmp_path / "runs" / "C" / "r2" / "sbr_report.json"
    for p in (good, bad):
        p.parent.mkdir(parents=True)
    good.write_text(json.dumps({"passed": 1, "total": 2, "sbr_percent": 50.0}))
    bad.write_text(json.dumps({"total": 3}))
    assert collect_sbr("C", tmp_path / "runs")["total"] == 2


def test_collect_sbr_skips_a_report_that_is_not_a_json_object(tmp_path):
    """F3: a JSON list passes _load and then fails on data["passed"]."""
    from evaluation.report import collect_sbr
    p = tmp_path / "runs" / "C" / "r1" / "sbr_report.json"
    p.parent.mkdir(parents=True)
    p.write_text("[1, 2]")
    assert collect_sbr("C", tmp_path / "runs") is None


# --- Finding 4: core/design_checks.py:131 -----------------------------------

def test_unreachable_screens_tolerates_navigation_given_as_a_list():
    """F4: (design.get("navigation") or {}).get("items") raises
    AttributeError for navigation == ["Home", "Profile"]."""
    from core import design_checks as dc
    design = {"screens": [{"name": "Home"}, {"name": "Profile"}],
              "navigation": ["Home", "Profile"]}
    assert dc.unreachable_screens(design) == []


def test_unreachable_screens_tolerates_navigation_given_as_a_string():
    from core import design_checks as dc
    design = {"screens": [{"name": "Home"}, {"name": "Profile"}],
              "navigation": "Home, Profile"}
    assert dc.unreachable_screens(design) == []


# --- Finding 6: autoincrement logic duplicated and divergent ----------------

def test_both_autoincrement_helpers_agree_on_every_pk_type():
    """F6: utils/code_scaffold._pk_is_autoincrement and
    utils/acceptance_tests._is_autoincrement disagree on tinyint, mediumint
    and 'integer unsigned' (scaffold's set lacks the first two and splits only
    on '(', not on whitespace)."""
    from utils.code_scaffold import _pk_is_autoincrement
    from utils.acceptance_tests import _is_autoincrement
    types = ["integer", "INT", "int(11)", "bigint", "smallint", "serial",
             "bigserial", "tinyint", "mediumint", "integer unsigned",
             "int unsigned", "bigint unsigned", "uuid", "varchar(36)",
             "text", "", None]
    disagree = {}
    for t in types:
        table = {"columns": [{"name": "id", "type": t, "pk": True}]}
        a, b = _pk_is_autoincrement(table, "id"), _is_autoincrement(table, "id")
        if a != b:
            disagree[t] = (a, b)
    assert disagree == {}, f"(scaffold, acceptance) differ for: {disagree}"


# --- Finding 7: utils/self_heal.py:91-94 ------------------------------------

def _broken_requirements():
    r = copy.deepcopy(SAMPLE_REQUIREMENTS)
    r["database_schema"] = copy.deepcopy(SAMPLE_DB_SCHEMA)
    r["database_schema"]["tables"][1]["relationships"][0]["to_table"] = "ghost"
    return r


def test_self_heal_does_not_accept_an_empty_replacement_schema():
    """F7: {} has no "error" key, so it replaces the schema; fix_gaps also
    requires bool(result.get("tables"))."""
    from utils.self_heal import self_heal
    r = _broken_requirements()
    original = copy.deepcopy(r["database_schema"])
    out = self_heal(r, None, lambda req, d: {}, {"database": lambda req, m: {}},
                    max_rounds=1)
    assert out["requirements"]["database_schema"] == original
    assert out["rounds"][0]["healed_steps"] == []


def test_self_heal_does_not_accept_a_replacement_with_no_tables():
    """F7: {"tables": []} is accepted the same way."""
    from utils.self_heal import self_heal
    r = _broken_requirements()
    original = copy.deepcopy(r["database_schema"])
    out = self_heal(r, None, lambda req, d: {},
                    {"database": lambda req, m: {"tables": [], "assumptions": []}},
                    max_rounds=1)
    assert out["requirements"]["database_schema"] == original
