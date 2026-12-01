"""What every visitor asked this system to build -- for the owner, not the client.

The client-facing app is one Streamlit script; this console is another, and
nothing in the first imports or links to the second. That separation is the
access control. The alternatives both leak: a file under `pages/` is added to
the client app's own sidebar by Streamlit's page discovery, and a tenth tab in
`main_ui` sits beside the nine tabs the client already uses. There is no
authentication module in this system -- deliberately, since its absence is a
finding the thesis reports -- so the passcode here is a lock on a door, not an
identity. It is read from the environment, compared in constant time, and
announced loudly when it is unset rather than defaulting to open in silence.

What the console can show is bounded by what was stored, which is why this
module is separate from the page that renders it: these functions are the
answer to "what did people ask for", and they are testable without Streamlit.

A session's requirements artifact is the chat's outcome, so what a visitor
wanted is answerable for every session that got that far. The conversation
itself was not persisted before today: `chat_history` lived in
`st.session_state` and died with the browser tab. Sessions older than that
have no transcript and no reading can recover one -- the console says so per
session rather than showing an empty box.
"""
from __future__ import annotations

import hmac
import os
import re
from typing import Any, Dict, List, Optional, Tuple

# The pipeline's stages in the order a session passes through them. The
# furthest one present is how far that visitor actually got.
STAGES: Tuple[str, ...] = (
    "requirements",
    "design",
    "cycle_plan",
    "quality_report",
    "support_governance",
)

STAGE_LABELS: Dict[str, str] = {
    "requirements": "Requirements",
    "design": "Design",
    "cycle_plan": "Plan",
    "quality_report": "Quality",
    "support_governance": "Support",
}

CHAT_KIND = "chat"
PASSCODE_ENV = "OWNER_CONSOLE_PASSCODE"

_ARABIC = re.compile(r"[؀-ۿ]")


# ---------------------------------------------------------------------------
# The lock
# ---------------------------------------------------------------------------

def passcode_configured() -> bool:
    """Whether a passcode exists to check against."""
    return bool((os.environ.get(PASSCODE_ENV) or "").strip())


def passcode_ok(given: str) -> bool:
    """Constant-time check. False when nothing is configured to match.

    An unset passcode must not make every string correct, which is what a
    plain `==` against "" would do. Whether an unprotected console opens at
    all is the page's decision, not this function's.
    """
    expected = (os.environ.get(PASSCODE_ENV) or "").strip()
    if not expected:
        return False
    return hmac.compare_digest(str(given or "").strip(), expected)


# ---------------------------------------------------------------------------
# Reading one session
# ---------------------------------------------------------------------------

def feature_names(requirements: Optional[Dict[str, Any]]) -> List[str]:
    """The features a visitor asked for, by whichever key names them.

    Requirements come from a model, so the key is not guaranteed: observed
    payloads use "name", and "title" and a bare string both appear in tests
    and older rows.
    """
    # A string here would iterate character by character, which is how a
    # model answering "features" in prose turns into 40 one-letter features.
    items = (requirements or {}).get("features")
    out: List[str] = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, str):
            name = item
        elif isinstance(item, dict):
            name = (item.get("name") or item.get("title")
                    or item.get("feature") or "")
        else:
            name = ""
        name = str(name).strip()
        if name:
            out.append(name)
    return out


def role_names(requirements: Optional[Dict[str, Any]]) -> List[str]:
    items = (requirements or {}).get("user_roles")
    out: List[str] = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, str):
            name = item
        elif isinstance(item, dict):
            name = item.get("role") or item.get("name") or ""
        else:
            name = ""
        name = str(name).strip()
        if name:
            out.append(name)
    return out


def table_count(requirements: Optional[Dict[str, Any]]) -> int:
    """Tables in the schema the requirements carry, if they carry one."""
    schema = (requirements or {}).get("database_schema")
    if isinstance(schema, dict):
        tables = schema.get("tables")
        if isinstance(tables, list):
            return len(tables)
        return len(schema)
    if isinstance(schema, list):
        return len(schema)
    return 0


def script_of(text: str) -> str:
    """"ar" when the visitor wrote Arabic, "en" when they wrote Latin.

    The interface offers both languages, and which one a visitor chose is part
    of the record -- it is also the only evidence left of the language the
    conversation was held in, now that the conversation itself is gone.
    """
    if _ARABIC.search(text or ""):
        return "ar"
    if re.search(r"[A-Za-z]", text or ""):
        return "en"
    return ""


def reached(artifacts: Dict[str, Any]) -> str:
    """The furthest stage this session produced, or "" for none."""
    furthest = ""
    for stage in STAGES:
        if isinstance(artifacts.get(stage), dict) and artifacts[stage]:
            furthest = stage
    return furthest


def failing_checks(report: Optional[Dict[str, Any]]) -> List[str]:
    """Checklist entries the reviewer marked false.

    Deliberately a copy of `utils.fix_gaps.failing_checks` rather than an
    import: this console must stay readable from a database alone, and
    `utils.fix_gaps` pulls in the repair machinery it has no use for.
    """
    checklist = (report or {}).get("checklist")
    if not isinstance(checklist, dict):
        return []
    return [name for name, passed in checklist.items() if not passed]


def transcript(chat: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    """The stored conversation as role/content pairs. Empty when none was saved."""
    msgs = (chat or {}).get("messages")
    out: List[Dict[str, str]] = []
    for msg in msgs if isinstance(msgs, list) else []:
        if not isinstance(msg, dict):
            continue
        content = str(msg.get("content") or "").strip()
        if not content:
            continue
        role = "assistant" if msg.get("role") == "assistant" else "user"
        out.append({"role": role, "content": content})
    return out


def summarise_session(session: Dict[str, Any],
                      artifacts: Dict[str, Any],
                      chat: Optional[Dict[str, Any]] = None,
                      usage: Optional[List[Dict[str, Any]]] = None
                      ) -> Dict[str, Any]:
    """One row of the history: who came, what they wanted, what it cost.

    `usage` is that session's model calls grouped by model. None and [] are
    not the same thing and must not be shown the same way: no metering was
    running when the older sessions ran, so their spend is unknown, which is
    not zero. `metered` carries that difference to the page.
    """
    req = artifacts.get("requirements") if isinstance(
        artifacts.get("requirements"), dict) else {}
    name = str((req or {}).get("project_name") or "").strip()
    features = feature_names(req)
    msgs = transcript(chat)
    quality = artifacts.get("quality_report") if isinstance(
        artifacts.get("quality_report"), dict) else {}
    failing = failing_checks(quality)
    stages = [s for s in STAGES
              if isinstance(artifacts.get(s), dict) and artifacts[s]]
    spend = summarise_usage(usage or [])
    return {
        "session_id": str(session.get("id") or ""),
        "first_seen": str(session.get("created_at") or "")[:19],
        "last_seen": str(session.get("updated_at") or "")[:19],
        "app_name": name,
        "language": script_of(name),
        "features": features,
        "feature_count": len(features),
        "roles": role_names(req),
        "tables": table_count(req),
        "stages": stages,
        "reached": reached(artifacts),
        "complete": len(stages) == len(STAGES),
        "revisions": int(session.get("artifact_count") or 0),
        "failing_checks": failing,
        "issue_count": len((quality or {}).get("issues") or []),
        "required_fixes": len((quality or {}).get("required_fixes") or []),
        "reviewed": bool(quality),
        "turns": len(msgs),
        "transcript": msgs,
        "artifacts": artifacts,
        "metered": bool(usage),
        "calls": spend["calls"],
        "tokens": spend["tokens"],
        "cost_usd": spend["cost_usd"],
        "unpriced_models": spend["unpriced_models"],
        "models": spend["models"],
    }


# ---------------------------------------------------------------------------
# Reading all of them
# ---------------------------------------------------------------------------

def summarise_usage(usage: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Totals for one session's model calls, priced by the current card."""
    from core.usage_meter import summarise
    return summarise(usage)


def corpus_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The totals above the table, so the shape of the record is visible at once."""
    named = [r for r in rows if r["app_name"]]
    reviewed = [r for r in rows if r["reviewed"]]
    days = sorted({r["first_seen"][:10] for r in rows if r["first_seen"]})
    metered = [r for r in rows if r.get("metered")]
    priced = [r for r in metered if r.get("cost_usd") is not None]
    return {
        # Spend is totalled over the metered sessions only, and the count of
        # them travels with it: a total that silently averaged in sessions
        # nobody measured would read as if the whole corpus cost that much.
        "metered": len(metered),
        "unmetered": len(rows) - len(metered),
        "calls": sum(r.get("calls") or 0 for r in metered),
        "tokens": sum(r.get("tokens") or 0 for r in metered),
        "cost_usd": sum(r["cost_usd"] for r in priced) if priced else None,
        "unpriced_models": sorted({m for r in metered
                                   for m in (r.get("unpriced_models") or [])}),
        "sessions": len(rows),
        "named_apps": len(named),
        "complete": sum(1 for r in rows if r["complete"]),
        "abandoned_at_chat": sum(1 for r in rows if not r["app_name"]),
        "reviewed": len(reviewed),
        "clean_reviews": sum(1 for r in reviewed if not r["failing_checks"]),
        "features_requested": sum(r["feature_count"] for r in rows),
        "with_transcript": sum(1 for r in rows if r["turns"]),
        "arabic": sum(1 for r in named if r["language"] == "ar"),
        "english": sum(1 for r in named if r["language"] == "en"),
        "first_day": days[0] if days else "",
        "last_day": days[-1] if days else "",
    }


def history(limit: int = 500) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Every session the store holds, newest first, with its totals.

    Imported here rather than at module scope so the summarising functions
    above can be tested without a database behind them.
    """
    from db.db_service import (list_sessions, load_session_artifacts,
                               get_latest_artifact, usage_by_session)

    rows: List[Dict[str, Any]] = []
    spend = usage_by_session() or {}
    for session in list_sessions(limit=limit,
                                 resumable_only=False) or []:
        sid = session.get("id") or ""
        if not sid:
            continue
        artifacts = load_session_artifacts(sid) or {}
        chat = get_latest_artifact(sid, CHAT_KIND)
        rows.append(summarise_session(session, artifacts, chat,
                                      spend.get(sid)))
    return rows, corpus_summary(rows)


def money(amount: Optional[float]) -> str:
    """A cost for display. "—" when it was never measured, not "$0.00".

    Sub-cent spends are real and common -- a chat turn costs a fraction of a
    cent -- so a figure under a cent is shown to four places rather than
    rounded away to nothing.
    """
    if amount is None:
        return "\u2014"
    if amount and amount < 0.01:
        return f"${amount:.4f}"
    return f"${amount:,.2f}"


def thousands(n: Optional[int]) -> str:
    """A token count for display, blank where nothing was metered."""
    if not n:
        return "\u2014"
    return f"{int(n):,}"


def matches(row: Dict[str, Any], needle: str) -> bool:
    """Free-text filter over the fields a person would search by."""
    needle = (needle or "").strip().casefold()
    if not needle:
        return True
    haystack = " ".join([row["session_id"], row["app_name"],
                         " ".join(row["features"]), " ".join(row["roles"])])
    return needle in haystack.casefold()
