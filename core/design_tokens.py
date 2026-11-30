"""Design-token models following the W3C Design Tokens Format Module 2025.10.

Source
------
Design Tokens Format Module and Color Module, Final Community Group Reports,
28 October 2025:

  https://www.w3.org/community/reports/design-tokens/CG-FINAL-format-20251028/
  https://www.w3.org/community/reports/design-tokens/CG-FINAL-color-20251028/

Both state: "It is not a W3C Standard nor is it on the W3C Standards Track."
Cite them as Community Group reports, never as a W3C standard.

What this grounds, and what it does not
---------------------------------------
The DTCG format defines the *structure* of a token: a ``$value`` typed by a
``$type`` drawn from a fixed registry, optionally ``$description``,
``$extensions`` and ``$deprecated``, nested in groups that may set a default
``$type``.

It deliberately does **not** define semantic roles. Format module section 3.7
says tools "should not infer the type or purpose of design tokens" from group
names, and section 6.10.1 leaves naming to each team's conventions. So the
role vocabulary in ``core.models.ColorSchemeModel`` -- primary, secondary,
accent, surface, background, text_primary, error, success, warning -- is *ours*,
not the spec's. Grounding the format in DTCG does not ground the roles, and the
paper must not claim it does.

Two normative points that differ from the pre-2025.10 drafts, and from the
pipeline's current output
-------------------------------------------------------------------------------
* A colour ``$value`` is an **object** -- ``colorSpace`` and ``components``
  required, ``alpha`` and ``hex`` optional -- not a hex string. A bare
  ``"#E91E63"`` is not a valid colour value here.
* A dimension ``$value`` is an **object** ``{"value": <number>,
  "unit": "px"|"rem"}``, not the string ``"16px"``.

``ui/prototype_render.py`` reads flat hex strings, so ``to_hex_map`` and
``color_token`` below bridge the two representations rather than pretending the
pipeline already speaks DTCG.
"""
from __future__ import annotations

import re
from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

# --------------------------------------------------------------------------
# References (format module section 7)
# --------------------------------------------------------------------------

#: Curly-brace alias form, e.g. "{color.palette.blue}". The whole $value is the
#: string; it resolves to the target's complete $value and cannot index into it.
ALIAS_RE = re.compile(r"^\{[^{}]+\}$")


class JsonPointerRef(BaseModel):
    """The ``{"$ref": "#/colors/blue/$value"}`` form (sections 6.6.2, 7.1.2).

    Section 6.6 says pointer support MAY be provided while 6.6.2 and 7.1.2 say
    MUST; the stricter reading is taken here.
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    ref: str = Field(alias="$ref")

    @field_validator("ref")
    @classmethod
    def _looks_like_pointer(cls, v: str) -> str:
        if not v.startswith("#/"):
            raise ValueError('$ref must be a JSON Pointer beginning with "#/"')
        return v


#: The alias branch must match the brace form exactly. A plain ``str`` here
#: would make every string a valid reference, so ``"#E91E63"`` would sail
#: through as a colour $value -- precisely the form the 2025.10 colour module
#: no longer accepts.
AliasString = Annotated[str, StringConstraints(pattern=r"^\{[^{}]+\}$")]

Reference = Union[AliasString, JsonPointerRef]


def is_reference(value: Any) -> bool:
    """True when a $value (or sub-value) is a reference rather than literal."""
    if isinstance(value, JsonPointerRef):
        return True
    if isinstance(value, dict) and "$ref" in value:
        return True
    return isinstance(value, str) and bool(ALIAS_RE.match(value))


# --------------------------------------------------------------------------
# Names (format module sections 5.1, 5.1.1)
# --------------------------------------------------------------------------

_FORBIDDEN_IN_NAME = ("{", "}", ".")


def validate_token_name(name: str) -> str:
    """A token or group name: no leading ``$``, and no ``{``, ``}`` or ``.``.

    Spaces are allowed and names are case-sensitive. Raises ValueError so the
    caller can report the offending key, which the spec asks tools to do.
    """
    if not isinstance(name, str) or not name:
        raise ValueError("token name must be a non-empty string")
    if name.startswith("$"):
        raise ValueError(f'token name must not begin with "$": {name!r}')
    for ch in _FORBIDDEN_IN_NAME:
        if ch in name:
            raise ValueError(f"token name must not contain {ch!r}: {name!r}")
    return name


# --------------------------------------------------------------------------
# Value types (format module section 8, colour module section 4)
# --------------------------------------------------------------------------

COLOR_SPACES = (
    "srgb", "srgb-linear", "hsl", "hwb", "lab", "lch", "oklab", "oklch",
    "display-p3", "a98-rgb", "prophoto-rgb", "rec2020", "xyz-d65", "xyz-d50",
)
ColorSpace = Literal[
    "srgb", "srgb-linear", "hsl", "hwb", "lab", "lch", "oklab", "oklch",
    "display-p3", "a98-rgb", "prophoto-rgb", "rec2020", "xyz-d65", "xyz-d50",
]

#: Per-space component ranges, from the colour module's section 4.2 table.
#: ``None`` means unbounded in that direction. Every space takes exactly three
#: components. Hue is half-open: 360 MUST NOT be used.
COMPONENT_RANGES: Dict[str, List[tuple]] = {
    "srgb": [(0, 1)] * 3,
    "srgb-linear": [(0, 1)] * 3,
    "display-p3": [(0, 1)] * 3,
    "a98-rgb": [(0, 1)] * 3,
    "prophoto-rgb": [(0, 1)] * 3,
    "rec2020": [(0, 1)] * 3,
    "xyz-d65": [(0, 1)] * 3,
    "xyz-d50": [(0, 1)] * 3,
    "hsl": [(0, 360, "half-open"), (0, 100), (0, 100)],
    "hwb": [(0, 360, "half-open"), (0, 100), (0, 100)],
    "lab": [(0, 100), (None, None), (None, None)],
    "lch": [(0, 100), (0, None), (0, 360, "half-open")],
    "oklab": [(0, 1), (None, None), (None, None)],
    "oklch": [(0, 1), (0, None), (0, 360, "half-open")],
}

HEX6_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

Component = Union[float, Literal["none"]]


class ColorValue(BaseModel):
    """A colour ``$value`` (colour module section 4.1).

    ``colorSpace`` and ``components`` are required; ``alpha`` and ``hex`` are
    optional. ``alpha`` defaults to 1 when omitted. ``hex`` is a fallback and
    must be 6-digit notation, which is what keeps it from conflicting with
    ``alpha``; the spec does not say what to do when ``hex`` and ``components``
    disagree, so nothing here reconciles them.
    """

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    colorSpace: ColorSpace
    components: List[Component]
    alpha: Optional[float] = None
    hex: Optional[str] = None

    @field_validator("hex")
    @classmethod
    def _hex_is_six_digit(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if not HEX6_RE.match(v):
            raise ValueError(
                'hex must be 6-digit CSS notation, e.g. "#000000"; 3- and '
                f"8-digit forms are not permitted: {v!r}"
            )
        return v

    @field_validator("alpha")
    @classmethod
    def _alpha_range(cls, v: Optional[float]) -> Optional[float]:
        # The module states the range but prescribes nothing for values outside
        # it, so this rejects rather than silently clamping.
        if v is not None and not (0 <= v <= 1):
            raise ValueError(f"alpha must be between 0 and 1: {v}")
        return v

    @model_validator(mode="after")
    def _components_fit_space(self) -> "ColorValue":
        ranges = COMPONENT_RANGES[self.colorSpace]
        if len(self.components) != 3:
            raise ValueError(
                f"{self.colorSpace} takes 3 components, got {len(self.components)}"
            )
        for i, (component, spec) in enumerate(zip(self.components, ranges)):
            if component == "none":  # permitted anywhere (section 4.1.1.1)
                continue
            low, high = spec[0], spec[1]
            half_open = len(spec) > 2
            if low is not None and component < low:
                raise ValueError(
                    f"{self.colorSpace} component {i} must be >= {low}: {component}"
                )
            if high is not None:
                if half_open and component >= high:
                    raise ValueError(
                        f"{self.colorSpace} component {i} must be < {high} "
                        f"(360 must not be used): {component}"
                    )
                if not half_open and component > high:
                    raise ValueError(
                        f"{self.colorSpace} component {i} must be <= {high}: {component}"
                    )
        return self

    def effective_alpha(self) -> float:
        """1.0 when alpha was omitted, as the module requires."""
        return 1.0 if self.alpha is None else self.alpha


class DimensionValue(BaseModel):
    """``{"value": <number>, "unit": "px"|"rem"}`` (format module section 8.2).

    Both properties are required, the unit even when the value is 0. The plain
    string ``"16px"`` seen in some of the spec's own examples is not valid
    against its normative text.
    """

    model_config = ConfigDict(extra="forbid")

    value: float
    unit: Literal["px", "rem"]

    def __str__(self) -> str:
        number = int(self.value) if float(self.value).is_integer() else self.value
        return f"{number}{self.unit}"


class DurationValue(BaseModel):
    """``{"value": <number>, "unit": "ms"|"s"}`` (section 8.5)."""

    model_config = ConfigDict(extra="forbid")

    value: float
    unit: Literal["ms", "s"]


#: Case-sensitive weight aliases and their numeric equivalents (section 8.4).
FONT_WEIGHT_ALIASES: Dict[str, int] = {
    "thin": 100, "hairline": 100,
    "extra-light": 200, "ultra-light": 200,
    "light": 300,
    "normal": 400, "regular": 400, "book": 400,
    "medium": 500,
    "semi-bold": 600, "demi-bold": 600,
    "bold": 700,
    "extra-bold": 800, "ultra-bold": 800,
    "black": 900, "heavy": 900,
    "extra-black": 950, "ultra-black": 950,
}

FontFamilyValue = Union[str, List[str]]
FontWeightValue = Union[int, float, str]


def normalise_font_weight(value: FontWeightValue) -> int:
    """A weight as a number in [1, 1000]; aliases are case-sensitive."""
    if isinstance(value, str):
        if value not in FONT_WEIGHT_ALIASES:
            raise ValueError(
                f"unknown font weight alias {value!r}; the spec rejects strings "
                "outside its alias table"
            )
        return FONT_WEIGHT_ALIASES[value]
    weight = int(value)
    if not (1 <= weight <= 1000):
        raise ValueError(f"font weight must be in [1, 1000]: {value}")
    return weight


class TypographyValue(BaseModel):
    """The composite ``typography`` type (format module section 9.8).

    Five sub-properties: fontFamily, fontSize, fontWeight, letterSpacing,
    lineHeight. ``lineHeight`` is a plain number, read as a multiple of
    fontSize. The spec words each as "MUST be a valid ... or a reference" and
    never calls any of them optional, so all five are required here -- note
    that this is a reading of the text rather than an explicit statement, and
    the spec's issue 102 still questions lineHeight's type.

    Any sub-value may be a reference instead of a literal, which is why the
    annotations admit ``Reference``.
    """

    model_config = ConfigDict(extra="forbid")

    fontFamily: Union[FontFamilyValue, Reference]
    fontSize: Union[DimensionValue, Reference]
    fontWeight: Union[FontWeightValue, Reference]
    letterSpacing: Union[DimensionValue, Reference]
    lineHeight: Union[float, Reference]


# --------------------------------------------------------------------------
# Tokens (format module sections 5.1, 5.2)
# --------------------------------------------------------------------------

class _Token(BaseModel):
    """Shared token properties. ``$value`` is the only required one."""

    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    type: Optional[str] = Field(default=None, alias="$type")
    description: Optional[str] = Field(default=None, alias="$description")
    extensions: Optional[Dict[str, Any]] = Field(default=None, alias="$extensions")
    deprecated: Optional[Union[bool, str]] = Field(default=None, alias="$deprecated")


class ColorToken(_Token):
    type: Literal["color"] = Field(default="color", alias="$type")
    value: Union[ColorValue, Reference] = Field(alias="$value")


class DimensionToken(_Token):
    type: Literal["dimension"] = Field(default="dimension", alias="$type")
    value: Union[DimensionValue, Reference] = Field(alias="$value")


class FontFamilyToken(_Token):
    type: Literal["fontFamily"] = Field(default="fontFamily", alias="$type")
    value: Union[FontFamilyValue, Reference] = Field(alias="$value")


class FontWeightToken(_Token):
    type: Literal["fontWeight"] = Field(default="fontWeight", alias="$type")
    value: Union[FontWeightValue, Reference] = Field(alias="$value")


class TypographyToken(_Token):
    type: Literal["typography"] = Field(default="typography", alias="$type")
    value: Union[TypographyValue, Reference] = Field(alias="$value")


AnyToken = Union[
    ColorToken, DimensionToken, FontFamilyToken, FontWeightToken, TypographyToken
]

#: Group ``$type`` inheritance (section 6.7.3) is a property of the whole
#: document, not of one model, so it is resolved by a pass over the tree rather
#: than by Pydantic. A token with no ``$type`` and no inheritable parent type is
#: invalid; ``resolve_types`` below reports that case.


def resolve_types(tree: Dict[str, Any], inherited: Optional[str] = None,
                  path: str = "") -> List[str]:
    """Walk a token document, applying group ``$type`` inheritance.

    Returns a list of problems, each naming the path where it was found: an
    object holding both ``$value`` and children (invalid per section 6.1), a
    token with no resolvable type, or an illegal name. An empty list means the
    tree's structure and typing are sound -- it does not validate ``$value``
    shapes, which the token models above do.
    """
    problems: List[str] = []
    group_type = tree.get("$type", inherited)

    children = {k: v for k, v in tree.items() if not k.startswith("$")}
    if "$value" in tree:
        if children:
            problems.append(
                f"{path or '<root>'}: object has both $value and children, "
                "which section 6.1 makes invalid"
            )
        if group_type is None:
            problems.append(
                f"{path or '<root>'}: token has no $type and no parent group "
                "supplies one"
            )
        return problems

    for name, child in children.items():
        here = f"{path}.{name}" if path else name
        try:
            validate_token_name(name)
        except ValueError as exc:
            problems.append(f"{here}: {exc}")
        if isinstance(child, dict):
            problems.extend(resolve_types(child, group_type, here))
    return problems


# --------------------------------------------------------------------------
# Bridges to and from the pipeline's current flat representation
# --------------------------------------------------------------------------

def _srgb_components(hex_color: str) -> List[float]:
    h = hex_color.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if not HEX6_RE.match("#" + h):
        raise ValueError(f"not a hex colour: {hex_color!r}")
    return [round(int(h[i:i + 2], 16) / 255, 6) for i in (0, 2, 4)]


def color_token(hex_color: str, description: Optional[str] = None) -> ColorToken:
    """A DTCG colour token from one of the pipeline's hex strings.

    ``components`` carries the real value in sRGB and ``hex`` repeats it as the
    spec's fallback, so the renderer keeps a string to read.
    """
    canonical = "#" + hex_color.lstrip("#").lower()
    if len(canonical) == 4:
        canonical = "#" + "".join(c * 2 for c in canonical[1:])
    return ColorToken(
        **{
            "$value": ColorValue(
                colorSpace="srgb",
                components=_srgb_components(hex_color),
                hex=canonical,
            ),
            "$description": description,
        }
    )


def from_color_scheme(scheme: Dict[str, Any]) -> Dict[str, Any]:
    """Turn ``design["color_scheme"]`` into a DTCG colour group.

    Keys that do not carry a hex colour are skipped and named in the group's
    ``$extensions`` rather than dropped silently, because a missing role is
    exactly what the conformance measurement needs to see.
    """
    group: Dict[str, Any] = {"$type": "color"}
    skipped: List[str] = []
    for role, value in (scheme or {}).items():
        if not isinstance(role, str) or role.startswith("$"):
            skipped.append(str(role))
            continue
        try:
            validate_token_name(role)
            token = color_token(value if isinstance(value, str) else "")
        except ValueError:
            skipped.append(role)
            continue
        group[role] = token.model_dump(by_alias=True, exclude_none=True)
    if skipped:
        group["$extensions"] = {"org.agenticai.skipped": skipped}
    return group


def to_hex_map(group: Dict[str, Any]) -> Dict[str, str]:
    """Flatten a DTCG colour group back to ``{role: "#rrggbb"}``.

    ``ui/prototype_render.py`` reads flat hex strings, so this is what lets a
    DTCG document drive the existing renderer. Tokens whose ``$value`` is a
    reference are left out: resolving aliases is the document's job, not this
    function's.
    """
    out: Dict[str, str] = {}
    for role, token in (group or {}).items():
        if role.startswith("$") or not isinstance(token, dict):
            continue
        value = token.get("$value")
        if not isinstance(value, dict) or is_reference(value):
            continue
        if isinstance(value.get("hex"), str):
            out[role] = value["hex"]
            continue
        components = value.get("components")
        if value.get("colorSpace") == "srgb" and isinstance(components, list):
            try:
                out[role] = "#" + "".join(
                    f"{round(float(c) * 255):02x}" for c in components
                )
            except (TypeError, ValueError):
                continue
    return out
