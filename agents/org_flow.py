"""Condition CREWAI: one system that applies the framework at both layers.

Why this module exists
----------------------
The study had grown five crew-shaped arms -- CREW, CREW_FULL, FLOW,
FLOW_CYCLES and a baseline -- each exercising a different slice of CrewAI.
That was useful for attributing an effect to a mechanism, but it answered a
question nobody asked of the thesis: the claim to defend is "an autonomous
software development organization built on CrewAI, measured against the same
organization without it". That needs ONE full system and ONE control.

This is the full system. It is not a sixth variant: it is the composition the
other arms each had half of.

    CREW / CREW_FULL   Agent / Task / Crew, one kickoff        (agent layer)
    FLOW / FLOW_CYCLES Flow + llm.call, no agents at all       (orchestration)
    CREWAI (here)      Flow whose steps kick off Crews         (both)

The second row is worth dwelling on, because it is the thing that made the
earlier arms impossible to add up. ``agents/flow_pipeline.py`` imports ``LLM``
and ``Flow`` and nothing else -- no ``Agent``, no ``Task``, no ``Crew``. Each
of its steps is a single ``llm.call``. So FLOW was not "more framework" than
CREW; it was a different, thinner slice, and stacking the two conditions side
by side never produced the composition CrewAI itself documents as the full
shape: a Flow that provides deterministic structure while each step delegates
real work to a crew of agents.

What "full" means here, concretely
----------------------------------
Every mechanism the framework offers for this kind of work, in one run:

* **Agent layer** -- ``Process.hierarchical`` with a manager we build
  ourselves (ceilings, no self-delegation), six role-framed specialists, per
  agent tools, ``reasoning``, ``cache``, ``respect_context_window`` and
  ``output_json`` schemas. All of it is ``UnifiedCrewPipeline(full=True)``,
  reused rather than reimplemented, so this arm inherits every correction
  that arm already carries.

  Not ``guardrails``: the chain is empty now, for every task. They existed
  to mirror repairs the direct path's agent methods ran, those repairs have
  been removed, and a guardrail here would be a repair the direct path no
  longer has. The arm's iteration is what it declares below -- the gate and
  the bounded cycle -- not a retry buried in a task.
* **Orchestration layer** -- ``Flow`` with ``@start``, ``@listen``,
  ``@router`` and ``or_``: three crews in sequence, a quality gate that
  actually decides, a bounded repair cycle, and ``@persist`` so the state
  outlives the kickoff.
* **Memory** -- on, with the local ONNX embedder so no second vendor enters,
  and ONE store for the whole run shared across its crews. That is the point
  of passing ``memory_dir`` down: a fresh pipeline per kickoff would mint a
  fresh store per kickoff, and the crews would be unable to remember each
  other. Between runs the store is a new temporary directory, so repeats in a
  sweep stay independent.

Three crews, not one
--------------------
A Flow with a single step that kicks off a single crew would be a wrapper, not
an orchestration. The split follows the artifact dependencies and puts the
gate where it can still change the outcome:

    specification  requirements -> database_schema -> design
    review         cycle_plan, quality_report
    (gate)         repair the artifact the report names, then re-review
    handover       support_package

``support_package`` is deliberately after the gate. In every other arm it is
written before the quality verdict exists, so it documents artifacts that a
repair may then have changed. Here the handover describes what was actually
delivered.

Cost
----
Four kickoffs in the worst case: three crews plus one repair pass, the pass
being a single crew that rewrites the artifact and re-reviews it together.
Each kickoff is hierarchical, so each pays for a manager. That is the honest cost of applying
the framework fully, and it is bounded on four levels: per call
(``CALL_TIMEOUT_S``), per agent (``FULL_MAX_EXECUTION_TIME``), per crew
(``CREW_RUN_WALL_CLOCK_S``), and per run (``RUN_WALL_CLOCK_S`` below, checked
between kickoffs). A run that hits the last one returns what it has rather
than nothing.
"""

from __future__ import annotations

import json
import re
import os
import shutil
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from agents.crew_pipeline import STEP_KEYS, UnifiedCrewPipeline
from agents.crew_tools import counters as tool_counters
from agents.crew_tools import reset as reset_artifacts
from agents.flow_pipeline import FlowCyclesPipeline
from core.constants import MEMORY_EMBEDDER  # noqa: F401  (documents the choice)

try:
    from crewai.flow.flow import Flow, listen, start
    FLOW_AVAILABLE = True
except Exception:  # noqa: BLE001 -- the package may be absent entirely
    Flow = object  # type: ignore[assignment,misc]
    listen = start = None  # type: ignore[assignment]
    FLOW_AVAILABLE = False

try:
    from pydantic import BaseModel
    PYDANTIC_AVAILABLE = True
except Exception:  # noqa: BLE001
    BaseModel = object  # type: ignore[assignment,misc]
    PYDANTIC_AVAILABLE = False


# Which crew owns which artifacts. Order inside a list is the dependency
# order; the lists themselves are the Flow's steps.
SPEC_KEYS: List[str] = ["requirements", "database_schema", "design"]
REVIEW_KEYS: List[str] = ["cycle_plan", "quality_report"]
HANDOVER_KEYS: List[str] = ["support_package"]

# Repair passes. Each costs one kickoff -- a crew that rewrites the artifact
# the gate objected to and re-reviews it together -- so this is the lever on
# the worst-case cost.
#
# Two, and the first measured sweep is why. It ran at one, and four of the
# five runs ended "cycle budget spent -> handover": the gate refused, one
# repair ran, the re-review found further mismatches, and the run stopped
# there with the budget as the binding constraint rather than the mechanism.
# Projects 3 and 4 are the clearest -- their remaining fixes were concrete
# and in range (add a password-reset token table, add a Log In screen) and
# nothing but the ceiling stopped them.
#
# The price is known rather than guessed: the same project measured with one
# repair pass cost 599s and 184 calls, and with none 333s and 105 calls, so a
# pass is roughly 45% of a run on top. Two passes puts a run near 900s.
#
# At two, the arm can answer "does a second attempt help when the first did
# not?" -- which one cannot. A run still FAILing after both is visible in
# `crews.gate`, and the report each refusal was aimed at is kept beside the
# final one (see `refused_reports`), so a remaining FAIL can be read rather
# than guessed at.
MAX_REPAIR_CYCLES = 2

# The whole run's ceiling, checked between kickoffs. Deliberately not a signal
# handler: the per-crew cap is already SIGALRM-based and nesting two would
# have one cancel the other. 75 minutes is three crews at the per-crew cap
# plus room for one repair.
RUN_WALL_CLOCK_S = int(os.getenv("ORG_RUN_WALL_CLOCK_S") or 4500)


if PYDANTIC_AVAILABLE:
    class OrgFlowState(BaseModel):
        """Flow state, and the run's whole record.

        Persisted by ``@persist()``, so an interrupted run can be resumed and
        a later run can be forked from an earlier one's state.
        """

        user_input: str = ""
        artifacts: Dict[str, Any] = {}
        latency_s: Dict[str, float] = {}
        errors: Dict[str, str] = {}
        # Which crews ran, in order, and what each cost. This is the record
        # that distinguishes this arm from a single-kickoff crew: the unit of
        # work is the crew, not the task.
        kickoffs: List[str] = []
        cycle: int = 0
        gate: str = ""
        repaired: Dict[str, int] = {}
        history: List[str] = []
        # Every quality report the gate refused, oldest first, each one the
        # verdict a repair pass was aimed at. `artifacts` keeps only the
        # newest version of each artifact, so after a repair the run's stored
        # report is the one written by the RE-review and the complaint that
        # triggered the repair is gone. Without both, a FAIL after repair
        # cannot be read: it may mean the repair failed to address the
        # complaint, or that it addressed it and a fresh review found
        # something else. Empty on a run the gate never refused.
        refused_reports: List[Dict[str, Any]] = []

        # The artifact version each repair pass replaced, as
        # {"cycle": n, "key": ..., "artifact": {...}}. Without it a repair can
        # only be judged by the reviewer's own issue count, which is an LLM
        # verdict re-formed from scratch on every pass and so not a stable
        # ruler. With it the deterministic measures in quality_eval -- coverage,
        # fk_integrity, orphans -- can be computed before and after a pass,
        # which is the only way to say whether repair helps.
        replaced: List[Dict[str, Any]] = []

        # Repair passes whose output was refused and rolled back, as
        # {"cycle": n, "key": ..., "unknown_before": n, "unknown_after": n,
        #  "ids": [...]}. A pass recorded here left the artifact exactly as it
        # was, which is why it is kept apart from `repaired`.
        rolled_back: List[Dict[str, Any]] = []
else:  # pragma: no cover -- pydantic is a hard dependency of crewai
    OrgFlowState = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Where a repair should aim
# ---------------------------------------------------------------------------
# The first real run made this necessary. The gate returned three required
# fixes -- make orders.user_id nullable with ON DELETE SET NULL, add a
# promo_codes table, add driver location columns on deliveries -- every one of
# them a change to the database schema. The targeting it inherited from
# FlowCyclesPipeline._target_of counts how often each artifact's NAME appears
# in the report, read "design" six times against "database" once, and sent the
# repair to the design. The gate then refused again, and a sweep run that way
# would have produced ten observations saying "the repair cycle does not help"
# when what they actually showed was "aiming by word-count does not work".
#
# So the aim is taken from what the fixes ASK FOR, against the artifacts
# themselves: a fix naming a real table or column is a schema fix, one naming
# a real screen or component is a design fix. Artifact names in the prose are
# the weakest signal, used only to break a tie.

# Vocabulary signals, as a fallback for a fix that names nothing concrete.
_SCHEMA_WORDS = ("table", "column", "nullable", "schema", "on delete",
                 "foreign key", "primary key", "index", "constraint",
                 "varchar", "uuid", "timestamp", "cascade", "store")
_DESIGN_WORDS = ("screen", "button", "input", "colour", "color", "contrast",
                 "navigation", "component", "layout", "icon", "ui", "ux",
                 "typography", "accessib", "responsive")
_PLAN_WORDS = ("sprint", "cycle plan", "task", "estimate", "risk",
               "dependency", "milestone", "backlog")

# `requirements` is deliberately NOT a repair target. The gate does review it,
# but rewriting the specification mid-run changes what is being built, and
# only the targeted artifacts are regenerated -- so the design, schema and
# plan would go on describing the previous project while nothing said so. A
# report that implicates nothing else is treated as unfixable here, which is
# honest, rather than repaired into an inconsistency.
REPAIRABLE = ("database_schema", "design", "cycle_plan")

# At most this many artifacts in one repair crew. Three fixes spanning three
# artifacts is a full re-run, and the point of a bounded cycle is to be
# bounded; what gets dropped is recorded in the run's history.
MAX_REPAIR_TARGETS = 2


def _vocabulary(artifacts: Dict[str, Any]) -> Dict[str, set]:
    """Concrete names each artifact owns: tables, columns, screens, tasks.

    These are what a fix actually mentions when it means business. Short
    names are dropped because a two-letter table would match any prose.
    """
    words: Dict[str, set] = {key: set() for key in REPAIRABLE}
    schema = artifacts.get("database_schema") or {}
    for table in (schema.get("tables") or []):
        if not isinstance(table, dict):
            continue
        if table.get("name"):
            words["database_schema"].add(str(table["name"]).lower())
        for column in table.get("columns") or []:
            if isinstance(column, dict) and column.get("name"):
                words["database_schema"].add(str(column["name"]).lower())
    design = artifacts.get("design") or {}
    for screen in (design.get("screens") or []):
        if isinstance(screen, dict) and screen.get("name"):
            words["design"].add(str(screen["name"]).lower())
        for component in (screen.get("key_components") or []) if isinstance(screen, dict) else []:
            if isinstance(component, dict) and component.get("name"):
                words["design"].add(str(component["name"]).lower())
    for component in (design.get("ui_components") or []):
        if isinstance(component, dict) and component.get("name"):
            words["design"].add(str(component["name"]).lower())
    plan = artifacts.get("cycle_plan") or {}
    for task in (plan.get("tasks") or []):
        if isinstance(task, dict) and task.get("title"):
            words["cycle_plan"].add(str(task["title"]).lower())
    return {key: {w for w in value if len(w) > 3} for key, value in words.items()}


def _snapshot(state: Any, targets: List[str]) -> None:
    """Keep the version of each target that the pass about to run will replace.

    The reviewer's issue count cannot answer whether a repair helped: it is an
    LLM verdict re-formed from scratch on every pass, so a rise may mean the
    reviewer looked harder, not that the artifacts got worse. The deterministic
    measures in ``evaluation/quality_eval.py`` can answer it -- but only against
    the version that was replaced, which nothing used to keep.

    Stored on the state and emitted in ``_finish``, never in ``state.artifacts``,
    so no crew is ever seeded with a pre-repair version of its own output.
    """
    for key in targets:
        before = state.artifacts.get(key)
        if isinstance(before, dict) and before:
            state.replaced.append({
                "cycle": state.cycle,
                "key": key,
                # json round-trip: the kickoff replaces the entry rather than
                # mutating it, but a shallow copy would still share its lists.
                "artifact": json.loads(json.dumps(before)),
            })


# The acceptance rule lives in core.traceability so the direct arm's repair
# loop applies the identical one -- see newly_unknown_feature_ids there.
from core.traceability import (  # noqa: E402
    all_targets_refused,
    any_target_refused,
    declared_feature_ids,
    newly_unknown_feature_ids,
    unknown_feature_ids,
)


def _last_snapshot(state: Any, key: str) -> Optional[Dict[str, Any]]:
    """The version of `key` kept by the most recent `_snapshot` call."""
    for item in reversed(getattr(state, "replaced", []) or []):
        if item.get("key") == key and isinstance(item.get("artifact"), dict):
            return item["artifact"]
    return None


def restore_aimed_verdict(state: Any, targets: List[str],
                          refused: List[str]) -> bool:
    """After a pass whose every target was refused, restore its own verdict.

    This arm regenerates the artifacts AND the re-review in ONE crew, so when
    a repair is refused the reviewer has already read the version that was
    discarded. Leaving its verdict in place was measurably wrong: with the
    reviewer approving the refused artifact, the arm recorded PASS, left the
    loop after one pass instead of two, and paid for one repair instead of two
    -- every one of those in its own favour against the direct arm, whose
    `_accept` runs before the re-review. The fix keeps ONE kickoff and restores
    the verdict the pass was aimed at, which is the state the artifacts are
    actually in.

    One refusal is enough, not all of them. The reviewer in that kickoff read
    every new version, so a single rolled-back artifact already makes its
    verdict describe a state the store is not in -- and the direction of that
    error is the one that favours this arm: a reviewer approving an artifact
    nobody kept ends the loop early and pays for fewer passes. On a partial
    refusal the aimed verdict is stale for the targets that WERE accepted, so
    neither verdict describes the store exactly; keeping the aimed one can
    only cost this arm an extra pass, never save it one, which is the
    conservative direction. The direct arm keeps its re-review on a partial
    refusal because its `_accept` runs first, so its verdict is exact.

    Known residue, not fixed here: in a partially refused kickoff a target
    downstream of a refused one -- a `cycle_plan` built against a design that
    was then rolled back -- was still produced against the refused version.
    Correcting that needs another kickoff, which would make the arms differ in
    what they spend, so it is recorded in MEASURES.md section 9 instead.

    Returns whether anything was restored.
    """
    if not any_target_refused(targets, refused):
        return False
    aimed = (getattr(state, "refused_reports", None) or [None])[-1]
    if not isinstance(aimed, dict) or not aimed:
        return False
    state.artifacts["quality_report"] = json.loads(json.dumps(aimed))
    every = all_targets_refused(targets, refused)
    state.history.append(
        f"{'every' if every else 'a'} target refused "
        f"(cycle {getattr(state, 'cycle', 0)}): kept the verdict the pass was "
        f"aimed at, not the review of the refused version")
    return True


def _refuse_regressive_repair(state: Any, targets: List[str]) -> List[str]:
    """Undo a repair that cites a feature id the requirements do not define.

    The first paid run of this loop showed why. The gate asked for a two-part
    fix: add an authentication feature to the REQUIREMENTS -- its own example
    named it F5 -- and then point the Sign In, Create Account and Profile
    screens at it instead of F4. `requirements` is deliberately not repairable
    (see REPAIRABLE), so the loop applied the half it could reach: three
    screens now cited F5, the specification defines F1 to F4, and traceability
    was measurably worse than before the repair. Half of a cross-artifact fix
    is worse than none of it.

    So a repaired artifact is accepted only if it does not cite MORE unknown
    feature ids than the version it replaced. The check is deterministic and
    costs nothing; a refused pass restores the previous version and says so in
    the history, and `rolled_back` records it. The gate's verdict for that pass
    described the version that was refused -- `refused_reports` still holds it,
    and the history line marks it -- which is the honest record of what
    happened rather than a silent overwrite.

    It does not make the loop succeed where it structurally cannot: a fix that
    needs the specification changed stays unapplied. It stops the loop from
    making the artifacts worse while reporting a repair.
    """
    requirements = (getattr(state, "artifacts", {}) or {}).get("requirements")
    refused: List[str] = []
    for key in targets:
        after = (getattr(state, "artifacts", {}) or {}).get(key)
        before = _last_snapshot(state, key)
        if not isinstance(after, dict) or not isinstance(before, dict):
            continue
        added = newly_unknown_feature_ids(key, before, after, requirements)
        if not added:
            continue
        state.artifacts[key] = json.loads(json.dumps(before))
        state.rolled_back.append({
            "cycle": getattr(state, "cycle", 0),
            "key": key,
            "unknown_before": len(unknown_feature_ids(key, before, requirements)),
            "unknown_after": len(unknown_feature_ids(key, after, requirements)),
            "ids": added,
        })
        state.history.append(
            f"refused repair of {key} (cycle {getattr(state, 'cycle', 0)}): "
            f"cites undefined feature id(s) {', '.join(added)} -> restored")
        refused.append(key)
    return refused


#: A required fix that asks for something to be ADDED to the specification.
#: `requirements` is not a repair target (see REPAIRABLE), so such a fix cannot
#: be carried out -- and the measured cost of trying was high. In every refused
#: repair across two sweeps the gate had asked, in these words, for a feature to
#: be added to the requirements:
#:
#:   "Add an authentication feature to REQUIREMENTS (register, sign in, ...)"
#:   "Add an authentication feature F5 ... to REQUIREMENTS"
#:   "Add an authentication/account feature (for example F5 ...) to Requirements"
#:   "Add an F5 Sign In and Create Account feature ... to the Requirements"
#:
#: The pilot's report carried two more fixes beside the first of those: one that
#: depended on it ("Update the Design feature_ids ... to reference the new
#: authentication feature") and one that was perfectly applicable ("Align
#: due_date between Design and Database"). Because the unapplicable pair named
#: screens, the pass aimed at the design, applied the dependent half, and
#: orphaned three screens -- while the applicable fix was never attempted.
_ADDS_TO_REQUIREMENTS = re.compile(
    r"\b(?:add|define|create|introduce|specify|document)\b[^.;]*?"
    r"\b(?:in|to|into)\s+(?:the\s+)?requirements?\b", re.I)


def _fix_texts(report: Any) -> List[str]:
    """The fixes a report asks for, as text, however it states them."""
    if not isinstance(report, dict):
        return []
    fixes = [str(f) for f in (report.get("required_fixes") or [])
             if isinstance(f, (str, int, float))]
    if not fixes:
        # No explicit fixes: the issue text is the only other place the report
        # says what is wrong.
        fixes = [json.dumps(i, ensure_ascii=False)
                 for i in (report.get("issues") or [])]
    return [f for f in fixes if f.strip()]


def applicable_fixes(report: Any) -> Tuple[List[str], List[str]]:
    """(the fixes this run can carry out, the ones it cannot).

    A fix that asks for an addition to the requirements is dropped before a
    pass is spent on it, rather than after. Nothing downstream can apply it,
    and a pass aimed at it either does nothing or -- measured twice -- applies a
    dependent half of it and makes traceability worse.

    Deliberately narrow: only the "add something to the requirements" shape is
    dropped. A fix that merely mentions the requirements while asking for a
    change elsewhere ("align the design with the requirements") is applicable
    and is kept.
    """
    kept, dropped = [], []
    for fix in _fix_texts(report):
        (dropped if _ADDS_TO_REQUIREMENTS.search(fix) else kept).append(fix)
    return kept, dropped


def targets_of(report: Any, artifacts: Dict[str, Any]) -> List[str]:
    """Which artifacts a repair should regenerate, strongest first.

    Empty means the report names nothing this run can act on, and the caller
    then finishes rather than repairing something at random.
    """
    if not isinstance(report, dict):
        return []
    # Only the fixes this run can carry out. Aiming at an unapplicable fix is
    # what sent a pass to the design in order to satisfy a requirements change
    # -- see applicable_fixes.
    fixes, _unapplicable = applicable_fixes(report)
    if not fixes:
        return []

    vocabulary = _vocabulary(artifacts)
    scores: Dict[str, int] = {key: 0 for key in REPAIRABLE}
    for fix in fixes:
        text = fix.lower()
        # A concrete name is worth more than a vocabulary word, and far more
        # than an artifact's own name appearing in prose.
        for key, names in vocabulary.items():
            hits = sum(1 for name in names if name in text)
            scores[key] += 3 * min(hits, 3)
        for word in _SCHEMA_WORDS:
            if word in text:
                scores["database_schema"] += 1
        for word in _DESIGN_WORDS:
            if word in text:
                scores["design"] += 1
        for word in _PLAN_WORDS:
            if word in text:
                scores["cycle_plan"] += 1

    ranked = [key for key in sorted(scores, key=lambda k: -scores[k])
              if scores[key] > 0]
    # STEP_KEYS order inside the crew, so an artifact is regenerated before
    # anything downstream of it reads the new version.
    chosen = set(ranked[:MAX_REPAIR_TARGETS])
    return [key for key in STEP_KEYS if key in chosen]


# ---------------------------------------------------------------------------
# What the gate counts as a refusal
# ---------------------------------------------------------------------------
# The verdict is FlowCyclesPipeline's rule, and `required_fixes` is
# the right field for it to key on.
#
# This was briefly changed to key on the checklist and High-severity
# issues instead, on the reading that refusing four of five runs over
# Medium remarks was miscalibration. A measured run settled it the
# other way. `core/prompts.py` tells the reviewer "High = a core
# feature cannot work as specified; Medium = a real mismatch between
# artifacts", and "if a checklist field is false, at least one High
# issue must explain why; if no High issue exists, set it true". So a
# cross-artifact mismatch -- the whole class this gate exists to catch
# and `targets_of` exists to repair -- is REQUIRED to be Medium, and
# the checklist cannot be false unless a High issue is already there.
# Those two signals are one signal, at a bar these artifacts rarely
# reach.
#
# Keyed on them, the gate passed a run whose reviewer had just found
# `carts.user_id` NOT NULL against a design that lets guests add to a
# cart, a wishlist control with no table behind it, and a "Step 2 of
# 3" header on a one-page checkout. The reviewer was discriminating
# correctly and the gate threw the result away.
#
# So the 80% refusal rate is the specification crews' real defect
# rate, not an artifact of the rule, and what the four refused runs
# actually show is the repair budget -- see MAX_REPAIR_CYCLES above.
gate_of = FlowCyclesPipeline._gate_of

#: Verdicts that end the repair loop. An allowlist, not "anything but FAIL":
#: `gate_of` returns whatever string a model volunteers in `gate_decision`,
#: `gate`, `decision` or `status`, uppercased, so the two forms disagree on
#: every verdict outside this list -- "NEEDS_REVISION" is adverse to an
#: allowlist and acceptable to `!= "FAIL"`.
GATE_ACCEPTED = ("PASS", "APPROVED", "OK", "UNKNOWN")


def gate_accepted(verdict: Any) -> bool:
    """Whether this verdict ends the repair loop, for BOTH arms.

    The two loops used to ask this differently: the router here and the direct
    loop in `evaluation/pipeline_runner.py` tested the allowlist, while this
    arm's repair loop tested `!= "FAIL"`. Of the 266 stored quality reports
    none carries a verdict outside PASS/FAIL, so nothing reported was moved by
    it -- but a model that volunteers "NEEDS_REVISION" would have had the crew
    arm stop repairing and the direct arm carry on, which is a difference in
    how many passes each arm may spend. The allowlist wins because it is what
    the router already used, so the crew arm was not even consistent with
    itself. See evaluation/MEASURES.md section 9.

    UNKNOWN is accepted on purpose: a report the gate cannot read is not a
    refusal, and repairing on it spends a pass on nothing.
    """
    return str(verdict or "").strip().upper() in GATE_ACCEPTED


class OrgFlowPipeline:
    """The full CrewAI arm: a Flow orchestrating hierarchical crews."""

    def __init__(
        self,
        api_key: str,
        usage_at: Optional[Callable[[], Dict[str, Any]]] = None,
        state_id: Optional[str] = None,
        memory: bool = True,
        memory_dir: Optional[str] = None,
    ) -> None:
        self.api_key = api_key
        self.usage_at = usage_at
        self.state_id = state_id
        self.memory = memory
        # One store for the run, shared by its crews, new for each run. A
        # caller's path is honoured and kept, for an experiment that is
        # deliberately measuring what accumulates across runs.
        self._own_memory_dir = False
        self.memory_dir: Optional[str] = None
        if memory:
            if memory_dir:
                self.memory_dir = memory_dir
            else:
                self.memory_dir = tempfile.mkdtemp(prefix="org_flow_mem_")
                self._own_memory_dir = True
        self.available = FLOW_AVAILABLE and PYDANTIC_AVAILABLE
        # Accounting, accumulated across every kickoff in the run.
        self._usage_seen: Dict[str, int] = {}
        self._per_task: Dict[str, Dict[str, int]] = {}
        self._deadline = 0.0

    # ------------------------------------------------------------------
    def _cleanup(self) -> None:
        if self._own_memory_dir and self.memory_dir:
            shutil.rmtree(self.memory_dir, ignore_errors=True)
            self.memory_dir = None

    def _out_of_time(self) -> bool:
        return self._deadline > 0 and time.perf_counter() >= self._deadline

    def _mark(self, keys: List[str], result: Dict[str, Any]) -> None:
        """Fold one kickoff's cost into the run's per-artifact record.

        A repaired artifact is produced more than once, so costs accumulate
        rather than overwrite -- otherwise the price of the repair, which is
        the whole reason the cycle exists, vanishes from the record meant to
        show it.
        """
        reported = result.get("usage_per_task")
        if isinstance(reported, dict) and reported:
            for name, cost in reported.items():
                if not isinstance(cost, dict):
                    continue
                prior = self._per_task.get(name) or {}
                self._per_task[name] = {
                    k: prior.get(k, 0) + int(v)
                    for k, v in cost.items() if isinstance(v, int)}
            return
        # No per-task figures from the crew: difference the probe ourselves and
        # attribute the whole kickoff to its keys jointly, under a name that
        # says so rather than pretending to a precision we do not have.
        if self.usage_at is None:
            return
        try:
            cur = self.usage_at() or {}
            delta = {k: int(v) - int(self._usage_seen.get(k, 0))
                     for k, v in cur.items() if isinstance(v, int)}
            name = "crew:" + "+".join(keys)
            prior = self._per_task.get(name) or {}
            self._per_task[name] = {k: prior.get(k, 0) + v
                                    for k, v in delta.items()}
            self._usage_seen.update({k: v for k, v in cur.items()
                                     if isinstance(v, int)})
        except Exception:  # noqa: BLE001 -- accounting must not fail a run
            pass

    # ------------------------------------------------------------------
    def _kickoff(self, state: Any, keys: List[str],
                 extra_instruction: str = "",
                 instruction_for: Optional[str] = None) -> Dict[str, Any]:
        """Run one crew over ``keys``, seeded with what the project has so far.

        Returns the crew's own result dict. Whatever it produced is folded into
        the Flow state before returning, including on the failure path, so a
        crew that dies halfway still contributes its finished artifacts.
        """
        label = "+".join(keys) + (" (repair)" if extra_instruction else "")
        if self._out_of_time():
            state.errors["_run"] = "run wall clock reached before " + label
            state.history.append(f"skipped {label}: out of time")
            return {"error": "out of time", "artifacts": {}}

        start_t = time.perf_counter()
        crew = UnifiedCrewPipeline(
            self.api_key,
            full=True,                       # the whole agent layer
            usage_at=self.usage_at,
            memory=self.memory,
            memory_dir=self.memory_dir,      # the run's shared store
            keys=keys,
            seed=dict(state.artifacts),      # earlier crews' output, as given
            extra_instruction=extra_instruction,
            instruction_for=instruction_for,
        )
        # reset=False: the artifact store is the run's, not this crew's. The
        # second crew's tools need what the first one published -- the tools
        # read it through `crew_tools._STORE`, and a crew that reset it would
        # hand its specialists an empty one.
        result = crew.run(state.user_input, reset=False) or {}

        got = result.get("artifacts")
        if isinstance(got, dict):
            for key, payload in got.items():
                if isinstance(payload, dict) and payload and "error" not in payload:
                    state.artifacts[key] = payload
                elif isinstance(payload, dict) and "error" in payload:
                    state.errors[key] = str(payload.get("error"))[:200]
        for key, seconds in (result.get("latency_s") or {}).items():
            if isinstance(seconds, (int, float)):
                state.latency_s[key] = state.latency_s.get(key, 0.0) + float(seconds)
        if result.get("error"):
            state.errors.setdefault(label, str(result["error"])[:200])
        if result.get("manager_degraded"):
            # The arm's claim is a manager with ceilings. A run that fell back
            # to CrewAI's unbounded one is not that configuration, and no
            # figure should be built from it.
            state.history.append(f"{label}: MANAGER DEGRADED")

        self._mark(keys, result)
        state.kickoffs.append(label)
        state.history.append(
            f"{label}: {round(time.perf_counter() - start_t, 1)}s, "
            f"{len([k for k in keys if k in state.artifacts])}/{len(keys)} artifacts")
        return result

    # ------------------------------------------------------------------
    def run(self, user_input: str) -> Dict[str, Any]:
        """Execute the organization once. Same return shape as every arm."""
        if not self.available:
            return {"error": "CrewAI Flow unavailable", "artifacts": {},
                    "latency_s": {}}
        try:
            from crewai.flow import or_, persist, router
        except Exception as exc:  # noqa: BLE001
            return {"error": f"router/persist unavailable: {exc}"[:200],
                    "artifacts": {}, "latency_s": {}}

        pipeline = self

        @persist()
        class OrgFlow(Flow[OrgFlowState]):  # type: ignore[misc,valid-type]
            """Three crews, a gate that decides, and a bounded repair cycle."""

            @start()
            def specification(self):
                self.state.user_input = self.state.user_input or user_input
                pipeline._kickoff(self.state, SPEC_KEYS)
                return "specified"

            @listen(specification)
            def review(self, _=None):
                pipeline._kickoff(self.state, REVIEW_KEYS)
                self.state.gate = gate_of(self.state.artifacts.get("quality_report"))
                self.state.history.append(
                    f"cycle {self.state.cycle}: gate {self.state.gate}")
                return "reviewed"

            @router(review)
            def gate(self, _=None):
                """The verdict, acted on.

                Every arm writes a quality report. This is the one where it
                changes what happens next. Repair only while there is budget,
                a verdict that is actually adverse, and an artifact the report
                identifies -- a repair aimed at nothing costs a kickoff and
                teaches nothing.
                """
                if pipeline._out_of_time():
                    self.state.history.append("out of time -> handover")
                    return "accepted"
                if self.state.cycle >= MAX_REPAIR_CYCLES:
                    self.state.history.append("cycle budget spent -> handover")
                    return "accepted"
                if gate_accepted(self.state.gate):
                    return "accepted"
                targets = targets_of(
                    self.state.artifacts.get("quality_report"),
                    self.state.artifacts)
                if not targets:
                    # Say WHY there is no target. "no target" alone cannot be
                    # told apart from a report that named nothing at all, and
                    # the measured case is the opposite: the gate named exactly
                    # one thing and it was a change to the requirements.
                    _kept, unapplicable = applicable_fixes(
                        self.state.artifacts.get("quality_report"))
                    if unapplicable:
                        self.state.history.append(
                            f"{len(unapplicable)} unapplicable fix(es) (ask the "
                            f"requirements to change), nothing else to aim at: "
                            f"{unapplicable[0][:80]}")
                    self.state.history.append("gate adverse, no target -> handover")
                    return "accepted"
                # Before the repair overwrites it: this is the verdict the
                # pass about to run was aimed at.
                self.state.refused_reports.append(
                    dict(self.state.artifacts.get("quality_report") or {}))
                _snapshot(self.state, targets)
                self.state.cycle += 1
                for target in targets:
                    self.state.repaired[target] = self.state.repaired.get(target, 0) + 1
                self.state.history.append(
                    f"repair {'+'.join(targets)} (cycle {self.state.cycle})")
                return "needs_repair"

            # The emitted label differs from the handler name deliberately:
            # crewai's flow validator rejects a listener triggered by its own
            # completion, and it is right to -- that is an infinite loop.
            @listen("needs_repair")
            def repair(self):
                """Re-run the artifact the gate named, then re-review it.

                A plain bounded ``while`` inside one step, not a router
                re-entering itself. The DSL form was tried twice in
                ``flow_pipeline`` and left the flow dead-ended; the guide's own
                framing allows the procedural form, and the router still makes
                the decision to enter this step at all.
                """
                while True:
                    # No `or ["design"]`. The router only enters this step
                    # with non-empty targets and the report does not change in
                    # between, so the default was already unreachable -- but it
                    # was a divergence in what each loop MAY edit: the direct
                    # arm hands over instead of repairing something at random,
                    # and a fall-back that aims a paid pass at the design on
                    # the strength of nothing is not a rule either arm should
                    # have. See evaluation/MEASURES.md section 9.
                    targets = targets_of(
                        self.state.artifacts.get("quality_report"),
                        self.state.artifacts)
                    if not targets:
                        self.state.history.append(
                            "no target on re-entry -> handover")
                        break
                    # The required fixes travel as an explicit instruction, not
                    # only as context: a crew re-running an artifact needs to
                    # be told what was wrong with the version it is replacing.
                    report = self.state.artifacts.get("quality_report") or {}
                    # Only what this run can carry out: telling a repair crew to
                    # add a feature to the requirements cannot work, and asking
                    # anyway is how a dependent half gets applied instead.
                    fixes, unapplicable = applicable_fixes(report)
                    if unapplicable:
                        self.state.history.append(
                            f"dropped {len(unapplicable)} unapplicable fix(es) "
                            f"(ask the requirements to change): "
                            f"{unapplicable[0][:80]}")
                    instruction = ("\n".join(f"- {f}" for f in fixes) if fixes
                                   else json.dumps(report, ensure_ascii=False)[:2000])
                    # ONE kickoff, not two. The rewritten artifacts and the
                    # re-review go in the same crew, so a repair pass pays for
                    # one manager instead of two. `keys` is ordered by
                    # STEP_KEYS, so each target is produced before the
                    # reviewer reads it, and the reviewer sees the new
                    # versions through CrewAI's own `context` rather than
                    # through a stale seed.
                    #
                    # Several targets, because the first real run proved one
                    # is not enough: all three required fixes needed the
                    # schema and the repair rewrote only the design.
                    # `instruction_for` lists exactly the targets, so each
                    # one is told what to fix and the reviewer is not.
                    pipeline._kickoff(self.state, targets + ["quality_report"],
                                      instruction,
                                      instruction_for=targets)
                    # Before the verdict is read: a repair that cites a feature
                    # id the specification does not define is refused and the
                    # previous version restored. See _refuse_regressive_repair.
                    refused = _refuse_regressive_repair(self.state, targets)
                    # The reviewer in that same crew read the refused version,
                    # so its verdict must not stand for the restored one.
                    restore_aimed_verdict(self.state, targets, refused)
                    self.state.gate = gate_of(
                        self.state.artifacts.get("quality_report"))
                    self.state.history.append(
                        f"after repair {self.state.cycle}: gate {self.state.gate}")
                    # The same predicate the router above and the direct arm's
                    # loop use. This line read `!= "FAIL"` and was the one
                    # place in either arm that did.
                    if gate_accepted(self.state.gate):
                        break
                    if pipeline._out_of_time():
                        self.state.history.append("out of time -> handover")
                        break
                    if self.state.cycle >= MAX_REPAIR_CYCLES:
                        self.state.history.append("cycle budget spent -> handover")
                        break
                    nxt = targets_of(self.state.artifacts.get("quality_report"),
                                     self.state.artifacts)
                    if not nxt:
                        self.state.history.append("no target -> handover")
                        break
                    # Same reason as in the router, for the second pass.
                    self.state.refused_reports.append(
                        dict(self.state.artifacts.get("quality_report") or {}))
                    _snapshot(self.state, nxt)
                    self.state.cycle += 1
                    for one in nxt:
                        self.state.repaired[one] = self.state.repaired.get(one, 0) + 1
                    self.state.history.append(
                        f"repair {'+'.join(nxt)} (cycle {self.state.cycle})")
                return "accepted"

            # Fires on either path. Listening to the label alone left the last
            # crew unrun after every repair in the earlier flow -- 5 of 6
            # artifacts -- which is why this is or_().
            @listen(or_("accepted", repair))
            def handover(self):
                pipeline._kickoff(self.state, HANDOVER_KEYS)
                return "done"

        # One reset for the whole run: the artifact store belongs to the run,
        # and each crew is told not to clear it.
        reset_artifacts()
        start_t = time.perf_counter()
        self._deadline = start_t + RUN_WALL_CLOCK_S
        if self.usage_at is not None:
            try:
                self._usage_seen = {k: int(v) for k, v in (self.usage_at() or {}).items()
                                    if isinstance(v, int)}
            except Exception:  # noqa: BLE001
                self._usage_seen = {}

        flow = OrgFlow()
        kick: Dict[str, Any] = {"inputs": {"user_input": user_input}}
        if self.state_id:
            # Fork, not resume. A missing snapshot falls back to default
            # behaviour, so a first run needs no special case.
            kick["restore_from_state_id"] = self.state_id

        try:
            flow.kickoff(**kick)
        except Exception as exc:  # noqa: BLE001
            state = getattr(flow, "state", None)
            return self._finish(state, start_t,
                                f"{type(exc).__name__}: {exc}"[:300])
        finally:
            self._cleanup()

        return self._finish(flow.state, start_t, None)

    # ------------------------------------------------------------------
    def _finish(self, state: Any, start_t: float,
                error: Optional[str]) -> Dict[str, Any]:
        """Assemble the result, including from a run that died partway."""
        artifacts = dict(getattr(state, "artifacts", {}) or {})
        # Added here, after the last kickoff, so they are never handed to a
        # crew through `seed` -- a reviewer must not be shown its own earlier
        # verdict as if it were an input artifact.
        for cycle, report in enumerate(
                getattr(state, "refused_reports", []) or []):
            if isinstance(report, dict) and report:
                artifacts[f"quality_report_cycle{cycle}"] = report
        # Same placement, same reason: the pre-repair versions must never be
        # handed to a crew as input. `cycle` matches the quality_report_cycleN
        # index, so design_cycle0 is the version the first pass replaced and
        # quality_report_cycle0 is the verdict it was aimed at.
        for item in getattr(state, "replaced", []) or []:
            key, cycle = item.get("key"), item.get("cycle")
            if key and isinstance(item.get("artifact"), dict):
                artifacts[f"{key}_cycle{cycle}"] = item["artifact"]
        out: Dict[str, Any] = {
            "artifacts": artifacts,
            "latency_s": dict(getattr(state, "latency_s", {}) or {}),
            "total_latency_s": round(time.perf_counter() - start_t, 2),
            "tokens": {},
            # The unit of work in this arm is the crew, so the record names
            # the kickoffs. Nothing else in the study reports this, and it is
            # what shows the Flow actually orchestrated crews rather than
            # wrapping one.
            "crews": {"kickoffs": list(getattr(state, "kickoffs", []) or []),
                      "passes": getattr(state, "cycle", 0),
                      "gate": getattr(state, "gate", ""),
                      "repaired": dict(getattr(state, "repaired", {}) or {}),
                      "history": list(getattr(state, "history", []) or []),
                      # Passes whose output was refused and rolled back. A run
                      # with entries here repaired fewer artifacts than
                      # `repaired` counts, and that difference is the finding.
                      "rolled_back": list(getattr(state, "rolled_back", []) or [])},
            "tools": tool_counters(),
        }
        if self._per_task:
            out["usage_per_task"] = self._per_task
        if error:
            out["error"] = error
            return out
        missing = [k for k in STEP_KEYS if k not in artifacts]
        if missing:
            errors = dict(getattr(state, "errors", {}) or {})
            detail = "; ".join(f"{k}: {errors.get(k, 'missing')}" for k in missing)
            out["error"] = f"artifacts missing -> {detail}"[:300]
        return out
