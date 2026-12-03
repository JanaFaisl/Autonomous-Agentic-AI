"""A real SQLAlchemy-backed db_service on a temporary sqlite file.

`tests/test_db_service.py` forces `SQLALCHEMY_AVAILABLE = False`, so it only
ever exercises the sqlite3 fallback. SQLAlchemy is installed, so the app runs
the other branch; this fixture runs it, offline, against a file in tmp_path.
"""
import sqlite3

import pytest


@pytest.fixture
def sa_db(tmp_path, monkeypatch):
    import db.db_service as db_mod
    if not db_mod.SQLALCHEMY_AVAILABLE:
        pytest.skip("sqlalchemy not installed; nothing to exercise")
    path = tmp_path / "sa.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{path}")
    monkeypatch.setattr(db_mod, "_ENGINE", None, raising=False)
    monkeypatch.setattr(db_mod, "_SessionLocal", None, raising=False)
    monkeypatch.setattr(db_mod, "_sqlite_conn", None, raising=False)
    monkeypatch.setattr(db_mod, "_owner_column_ready", False, raising=False)
    monkeypatch.setattr(db_mod, "_portfolio_ready", False, raising=False)
    monkeypatch.setattr(db_mod, "_usage_ready", False, raising=False)
    monkeypatch.setattr(db_mod, "_CURRENT_OWNER", None, raising=False)
    yield db_mod, path
    if db_mod._ENGINE is not None:
        db_mod._ENGINE.dispose()
    db_mod._ENGINE = None
    db_mod._SessionLocal = None


def raw(path, sql, params=()):
    conn = sqlite3.connect(str(path))
    try:
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()
