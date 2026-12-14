"""Design defects that can be found without asking a model.

Why
---
Across the five stored CREWAI designs the quality gate raised nine issues, and
all nine were dangling references: something named with no counterpart where
one would have to be. Finding them cost a quality crew and then a repair
kickoff, and a repair kickoff is about 45% of a run (measured: the same
project took 599s and 184 calls with one, 333s and 105 without).

Two of the three classes are mechanically detectable, so they do not need to
be bought:

  * a screen the design defines that nothing navigates to. Six such screens
    sit in the five stored designs, and one of them -- `Moderation Queue` in
    project 4 -- is verbatim one of the nine issues the gate charged a repair
    cycle to find.
  * an affordance whose storage is missing from the schema: the wishlist heart
    with no favorites table, the 'Popular' sort with no popularity column, the
    'Forgot password?' link with no reset-token table.

Run before the gate, each defect caught is a repair pass not paid for, which
is why this lowers cost and raises coherence with one mechanism rather than
trading one against the other.

Scope, honestly
---------------
`unbacked_affordances` is a keyword heuristic over a closed map built from the
defects actually measured. It finds an affordance of a named kind whose
storage is absent; it does not find every unsupported affordance, and it says
nothing about whether an existing column is the RIGHT one. The third class --
a constraint that contradicts a flow, such as `carts.user_id NOT NULL` against
a design that lets guests add to a cart -- is a constraint question and
belongs to `check_foreign_keys`, not here.

The checks are conservative by design: a miss costs what it costs today, while
a false positive sends a sound design back for no reason. The patterns were
narrowed until the one run the gate passed on its own merits -- project 5 --
came back clean, which cost some real finds: a bare "save" matched the submit
button on a form in two designs, "review" matched "review items" in prose,
and "follow" matched the middle of "following", so all three were dropped in
favour of the noun forms. `Saved Doctors List` in project 3 is a genuine
favourites feature that is now missed as a result. That trade is deliberate.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List, Optional, Set

# An affordance of this kind needs somewhere to put its data. Each entry is
# (what the design calls it, what the schema would have to name). Built from
# the measured defects, so every row has a run behind it; the cousins of those
# rows are included because the same omission is as likely for them.
AFFORDANCE_STORAGE: List[Dict[str, Any]] = [
    {"affordance": "save / wishlist / favourite",
     "pattern": r"wishlist|favou?rite|bookmark|\bheart\b",
     "needs": ("favorite", "favourite", "wishlist", "saved", "bookmark")},
    {"affordance": "password reset",
     "pattern": r"forgot password|reset password|password reset",
     "needs": ("reset", "password_reset", "recovery")},
    {"affordance": "sort or rank by popularity",
     "pattern": r"popular|trending|most[- ]viewed|best[- ]sell",
     "needs": ("popular", "view_count", "views", "rank", "score", "sales",
               "sold", "rating")},
    {"affordance": "rating or review",
     "pattern": r"\brating\b|star rating|write a review|\breviews\b",
     "needs": ("rating", "review", "score", "stars")},
    {"affordance": "comment",
     "pattern": r"\bcomment",
     "needs": ("comment", "reply", "message", "post")},
    {"affordance": "like or upvote",
     "pattern": r"\blikes\b|upvote|downvote|like button",
     "needs": ("like", "vote", "reaction")},
    {"affordance": "follow",
     "pattern": r"\bfollowers?\b|follow button|follow this",
     "needs": ("follow", "subscription", "subscriber")},
    {"affordance": "notification",
     "pattern": r"notification",
     "needs": ("notification", "alert", "message")},
]


def _text(component: Any) -> str:
    """Everything a component says about itself, lowercased."""
    if not isinstance(component, dict):
        return ""
    return " ".join(str(component.get(k) or "") for k in
                    ("name", "ref", "styling", "interaction")).lower()


def _screens(design: Any) -> List[Dict[str, Any]]:
    if not isinstance(design, dict):
        return []
    return [s for s in (design.get("screens") or []) if isinstance(s, dict)]


def schema_vocabulary(schema: Any) -> Set[str]:
    """Every table and column name in the schema, lowercased."""
    out: Set[str] = set()
    if not isinstance(schema, dict):
        return out
    for table in (schema.get("tables") or []):
        if not isinstance(table, dict):
            continue
        name = str(table.get("name") or "").lower()
        if name:
            out.add(name)
        for column in (table.get("columns") or []):
            if isinstance(column, dict):
                col = str(column.get("name") or "").lower()
                if col:
                    out.add(col)
                    out.add(f"{name}.{col}")
            elif isinstance(column, str):
                out.add(column.lower())
    return out


def unreachable_screens(design: Any) -> List[str]:
    """Screens nothing navigates to, excluding the entry screen.

    A screen counts as reachable when the global navigation lists it or any
    OTHER screen's text names it. The first screen is where the app opens, so
    it needs nobody to point at it.
    """
    screens = _screens(design)
    if len(screens) < 2:
        return []
    # `navigation` is a free-form field in the schema, so a model may return a
    # dict with "items", a bare list of screen names, or a single string. Every
    # other helper in this file tolerates the shapes it is given; this one used
    # to assume the dict and raised AttributeError on the other two, taking the
    # whole design check down with it.
    nav_field = design.get("navigation")
    if isinstance(nav_field, dict):
        nav_items = nav_field.get("items") or []
    elif isinstance(nav_field, (list, tuple)):
        nav_items = list(nav_field)
    elif isinstance(nav_field, str):
        nav_items = [nav_field]
    else:
        nav_items = []
    nav = " ".join(str(x) for x in nav_items)
    out: List[str] = []
    for index, screen in enumerate(screens):
        if index == 0:
            continue
        name = str(screen.get("name") or "").strip()
        if not name:
            continue
        elsewhere = nav + " " + " ".join(
            json.dumps(other, ensure_ascii=False)
            for position, other in enumerate(screens) if position != index)
        if not re.search(re.escape(name), elsewhere, re.I):
            out.append(name)
    return out


def unbacked_affordances(design: Any, schema: Any) -> List[Dict[str, str]]:
    """Affordances of a known kind whose storage the schema does not have.

    Empty when there is no schema to check against: this reports a mismatch
    between two artifacts and cannot invent the second one.
    """
    vocabulary = schema_vocabulary(schema)
    if not vocabulary:
        return []
    out: List[Dict[str, str]] = []
    reported: Set[str] = set()
    for screen in _screens(design):
        for component in (screen.get("key_components") or []):
            text = _text(component)
            if not text:
                continue
            for rule in AFFORDANCE_STORAGE:
                if rule["affordance"] in reported:
                    continue
                if not re.search(rule["pattern"], text):
                    continue
                if any(need in word for need in rule["needs"]
                       for word in vocabulary):
                    continue
                reported.add(rule["affordance"])
                out.append({
                    "screen": str(screen.get("name") or "?"),
                    "component": str(component.get("name") or "?"),
                    "affordance": rule["affordance"],
                    "needs": " or ".join(rule["needs"][:3]),
                })
    return out


def _singular(word: str) -> str:
    """Depluralisation good enough to match a table name against prose.

    The first version dropped a trailing "s" and nothing else, which turned
    `categories` into `categorie` and `specialties` into `specialtie` while a
    design says "category" and "specialty". Seven of the nineteen tables
    `orphan_tables` flagged across the twelve pooled runs were that bug and
    nothing else, so the -ies and -es endings are handled here.
    """
    if len(word) <= 3 or not word.endswith("s") or word.endswith("ss"):
        return word
    if word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("ches", "shes", "sses", "xes", "zes")):
        return word[:-2]
    return word[:-1]


def orphan_tables(design: Any, schema: Any) -> List[str]:
    """Tables the design never uses: the mirror image of `unbacked_affordances`.

    DELIBERATELY NOT in `defect_notes` or `summary`, and not part of the
    pre-registered composite. `defect_notes` is read by `agents/design_agent`
    and rebuilt by the crew path, so adding a check to it would change what
    both arms are told and therefore what the experiment measures. This is a
    candidate measure awaiting pre-registration in `evaluation/MEASURES.md`;
    wire it in only as a recorded apparatus change.

    Why it exists. `unbacked_affordances` counts one direction of
    design/schema inconsistency -- a design element with no storage behind it.
    Nothing counted the other direction, a table nothing on screen ever
    touches, and the gate's own reports raise both ("the design shows data the
    schema cannot store" and "the database includes favourites ... none of
    which any requirement asks for"). A one-directional measure favours
    whichever arm happens to err in the direction it cannot see.

    A table counts as used when every token of its name appears somewhere in
    the design, singularised, not necessarily adjacent: `note_comments` is
    used by a design that says "Comments" on a "Note Detail" screen. Matching
    the full table name as a substring instead would measure naming
    convention, not coverage -- it judged 14 of 21 tables orphaned in a design
    that plainly covered them.

    **IT FAILED VALIDATION. Do not use it as a defect measure.** Checked
    against the twelve pooled runs of `runs_pass_vs_framework` + `runs_p6`, it
    flagged nineteen tables, of which the gate's own reports name **none**.
    Seven were the depluralisation bug now fixed in `_singular`. Another seven
    are infrastructure that correctly has no screen -- `auth_tokens`,
    `user_sessions`, `password_reset_tokens`, `email_verification_tokens`,
    `audit_logs` -- and no exclusion rule for them is written here, because
    choosing one is a judgment that belongs in a pre-registration rather than
    in a helper. Five remain plausible, by inspection only. "No screen touches
    this table" is therefore not "this table is a defect", and the arm
    comparison built on this function in `evaluation/MEASURES.md` was
    withdrawn for that reason. It is kept, unwired, as the starting point for
    a measure that excludes infrastructure.
    """
    if not isinstance(schema, dict) or not isinstance(design, dict):
        return []
    words = set(re.findall(r"[a-z]+", json.dumps(design, ensure_ascii=False).lower()))
    words |= {_singular(w) for w in words}
    out: List[str] = []
    for table in (schema.get("tables") or []):
        if not isinstance(table, dict):
            continue
        name = str(table.get("name") or "").lower()
        tokens = [_singular(part) for part in name.split("_") if part]
        if tokens and not all(token in words for token in tokens):
            out.append(name)
    return out


def defect_notes(design: Any, schema: Any = None) -> List[str]:
    """The defects above, written as instructions for a redo."""
    notes = [
        f"Screen '{name}' cannot be reached: no other screen's interaction or "
        f"user_flow mentions it and the navigation does not list it. Either "
        f"add the control that opens it on the screen it belongs under, or "
        f"remove it."
        for name in unreachable_screens(design)
    ]
    notes += [
        f"Component '{d['component']}' on screen '{d['screen']}' offers "
        f"{d['affordance']}, but the database schema has no table or column "
        f"for it (expected something named {d['needs']}). Remove the "
        f"component, or keep it only if the schema is changed to store what "
        f"it needs."
        for d in unbacked_affordances(design, schema)
    ]
    return notes


def summary(design: Any, schema: Any = None) -> Dict[str, Any]:
    """The counts, for a report or a crew tool."""
    unreachable = unreachable_screens(design)
    unbacked = unbacked_affordances(design, schema)
    return {"screens": len(_screens(design)),
            "unreachable_screens": unreachable,
            "unbacked_affordances": [d["affordance"] for d in unbacked]}
