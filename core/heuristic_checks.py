"""Usability heuristics as deterministic checks, and why they are not scored.

Why this module exists, and why it is separate
----------------------------------------------
Every measure the project currently scores between the arms is saturated:
`req_has_screen`, `feature_fields`, `fk_checkable`, `undefined_component_refs`,
`off_palette_colors`, `off_set_icons`, `inert_screens` all sit at the ceiling
in both arms. Reading that as "the designs are finished" would be wrong, and
this module is the evidence. It checks the published usability heuristics that
`agents/design_agent.py`'s prompt does *not* name, and they are not saturated
at all: of 64 CREWAI screens, 43 carry a form input and 30 of those show no
sign of error handling; 40 carry a list and 24 have no empty state.

So the null between CREWAI and NOCREW_CYCLES is in part a property of the
instrument. We measured what the prompt already guarantees. That is a limit on
the measurement, not a verdict on the framework, and MEASURES.md section 10
states it in those terms.

It is a separate module from `core.design_checks` on purpose. `defect_notes`
and the run summary read `design_checks`, and both arms read those, so adding
a check there changes the treatment for every arm at once. Nothing here is
imported by an agent, a gate, a prompt or a summary: `tests/
test_heuristic_checks.py` asserts that, because the moment one of these
reaches a prompt it stops being a measurement and becomes part of what is
being measured.

Provenance of the rules
-----------------------
  * Nielsen, J. (1994). "Enhancing the explanatory power of usability
    heuristics." Proc. ACM CHI'94, 152-158. The ten heuristics, refined from a
    factor analysis of 249 usability problems; first published with Molich in
    1990.
  * Shneiderman, B., Plaisant, C., Cohen, M., Jacobs, S., Elmqvist, N. (2016).
    "Designing the User Interface", 6th ed., section 3.3.4 -- the eight Golden
    Rules, originally 1985.

Each function below names the heuristic it implements. Five of the eighteen
rules admit a mechanical check over `design.json`; the rest (match with the
real world, flexibility and efficiency, universal usability, reduce memory
load) do not, here or in the literature, and this module does not pretend to
cover them.

Precision, and what it cost
---------------------------
The first draft of these checks was eight one-line heuristics, and seven of
the eight were dominated by false positives: `Sign In` flagged for having no
back button, `Order Confirmation` flagged for a list with no empty state, a
search field flagged for no validation message, and `Icon Button` flagged as
inconsistent because two screens gave it two different icons -- which is what
a generic ref is for. Each narrowing below is a named false positive, kept in
the docstring so the rule cannot drift back.

The trade is the one `core.design_checks` already documents: a miss costs what
it costs today, a false positive sends a sound design back for no reason. Six
rounds of narrowing took the paired sweep from about 290 flags to 33, and each
exclusion below names the flag that bought it.

The calibration target is NOT the same, though, and that is deliberate.
`design_checks` is narrowed until the designs the gate passed on their own
merits come back clean, because its claim is "this design has a dangling
reference" and a sound design has none. The claim here is "this design does
not do what the published heuristics ask", and a design the gate passed can
still fail that -- the gate never asked. Forcing project 5 clean would delete
the finding. What is required instead is that every surviving flag be
defensible one by one, which is what `tests/test_heuristic_checks.py` asserts
screen by screen, and that the weakest surviving class be named rather than
counted silently: see `inputs_without_error_feedback`.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Set

from core.design_catalog import entry

#: Verbs that commit something a user would mind losing or repeating.
_COMMITTING = re.compile(
    r"\b(submit|save|pay|checkout|place order|upload|send|book|publish|"
    r"assign|approve|reject)\b", re.I)

#: Genuinely destructive, and deliberately NOT "sign out" / "log out": the
#: first draft flagged every Profile screen for not confirming a sign-out,
#: which no design guideline asks for.
_DESTRUCTIVE = re.compile(
    r"\b(delete|remove|deactivate|revoke|discard|clear all|wipe|"
    r"cancel (?:the )?(?:order|booking|appointment|subscription))\b", re.I)

#: Removal from a transient collection, which Shneiderman 6 answers with easy
#: reversal rather than with a confirmation: taking an item out of a cart or
#: un-bookmarking a note is undone by putting it back. The first draft
#: reported `Remove Item` on a Cart screen and `Remove Bookmark Button` on
#: Saved Notes; neither is a defect.
_REVERSIBLE_REMOVAL = re.compile(
    r"\b(cart|basket|bookmark|favou?rite|wishlist|saved|filter|chip|"
    r"selection|from the list)\b", re.I)

#: A list that holds a collection, as opposed to `List Row`, which is one
#: static row. A Profile screen's rows are account fields and cannot be
#: empty; keying on the catalog TYPE `List` put every Profile and Settings
#: screen in the report.
_COLLECTION_LISTS = {"Entity List", "Timeline"}

#: Navigation chrome shows the ACTIVE destination's icon, so the same bar
#: carries a different icon on every screen by design. All ten of the first
#: draft's consistency flags were a bottom navigation bar.
_NAV_CHROME = {"Bottom Navigation Bar", "Tab Bar"}

_BACKISH = re.compile(r"\b(back|cancel|close|dismiss|return|previous)\b", re.I)
_ERRORISH = re.compile(r"\b(error|invalid|required|validation|"
                       r"inline message|warning)\b", re.I)
_CLOSURE = re.compile(r"\b(success|confirmation|complete|completed|thank|"
                      r"receipt|done|submitted)\b", re.I)

#: A screen whose list cannot be empty by construction: it exists because
#: there is something in it. `Order Confirmation` was the false positive.
_NEVER_EMPTY = re.compile(r"\b(confirmation|receipt|summary|detail|details|"
                          r"checkout|success)\b", re.I)

#: Inputs a user fills in and can get wrong, so only free-entry controls.
#: Three exclusions, each a measured false positive. `Search Field`: a search
#: box with no validation message is not a defect, and flagging it put every
#: browse screen in the report. `Quantity Stepper` and `Dropdown`: a bounded
#: control cannot be given an invalid value, so there is nothing to diagnose
#: -- the stepper was the only input on the Cart screen, and the dropdowns
#: reported were a topic filter ("Narrows results to a topic") and a sort
#: order ("Changes sort order"), which are not forms at all.
_FORM_INPUTS = {"Text Input", "Password Input", "Date Picker"}

#: An input that states its own limit is practising error PREVENTION
#: (Shneiderman 5), which is a different rule from error recovery. "Limits
#: text to 200 characters" was reported as saying nothing about getting it
#: wrong, which reads the design unfairly.
_CONSTRAINT_STATED = re.compile(
    r"\b(limits?|limited|max|maximum|up to|at most|minimum|at least)\b", re.I)

#: The band `agents/design_agent.py`'s prompt itself states ("each with 6-12
#: meaningful components"), so this check asserts the prompt's own rule rather
#: than one of ours.
COMPONENT_BAND = (6, 12)


# ---------------------------------------------------------------------------
# shapes
# ---------------------------------------------------------------------------

def _screens(design: Any) -> List[Dict[str, Any]]:
    if not isinstance(design, dict):
        return []
    return [s for s in (design.get("screens") or []) if isinstance(s, dict)]


def _components(screen: Any) -> List[Dict[str, Any]]:
    if not isinstance(screen, dict):
        return []
    return [c for c in (screen.get("key_components") or []) if isinstance(c, dict)]


def _refs(screen: Any) -> Set[str]:
    return {" ".join(str(c.get("ref") or "").split())
            for c in _components(screen)} - {""}


def _types(screen: Any) -> Set[str]:
    out: Set[str] = set()
    for component in _components(screen):
        spec = entry(component.get("ref"))
        if spec and spec.get("type"):
            out.add(str(spec["type"]))
    return out


def _screen_text(screen: Any) -> str:
    return " ".join(str(c.get(k) or "") for c in _components(screen)
                    for k in ("name", "styling", "interaction"))


def _screen_label(screen: Any) -> str:
    return " ".join(str(screen.get(k) or "") for k in ("name", "purpose", "user_flow"))


def _nav_items(design: Any) -> List[str]:
    nav = design.get("navigation") if isinstance(design, dict) else None
    if not isinstance(nav, dict):
        return []
    return [str(i) for i in (nav.get("items") or []) if str(i).strip()]


def _is_nav_destination(screen: Any, design: Any) -> bool:
    """Matched in both directions, because the two vocabularies disagree.

    Every stored design names a navigation item `Home` and calls the screen
    behind it `Dashboard` or `Home Catalog`. A one-directional match flagged
    those screens as unreachable sub-screens, which they are not.
    """
    name = " ".join(str(screen.get("name") or "").split()).casefold()
    if not name:
        return False
    for item in _nav_items(design):
        label = " ".join(item.split()).casefold()
        if label and (label in name or name in label):
            return True
    return False


def _reached_from_another_screen(screen: Any, design: Any) -> bool:
    name = " ".join(str(screen.get("name") or "").split()).casefold()
    if not name:
        return False
    for other in _screens(design):
        if other is screen:
            continue
        if name in " ".join(_screen_text(other).split()).casefold():
            return True
    return False


# ---------------------------------------------------------------------------
# Nielsen 5 / Shneiderman 5 and 6: error prevention, easy reversal
# ---------------------------------------------------------------------------

def destructive_without_confirm(design: Any) -> List[str]:
    """A destructive action on a screen that offers no confirmation step.

    Narrowed twice. The first draft also triggered on the catalog ref
    `Destructive Button` alone; that ref is what a Sign Out button uses, and
    "confirm before signing out" is not a guideline -- it was 4 of the 6 flags
    on the paired sweep. It then still reported removal from a cart and from a
    bookmark list, which Shneiderman 6 answers with easy reversal rather than
    with a confirmation.
    """
    out: List[str] = []
    for screen in _screens(design):
        confirms = {"Confirm Dialog", "Bottom Sheet"} & _refs(screen)
        if confirms:
            continue
        for component in _components(screen):
            text = f"{component.get('name') or ''} {component.get('interaction') or ''}"
            if _REVERSIBLE_REMOVAL.search(f"{text} {_screen_label(screen)}"):
                continue
            if _DESTRUCTIVE.search(text):
                out.append(f"{screen.get('name')}: '{component.get('name')}' "
                           f"destroys data with no confirmation step")
                break
    return out


# ---------------------------------------------------------------------------
# Nielsen 1 / Shneiderman 3: visibility of system status, informative feedback
# ---------------------------------------------------------------------------

def committing_action_without_feedback(design: Any) -> List[str]:
    """A committing action with neither an acknowledgement nor a destination.

    A screen may legitimately acknowledge by navigating -- "Opens Order
    Confirmation" is feedback -- so a named destination counts and only a
    silent commit is reported.
    """
    out: List[str] = []
    for screen in _screens(design):
        text = _screen_text(screen)
        if not _COMMITTING.search(text):
            continue
        if {"Alert", "Banner", "Badge"} & _types(screen):
            continue
        if re.search(r"\bopens?\b|\bnavigates?\b", text, re.I):
            continue
        out.append(f"{screen.get('name')}: commits with no acknowledgement "
                   f"and no destination")
    return out


# ---------------------------------------------------------------------------
# Nielsen 3: user control and freedom
# ---------------------------------------------------------------------------

def no_back_affordance(design: Any) -> List[str]:
    """A screen a user can enter and not leave: a dead end.

    Three narrowings, each from a measured false positive.

    A navigation destination needs no back affordance, and the match runs in
    both directions because the two vocabularies disagree -- every stored
    design offers a nav item `Home` and calls the screen `Home Catalog` or
    `Dashboard`. One-directional matching flagged those.

    Only a screen some other screen navigates to is in scope, so an entry
    screen is not reported for lacking a way back to nothing.

    And the reported condition is a dead end, not a missing `Back Header`.
    `Sign In` is reached from `Profile` ("Ends session; opens Sign In") and has
    no back control, yet it is plainly not a trap: its own button opens Home.
    Nielsen 3 asks for a marked exit, so the check asks whether an exit exists
    at all -- a back control, a back-ish interaction, or any interaction that
    opens another screen.
    """
    out: List[str] = []
    names = {" ".join(str(s.get("name") or "").split()).casefold()
             for s in _screens(design)} - {""}
    for screen in _screens(design):
        if _is_nav_destination(screen, design):
            continue
        if not _reached_from_another_screen(screen, design):
            continue
        if "Back Header" in _refs(screen):
            continue
        text = _screen_text(screen)
        if _BACKISH.search(text):
            continue
        # An exit is an interaction that opens some OTHER screen of this design.
        here = " ".join(str(screen.get("name") or "").split()).casefold()
        haystack = " ".join(text.split()).casefold()
        if any(other != here and other in haystack for other in names):
            continue
        out.append(str(screen.get("name")))
    return out


# ---------------------------------------------------------------------------
# Nielsen 10 / 8: help, and not showing what is not there
# ---------------------------------------------------------------------------

def list_without_empty_state(design: Any) -> List[str]:
    """A list that can be empty, on a screen that does not say what then.

    Narrowed twice. Lists that cannot be empty by construction are excluded --
    an order confirmation's line items, a receipt, a detail screen's
    attributes. And the check now wants a COLLECTION, not the catalog type
    `List`: `List Row` is one static row, so keying on the type reported every
    Profile and Settings screen, whose rows are account fields.
    """
    out: List[str] = []
    for screen in _screens(design):
        if not (_COLLECTION_LISTS & _refs(screen)):
            continue
        if _NEVER_EMPTY.search(_screen_label(screen)):
            continue
        if "Empty State" in _refs(screen):
            continue
        if re.search(r"empty|no results|none yet|nothing|no items",
                     _screen_text(screen), re.I):
            continue
        out.append(str(screen.get("name")))
    return out


# ---------------------------------------------------------------------------
# Nielsen 9: help users recognise, diagnose and recover from errors
# ---------------------------------------------------------------------------

def inputs_without_error_feedback(design: Any) -> List[str]:
    """A form the user can submit wrong, with nothing said about getting it wrong.

    Narrowed three times. Only `_FORM_INPUTS` count, so a search box, a
    stepper and a sort dropdown no longer put every browse screen in the
    report; the screen must also commit something, since an input with no
    submit has nothing to validate against; and an input that states its own
    limit is excluded, because that is error prevention rather than silence.

    This is the weakest surviving check of the eight, and the reason is in the
    residue: the clear cases are forms (`Edit Profile`, `Admin Bouquet
    Editor`), and the arguable ones are comment and message composers, where
    "Accepts message text" plausibly leaves the error path to the platform.
    """
    out: List[str] = []
    for screen in _screens(design):
        if not (_FORM_INPUTS & _refs(screen)):
            continue
        text = _screen_text(screen)
        if not _COMMITTING.search(text):
            continue
        if _ERRORISH.search(text) or _CONSTRAINT_STATED.search(text):
            continue
        out.append(str(screen.get("name")))
    return out


# ---------------------------------------------------------------------------
# Nielsen 8: aesthetic and minimalist design -- the prompt's own band
# ---------------------------------------------------------------------------

def component_count_out_of_band(design: Any,
                                band: Iterable[int] = COMPONENT_BAND) -> List[str]:
    """Screens outside the component count the design prompt itself states.

    This is the one check of the eight that needed no narrowing, because it
    asserts a number the prompt names rather than a judgement of ours.
    """
    low, high = tuple(band)
    out: List[str] = []
    for screen in _screens(design):
        count = len(_components(screen))
        if not low <= count <= high:
            out.append(f"{screen.get('name')}: {count} components, "
                       f"outside {low}-{high}")
    return out


# ---------------------------------------------------------------------------
# Nielsen 4 / Shneiderman 1: consistency and standards
# ---------------------------------------------------------------------------

def inconsistent_icon_for_component(design: Any) -> List[str]:
    """The same component, named the same way, given two different icons.

    Narrowed twice. Keyed on (ref, name) and not on ref alone: `Icon Button`
    is a generic entry whose whole purpose is to carry a different icon per
    use, and keying on the ref reported 65 violations on the paired sweep,
    essentially all of them correct design. Navigation chrome is then excluded
    outright, because a bottom nav shows the ACTIVE destination's icon and so
    differs per screen by design -- all ten flags that survived the first
    narrowing were one navigation bar.
    """
    seen: Dict[tuple, str] = {}
    out: List[str] = []
    for screen in _screens(design):
        for component in _components(screen):
            ref = " ".join(str(component.get("ref") or "").split())
            if ref in _NAV_CHROME:
                continue
            name = " ".join(str(component.get("name") or "").split()).casefold()
            icon = str(component.get("icon") or "").strip().casefold()
            if not ref or not name or icon in ("", "none"):
                continue
            key = (ref, name)
            if key in seen and seen[key] != icon:
                out.append(f"'{component.get('name')}' carries icon "
                           f"'{seen[key]}' and '{icon}' ({screen.get('name')})")
            else:
                seen.setdefault(key, icon)
    return out


# ---------------------------------------------------------------------------
# Shneiderman 4: design dialogs to yield closure
# ---------------------------------------------------------------------------

def flow_without_closure(design: Any) -> List[str]:
    """A multi-step flow with no screen or message that ends it."""
    if not isinstance(design, dict):
        return []
    whole = " ".join(_screen_label(s) + " " + _screen_text(s)
                     for s in _screens(design))
    out: List[str] = []
    for screen in _screens(design):
        if "Progress Steps" not in _refs(screen):
            continue
        if _CLOSURE.search(whole):
            continue
        out.append(f"{screen.get('name')}: multi-step flow with no closure")
    return out


#: name -> (heuristic, function). Used by the tests and by any analysis
#: script; deliberately NOT consumed by any agent, gate, prompt or summary.
CHECKS = {
    "destructive_without_confirm": ("Nielsen 5 / Shneiderman 5+6",
                                    destructive_without_confirm),
    "committing_action_without_feedback": ("Nielsen 1 / Shneiderman 3",
                                           committing_action_without_feedback),
    "no_back_affordance": ("Nielsen 3", no_back_affordance),
    "list_without_empty_state": ("Nielsen 10", list_without_empty_state),
    "inputs_without_error_feedback": ("Nielsen 9", inputs_without_error_feedback),
    "component_count_out_of_band": ("Nielsen 8", component_count_out_of_band),
    "inconsistent_icon_for_component": ("Nielsen 4 / Shneiderman 1",
                                        inconsistent_icon_for_component),
    "flow_without_closure": ("Shneiderman 4", flow_without_closure),
}


def heuristic_report(design: Any) -> Dict[str, List[str]]:
    """Every check's findings for one design. Empty lists are kept, so a
    caller can tell "clean" from "not run"."""
    return {name: (fn(design) or []) for name, (_, fn) in CHECKS.items()}
