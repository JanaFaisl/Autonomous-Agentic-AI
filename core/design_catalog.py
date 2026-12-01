"""The closed set of UI components a design may use, and how one expands.

Why this exists
---------------
Measured across the five stored CREWAI designs: 394 components and 107,146
bytes of inline component specification, which is about 85% of a design
artifact. Five of the nine fields on a component describe the KIND of
component rather than its appearance on one screen -- `has_image` took 2
distinct values across all 394 uses, `size` 3, `position` 3, `image_type` 5,
`type` 16 -- while `styling` (394 distinct values) and `interaction` (347)
were genuinely per-use. So those five belong to a catalog the design points
at, and writing them 394 times buys nothing.

Replacing them with a `ref` is a 26% cut in component bytes, so roughly 23%
of the design artifact. Worth having, and smaller than it first looks: an
earlier estimate of 65% was wrong because it also dropped `styling` and
`interaction`, which carry real information and are kept.

The second effect matters more than the saving. Three of the nine defects the
quality gate raised across those runs were the design inventing an affordance
nothing else supported -- a wishlist heart with no favorites table, a
'Popular' sort with no popularity field, a 'Forgot password?' link with no
reset-token table. A sentence in a prompt asks the design not to do that. A
closed catalog plus `unknown_components` makes it visible when it does, which
is a check rather than a request.

What this is not
----------------
It is not a style template. The colour scheme, typography, icons, animations,
accessibility and responsive notes together are 3.5-5.7% of a design, so
freezing them would save almost nothing. The cost is in the screens.

It is also deliberately local rather than a fetched UI kit. An experiment
whose output depends on a remote resource that can change cannot be rerun
years later and compared, and a catalog of this size needs no network.

The artifact keeps its full shape
---------------------------------
`ui/prototype_render.py` reads `type`, `has_image`, `image_type` and
`styling` to draw the clickable preview, and `core/traceability.py` reads
component names, so `expand` fills every field back in from the entry before
the design is stored. The model writes less; nothing downstream sees less.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

# Fields an entry owns. `type` is the kind of thing a component IS, so the
# entry decides it outright. The other four are defaults a single use may
# override -- a Primary Button sits at the bottom of 13 of the 87 button uses
# measured, not all of them, so fixing position outright would move
# components the design meant to place elsewhere.
OWNED = ("type",)
DEFAULTED = ("position", "size", "has_image", "image_type")

# One entry per kind of component, keyed by the `ref` a design writes. The
# types are exactly the 16 seen across the stored designs, so nothing the
# designs already do is now unsayable.
CATALOG: Dict[str, Dict[str, Any]] = {
    # Actions
    "Primary Button": {"type": "Button", "position": "bottom", "size": "large"},
    "Secondary Button": {"type": "Button", "position": "bottom", "size": "medium"},
    "Destructive Button": {"type": "Button", "position": "bottom", "size": "medium"},
    "Icon Button": {"type": "Button", "position": "top", "size": "small"},
    # Entry
    "Text Input": {"type": "Input", "position": "center", "size": "medium"},
    "Password Input": {"type": "Input", "position": "center", "size": "medium"},
    "Search Field": {"type": "Input", "position": "top", "size": "medium"},
    "Dropdown": {"type": "Input", "position": "center", "size": "medium"},
    "Date Picker": {"type": "Input", "position": "center", "size": "medium"},
    "Quantity Stepper": {"type": "Input", "position": "center", "size": "small"},
    "Checkbox": {"type": "Checkbox", "position": "center", "size": "small"},
    "Toggle": {"type": "Toggle", "position": "center", "size": "medium"},
    # Structure
    "Screen Header": {"type": "Header", "position": "top", "size": "medium"},
    "Back Header": {"type": "Header", "position": "top", "size": "medium"},
    "Section Label": {"type": "Text", "position": "center", "size": "small"},
    "Tab Bar": {"type": "Tabs", "position": "top", "size": "small"},
    "Progress Steps": {"type": "Tabs", "position": "top", "size": "small"},
    "Bottom Navigation Bar": {"type": "Footer", "position": "bottom",
                              "size": "medium"},
    # Collections. `Entity Card` and `Entity List` are the domain-specific
    # slots: every stored design had exactly one card per domain object
    # (Flower Card, Task Card, Doctor Card, Note Card, Product Card), so the
    # pattern is catalogued once and `name` says which object it shows.
    "Entity Card": {"type": "Card", "position": "center", "size": "medium"},
    "Media Card": {"type": "Card", "position": "center", "size": "medium",
                   "has_image": True, "image_type": "content"},
    "Message Bubble": {"type": "Card", "position": "center", "size": "medium"},
    "Entity List": {"type": "List", "position": "center", "size": "large"},
    "List Row": {"type": "List", "position": "center", "size": "medium"},
    "Timeline": {"type": "List", "position": "center", "size": "large"},
    # State and feedback
    "Status Chip": {"type": "Badge", "position": "center", "size": "small"},
    "Filter Chip": {"type": "Chip", "position": "top", "size": "small"},
    "Empty State": {"type": "Banner", "position": "center", "size": "medium"},
    "Banner": {"type": "Banner", "position": "top", "size": "small"},
    "Toast": {"type": "Alert", "position": "bottom", "size": "small"},
    "Bottom Sheet": {"type": "Modal", "position": "bottom", "size": "large"},
    "Confirm Dialog": {"type": "Modal", "position": "center", "size": "medium"},
    # Imagery
    "Avatar": {"type": "Image", "position": "top", "size": "small",
               "has_image": True, "image_type": "user"},
    "Hero Image": {"type": "Image", "position": "top", "size": "large",
                   "has_image": True, "image_type": "background"},
    "Product Image": {"type": "Image", "position": "center", "size": "medium",
                      "has_image": True, "image_type": "product"},
}

# Every entry carries these, so an expanded component is always complete.
_FALLBACK = {"position": "center", "size": "medium", "has_image": False,
             "image_type": "none"}


def refs() -> List[str]:
    """Every ref a design may use, in catalog order."""
    return list(CATALOG)


def catalog_block() -> str:
    """The catalog as prompt text: one line per entry, grouped as declared."""
    return "\n".join(f"  {name} ({spec['type']})" for name, spec in CATALOG.items())


def entry(ref: Optional[str]) -> Optional[Dict[str, Any]]:
    """The entry for a ref, matched case- and spacing-insensitively.

    The stored designs wrote both "Bottom Navigation" and "Bottom Navigation
    Bar" for the same component, so an exact-match lookup would reject one
    spelling of a thing that is plainly in the catalog.
    """
    if not isinstance(ref, str) or not ref.strip():
        return None
    want = " ".join(ref.split()).casefold()
    for name, spec in CATALOG.items():
        if " ".join(name.split()).casefold() == want:
            return spec
    # "Bottom Navigation" -> "Bottom Navigation Bar". Only on a word boundary,
    # and only when the shorter name is itself at least two words: a one-word
    # ref like "Text" would otherwise be answered with "Text Input", and a
    # design that writes one word has not named a catalog entry.
    for name, spec in CATALOG.items():
        folded = " ".join(name.split()).casefold()
        short, long = sorted((folded, want), key=len)
        if len(short.split()) >= 2 and long.startswith(short + " "):
            return spec
    return None


def expand(design: Any) -> Any:
    """Fill each component's catalogued fields in place, and return the design.

    A component keeps every field it stated except `type`, which the ref owns.
    A component with no usable ref is left exactly as it is: this runs on
    model output, and dropping or rewriting an unrecognised component would
    hide the very thing `unknown_components` exists to report.
    """
    if not isinstance(design, dict):
        return design
    for screen in (design.get("screens") or []):
        if not isinstance(screen, dict):
            continue
        for component in (screen.get("key_components") or []):
            if not isinstance(component, dict):
                continue
            spec = entry(component.get("ref") or component.get("name"))
            if spec is None:
                continue
            for field in OWNED:
                component[field] = spec[field]
            for field in DEFAULTED:
                if component.get(field) in (None, ""):
                    component[field] = spec.get(field, _FALLBACK[field])
    return design


def unknown_components(design: Any) -> List[Dict[str, str]]:
    """Components whose ref is not in the catalog, as feedback for a retry.

    This is the check the catalog exists for. An affordance the design
    invented has no entry, so it shows up here by construction rather than
    waiting for a reviewer to notice it three crews later.
    """
    out: List[Dict[str, str]] = []
    if not isinstance(design, dict):
        return out
    for screen in (design.get("screens") or []):
        if not isinstance(screen, dict):
            continue
        for component in (screen.get("key_components") or []):
            if not isinstance(component, dict):
                continue
            ref = component.get("ref") or component.get("name")
            if entry(ref) is None:
                out.append({"screen": str(screen.get("name") or "?"),
                            "component": str(component.get("name") or "?"),
                            "ref": str(ref or "")})
    return out


def coverage(design: Any) -> Tuple[int, int]:
    """(components with a catalogued ref, components in all) for reporting."""
    total = unknown = 0
    if isinstance(design, dict):
        for screen in (design.get("screens") or []):
            if not isinstance(screen, dict):
                continue
            for component in (screen.get("key_components") or []):
                if isinstance(component, dict):
                    total += 1
                    if entry(component.get("ref") or component.get("name")) is None:
                        unknown += 1
    return total - unknown, total
