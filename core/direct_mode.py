"""Condition NOCREW: role framing and schema enforcement on the direct path.

Why this exists
---------------
Removing CrewAI removes three things at once, because the agents bundle them:
the framework, the role framing (``role``/``goal``/``backstory``, which reach
the model only on the orchestrated path), and schema-enforced output
(``output_json`` Pydantic validation). A CREW/ANTHROPIC contrast therefore cannot
say which of the three mattered.

NOCREW restores the last two *without* the framework, using the fields the Messages
API already has for them. What then remains between CREW and NOCREW is the
framework itself: its reasoning loop, its own prompt additions, its retries and
``expected_output``.

* **Role framing** goes in the ``system`` field, carrying the agent's role text
  verbatim. The text is read from the agent's ``role_spec`` -- the same dict
  that builds ``Agent(**kwargs)`` on the orchestrated path -- so the two paths
  cannot drift apart. Writing fresh role text here would have introduced a
  third variable and voided the comparison.
* **Schema enforcement** becomes a forced tool call whose ``input_schema`` is
  generated from the very Pydantic model ``output_json`` uses. The reply arrives
  as a ``tool_use`` block whose ``input`` is already structured, so nothing is
  parsed out of prose.

  The API's own ``output_config.format`` was tried first and is the tidier
  field, but it could not carry this pipeline's largest schema: the Design
  model is refused with *"too many optional parameters (36)"*, and marking
  every property required trades that for *"too many parameters with union
  types (29)"*. A forced tool accepts all six schemas unmodified on
  ``claude-sonnet-4-6``, so one mechanism serves every agent.

  Note for a later model change: ``claude-sonnet-5-5`` refuses forced tool
  choice (*"type 'tool' and 'any' are not supported for this model"*) while it
  does accept ``output_config``. Neither mechanism covers both models, so the
  choice follows the model.

A caveat the paper owes the reader: NOCREW reaches schema conformance by a
*different mechanism* than CrewAI's. It answers "can conformance be had without
the framework?", not "is CrewAI's mechanism equivalent to the API's own
structured output?".

Both switches are off by default, so importing this module changes nothing.
They are module attributes rather than environment variables so one process can
flip arms between runs -- which is what keeps the comparison paired.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

# Flipped by evaluation/crew_vs_direct.py per arm; never by the application.
ROLE_FRAMING = False
SCHEMA_TOOL = False

_TOOL_NAME = re.compile(r"[^A-Za-z0-9_-]")

def role_system(role_spec: Optional[Dict[str, str]]) -> Optional[str]:
    """The agent's own role, goal and backstory as a system prompt.

    Ordered backstory-first because that is the narrative frame; the role and
    goal then state the assignment. Returns None when there is nothing to send,
    so callers can merge the result unconditionally.
    """
    if not role_spec:
        return None
    parts = []
    backstory = (role_spec.get("backstory") or "").strip()
    if backstory:
        # The agent files wrap these in triple-quoted strings, so inner lines
        # carry source indentation that would otherwise reach the model.
        parts.append("\n".join(line.strip() for line in backstory.splitlines()))
    if role_spec.get("role"):
        parts.append(f"Role: {role_spec['role'].strip()}")
    if role_spec.get("goal"):
        parts.append(f"Goal: {role_spec['goal'].strip()}")
    return "\n\n".join(parts) or None


def system_field(role_spec: Optional[Dict[str, str]],
                 base: Optional[str] = None) -> Optional[str]:
    """The `system` value for an agent that already sends task instructions there.

    The Requirements Analyst puts its task prompt in `system` on both paths, so
    role framing has to be prepended rather than replace it. Outside NOCREW the base
    is returned untouched.
    """
    if not ROLE_FRAMING:
        return base
    role = role_system(role_spec)
    if not role:
        return base
    return f"{role}\n\n{base}" if base else role


def _inline_refs(schema: Any, defs: Dict[str, Any],
                 _chain: tuple = ()) -> Any:
    """Resolve local ``$ref``s against ``$defs`` so the schema is self-contained.

    Pydantic emits nested models as ``$ref`` plus a ``$defs`` table. Rather than
    rely on the API accepting that form, every reference is inlined.

    Recursion is bounded by the chain of reference *names* already being
    expanded, not by nesting depth. An earlier version capped raw depth, which
    silently replaced legitimate deep subschemas with a bare ``{"type":
    "object"}`` -- it even turned the string ``"string"`` into an object -- and
    the API rejected the result as invalid. A self-referential model is the only
    thing that needs cutting off, and only its repeat is cut.
    """
    if isinstance(schema, dict):
        ref = schema.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            name = ref.rsplit("/", 1)[-1]
            target = defs.get(name)
            if target is None or name in _chain:
                return {"type": "object"}
            merged = _inline_refs(target, defs, _chain + (name,))
            # Keep any sibling keywords (description, default) that sat next to
            # the $ref.
            extra = {k: v for k, v in schema.items() if k != "$ref"}
            if isinstance(merged, dict) and extra:
                merged = {**merged, **_inline_refs(extra, defs, _chain)}
            return merged
        return {k: _inline_refs(v, defs, _chain)
                for k, v in schema.items() if k != "$defs"}
    if isinstance(schema, list):
        return [_inline_refs(v, defs, _chain) for v in schema]
    return schema


def _strict(node: Any) -> Any:
    """Add ``additionalProperties: false`` to every object in a schema.

    The structured-output field refuses a schema without it, which is how it
    guarantees no field outside the model appears in the reply.
    """
    if isinstance(node, dict):
        out = {k: _strict(v) for k, v in node.items()}
        if out.get("type") == "object" or "properties" in out:
            out["additionalProperties"] = False
        return out
    if isinstance(node, list):
        return [_strict(v) for v in node]
    return node


def schema_of(model: Any) -> Optional[Dict[str, Any]]:
    """A self-contained JSON Schema for a Pydantic model, or None."""
    if model is None or not hasattr(model, "model_json_schema"):
        return None
    try:
        raw = model.model_json_schema()
    except Exception:  # noqa: BLE001 -- a broken model must not break a run
        return None
    if not isinstance(raw, dict):
        return None
    schema = _inline_refs(raw, raw.get("$defs") or {})
    if not isinstance(schema, dict):
        return None
    schema.setdefault("type", "object")
    return _strict(schema)


# ---------------------------------------------------------------------------
# What the API will accept as a json_schema
# ---------------------------------------------------------------------------
# The numbers the refusals named. Not a documented ceiling and not ours to
# set: they are what the API said when it declined a schema, recorded so a
# schema's margin can be read without another round trip. Nested counts, the
# way the refusal counts them -- the Design model has ten properties at the
# top and forty once its components are walked into.
#
# Re-asked on claude-sonnet-5-5 against /v1/messages, 2 Dec 2026:
#
#     "Schemas contains too many optional parameters (40), which would make
#      grammar compilation inefficient. Reduce the number of optional
#      parameters in your tool schemas (limit: 24)."
#
# So the optional limit is 24, not the 36 an earlier refusal named. That
# matters beyond design: `requirements` counts 22, which leaves a margin of
# two. One optional property added to that model and the arm silently stops
# enforcing its largest remaining schema -- so the margin is worth watching,
# and `evaluation/schema_probe.py --online --messages` is what watches it.
#
# The union limit has not been re-named by a refusal; design trips the
# optional one first, so 29 is the last figure the API actually gave and it
# stays until something contradicts it.
OPTIONAL_LIMIT = 24
UNION_LIMIT = 29

# Which artifacts actually went out with their schema enforced, this process.
# A run has to be able to say so: `design` is over both limits, so its
# artifact is the one the API will not police, and a reader who assumes all
# six were enforced would draw the wrong conclusion from the one that was not.
# `evaluation/pipeline_runner.py` copies this into metrics.json.
SCHEMA_ENFORCED: Dict[str, bool] = {}


def shape(schema: Any) -> Dict[str, int]:
    """Optional and union-typed properties, counted through the whole tree."""
    optional = 0
    unions = 0

    def walk(node: Any) -> None:
        nonlocal optional, unions
        if isinstance(node, dict):
            props = node.get("properties")
            if isinstance(props, dict):
                required = set(node.get("required") or [])
                for key, value in props.items():
                    if key not in required:
                        optional += 1
                    if isinstance(value, dict) and ("anyOf" in value
                                                    or "oneOf" in value):
                        unions += 1
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)
    return {"optional": optional, "unions": unions}


def fits(schema: Any) -> bool:
    """Whether this schema is inside the limits the refusals named.

    Checked before the request rather than after it, because the alternative
    is a 400 on every call for that artifact. A rejected request costs no
    tokens, but it costs the artifact: the agent sees an HTTP error, returns
    one, and the run is short an artifact it paid for everything else in.
    """
    counts = shape(schema)
    return counts["optional"] < OPTIONAL_LIMIT and counts["unions"] < UNION_LIMIT


def payload_extras(role_spec: Optional[Dict[str, str]] = None,
                   schema_model: Any = None,
                   tool_name: str = "emit_artifact") -> Dict[str, Any]:
    """The fields to merge into a direct Messages API request for this arm.

    Returns ``{}`` when both switches are off, so the call site reads the same
    in every condition and the default path is untouched.
    """
    extras: Dict[str, Any] = {}

    if ROLE_FRAMING:
        system = role_system(role_spec)
        if system:
            extras["system"] = system

    if SCHEMA_TOOL:
        schema = schema_of(schema_model)
        if schema and not fits(schema):
            # Over the limits the API named. Sending it anyway is a 400 and a
            # lost artifact, so the request goes out unenforced and says so.
            # Measured 2 Dec 2026: of the six, only `design` is over -- 40
            # optional against a limit of 36, and 33 unions against 29 -- and
            # design is 45% of a run, so the alternative was losing the most
            # expensive artifact on every single run.
            #
            # This is an asymmetry and it belongs in the write-up rather than
            # here: the crew arm enforces the same model through CrewAI's
            # `output_json`, which has no such limit, so for `design` the two
            # arms are not held to the same enforcement. It is also the
            # artifact where NOCREW already violates its own schema in 10 of
            # 40 stored runs, which is the same fact seen from the other side.
            SCHEMA_ENFORCED[tool_name] = False
            schema = None
        if schema:
            SCHEMA_ENFORCED[tool_name] = True
            # Structured outputs, not a forced tool call.
            #
            # This arm never executed a tool: it declared one, forced it with
            # `tool_choice: {"type": "tool"}`, and read the arguments back as
            # the artifact -- a way of making the API guarantee a shape. That
            # field is removed on every model this project now runs: Opus 5.5,
            # Sonnet 5.5 and the Fable line all reject it with a 400, and the
            # twenty stored NOCREW runs survived only because they ran on
            # sonnet-4-5, where it was still allowed. The arm had never been
            # run on a current model.
            #
            # `output_config.format` is the API's own answer to the same need
            # and the replacement the migration notes give for exactly this
            # case: the same JSON Schema, the same guarantee, in a field the
            # current models accept. What the comparison holds constant is
            # unchanged -- both arms still demand one schema-valid artifact,
            # by two different mechanisms, which is the question being asked.
            extras["output_config"] = {
                "format": {"type": "json_schema", "schema": schema},
            }

    return extras


def extract(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The artifact from a schema-constrained direct reply, or None.

    Two shapes, because two mechanisms have produced them. A `tool_use` block
    is what the forced-tool arm returned and what stored replies still hold;
    structured outputs put the JSON in a text block instead. Both are read, so
    a reply recorded before the switch still parses.

    The text path is taken only when SCHEMA_TOOL is on. With it off, no
    schema was requested and a text block is just prose for the caller's own
    parser -- returning something here would change what every other arm
    does, and this module exists to leave them alone.

    Returns None when neither shape is present, so the caller falls back to
    its existing text parsing: a refusal, or a stop before any answer, still
    has to be handled.
    """
    for block in data.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "tool_use":
            got = block.get("input")
            if isinstance(got, dict):
                return got
    if SCHEMA_TOOL:
        from core.utils import message_text, parse_json_from_text
        text = message_text(data)
        if text:
            got = parse_json_from_text(text)
            if isinstance(got, dict) and "error" not in got:
                return got
    return None
