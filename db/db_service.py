"""
Database helper for prototype state persistence.
Convex-Chef-inspired schema: sessions + events + artifacts.
"""
import logging
import os
import json
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_sqlite_init_lock = threading.Lock()

# SQLite type mapping used by create_table_from_schema (defined once, not rebuilt per call)
_SQLITE_TYPE_MAP = {
    "UUID": "TEXT", "VARCHAR": "TEXT", "CHAR": "TEXT", "STRING": "TEXT", "TEXT": "TEXT",
    "INT": "INTEGER", "INTEGER": "INTEGER", "BIGINT": "INTEGER", "SMALLINT": "INTEGER",
    "BOOLEAN": "INTEGER", "BOOL": "INTEGER",
    "TIMESTAMP": "TEXT", "DATE": "TEXT", "DATETIME": "TEXT", "TIME": "TEXT",
    "JSON": "TEXT", "JSONB": "TEXT",
    "FLOAT": "REAL", "DOUBLE": "REAL", "DECIMAL": "REAL", "NUMERIC": "REAL", "REAL": "REAL",
}


def _quote_identifier(name: str) -> str:
    """Return a safely double-quoted SQL identifier with embedded quotes stripped."""
    return '"' + name.replace('"', '') + '"'

# Check if Streamlit is available (for error logging)
try:
    import streamlit as st
    STREAMLIT_AVAILABLE = True
except ImportError:
    STREAMLIT_AVAILABLE = False
    # Create a dummy st object for compatibility
    class _DummySt:
        session_state = type('obj', (object,), {})()
    st = _DummySt()

try:
    from sqlalchemy import (
        create_engine, Column, String, DateTime, Text, Integer, JSON,
        ForeignKey, Index
    )
    from sqlalchemy.dialects.postgresql import JSONB
    from sqlalchemy.orm import declarative_base, sessionmaker, relationship
    SQLALCHEMY_AVAILABLE = True
except ImportError:
    SQLALCHEMY_AVAILABLE = False
    # Fallback to simple SQLite if SQLAlchemy not available
    import sqlite3
    from typing import Dict, List, Optional

Base = None
_ENGINE = None
_SessionLocal = None

if SQLALCHEMY_AVAILABLE:
    Base = declarative_base()

def _now() -> datetime:
    return datetime.now(timezone.utc)

def get_database_url() -> str:
    """Get database URL from env or use SQLite fallback."""
    return os.getenv("DATABASE_URL", "sqlite:///./app.db")

def init_db() -> None:
    """Initialize database connection and create tables."""
    global _ENGINE, _SessionLocal
    if not SQLALCHEMY_AVAILABLE:
        # Fallback: use simple SQLite
        _init_sqlite_fallback()
        return
    
    if _ENGINE is not None:
        return
    
    url = get_database_url()
    # pool_pre_ping avoids stale connections in long-running Streamlit sessions
    _ENGINE = create_engine(url, pool_pre_ping=True, future=True)
    _SessionLocal = sessionmaker(bind=_ENGINE, autoflush=False, autocommit=False, future=True)
    Base.metadata.create_all(_ENGINE)
    # `create_all` only creates tables that are missing, so it never adds a
    # column to the existing `sessions` table. The ORM model declares `owner`,
    # which means every Session query names it -- so on a database older than
    # the column, every read and write through the ORM fails. This migration
    # ran on the fallback path only; here it is the difference between a
    # working store and one that silently returns 0 from save_artifact.
    _ensure_owner_column()

def db_session():
    """Get a database session."""
    if not SQLALCHEMY_AVAILABLE:
        return None
    if _SessionLocal is None:
        init_db()
    return _SessionLocal()

if SQLALCHEMY_AVAILABLE:
    class Session(Base):
        __tablename__ = "sessions"
        id = Column(String(64), primary_key=True)  # your session_id
        # The browser this session's work belongs to; see `set_current_owner`.
        # Nullable, because every session stored before it existed has none,
        # and because the harness writes sessions that belong to no browser.
        owner = Column(String(64), nullable=True)
        created_at = Column(DateTime, default=_now, nullable=False)
        updated_at = Column(DateTime, default=_now, onupdate=_now, nullable=False)

        events = relationship("Event", back_populates="session", cascade="all, delete-orphan")
        artifacts = relationship("Artifact", back_populates="session", cascade="all, delete-orphan")

    class Event(Base):
        __tablename__ = "events"
        id = Column(Integer, primary_key=True, autoincrement=True)
        session_id = Column(String(64), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False)

        # INPUT / CLICK / NAV
        type = Column(String(32), nullable=False)  # "input" | "click" | "navigation"
        screen = Column(String(128), nullable=True)
        field = Column(String(128), nullable=True)
        value = Column(Text, nullable=True)
        button = Column(String(256), nullable=True)
        nav_from = Column(String(128), nullable=True)
        nav_to = Column(String(128), nullable=True)

        created_at = Column(DateTime, default=_now, nullable=False)

        session = relationship("Session", back_populates="events")

    Index("ix_events_session_time", Event.session_id, Event.created_at.desc())
    Index("ix_events_session_type", Event.session_id, Event.type)

    class Artifact(Base):
        __tablename__ = "artifacts"
        id = Column(Integer, primary_key=True, autoincrement=True)
        session_id = Column(String(64), ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False)

        # "requirements" | "design" | "database_schema"
        kind = Column(String(32), nullable=False)
        version = Column(Integer, nullable=False, default=1)

        # Use JSONB when on Postgres; SQLAlchemy will handle it. SQLite will store as TEXT via fallback.
        payload_json = Column(JSON().with_variant(JSONB, "postgresql"), nullable=False)

        created_at = Column(DateTime, default=_now, nullable=False)

        session = relationship("Session", back_populates="artifacts")

    Index("ix_artifacts_session_kind_version", Artifact.session_id, Artifact.kind, Artifact.version.desc())

# Fallback SQLite implementation (simple, no SQLAlchemy)
_sqlite_conn = None

def _init_sqlite_fallback():
    """Initialize simple SQLite fallback if SQLAlchemy not available."""
    global _sqlite_conn
    if _sqlite_conn is not None:
        return
    with _sqlite_init_lock:
        if _sqlite_conn is not None:  # re-check after acquiring lock
            return

        # Inside the lock, not after it. The re-check used to be the whole
        # body of the `with`, so the connect and the CREATE TABLEs ran
        # unlocked: two threads could both pass the check, both connect, and
        # the second assignment would replace a connection the first was
        # already writing through. Streamlit runs script runs on threads, so
        # this was reachable, and the symptom would have been a write that
        # silently went to a discarded connection.
        _sqlite_conn = sqlite3.connect("app.db", check_same_thread=False)
        _sqlite_conn.row_factory = sqlite3.Row
        cursor = _sqlite_conn.cursor()
    
        # Create tables
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
    
        cursor.execute("""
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
            )
        """)
    
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS artifacts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                payload_json TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
            )
        """)
    
        # Create indexes
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS ix_events_session_time 
            ON events(session_id, created_at DESC)
        """)
    
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS ix_events_session_type 
            ON events(session_id, type)
        """)
    
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS ix_artifacts_session_kind_version 
            ON artifacts(session_id, kind, version DESC)
        """)
    
        _sqlite_conn.commit()


# Who the work belongs to.
#
# There is no authentication in this system, so there is no user to key on.
# What there is, is a browser: the app mints a token on first visit and keeps
# it in the page's URL, and every session that browser opens is stamped with
# it. That is not identity -- anyone holding the URL holds the token -- but it
# is enough for the one thing it has to do, which is stop the resume list
# offering one visitor the work of another.
#
# Set per script run by the app, like `core.direct_mode`'s switches, so the
# dozen call sites that save artifacts did not each have to grow a parameter.
# It stays None in the harness and in the owner console, and a row written
# with None belongs to nobody and is offered to nobody.
_CURRENT_OWNER: Optional[str] = None
_owner_column_ready = False


def set_current_owner(token: Optional[str]) -> None:
    """Stamp sessions created from here on with this browser's token."""
    global _CURRENT_OWNER
    _CURRENT_OWNER = str(token).strip() if token else None


def _ensure_owner_column() -> None:
    """Add `sessions.owner` to a database made before it existed.

    `CREATE TABLE` only runs for a new file, and app.db is older than this
    column, so the migration has to be its own step. ALTER TABLE ADD COLUMN
    raises once the column is there, which is the success case on every run
    after the first.
    """
    global _owner_column_ready
    if _owner_column_ready:
        return
    try:
        _run("ALTER TABLE sessions ADD COLUMN owner TEXT")
    except Exception:  # noqa: BLE001 -- already added, which is fine
        pass
    _owner_column_ready = True


def _ensure_session(sid: str) -> None:
    """Ensure a session exists, stamped with whoever is working in it."""
    if not SQLALCHEMY_AVAILABLE:
        # SQLite fallback
        if _sqlite_conn is None:
            _init_sqlite_fallback()
        _ensure_owner_column()
        cursor = _sqlite_conn.cursor()
        cursor.execute("INSERT OR IGNORE INTO sessions (id, owner) VALUES (?, ?)",
                       (sid, _CURRENT_OWNER))
        # A session that existed before the owner was known is claimed on the
        # next write, but never re-assigned: the first browser to work in it
        # keeps it.
        cursor.execute("UPDATE sessions SET owner = ? "
                       "WHERE id = ? AND (owner IS NULL OR owner = '')",
                       (_CURRENT_OWNER, sid))
        _sqlite_conn.commit()
        return

    with db_session() as s:
        obj = s.get(Session, sid)
        if obj is None:
            # The owner was missing here while the fallback branch above set
            # it, so on the SQLAlchemy path -- the one that actually runs when
            # SQLAlchemy is installed -- every session was stored ownerless and
            # `list_sessions(owner=...)` matched nothing. The resume picker was
            # empty for every visitor, with no error anywhere.
            s.add(Session(id=sid, owner=_CURRENT_OWNER))
        else:
            # A session that existed before the owner was known is claimed on
            # the next write, but never re-assigned: the first browser to work
            # in it keeps it. Same rule as the fallback branch.
            if _CURRENT_OWNER and not obj.owner:
                obj.owner = _CURRENT_OWNER
            # `updated_at` has `onupdate=_now`, which fires only when the row
            # is actually updated -- and nothing updated it after creation. The
            # resume picker orders by this column and shows it as "when", so a
            # session resumed and extended for an hour still sorted and
            # displayed as of its creation.
            obj.updated_at = _now()
        s.commit()

def save_input(session_id: str, screen: str, field: str, value: str) -> None:
    """Save an input event."""
    try:
        _ensure_session(session_id)
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cursor = _sqlite_conn.cursor()
            cursor.execute("""
                INSERT INTO events (session_id, type, screen, field, value)
                VALUES (?, ?, ?, ?, ?)
            """, (session_id, "input", screen, field, value))
            _sqlite_conn.commit()
            return
        
        with db_session() as s:
            s.add(Event(
                session_id=session_id,
                type="input",
                screen=screen,
                field=field,
                value=value
            ))
            s.commit()
    except Exception as e:
        logger.error("save_input error: %s", e, exc_info=True)
        return

def save_click(session_id: str, screen: str, button: str) -> None:
    """Save a click event."""
    try:
        _ensure_session(session_id)
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cursor = _sqlite_conn.cursor()
            cursor.execute("""
                INSERT INTO events (session_id, type, screen, button)
                VALUES (?, ?, ?, ?)
            """, (session_id, "click", screen, button))
            _sqlite_conn.commit()
            return

        with db_session() as s:
            s.add(Event(
                session_id=session_id,
                type="click",
                screen=screen,
                button=button
            ))
            s.commit()
    except Exception as e:
        logger.error("save_click error: %s", e, exc_info=True)
        return

def save_navigation(session_id: str, from_screen: str, to_screen: str) -> None:
    """Save a navigation event."""
    try:
        _ensure_session(session_id)
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cursor = _sqlite_conn.cursor()
            cursor.execute("""
                INSERT INTO events (session_id, type, nav_from, nav_to)
                VALUES (?, ?, ?, ?)
            """, (session_id, "navigation", from_screen, to_screen))
            _sqlite_conn.commit()
            return

        with db_session() as s:
            s.add(Event(
                session_id=session_id,
                type="navigation",
                nav_from=from_screen,
                nav_to=to_screen
            ))
            s.commit()
    except Exception as e:
        logger.error("save_navigation error: %s", e, exc_info=True)
        return

def save_artifact(session_id: str, kind: str, payload: Dict[str, Any]) -> int:
    """Save a versioned JSON artifact. Returns the new version number, or 0 on error."""
    try:
        _ensure_session(session_id)
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cursor = _sqlite_conn.cursor()
            cursor.execute("""
                SELECT MAX(version) as max_version FROM artifacts
                WHERE session_id = ? AND kind = ?
            """, (session_id, kind))
            row = cursor.fetchone()
            next_version = (row[0] + 1) if row and row[0] else 1
            cursor.execute("""
                INSERT INTO artifacts (session_id, kind, version, payload_json)
                VALUES (?, ?, ?, ?)
            """, (session_id, kind, next_version, json.dumps(payload)))
            _sqlite_conn.commit()
            return next_version

        with db_session() as s:
            latest = (
                s.query(Artifact)
                .filter(Artifact.session_id == session_id, Artifact.kind == kind)
                .order_by(Artifact.version.desc())
                .first()
            )
            next_version = (latest.version + 1) if latest else 1
            s.add(Artifact(
                session_id=session_id,
                kind=kind,
                version=next_version,
                payload_json=payload
            ))
            s.commit()
            return next_version
    except Exception as e:
        logger.error("save_artifact error (session=%s, kind=%s): %s", session_id, kind, e, exc_info=True)
        return 0

def get_latest_artifact(session_id: str, kind: str) -> Optional[Dict[str, Any]]:
    """Get the latest version of an artifact. Returns None if not found or on error."""
    try:
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cursor = _sqlite_conn.cursor()
            cursor.execute("""
                SELECT payload_json FROM artifacts
                WHERE session_id = ? AND kind = ?
                ORDER BY version DESC
                LIMIT 1
            """, (session_id, kind))
            row = cursor.fetchone()
            if not row:
                return None
            return json.loads(row[0])

        with db_session() as s:
            latest = (
                s.query(Artifact)
                .filter(Artifact.session_id == session_id, Artifact.kind == kind)
                .order_by(Artifact.version.desc())
                .first()
            )
            if not latest:
                return None
            if isinstance(latest.payload_json, str):
                try:
                    return json.loads(latest.payload_json)
                except Exception:
                    logger.error("get_latest_artifact: failed to decode JSON for session=%s kind=%s", session_id, kind)
                    return None
            return latest.payload_json
    except Exception as e:
        logger.error("get_latest_artifact error (session=%s, kind=%s): %s", session_id, kind, e, exc_info=True)
        return None

# The same artifact has been saved under two different kinds: "cycle_plan" in
# one place and "plan" in another. Rather than migrate stored rows, read both
# and present one name, so a session saved either way still loads.
ARTIFACT_KIND_ALIASES: Dict[str, List[str]] = {
    "requirements": ["requirements"],
    "design": ["design"],
    "cycle_plan": ["cycle_plan", "plan"],
    "quality_report": ["quality_report"],
    "support_governance": ["support_governance"],
}

_CANONICAL_OF: Dict[str, str] = {alias: canonical
                                 for canonical, aliases
                                 in ARTIFACT_KIND_ALIASES.items()
                                 for alias in aliases}


def canonical_kind(kind: str) -> str:
    """The one name a stored kind is presented under. Unknown kinds pass through."""
    return _CANONICAL_OF.get(kind, kind)


def list_sessions(limit: int = 25,
                  resumable_only: bool = True,
                  owner: Optional[str] = None) -> List[Dict[str, Any]]:
    """Prior sessions, newest first, each with the artifact kinds it holds.

    Without this, nothing can resume. Artifacts were already being saved for
    every kind, and `get_latest_artifact` was already written, but the UI mints
    `session_{timestamp}` on every start -- so the key needed to find yesterday's
    work was gone the moment the app restarted. The store was never the gap; the
    way back into it was.

    `resumable_only` is the default because this list's first caller is the
    client's "continue earlier work" picker, which must offer only sessions it
    can actually reopen. A kind outside `ARTIFACT_KIND_ALIASES` is not
    loadable -- a saved chat transcript is the first of them -- so a session
    holding nothing else would be offered and then resume to nothing. Pass
    False to see the store as it is, which is what the owner console wants.

    `owner` scopes the listing to one browser's work. The client app always
    passes one, because the resume picker it fills must never offer a visitor
    somebody else's project; the owner console passes none, because seeing
    every session is its whole purpose. A session stamped with no owner --
    every session stored before this existed -- belongs to nobody and is
    offered to nobody, which is the safe direction for the default to fail in.
    """
    try:
        if not SQLALCHEMY_AVAILABLE:
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            _ensure_owner_column()
            cur = _sqlite_conn.cursor()
            where = "WHERE s.owner = ?" if owner else ""
            params = ([str(owner)] if owner else []) + [int(limit)]
            cur.execute(
                f"""
                SELECT s.id, s.created_at, s.updated_at,
                       GROUP_CONCAT(DISTINCT a.kind), COUNT(a.id)
                FROM sessions s LEFT JOIN artifacts a ON a.session_id = s.id
                {where}
                GROUP BY s.id
                HAVING COUNT(a.id) > 0
                ORDER BY s.updated_at DESC, s.id DESC
                LIMIT ?
                """,
                tuple(params),
            )
            listed: List[Dict[str, Any]] = []
            for r in cur.fetchall():
                # Canonical, so the label names what resuming will load:
                # a session saved both ways held one plan, not two.
                kinds = {canonical_kind(k)
                         for k in (r[3] or "").split(",") if k}
                if resumable_only:
                    kinds = {k for k in kinds if k in ARTIFACT_KIND_ALIASES}
                    if not kinds:
                        continue
                listed.append({"id": r[0], "created_at": r[1],
                               "updated_at": r[2], "kinds": sorted(kinds),
                               "artifact_count": r[4]})
            return listed

        with db_session() as s:
            query = s.query(Session.id, Session.created_at, Session.updated_at)
            if owner:
                query = query.filter(Session.owner == str(owner))
            rows = (query.order_by(Session.updated_at.desc())
                    .limit(int(limit) * 3).all())
            out: List[Dict[str, Any]] = []
            for sid, created, updated in rows:
                kinds = [k for (k,) in s.query(Artifact.kind)
                         .filter(Artifact.session_id == sid).distinct().all()]
                if not kinds:
                    continue          # a session with no artifacts is nothing to resume
                shown = {canonical_kind(k) for k in kinds}
                if resumable_only:
                    shown = {k for k in shown if k in ARTIFACT_KIND_ALIASES}
                    if not shown:
                        continue
                # Artifacts, not kinds. The SQLite branch returns
                # COUNT(artifacts.id) under this name and the owner console
                # shows it as "Revisions", so counting distinct kinds here
                # capped it at five and made a session that had been redone
                # a dozen times look like one that had been run once. The
                # two backends have to answer the same question.
                revisions = (s.query(Artifact)
                             .filter(Artifact.session_id == sid).count())
                out.append({"id": sid,
                            "created_at": str(created),
                            "updated_at": str(updated),
                            "kinds": sorted(shown),
                            "artifact_count": int(revisions)})
                if len(out) >= int(limit):
                    break
            return out
    except Exception:  # noqa: BLE001 -- a listing failure must not break the app
        return []


def _newest_by_canonical(rows) -> Dict[str, Any]:
    """Collapse (kind, payload_json) rows, oldest first, to newest per kind."""
    out: Dict[str, Any] = {}
    for kind, payload in rows:                 # oldest first, so newest wins
        canonical = _CANONICAL_OF.get(kind)
        if canonical is None:
            continue
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (ValueError, TypeError):
                continue
        if isinstance(payload, dict) and payload:
            out[canonical] = payload
    return out


def load_session_artifacts(session_id: str) -> Dict[str, Any]:
    """Every artifact of a session, keyed by canonical kind.

    Resolves the "cycle_plan" / "plan" split above. Which of two aliases is
    the newer is decided by the artifact's own autoincrement id -- not by the
    order of the alias list, and not by `version`, which is numbered per
    (session, kind) and so says nothing across two kinds. Taking the first
    alias that happened to exist returned the older plan whenever a session
    had been saved both ways, which two stored sessions had been.
    """
    try:
        rows = _run(
            f"""SELECT kind, payload_json FROM artifacts
                WHERE session_id = {_placeholder()}
                ORDER BY id ASC""",
            (session_id,), fetch=True)
    except Exception:  # noqa: BLE001 -- resuming must survive a query failure
        rows = None
    if rows is not None:
        return _newest_by_canonical(rows)

    # No usable query path. Alias order is the wrong tie-break, but a stale
    # plan is still worth more than no session at all.
    out: Dict[str, Any] = {}
    for canonical, aliases in ARTIFACT_KIND_ALIASES.items():
        for alias in aliases:
            payload = get_latest_artifact(session_id, alias)
            if isinstance(payload, dict) and payload:
                out[canonical] = payload
                break
    return out


def get_screen_state(session_id: str) -> Dict[str, Dict[str, str]]:
    """
    Reconstruct latest inputs per screen/field from event log.
    """
    state: Dict[str, Dict[str, str]] = {}
    try:
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cursor = _sqlite_conn.cursor()
            cursor.execute("""
                SELECT screen, field, value FROM events
                WHERE session_id = ? AND type = 'input'
                ORDER BY created_at ASC
            """, (session_id,))
            rows = cursor.fetchall()
            for row in rows:
                if row["screen"] and row["field"]:
                    state.setdefault(row["screen"], {})
                    state[row["screen"]][row["field"]] = row["value"] or ""
            return state
        
        with db_session() as s:
            rows = (
                s.query(Event)
                .filter(Event.session_id == session_id, Event.type == "input")
                .order_by(Event.created_at.asc())
                .all()
            )
            for r in rows:
                if not r.screen or not r.field:
                    continue
                state.setdefault(r.screen, {})
                state[r.screen][r.field] = r.value or ""
        return state
    except Exception as e:
        logger.error("get_screen_state error (session=%s): %s", session_id, e, exc_info=True)
        return {}

def clear_session(session_id: str) -> None:
    """Clear all data for a session."""
    try:
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cursor = _sqlite_conn.cursor()
            cursor.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            _sqlite_conn.commit()
            return
        
        with db_session() as s:
            obj = s.get(Session, session_id)
            if obj:
                s.delete(obj)
                s.commit()
    except Exception as e:
        logger.error("clear_session error (session=%s): %s", session_id, e, exc_info=True)


# ============================================================================
# Domain Data Layer: Dynamic table creation and CRUD operations
# ============================================================================

def create_table_from_schema(table_name: str, columns: List[Dict[str, Any]]) -> Tuple[bool, str]:
    """
    Create a domain table from schema definition.
    
    Args:
        table_name: Name of the table to create
        columns: List of column definitions with keys: name, type, pk, nullable, unique, default
    
    Returns:
        Tuple of (success: bool, error_message: str)
    """
    try:
        # Check if table already exists
        if table_exists(table_name):
            return False, "Table already exists"
        
        if not columns or len(columns) == 0:
            return False, "No columns defined in schema"
        
        # First pass: collect primary key columns
        pk_columns = []  # List of (col_name_escaped, sqlite_type, original_col_name) tuples
        
        for col in columns:
            if not isinstance(col, dict):
                continue
            col_name = col.get("name", "").strip()
            if not col_name:
                continue
            
            col_type = str(col.get("type", "TEXT")).strip().upper()
            base_type = col_type.split("(")[0].strip()
            sqlite_type = _SQLITE_TYPE_MAP.get(base_type, "TEXT")

            col_name_escaped = _quote_identifier(col_name)

            is_pk = col.get("pk") or col.get("primary_key") or False
            if is_pk:
                pk_columns.append((col_name_escaped, sqlite_type, col_name))

        # Build CREATE TABLE statement
        col_defs = []
        for col in columns:
            if not isinstance(col, dict):
                continue

            col_name = col.get("name", "").strip()
            if not col_name:
                continue

            col_type = str(col.get("type", "TEXT")).strip().upper()
            base_type = col_type.split("(")[0].strip()
            sqlite_type = _SQLITE_TYPE_MAP.get(base_type, "TEXT")
            
            col_name_escaped = _quote_identifier(col_name)

            col_def = f"{col_name_escaped} {sqlite_type}"
            
            # Check if this column should be a primary key
            is_pk = col.get("pk") or col.get("primary_key") or False
            
            # Add PRIMARY KEY inline ONLY if it's the single PK (not composite)
            if is_pk and len(pk_columns) == 1:
                col_def += " PRIMARY KEY"
                # If it's INTEGER PRIMARY KEY, make it AUTOINCREMENT
                if sqlite_type == "INTEGER":
                    col_def += " AUTOINCREMENT"
            
            # Add NOT NULL for primary keys or explicitly non-nullable columns
            nullable = col.get("nullable", True)
            if not nullable or is_pk:
                col_def += " NOT NULL"
            
            # Add UNIQUE (but not if it's already a PK)
            is_unique = col.get("unique") or False
            if is_unique and not is_pk:
                col_def += " UNIQUE"
            
            # Add DEFAULT
            default_val = col.get("default")
            if default_val is not None and default_val != "":
                if isinstance(default_val, bool):  # must come before int — bool is a subclass of int
                    col_def += f" DEFAULT {1 if default_val else 0}"
                elif isinstance(default_val, (int, float)):
                    col_def += f" DEFAULT {default_val}"
                elif isinstance(default_val, str) and default_val.strip().upper() in (
                        "CURRENT_TIMESTAMP", "CURRENT_DATE", "CURRENT_TIME"):
                    col_def += f" DEFAULT {default_val.strip().upper()}"  # keyword, not a string literal
                elif isinstance(default_val, str) and default_val.strip().lower() in ("now()", "current_timestamp()"):
                    col_def += " DEFAULT CURRENT_TIMESTAMP"  # PostgreSQL spelling the schema agent often emits
                elif isinstance(default_val, str) and default_val.strip().lower() in ("gen_random_uuid()", "uuid_generate_v4()"):
                    col_def += " DEFAULT (lower(hex(randomblob(16))))"  # SQLite has no uuid function
                elif isinstance(default_val, str):
                    default_val_escaped = default_val.replace("'", "''")
                    col_def += f" DEFAULT '{default_val_escaped}'"
                else:
                    default_val_escaped = str(default_val).replace("'", "''")
                    col_def += f" DEFAULT '{default_val_escaped}'"
            
            col_defs.append(col_def)
        
        if not col_defs:
            return False, "No valid column definitions found"
        
        # Handle composite primary keys (multiple PK columns)
        if len(pk_columns) > 1:
            # Composite primary key: add as separate constraint
            pk_col_names = [name for name, _, _ in pk_columns]
            pk_constraint = f', PRIMARY KEY ({", ".join(pk_col_names)})'
        else:
            pk_constraint = ""
        
        # Create table SQL
        create_sql = f'CREATE TABLE IF NOT EXISTS {_quote_identifier(table_name)} ({", ".join(col_defs)}{pk_constraint})'
        
        # Execute using appropriate connection method
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cur = _sqlite_conn.cursor()
            try:
                cur.execute(create_sql)
                _sqlite_conn.commit()
                return True, ""
            except Exception as e:
                return False, f"SQL Error: {str(e)}"
        else:
            # SQLAlchemy: use raw connection
            if _ENGINE is None:
                init_db()
            conn = _ENGINE.raw_connection()
            try:
                cur = conn.cursor()
                cur.execute(create_sql)
                conn.commit()
                cur.close()
                conn.close()
                return True, ""
            except Exception as e:
                conn.close()
                return False, f"SQL Error: {str(e)}"
        
    except Exception as e:
        return False, f"Unexpected error: {str(e)}"


def table_exists(table_name: str) -> bool:
    """Check if a domain table exists in the database."""
    try:
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cur = _sqlite_conn.cursor()
            cur.execute("""
                SELECT name FROM sqlite_master 
                WHERE type='table' AND name=? COLLATE NOCASE
            """, (table_name,))
            exists = cur.fetchone() is not None
            return exists
        else:
            # SQLAlchemy: use raw connection
            if _ENGINE is None:
                init_db()
            conn = _ENGINE.raw_connection()
            try:
                cur = conn.cursor()
                cur.execute("""
                    SELECT name FROM sqlite_master 
                    WHERE type='table' AND name=? COLLATE NOCASE
                """, (table_name,))
                exists = cur.fetchone() is not None
                cur.close()
                conn.close()
                return exists
            except Exception:
                conn.close()
                return False
    except Exception:
        return False


def list_domain_tables() -> List[str]:
    """List all domain tables (excludes system tables: sessions, events, artifacts,
    project_tables)."""
    try:
        system_tables = {"sessions", "events", "artifacts", "project_tables"}
        
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cur = _sqlite_conn.cursor()
            cur.execute("""
                SELECT name FROM sqlite_master
                WHERE type='table'
                AND name NOT LIKE 'sqlite_%'
                ORDER BY name
            """)
            tables = [row[0] for row in cur.fetchall() if row[0] not in system_tables]
            return tables
        else:
            # SQLAlchemy: use raw connection
            if _ENGINE is None:
                init_db()
            conn = _ENGINE.raw_connection()
            try:
                cur = conn.cursor()
                cur.execute("""
                    SELECT name FROM sqlite_master
                    WHERE type='table'
                    AND name NOT LIKE 'sqlite_%'
                    ORDER BY name
                """)
                tables = [row[0] for row in cur.fetchall() if row[0] not in system_tables]
                cur.close()
                conn.close()
                return tables
            except Exception:
                conn.close()
                return []
    except Exception:
        return []


def fetch_objects(table_name: str, limit: int = 50) -> List[Dict[str, Any]]:
    """Fetch rows from a domain table as list of dictionaries."""
    try:
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cur = _sqlite_conn.cursor()
            cur.execute(f'SELECT * FROM {_quote_identifier(table_name)} LIMIT ?', (limit,))
            rows = cur.fetchall()
            # Get column names
            col_names = [description[0] for description in cur.description]
            return [dict(zip(col_names, row)) for row in rows]
        else:
            # SQLAlchemy: use raw connection
            if _ENGINE is None:
                init_db()
            conn = _ENGINE.raw_connection()
            try:
                cur = conn.cursor()
                cur.execute(f'SELECT * FROM {_quote_identifier(table_name)} LIMIT ?', (limit,))
                rows = cur.fetchall()
                # Get column names
                col_names = [description[0] for description in cur.description]
                result = [dict(zip(col_names, row)) for row in rows]
                cur.close()
                conn.close()
                return result
            except Exception as e:
                conn.close()
                return []
    except Exception:
        return []


def insert_object(table_name: str, data: Dict[str, Any]) -> None:
    """Insert a new row into a domain table."""
    try:
        cols = list(data.keys())
        placeholders = ", ".join(["?"] * len(cols))
        cols_sql = ", ".join([_quote_identifier(col) for col in cols])
        values = [data[c] for c in cols]

        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cur = _sqlite_conn.cursor()
            cur.execute(f'INSERT INTO {_quote_identifier(table_name)} ({cols_sql}) VALUES ({placeholders})', values)
            _sqlite_conn.commit()
        else:
            # SQLAlchemy: use raw connection
            if _ENGINE is None:
                init_db()
            conn = _ENGINE.raw_connection()
            try:
                cur = conn.cursor()
                cur.execute(f'INSERT INTO {_quote_identifier(table_name)} ({cols_sql}) VALUES ({placeholders})', values)
                conn.commit()
                cur.close()
                conn.close()
            except Exception:
                conn.close()
                raise
    except Exception as e:
        if STREAMLIT_AVAILABLE and hasattr(st, 'session_state'):
            if "db_errors" not in st.session_state:
                st.session_state.db_errors = []
            st.session_state.db_errors.append(f"insert_object error: {str(e)}")
        raise


def get_table_columns(table_name: str) -> List[str]:
    """Get column names for a domain table."""
    try:
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cur = _sqlite_conn.cursor()
            cur.execute(f'PRAGMA table_info({_quote_identifier(table_name)})')
            columns = [row[1] for row in cur.fetchall()]
            return columns
        else:
            # SQLAlchemy: use raw connection
            if _ENGINE is None:
                init_db()
            conn = _ENGINE.raw_connection()
            try:
                cur = conn.cursor()
                cur.execute(f'PRAGMA table_info({_quote_identifier(table_name)})')
                columns = [row[1] for row in cur.fetchall()]
                cur.close()
                conn.close()
                return columns
            except Exception:
                conn.close()
                return []
    except Exception:
        return []


def count_rows(table_name: str) -> int:
    """Return the number of rows in a domain table, or -1 if it can't be counted."""
    sql = f'SELECT COUNT(*) FROM {_quote_identifier(table_name)}'
    try:
        if not SQLALCHEMY_AVAILABLE:
            # SQLite fallback
            if _sqlite_conn is None:
                _init_sqlite_fallback()
            cur = _sqlite_conn.cursor()
            cur.execute(sql)
            return int(cur.fetchone()[0])
        else:
            # SQLAlchemy: use raw connection
            if _ENGINE is None:
                init_db()
            conn = _ENGINE.raw_connection()
            try:
                cur = conn.cursor()
                cur.execute(sql)
                total = int(cur.fetchone()[0])
                cur.close()
                conn.close()
                return total
            except Exception:
                conn.close()
                return -1
    except Exception:
        return -1


# ----------------------------------------------------------------------
# Project table registry
#
# The database accumulates domain tables across every session, so listing the
# raw table names shows tables from unrelated past projects. This registry
# records which tables were created for which session, letting the UI show the
# current project's tables instead of everything ever created.
# ----------------------------------------------------------------------

_PROJECT_TABLES = "project_tables"


def _run(sql: str, params: tuple = (), fetch: bool = False):
    """Execute a single statement on whichever connection backend is available."""
    if not SQLALCHEMY_AVAILABLE:
        if _sqlite_conn is None:
            _init_sqlite_fallback()
        cur = _sqlite_conn.cursor()
        cur.execute(sql, params)
        rows = cur.fetchall() if fetch else None
        _sqlite_conn.commit()
        return rows

    if _ENGINE is None:
        init_db()
    conn = _ENGINE.raw_connection()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        rows = cur.fetchall() if fetch else None
        conn.commit()
        cur.close()
        return rows
    finally:
        conn.close()


def _ensure_project_registry() -> None:
    _run(
        f'CREATE TABLE IF NOT EXISTS {_quote_identifier(_PROJECT_TABLES)} ('
        "session_id TEXT NOT NULL, table_name TEXT NOT NULL, source TEXT, "
        "created_at TEXT, PRIMARY KEY (session_id, table_name))"
    )


def register_project_table(session_id: str, table_name: str, source: str = "") -> None:
    """Record that `table_name` belongs to this session's project.

    The registry is advisory: a failure here must never prevent the table itself
    from being created, so errors are swallowed.
    """
    if not session_id or not table_name:
        return
    try:
        _ensure_project_registry()
        _run(
            f'INSERT OR REPLACE INTO {_quote_identifier(_PROJECT_TABLES)} '
            "(session_id, table_name, source, created_at) VALUES (?, ?, ?, ?)",
            (session_id, table_name, source, _now().isoformat()),
        )
    except Exception as e:
        logger.debug("register_project_table failed for %s: %s", table_name, e)


def drop_domain_tables(names: List[str]) -> int:
    """Permanently drop the given domain tables (never the system tables) and their project registrations.

    Returns how many tables were dropped.
    """
    allowed = set(list_domain_tables())
    dropped = 0
    _ensure_project_registry()
    for name in names:
        if name not in allowed:
            continue
        try:
            _run(f"DROP TABLE IF EXISTS {_quote_identifier(name)}")
            _run(f"DELETE FROM {_quote_identifier(_PROJECT_TABLES)} WHERE table_name = ?", (name,))
            dropped += 1
        except Exception as e:
            logger.debug("drop_domain_tables failed for %s: %s", name, e)
    return dropped


def list_project_tables(session_id: str) -> List[str]:
    """Table names registered to this session, most recently added first."""
    if not session_id:
        return []
    try:
        _ensure_project_registry()
        rows = _run(
            f'SELECT table_name FROM {_quote_identifier(_PROJECT_TABLES)} '
            "WHERE session_id = ? ORDER BY created_at DESC",
            (session_id,),
            fetch=True,
        ) or []
        return [r[0] for r in rows]
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Portfolio: customers, projects, and which sessions belong to which project
# ---------------------------------------------------------------------------
# Resuming a session made work survive a restart, but a session is not a
# customer. The store knew `session_id`, `kind` and `payload` and nothing about
# who asked for the work or which piece of work it belonged to -- so there was
# a history with no owner. These three tables are the smallest thing that turns
# that history into a portfolio: a customer has projects, a project has
# sessions, and a session already has artifacts.
#
# Sessions are linked through a join table rather than a column on `sessions`,
# so no existing database needs altering to gain this.
_CUSTOMERS = "org_customers"
_PROJECTS = "org_projects"
_PROJECT_SESSIONS = "org_project_sessions"

PROJECT_STATUSES = ("enquiry", "active", "delivered", "on_hold", "cancelled")

_portfolio_ready = False


def _placeholder() -> str:
    """The parameter marker this backend wants.

    `_run` is shared with older code that hardcodes "?" for both backends,
    which silently only works because the default URL is SQLite. Rather than
    inherit that, these functions ask the engine's dialect and fall back to
    "?" when there is no engine to ask.
    """
    if not SQLALCHEMY_AVAILABLE or _ENGINE is None:
        return "?"
    try:
        return "?" if _ENGINE.dialect.paramstyle == "qmark" else "%s"
    except Exception:  # noqa: BLE001
        return "?"


def _ensure_portfolio() -> None:
    """Create the portfolio tables once per process. Safe to call repeatedly."""
    global _portfolio_ready
    if _portfolio_ready:
        return
    try:
        _run(f"""CREATE TABLE IF NOT EXISTS {_CUSTOMERS} (
                 id TEXT PRIMARY KEY,
                 name TEXT NOT NULL,
                 contact TEXT,
                 notes TEXT,
                 created_at TEXT NOT NULL)""")
        _run(f"""CREATE TABLE IF NOT EXISTS {_PROJECTS} (
                 id TEXT PRIMARY KEY,
                 customer_id TEXT NOT NULL,
                 name TEXT NOT NULL,
                 status TEXT NOT NULL,
                 notes TEXT,
                 created_at TEXT NOT NULL,
                 updated_at TEXT NOT NULL)""")
        _run(f"""CREATE TABLE IF NOT EXISTS {_PROJECT_SESSIONS} (
                 project_id TEXT NOT NULL,
                 session_id TEXT NOT NULL,
                 linked_at TEXT NOT NULL,
                 PRIMARY KEY (project_id, session_id))""")
        _portfolio_ready = True
    except Exception:  # noqa: BLE001 -- the app runs without a portfolio
        logger.error("portfolio tables unavailable", exc_info=True)


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def add_customer(name: str, contact: str = "", notes: str = "") -> Optional[str]:
    """Create a customer. Returns its id, or None on failure."""
    if not (name or "").strip():
        return None
    _ensure_portfolio()
    cid, p = _new_id("cus"), _placeholder()
    try:
        _run(f"INSERT INTO {_CUSTOMERS} (id, name, contact, notes, created_at) "
             f"VALUES ({p}, {p}, {p}, {p}, {p})",
             (cid, name.strip(), contact.strip(), notes.strip(),
              _now().isoformat()))
        return cid
    except Exception:  # noqa: BLE001
        logger.error("add_customer failed", exc_info=True)
        return None


def list_customers(limit: int = 100) -> List[Dict[str, Any]]:
    """Customers, newest first, each with how many projects it has."""
    _ensure_portfolio()
    p = _placeholder()
    try:
        rows = _run(
            f"""SELECT c.id, c.name, c.contact, c.notes, c.created_at,
                       (SELECT COUNT(*) FROM {_PROJECTS} pr
                        WHERE pr.customer_id = c.id)
                FROM {_CUSTOMERS} c
                ORDER BY c.created_at DESC LIMIT {p}""",
            (int(limit),), fetch=True) or []
        return [{"id": r[0], "name": r[1], "contact": r[2], "notes": r[3],
                 "created_at": r[4], "project_count": r[5]} for r in rows]
    except Exception:  # noqa: BLE001
        return []


def add_project(customer_id: str, name: str, status: str = "enquiry",
                notes: str = "") -> Optional[str]:
    """Create a project for a customer. Returns its id, or None on failure."""
    if not customer_id or not (name or "").strip():
        return None
    if status not in PROJECT_STATUSES:
        status = "enquiry"
    _ensure_portfolio()
    pid, p, now = _new_id("prj"), _placeholder(), _now().isoformat()
    try:
        _run(f"INSERT INTO {_PROJECTS} "
             f"(id, customer_id, name, status, notes, created_at, updated_at) "
             f"VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p})",
             (pid, customer_id, name.strip(), status, notes.strip(), now, now))
        return pid
    except Exception:  # noqa: BLE001
        logger.error("add_project failed", exc_info=True)
        return None


def set_project_status(project_id: str, status: str) -> bool:
    """Move a project along. Returns whether it was accepted."""
    if status not in PROJECT_STATUSES:
        return False
    _ensure_portfolio()
    p = _placeholder()
    try:
        _run(f"UPDATE {_PROJECTS} SET status = {p}, updated_at = {p} "
             f"WHERE id = {p}", (status, _now().isoformat(), project_id))
        return True
    except Exception:  # noqa: BLE001
        return False


def list_projects(customer_id: Optional[str] = None,
                  limit: int = 100) -> List[Dict[str, Any]]:
    """Projects, newest first, each with its customer and session count."""
    _ensure_portfolio()
    p = _placeholder()
    where, params = "", []
    if customer_id:
        where = f"WHERE pr.customer_id = {p}"
        params.append(customer_id)
    params.append(int(limit))
    try:
        rows = _run(
            f"""SELECT pr.id, pr.customer_id, c.name, pr.name, pr.status,
                       pr.notes, pr.created_at, pr.updated_at,
                       (SELECT COUNT(*) FROM {_PROJECT_SESSIONS} ps
                        WHERE ps.project_id = pr.id)
                FROM {_PROJECTS} pr
                LEFT JOIN {_CUSTOMERS} c ON c.id = pr.customer_id
                {where}
                ORDER BY pr.updated_at DESC LIMIT {p}""",
            tuple(params), fetch=True) or []
        return [{"id": r[0], "customer_id": r[1], "customer_name": r[2],
                 "name": r[3], "status": r[4], "notes": r[5],
                 "created_at": r[6], "updated_at": r[7],
                 "session_count": r[8]} for r in rows]
    except Exception:  # noqa: BLE001
        return []


def link_session_to_project(project_id: str, session_id: str) -> bool:
    """Record that a working session belongs to a project.

    This is the join that makes the portfolio real: a project's sessions are
    how its artifacts are found, since artifacts hang off sessions.
    """
    if not project_id or not session_id:
        return False
    _ensure_portfolio()
    p = _placeholder()
    try:
        _ensure_session(session_id)
        existing = _run(
            f"SELECT 1 FROM {_PROJECT_SESSIONS} "
            f"WHERE project_id = {p} AND session_id = {p}",
            (project_id, session_id), fetch=True)
        if existing:
            return True
        _run(f"INSERT INTO {_PROJECT_SESSIONS} "
             f"(project_id, session_id, linked_at) VALUES ({p}, {p}, {p})",
             (project_id, session_id, _now().isoformat()))
        _run(f"UPDATE {_PROJECTS} SET updated_at = {p} WHERE id = {p}",
             (_now().isoformat(), project_id))
        return True
    except Exception:  # noqa: BLE001
        logger.error("link_session_to_project failed", exc_info=True)
        return False


def project_sessions(project_id: str) -> List[str]:
    """A project's session ids, newest link first."""
    _ensure_portfolio()
    p = _placeholder()
    try:
        rows = _run(f"SELECT session_id FROM {_PROJECT_SESSIONS} "
                    f"WHERE project_id = {p} ORDER BY linked_at DESC",
                    (project_id,), fetch=True) or []
        return [r[0] for r in rows]
    except Exception:  # noqa: BLE001
        return []


def project_latest_artifacts(project_id: str) -> Dict[str, Any]:
    """The newest artifact of each kind anywhere in a project's sessions.

    A project is usually worked on across several sessions, so the current
    state of the work is not one session's artifacts but the latest of each
    kind across all of them -- which is what a portfolio has to be able to
    answer.

    Recency is taken from the artifact's own autoincrement id rather than from
    a timestamp: `artifacts.created_at` and the portfolio's `linked_at` are
    written in different formats (CURRENT_TIMESTAMP vs isoformat), so
    comparing them across tables would sort wrongly. The id is monotonic and
    needs no parsing. Link order is not used at all, because a session linked
    later may well hold older work.
    """
    _ensure_portfolio()
    p = _placeholder()
    try:
        rows = _run(
            f"""SELECT a.kind, a.payload_json
                FROM artifacts a
                JOIN {_PROJECT_SESSIONS} ps ON ps.session_id = a.session_id
                WHERE ps.project_id = {p}
                ORDER BY a.id ASC""",
            (project_id,), fetch=True) or []
    except Exception:  # noqa: BLE001
        return {}
    return _newest_by_canonical(rows)


# ---------------------------------------------------------------------------
# Token usage per session
#
# Nothing in the app path recorded what a session cost. The six agents each
# POST to the Messages API and read the text out of the reply, discarding
# `usage`; the evaluation harness meters its own runs at the HTTP layer, but
# that is a separate process and its numbers are per experiment, not per
# visitor. So the store knew what every visitor asked for and not what
# answering them spent.
#
# One row per model call, keyed by session. Rows, not a running total: a total
# can only be read, while rows can be grouped by model, counted, and re-priced
# when a rate card changes -- and prices do change, so the cost is derived at
# read time from the tokens, never frozen into the row.
# ---------------------------------------------------------------------------

_USAGE = "session_usage"
_usage_ready = False

USAGE_FIELDS = ("input_tokens", "output_tokens",
                "cache_creation_input_tokens", "cache_read_input_tokens")


def _ensure_usage() -> None:
    """Create the usage table once per process. Safe to call repeatedly."""
    global _usage_ready
    if _usage_ready:
        return
    try:
        _run(f"""CREATE TABLE IF NOT EXISTS {_USAGE} (
                 id INTEGER PRIMARY KEY AUTOINCREMENT,
                 session_id TEXT NOT NULL,
                 model TEXT NOT NULL,
                 input_tokens INTEGER NOT NULL DEFAULT 0,
                 output_tokens INTEGER NOT NULL DEFAULT 0,
                 cache_creation_input_tokens INTEGER NOT NULL DEFAULT 0,
                 cache_read_input_tokens INTEGER NOT NULL DEFAULT 0,
                 created_at TEXT NOT NULL)""")
        _run(f"CREATE INDEX IF NOT EXISTS ix_{_USAGE}_session "
             f"ON {_USAGE}(session_id)")
        _usage_ready = True
    except Exception:  # noqa: BLE001 -- the app runs without accounting
        logger.error("usage table unavailable", exc_info=True)


def record_usage(session_id: str, model: str,
                 usage: Dict[str, Any]) -> bool:
    """Store one model call's token counts. Never raises.

    Accounting must not be able to fail a user's request, so every error path
    here returns False and the caller carries on.
    """
    if not session_id or not model:
        return False
    counts = []
    for field in USAGE_FIELDS:
        try:
            counts.append(max(0, int((usage or {}).get(field) or 0)))
        except (TypeError, ValueError):
            counts.append(0)
    if not any(counts):
        return False          # a reply with no tokens is not a call to bill
    _ensure_usage()
    p = _placeholder()
    try:
        _run(f"""INSERT INTO {_USAGE}
                 (session_id, model, input_tokens, output_tokens,
                  cache_creation_input_tokens, cache_read_input_tokens,
                  created_at)
                 VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p})""",
             (str(session_id), str(model), *counts, _now().isoformat()))
        return True
    except Exception:  # noqa: BLE001
        logger.error("record_usage failed", exc_info=True)
        return False


def usage_by_session() -> Dict[str, List[Dict[str, Any]]]:
    """Every session's calls, grouped by model: {session_id: [{model, ...}]}.

    Grouped in SQL and fetched in one query, because the owner console reads
    every session at once and a per-session query there would be one round
    trip per row on screen.
    """
    _ensure_usage()
    try:
        rows = _run(
            f"""SELECT session_id, model, COUNT(*),
                       SUM(input_tokens), SUM(output_tokens),
                       SUM(cache_creation_input_tokens),
                       SUM(cache_read_input_tokens)
                FROM {_USAGE}
                GROUP BY session_id, model
                ORDER BY session_id""", (), fetch=True) or []
    except Exception:  # noqa: BLE001
        return {}
    out: Dict[str, List[Dict[str, Any]]] = {}
    for sid, model, calls, inp, outp, cw, cr in rows:
        out.setdefault(str(sid), []).append({
            "model": str(model),
            "calls": int(calls or 0),
            "input_tokens": int(inp or 0),
            "output_tokens": int(outp or 0),
            "cache_creation_input_tokens": int(cw or 0),
            "cache_read_input_tokens": int(cr or 0),
        })
    return out
