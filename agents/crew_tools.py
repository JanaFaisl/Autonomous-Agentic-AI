"""Deterministic tools for the agents of condition CREW_FULL.

Why tools at all
----------------
Until now every agent in this pipeline could only write text. Its ``role`` was
a description -- "You are a database architect" -- with nothing behind it: the
agent could not look at what another agent had produced, could not check its
own draft against the schema it was required to meet, and could not tell
whether a colour pair it had chosen was actually readable. A role that cannot
act is a label.

These tools turn each role into a capability. They are the second half of
condition CREW_FULL, next to the hierarchical manager, planning and
delegation: CrewAI's coordination features are built for agents that *do*
things, and an agent with no tools leaves most of the framework idle. They are
also only now possible -- crewai below 1.15.22 cannot run a tool-using agent
against current Claude models at all (see
``evaluation/crewai_prefill_patch.py``).

Every tool here is deterministic and local. None of them calls a model, none
touches the network, and none costs a token beyond the text the agent reads
back. So any latency or token difference they produce comes from the agent
choosing to use them, never from the tools themselves.

**A confound the paper must declare.** Three of these tools --
``check_foreign_keys``, ``check_traceability`` and ``contrast_ratio`` --
compute quantities the evaluator also scores (fk integrity, unlinked
requirements, WCAG AA contrast). Handing an agent a tool that measures the
metric it will be graded on is teaching to the test: an improvement on those
three measures afterwards is evidence that the agent can run a checker, not
that it reasons better. The measures that stay honest under this change are
the ones no tool here computes: gold recall, the blind judge's preference,
artifact breadth, latency and cost. Any gain on fk integrity, traceability or
contrast must be reported as "the framework let the agent verify this", not as
a quality gain.

It also means CREW_FULL now differs from CREW by more than coordination: it
differs by coordination *and* tools. That is the right shape for answering
"you did not apply the framework properly", and the wrong shape for isolating
a single variable. Both arms' definitions have to say so.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from core.models import (
    PYDANTIC_AVAILABLE,
    CyclePlanOutputModel,
    DatabaseSchemaModel,
    DesignOutputModel,
    QualityReportOutputModel,
    RequirementsOutputModel,
    SupportGovernanceOutputModel,
)

try:
    from crewai.tools import tool

    TOOLS_AVAILABLE = True
except Exception:  # noqa: BLE001 -- crewai absent is a supported state
    TOOLS_AVAILABLE = False

    def tool(*_args: Any, **_kwargs: Any):  # type: ignore[misc]
        def decorate(func):
            return func
        return decorate


_MODELS = {
    "requirements": RequirementsOutputModel,
    "database_schema": DatabaseSchemaModel,
    "design": DesignOutputModel,
    "cycle_plan": CyclePlanOutputModel,
    "quality_report": QualityReportOutputModel,
    "support_package": SupportGovernanceOutputModel,
}

# Filled by the pipeline's task_callback as each task finishes, so a later
# agent can read an earlier artifact instead of re-reading it out of prose.
# Module level because a crewai tool is a free function with no handle on the
# pipeline instance; reset() is called at the start of every run so one run
# cannot read another's artifacts.
_STORE: Dict[str, Any] = {}


# ---------------------------------------------------------------------------
# Call budget
# ---------------------------------------------------------------------------
# Measured, not anticipated. One instrumented CREW_FULL run on project 2 was
# cut off by the wall-clock cap after 463 model calls and 1,921,743 tokens,
# having finished one artifact of six. The event log said why: the Database
# Agent called check_foreign_keys 167 times -- and only 30 of those inputs
# were distinct, one of them repeated 36 times verbatim. It asked the same
# question, got the same answer, and asked again, at a steady ~40 tool calls
# per 200 s until the cap stopped it.
#
# `max_iter=5` did not bound this: three delegations times five iterations is
# fifteen, and 302 tool calls landed on one task. Whatever the four
# `has_reached_max_iterations` checks in crew_agent_executor do, they were not
# the effective limit, so the guard has to live here, where we control it --
# the same reasoning as the wall-clock cap in agents/crew_pipeline.py.
#
# These tools invite the loop by their nature: three of them return a verdict
# the agent wants to make pass, so it retries. A budget is the cost of giving
# an agent a checker.
# Budgets are per tool, because the tools are not alike. Measured on the
# second instrumented run, with a uniform 25:
#
#   check_foreign_keys  167 -> 4     the guard worked; this tool takes a whole
#                                    schema, so a handful of calls is plenty
#   contrast_ratio       45          NOT a loop: a design has many colour
#                                    pairs, and each is a distinct, legitimate
#                                    question. A flat 25 was starving it
#   read_artifact        25          one read per upstream artifact, plus
#                                    re-reads while composing
#
# So a flat number both over-serves the schema checkers and under-serves the
# per-pair one. The uniform value stays as the fallback for anything unlisted.
TOOL_CALL_BUDGET = 25
TOOL_CALL_BUDGETS: Dict[str, int] = {
    # Whole-artifact verdicts: a few passes, then act on the answer.
    "check_foreign_keys": 10,
    "check_traceability": 10,
    "validate_artifact": 20,
    # One question per colour pair; volume here is the tool working as meant.
    "contrast_ratio": 60,
    # Six artifacts upstream, with re-reads while composing.
    "read_artifact": 25,
}
IDENTICAL_INPUT_LIMIT = 3      # a third identical call already teaches nothing

# A ceiling on the whole run, because the per-tool numbers above do not bound
# a single agent. Measured: the design agent alone made 90 tool calls
# (contrast_ratio 45, read_artifact 25, validate_artifact 20), and the per-tool
# budgets would still allow it 105. Per-tool limits stop one tool from being
# hammered; only an aggregate stops one agent from spending the run.
#
# Per-run rather than per-agent, and that is a compromise: a crewai tool is a
# free function with no handle on its caller, so these counters cannot tell
# which agent is asking. Attributing them would mean coupling this module to
# the event bus for a guard that works without it. The cost is that an agent
# late in the chain can find the budget spent -- it still completes, just
# unverified, and `counters()` records that it happened.
TOTAL_TOOL_CALL_BUDGET = 150

_CALLS: Dict[str, int] = {}
_SEEN: Dict[Tuple[str, str], int] = {}


def _guard(tool_name: str, *args: Any) -> Optional[str]:
    """Count this call and return a terminal message once it is pointless.

    Returns ``None`` while the call is worth serving. The refusal text is
    addressed to the agent and says what to do instead, because an agent that
    is merely refused tends to retry the refusal.
    """
    _CALLS[tool_name] = _CALLS.get(tool_name, 0) + 1
    total = _CALLS[tool_name]
    budget = TOOL_CALL_BUDGETS.get(tool_name, TOOL_CALL_BUDGET)
    grand_total = sum(_CALLS.values())

    fingerprint = hashlib.sha1(
        "\x00".join(str(a) for a in args).encode("utf-8", "replace")
    ).hexdigest()[:16]
    key = (tool_name, fingerprint)
    _SEEN[key] = _SEEN.get(key, 0) + 1
    repeats = _SEEN[key]

    if repeats > IDENTICAL_INPUT_LIMIT:
        return (f"STOP. You have called {tool_name} with this exact input "
                f"{repeats} times and the answer has not changed, because it "
                f"cannot: this tool is deterministic. Either change the input "
                f"or accept the last answer and finish the task.")
    if grand_total > TOTAL_TOOL_CALL_BUDGET:
        return (f"STOP. This run has made {grand_total} tool calls, past its "
                f"budget of {TOTAL_TOOL_CALL_BUDGET} across all tools. No "
                f"further checks will run for any agent. Finish the task with "
                f"what you have.")
    if total > budget:
        return (f"STOP. {tool_name} has been called {total} times in this "
                f"run, past its budget of {budget}. No further "
                f"checks will run. Finish the task with what you have.")
    return None


def counters() -> Dict[str, Any]:
    """Call counts for this run, so a budgeted run is visible in the metrics."""
    over = sorted(name for name, n in _CALLS.items()
                  if n > TOOL_CALL_BUDGETS.get(name, TOOL_CALL_BUDGET))
    looped = sorted({name for (name, _), n in _SEEN.items()
                     if n > IDENTICAL_INPUT_LIMIT})
    return {
        "total_calls": sum(_CALLS.values()),
        "total_over_budget": sum(_CALLS.values()) > TOTAL_TOOL_CALL_BUDGET,
        "tool_calls": dict(sorted(_CALLS.items())),
        "over_budget": over,
        "repeated_identical_input": looped,
    }


def reset() -> None:
    """Clear the artifact store and the call budget, once per run."""
    _STORE.clear()
    _CALLS.clear()
    _SEEN.clear()


def publish(name: str, artifact: Any) -> None:
    """Record a finished artifact under its pipeline key."""
    if isinstance(artifact, (dict, list)):
        _STORE[name] = artifact


def _loads(text: str) -> Tuple[Optional[Any], Optional[str]]:
    """Parse JSON an agent passed as a string, tolerating code fences."""
    if isinstance(text, (dict, list)):
        return text, None
    if not isinstance(text, str) or not text.strip():
        return None, "No JSON was provided."
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    try:
        return json.loads(cleaned), None
    except Exception as exc:  # noqa: BLE001
        return None, f"Not valid JSON: {exc}"


def _columns(table: Dict[str, Any]) -> List[str]:
    out = []
    for col in table.get("columns") or []:
        if isinstance(col, dict) and isinstance(col.get("name"), str):
            out.append(col["name"])
    return out


def _bare(ref: str) -> str:
    """``users.id`` -> ``id``. Both spellings appear in practice."""
    return ref.rsplit(".", 1)[-1].strip() if isinstance(ref, str) else ""


@tool("validate_artifact")
def validate_artifact(artifact_name: str, artifact_json: str) -> str:
    """Check a draft artifact against the schema it must satisfy.

    artifact_name is one of: requirements, database_schema, design,
    cycle_plan, quality_report, support_package. Pass the draft as a JSON
    string. Returns VALID, or the list of fields that are missing or of the
    wrong type, so the draft can be corrected before it is submitted.
    """
    _stop = _guard("validate_artifact", artifact_name, artifact_json)
    if _stop:
        return _stop
    model = _MODELS.get((artifact_name or "").strip())
    if model is None:
        return (f"Unknown artifact '{artifact_name}'. Expected one of: "
                f"{', '.join(_MODELS)}.")
    if not PYDANTIC_AVAILABLE:
        return "Schema validation is unavailable in this environment."

    data, err = _loads(artifact_json)
    if err:
        return err
    try:
        model.model_validate(data)
    except Exception as exc:  # noqa: BLE001 -- the message is the result
        lines = str(exc).splitlines()
        head = lines[:16]
        more = "" if len(lines) <= 16 else f"\n(+{len(lines) - 16} more lines)"
        return "INVALID:\n" + "\n".join(head) + more
    return "VALID: the draft satisfies the schema."


@tool("check_foreign_keys")
def check_foreign_keys(schema_json: str) -> str:
    """Check that every relationship in a database schema resolves.

    Pass the schema as a JSON string. For each relationship this reports
    whether the foreign-key column exists on the declaring table and whether
    the referenced column exists on the target table. Both `column` and
    `table.column` spellings are accepted. Returns the unresolved ones.
    """
    _stop = _guard("check_foreign_keys", schema_json)
    if _stop:
        return _stop
    data, err = _loads(schema_json)
    if err:
        return err
    if not isinstance(data, dict):
        return "Expected a JSON object with a 'tables' list."

    tables = {t.get("name"): t for t in (data.get("tables") or [])
              if isinstance(t, dict) and isinstance(t.get("name"), str)}
    if not tables:
        return "No tables found, so there is nothing to check."

    problems: List[str] = []
    checked = 0
    for name, table in tables.items():
        own = set(_columns(table))
        for rel in table.get("relationships") or []:
            if not isinstance(rel, dict):
                continue
            checked += 1
            target_name = rel.get("to_table")
            target = tables.get(target_name)
            if target is None:
                problems.append(f"{name}: target table '{target_name}' does not exist")
                continue
            # Both endpoints are accepted on either table. Two conventions are
            # in live use: `fk` on the declaring table pointing at `ref` on the
            # target, and -- the orchestrated path's habit -- `fk` naming the
            # column on the *other* table with `ref` pointing back. Insisting
            # on one of them reports a correct schema as broken, which is the
            # exact mistake that put a false 0.707 in an earlier fk score.
            pair = own | set(_columns(target))
            for field in ("fk", "ref"):
                value = rel.get(field)
                if value and _bare(value) not in pair:
                    problems.append(
                        f"{name} -> {target_name}: {field} '{value}' is not a "
                        f"column of either table")

    if not checked:
        return "No relationships are declared, so there is nothing to check."
    if not problems:
        return f"OK: all {checked} relationships resolve."
    return (f"{len(problems)} problem(s) in {checked} relationships:\n- "
            + "\n- ".join(problems[:20]))


@tool("check_traceability")
def check_traceability(requirements_json: str, design_json: str = "",
                       plan_json: str = "") -> str:
    """Check that every feature reaches a screen and a plan task.

    Pass requirements as JSON, and design and/or plan as JSON. Reports feature
    ids with no screen, feature ids with no task, and ids referenced by a
    screen or task that no feature declares. Leave design or plan empty to
    skip that half.
    """
    _stop = _guard("check_traceability", requirements_json, design_json, plan_json)
    if _stop:
        return _stop
    reqs, err = _loads(requirements_json)
    if err:
        return err
    if not isinstance(reqs, dict):
        return "Expected a JSON object of requirements."

    ids = {f.get("id") for f in (reqs.get("features") or [])
           if isinstance(f, dict) and f.get("id")}
    if not ids:
        return "The requirements declare no feature ids, so nothing can be traced."

    report: List[str] = []

    def covered(items: Any, label: str) -> None:
        if not isinstance(items, list):
            return
        seen: set = set()
        for item in items:
            if isinstance(item, dict):
                seen.update(i for i in (item.get("feature_ids") or [])
                            if isinstance(i, str))
        missing = sorted(ids - seen)
        unknown = sorted(seen - ids)
        if missing:
            report.append(f"features with no {label}: {', '.join(missing)}")
        if unknown:
            report.append(f"{label} ids that no feature declares: "
                          f"{', '.join(unknown)}")

    design, derr = _loads(design_json) if str(design_json).strip() else (None, None)
    if isinstance(design, dict) and not derr:
        covered(design.get("screens"), "screen")

    plan, perr = _loads(plan_json) if str(plan_json).strip() else (None, None)
    if isinstance(plan, dict) and not perr:
        covered(plan.get("tasks"), "task")

    if not report:
        return f"OK: all {len(ids)} features are covered."
    return "\n- ".join(["Gaps found:"] + report)


def _srgb(channel: int) -> float:
    c = channel / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _luminance(hex_colour: str) -> Optional[float]:
    value = (hex_colour or "").strip().lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if len(value) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", value):
        return None
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _srgb(r) + 0.7152 * _srgb(g) + 0.0722 * _srgb(b)


@tool("contrast_ratio")
def contrast_ratio(foreground_hex: str, background_hex: str) -> str:
    """Measure the WCAG 2.1 contrast ratio between two hex colours.

    Pass two colours such as #1A1A1A and #FFFFFF. Returns the ratio and
    whether it meets WCAG AA for normal text (4.5:1), AA for large text
    (3:1) and AAA (7:1), so an unreadable pair can be corrected.
    """
    _stop = _guard("contrast_ratio", foreground_hex, background_hex)
    if _stop:
        return _stop
    fg, bg = _luminance(foreground_hex), _luminance(background_hex)
    if fg is None or bg is None:
        return ("Both colours must be hex, e.g. #1A1A1A. "
                f"Got '{foreground_hex}' and '{background_hex}'.")
    lighter, darker = max(fg, bg), min(fg, bg)
    ratio = (lighter + 0.05) / (darker + 0.05)
    verdict = [
        f"ratio {ratio:.2f}:1",
        f"AA normal text (>=4.5): {'pass' if ratio >= 4.5 else 'FAIL'}",
        f"AA large text (>=3.0): {'pass' if ratio >= 3.0 else 'FAIL'}",
        f"AAA (>=7.0): {'pass' if ratio >= 7.0 else 'FAIL'}",
    ]
    return " | ".join(verdict)


@tool("read_artifact")
def read_artifact(artifact_name: str) -> str:
    """Read an artifact an earlier agent finished in this run.

    artifact_name is one of: requirements, database_schema, design,
    cycle_plan, quality_report, support_package. Returns the artifact as JSON,
    or says so when that agent has not finished yet.
    """
    _stop = _guard("read_artifact", artifact_name)
    if _stop:
        return _stop
    key = (artifact_name or "").strip()
    if key not in _MODELS:
        return (f"Unknown artifact '{artifact_name}'. Expected one of: "
                f"{', '.join(_MODELS)}.")
    if key not in _STORE:
        return (f"'{key}' has not been produced yet in this run. "
                f"Available now: {', '.join(sorted(_STORE)) or 'none'}.")
    try:
        return json.dumps(_STORE[key], ensure_ascii=False)[:20000]
    except Exception as exc:  # noqa: BLE001
        return f"'{key}' could not be serialised: {exc}"


# Which tools each agent gets. An agent is handed what its own role needs and
# nothing more: giving every agent every tool would widen the search space
# each one has to reason over for no gain, and would blur which capability
# mattered.
TOOLS_BY_AGENT: Dict[str, List[Any]] = {
    "requirements": [validate_artifact],
    "database_schema": [read_artifact, validate_artifact, check_foreign_keys],
    "design": [read_artifact, validate_artifact, contrast_ratio],
    "cycle_plan": [read_artifact, validate_artifact, check_traceability],
    "quality_report": [read_artifact, validate_artifact, check_foreign_keys,
                       check_traceability, contrast_ratio],
    "support_package": [read_artifact, validate_artifact],
}


def tools_for(agent_key: str) -> List[Any]:
    """The tool list for one agent, or empty when crewai tools are absent."""
    if not TOOLS_AVAILABLE:
        return []
    return list(TOOLS_BY_AGENT.get(agent_key, []))
