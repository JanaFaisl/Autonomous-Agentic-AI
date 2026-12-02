"""Does the API accept this pipeline's schemas for structured output?

Why this exists
---------------
`core/direct_mode.py` records that `output_config.format` was tried once and
refused the Design model -- "too many optional parameters (36)", and, with
every property marked required, "too many parameters with union types (29)".
The arm therefore used a forced tool call instead. Then the model changed:
claude-sonnet-5-5 refuses a forced `tool_choice` outright, so the arm moved
back to `output_config`, and whether the Design model still trips those limits
decides whether the NOCREW arm can run at all.

That question recurs with every model change, and the answer costs one
validation call per schema. This is that call, so nobody has to buy a sweep to
find out.

Offline it reports the margin: how many optional and union-typed properties
each schema carries, against the limits the refusal messages named. Online it
asks the API, preferring `/v1/messages/count_tokens`, which validates the
request and bills nothing; `--messages` falls back to a one-token generation
for the case where the free endpoint does not check this field.

    python -m evaluation.schema_probe                 # offline, free, now
    python -m evaluation.schema_probe --online        # asks the API
    python -m evaluation.schema_probe --online --messages
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict, List, Optional, Tuple

# The numbers the two refusal messages named. Not a documented ceiling and not
# ours to set -- they are what the API said, recorded so a schema's margin can
# be read without another round trip.
OPTIONAL_LIMIT = 36
UNION_LIMIT = 29


def models() -> List[Tuple[str, Any]]:
    """The six artifact models, in pipeline order. Missing ones are skipped."""
    from core import models as m
    wanted = [
        ("requirements", "RequirementsOutputModel"),
        ("database_schema", "DatabaseSchemaModel"),
        ("design", "DesignOutputModel"),
        ("cycle_plan", "CyclePlanOutputModel"),
        ("quality_report", "QualityReportOutputModel"),
        ("support_package", "SupportGovernanceOutputModel"),
    ]
    out = []
    for label, name in wanted:
        model = getattr(m, name, None)
        if model is not None:
            out.append((label, model))
    return out


def shape(schema: Dict[str, Any]) -> Dict[str, int]:
    """Optional and union-typed properties, counted through the whole tree.

    Nested, because the refusal counts them that way: the Design model has ten
    properties at the top and forty once its components are walked into.
    """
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


def ask(model_id: str, schema: Dict[str, Any],
        use_messages: bool,
        base_url: str = "https://api.anthropic.com") -> Tuple[Optional[bool], str]:
    """Send one request carrying the schema.

    Returns (accepted, message), where accepted is None for "could not ask".
    That third value matters: a missing key, a dead network or an empty
    account says nothing about the schema, and reporting it as a refusal
    would put a schema on the at-risk list for a reason that has nothing to
    do with the schema. The whole point of this probe is to tell those apart.
    """
    import requests

    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return None, ("ANTHROPIC_API_KEY is not set (checked the environment "
                      "and .env)")
    base = base_url.rstrip("/")
    endpoint = (f"{base}/v1/messages" if use_messages
                else f"{base}/v1/messages/count_tokens")
    body: Dict[str, Any] = {
        "model": model_id,
        "messages": [{"role": "user", "content": "ping"}],
        "output_config": {"format": {"type": "json_schema", "schema": schema}},
    }
    if use_messages:
        body["max_tokens"] = 1
    try:
        reply = requests.post(
            endpoint,
            headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
            json=body, timeout=60)
    except Exception as exc:  # noqa: BLE001
        return None, f"could not reach the API: {type(exc).__name__}: {exc}"
    if reply.status_code == 200:
        return True, "accepted"
    try:
        message = (reply.json().get("error") or {}).get("message", reply.text)
    except Exception:  # noqa: BLE001
        message = reply.text
    message = str(message)[:200]
    # An account with no credit refuses before it validates anything, so the
    # schema was never looked at. Same for authentication: neither is an
    # answer to the question this probe asks.
    lowered = message.lower()
    if ("credit balance" in lowered or "authentication" in lowered
            or "invalid x-api-key" in lowered or reply.status_code in (401, 403, 429)):
        return None, f"could not ask: {message}"
    return False, message


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check each artifact schema against structured output.")
    parser.add_argument("--online", action="store_true",
                        help="Ask the API instead of only counting locally.")
    parser.add_argument("--messages", action="store_true",
                        help="Use /v1/messages (one token) rather than the "
                             "free count_tokens endpoint.")
    parser.add_argument("--model", default=os.getenv("DEFAULT_MODEL")
                        or "claude-sonnet-5-5")
    # So the probe itself can be exercised before anyone pays for it: point
    # it at a stub that answers the way the API would, and read the output
    # you will get on the day the account has credit.
    parser.add_argument("--base-url", default="https://api.anthropic.com",
                        help="Where to send the request. For testing the "
                             "probe against a stub, not for normal use.")
    args = parser.parse_args()

    # The key lives in .env, as it does for every other entry point here;
    # without this the probe reported "not set" and called it a refusal.
    try:
        from dotenv import load_dotenv
        from pathlib import Path
        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    except Exception:  # noqa: BLE001 -- the environment may already carry it
        pass

    from core.direct_mode import schema_of

    print(f"  limits named by the refusals: optional < {OPTIONAL_LIMIT}, "
          f"unions < {UNION_LIMIT}")
    if args.online:
        where = "" if args.base_url == "https://api.anthropic.com" else \
            f" at {args.base_url}"
        print(f"  asking {args.model} via "
              f"{'/v1/messages' if args.messages else 'count_tokens (free)'}"
              f"{where}")
    print()
    print(f"  {'schema':18} {'optional':>9} {'unions':>7}   verdict")
    print("  " + "-" * 62)

    over: List[str] = []
    unasked: List[str] = []
    for label, model in models():
        schema = schema_of(model)
        if not schema:
            print(f"  {label:18} {'-':>9} {'-':>7}   no schema")
            continue
        counts = shape(schema)
        local = ("over the named limit"
                 if counts["optional"] >= OPTIONAL_LIMIT
                 or counts["unions"] >= UNION_LIMIT else "within")
        verdict = local
        if args.online:
            ok, message = ask(args.model, schema, args.messages,
                              args.base_url)
            if ok is None:
                verdict = f"UNASKED: {message}"
                unasked.append(label)
            elif ok:
                verdict = "ACCEPTED"
            else:
                verdict = f"REFUSED: {message}"
                over.append(label)
        elif local != "within":
            over.append(label)
        print(f"  {label:18} {counts['optional']:>9} {counts['unions']:>7}   {verdict}")

    print()
    if unasked:
        print(f"  not asked: {', '.join(unasked)}")
        print("  The API never looked at these schemas, so nothing here is a "
              "verdict on them. Fix the access and run it again.")
        print()
    if over:
        print(f"  at risk: {', '.join(over)}")
        print("  The NOCREW arm enforces its schema through this field, so a "
              "refusal here is that arm's artifact failing, not a warning.")
    elif not unasked:
        print("  every schema the API was asked about was accepted."
              if args.online else
              "  every schema is within the limits named by the refusals.")
    # 2, not 1, for "could not ask": a caller must be able to tell a refused
    # schema from a probe that never ran.
    if over:
        return 1
    return 2 if unasked else 0


if __name__ == "__main__":
    sys.exit(main())
