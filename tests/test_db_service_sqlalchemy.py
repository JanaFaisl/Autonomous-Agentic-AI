"""db_service on the SQLAlchemy branch, which the app actually runs.

The sqlite3-fallback tests in test_db_service.py never reach this code. The
failing counterparts (owner stamping, legacy databases, updated_at) are in
test_known_defects.py.
"""
from tests.sa_fixture import sa_db, raw  # noqa: F401  (fixture)
from tests.conftest import SAMPLE_REQUIREMENTS


def test_artifact_round_trips_and_versions_increment(sa_db):
    db, _ = sa_db
    assert db.save_artifact("s1", "requirements", SAMPLE_REQUIREMENTS) == 1
    assert db.save_artifact("s1", "requirements", {"v": 2}) == 2
    assert db.get_latest_artifact("s1", "requirements") == {"v": 2}


def test_unscoped_listing_shows_a_session_with_artifacts(sa_db):
    db, _ = sa_db
    db.save_artifact("s1", "requirements", SAMPLE_REQUIREMENTS)
    listed = db.list_sessions()
    assert [s["id"] for s in listed] == ["s1"]
    assert listed[0]["kinds"] == ["requirements"]
    assert listed[0]["artifact_count"] == 1


def test_a_session_without_artifacts_is_not_listed(sa_db):
    db, _ = sa_db
    db.save_click("s1", "Home", "Go")
    assert db.list_sessions() == []


def test_sqlalchemy_branch_is_the_one_under_test(sa_db):
    db, path = sa_db
    db.save_artifact("s1", "requirements", {})
    assert db.SQLALCHEMY_AVAILABLE is True
    assert db._sqlite_conn is None            # the fallback was never opened
    assert raw(path, "select count(*) from sessions") == [(1,)]
