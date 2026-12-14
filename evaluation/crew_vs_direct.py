"""Crew vs. no crew: the same six agents, with and without CrewAI.

What this measures
------------------
The paper's B2/B3 contrast compares two ways of wiring the same crew together,
which is why it could not show what the crew itself contributes. This driver
runs the comparison that can: the identical six agents, the identical prompts,
the identical call order and the identical renderer, with the framework either
present or absent.

Two things that were *not* the crew had to be equalised first, or the contrast
would have measured them instead:

* ``max_tokens``, ``temperature`` and the HTTP read timeout now come from
  ``core.constants`` on both paths. The direct call sites ran at a quarter of
  the budget and timed out after 90 s against the crew's 600 s.
* the Design agent's direct fallback sent its own compact prompt -- "screens:
  exactly 4 items", no JSON field names -- while the crew got the full 5218
  character design brief. It now sends that same brief. Every other agent
  already shared one prompt across both paths (``task.description = prompt``).

What remains, and it must be reported as a bundle because the agents bundle it:

1. CrewAI itself (``Agent``, ``Task``, ``Crew``, the reasoning loop);
2. the role framing -- ``role``, ``goal`` and ``backstory`` reach the model only
   on the orchestrated path;
3. schema-enforced output -- ``output_json`` Pydantic validation with retries.

Everything else is held equal, including the two things that silently were not
before this driver existed: the direct path now takes its ``max_tokens`` and
``temperature`` from ``core.constants.direct_call_kwargs()``, so it no longer
runs at a quarter of the token budget and at the API's default temperature.

How the switch works
--------------------
Each agent module binds ``CREWAI_AVAILABLE`` at import. Flipping that attribute
on the six modules therefore turns the crew on and off *within one process*,
which is what lets both conditions run back to back in the same session against
the same project -- a paired design, not two blocks measured hours apart.

Usage
-----
    python3 evaluation/crew_vs_direct.py --repeats 2
    python3 evaluation/crew_vs_direct.py --projects 1 --repeats 1   # pilot

Writes to ``evaluation/runs_crew_vs_direct`` (never the paper's
``evaluation/runs``), one directory per condition, plus ``order.jsonl``
recording the position, timing and token usage of every run.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Imported first and for its side effects: it pins the evaluation model before
# core.constants is read and restores the paper's 16000-token design budget.
from evaluation.interleaved_runner import (  # noqa: E402
    _AUTH_MARKERS,
    _BILLING_MARKERS,
    _EVAL_MODEL,
    _HTTP_FATAL_MARKERS,
    _NETWORK_MARKERS,
)
from evaluation.pipeline_runner import (  # noqa: E402
    _key_problem,
    _load_dotenv,
    run_baseline,
    run_flow_pipeline,
    run_flow_cycles_pipeline,
    run_crew_pipeline,
    run_org_pipeline,
    run_pipeline,
)
from evaluation.projects import PROJECTS  # noqa: E402
from evaluation import run_trace  # noqa: E402
from evaluation.usage_probe import install as install_probe, reset as reset_usage, snapshot  # noqa: E402

import os  # noqa: E402

OUT_DIR = ROOT / "evaluation" / "runs_crew_vs_direct"

CREW, NOCREW, ANTHROPIC, B0 = "CREW", "NOCREW", "ANTHROPIC", "B0"
CREW_FULL = "CREW_FULL"
FLOW, FLOW_CYCLES = "FLOW", "FLOW_CYCLES"
# The full system: a Flow orchestrating hierarchical crews, with memory, a
# gate that decides and a bounded repair cycle. See agents/org_flow.py.
CREWAI = "CREWAI"
# The same framework arm with the framework's OWN quality mechanism: CrewAI's
# `LLMGuardrail` on every task, its Guardrail Agent, its verdict, its retry
# budget -- and none of our gate, filter, targeting, refusal guard or run
# ceiling. The three of those that CrewAI has no equivalent for are simply
# gone; see agents/native_guardrails.py and MEASURES.md, "Condition
# CREWAI_NATIVE". Deliberately NOT in DEFAULT_CONDITIONS: it has never been
# run, it is costed at $11 (floor) to $44 (ceiling) over five projects, and a
# default that spends that by accident is not a default.
CREWAI_NATIVE = "CREWAI_NATIVE"
# CREWAI_NATIVE plus every other CrewAI capability that can be on at the same
# time: crew planning, knowledge sources, skills, the framework's own artifact
# store, its RPM controller, its tool-failure policy, checkpointing,
# streaming, all four callback surfaces, per-agent `planning_config`, a SECOND
# LLMGuardrail on the agent beside the task's, concurrent execution of the two
# tasks whose dependencies allow it, and one ConditionalTask. The arm exists
# to answer "which features did you leave unused" with a configuration rather
# than a list; `agents/native_maximal.FEATURE_INVENTORY` is that configuration,
# and it also records the features that CANNOT be on, with the source line
# that forbids each.
#
# Also NOT in DEFAULT_CONDITIONS, and for a stronger reason than CREWAI_NATIVE:
# two guardrails per artifact, crew planning, per-step observation and a
# planner that replans make this the most expensive arm the project can build.
# It has never been run.
CREWAI_MAX = "CREWAI_MAX"
NOCREW_CYCLES = "NOCREW_CYCLES"

# B0 (one prompt for all six artifacts) joins the pair so the baseline is
# measured in the same session, against the same projects, as the two arms it
# is compared with. run_baseline already takes the same 16000-token budget and
# 600 s timeout, so nothing has to be equalised for it.
# The four arms, from most machinery to least:
#   CREW_FULL  CrewAI used to the hilt: hierarchical process with a manager,
#              planning, delegation, per-agent reasoning, and a tool set per
#              agent. Answers the objection that a null result for CREW only
#              shows the framework was under-used. NOT a single-variable
#              contrast with CREW: it adds coordination AND capability, and
#              three of its tools compute measures the evaluator scores
#              (fk integrity, traceability, WCAG contrast). See the header of
#              agents/crew_tools.py before reporting anything from this arm.
#   CREW       CrewAI + role framing + output_json schema enforcement
#   NOCREW     role framing + forced schema tool, no framework
#   ANTHROPIC  the Messages API alone -- no framework, no role, no schema
#   B0         one prompt for all six artifacts
#
# CREW vs ANTHROPIC differs in three ways at once, so a tie between them cannot
# say which mattered. NOCREW keeps the role framing and the schema and drops
# only the framework, which is what makes CREW vs NOCREW isolate CrewAI itself.
#   NOCREW_CYCLES  NOCREW plus the CREWAI arm's bounded repair cycle, the
#              same gate and the same targeting function, sequenced by
#              ordinary Python. It exists because the one measure on which
#              the two default arms separated -- mechanical design defects,
#              1.00 against 4.00 over four paired projects -- is also the one
#              place CREWAI does something NOCREW does not: a gate-driven
#              repair pass over the design. With this arm the pass is held
#              constant and the framework is the only difference left, so
#              "CrewAI produces better designs" and "a second pass produces
#              better designs" stop being the same observation.
ALL_CONDITIONS = (CREWAI, CREWAI_NATIVE, CREWAI_MAX, CREW_FULL, CREW, FLOW_CYCLES, FLOW,
                  NOCREW_CYCLES, NOCREW, ANTHROPIC, B0)

# The study is three arms, and `evaluation/ARMS.md` is the whole of it:
#
#   CREWAI          Flow -> hierarchical crews, manager, tools, memory,
#                   a gate that decides, a bounded repair cycle, @persist
#   NOCREW_CYCLES   the same six artifacts, the same prompts, the same role
#                   framing, the same forced schema AND the same gate, router,
#                   budget, refusal guard and fix filter -- sequenced by
#                   ordinary Python
#   B0              one prompt, one call, every artifact
#
# The first two are the contrast the thesis claims to measure, and the control
# is `NOCREW_CYCLES` rather than `NOCREW` because CREWAI has a gate and a
# repair cycle: against plain NOCREW the pair differs by two variables, and
# "CrewAI produces better designs" and "a second pass produces better designs"
# stop being separable. `runs_pass_vs_framework` and `runs_p6`, the twelve runs
# every reported framework number comes from, were run as this pair; this
# default said `NOCREW` until 2026-12-14 and was stale against its own data.
#
# B0 is not a counterpart to either and is never reported as one. It is in the
# default sweep because it carries the project's only large effect -- 0.691
# against 0.989, `fk_checkable` 0.000 against 1.000, five projects of five --
# and without it the study has no positive result about quality at all.
#
# Every other condition in ALL_CONDITIONS stays runnable on an explicit
# `--arms`, its stored runs stay valid for what they measured, and
# `evaluation/RETIRED_ARMS.md` says what each one is still load-bearing for.
# Retired is not deleted: several recorded limits and withdrawals rest on those
# arms' data.
DEFAULT_CONDITIONS = (CREWAI, NOCREW_CYCLES, B0)
CONDITIONS = DEFAULT_CONDITIONS


def _agent_modules():
    """The six pipeline agent modules, each holding its own CREWAI_AVAILABLE."""
    from agents import (  # noqa: F401
        database_agent,
        design_agent,
        planning_agent,
        quality_agent,
        requirements_agent,
        support_agent,
    )
    return (requirements_agent, database_agent, design_agent,
            planning_agent, quality_agent, support_agent)


def set_crew(enabled: bool) -> bool:
    """Turn the crew on or off for every pipeline agent. Returns the state set.

    When CrewAI is not installed at all, ``enabled=True`` cannot be honoured;
    the caller is told so rather than silently measuring two identical arms.
    """
    import core.llm as llm

    if enabled and not llm.CREWAI_AVAILABLE:
        return False
    for module in _agent_modules():
        module.CREWAI_AVAILABLE = enabled
    return enabled


def set_arm(condition: str) -> bool:
    """Configure the process for one arm. Returns False if it cannot be honoured.

    Three independent switches, set together so no arm inherits another's state:
    the framework (per agent module), role framing and schema enforcement (both
    in core.direct_mode). B0 bypasses the agents entirely, so only the direct
    mode flags are cleared for it.
    """
    import core.direct_mode as dm

    # NOCREW_CYCLES is NOCREW plus a repair loop, so it carries NOCREW's
    # switches exactly: a different role framing or a dropped schema would
    # put a second difference into the arm that exists to isolate one.
    direct_arm = condition in (NOCREW, NOCREW_CYCLES)
    dm.ROLE_FRAMING = direct_arm
    dm.SCHEMA_TOOL = direct_arm

    if condition == B0:
        return True
    if condition in (FLOW, FLOW_CYCLES):
        # FLOW touches none of the six agent modules: FlowPipeline builds its
        # own LLM and sends its own prompts, and its role framing comes from
        # role_system() directly rather than from the ROLE_FRAMING switch. So
        # the crew flag is turned off for tidiness, not because the arm reads
        # it -- stated here so a reader does not have to derive it.
        return set_crew(False) is False
    # CREW_FULL builds its own crew inside UnifiedCrewPipeline, which checks
    # core.llm directly, so the per-module flags only have to be right for the
    # two single-agent arms.
    wanted = condition in (CREW, CREW_FULL, CREWAI, CREWAI_NATIVE, CREWAI_MAX)
    if wanted:
        # Backport of upstream PR #7450: CrewAI 1.6.1 asks for the forced final
        # answer as an assistant prefill, which current Claude models reject
        # outright. Unreachable in CREW (no tools, answers on the first pass);
        # it killed the first CREW_FULL pilot, where the manager delegates.
        # See evaluation/crewai_prefill_patch.py for why we patch rather than
        # upgrade.
        from evaluation.crewai_prefill_patch import apply as _fix_prefill
        _fix_prefill()
        # And the repair path: a Task with `output_json` re-asks the model
        # through `instructor` when its output does not validate, and
        # instructor's default for Anthropic is a forced `tool_choice`, which
        # these models answer with a 400 -- so the repair loses the artifact
        # it exists to save. Applied again here, though UnifiedCrewPipeline
        # also applies it, so this arm's configuration can be read in one
        # place. Idempotent. See core/instructor_json_mode.py.
        from core.instructor_json_mode import apply as _fix_repair_mode
        _fix_repair_mode()
    return set_crew(wanted) == wanted


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _order_for(repeat: int, project_id: int) -> tuple:
    """Rotate which condition goes first, so position never favours one arm."""
    shift = (repeat + project_id) % len(CONDITIONS)
    return CONDITIONS[shift:] + CONDITIONS[:shift]


def _took_expected_path(out: Path, condition: str) -> str:
    """Read back which path the run actually took, from its own artifact.

    The Requirements Analyst stamps ``model_used``: the orchestrated path writes
    the literal "CrewAI", the direct path writes the model id. This is the only
    end-to-end confirmation that the switch did what it claims.
    """
    try:
        used = json.loads((out / "requirements.json").read_text()).get("model_used", "")
    except (OSError, ValueError):
        return "unknown"
    if condition in (CREW_FULL, CREWAI, CREWAI_NATIVE, CREWAI_MAX):
        # The unified crew stamps nothing per artifact; its own kickoff either
        # produced the chain or failed, which `completed` already records. The
        # CREWAI arm has a stronger check of its own: metrics.json carries the
        # list of crews that were kicked off.
        return "n/a (unified crew)"
    if condition == CREW:
        return "ok" if used == "CrewAI" else f"UNEXPECTED ({used})"
    if condition == B0:
        # The baseline never goes through an agent, so it stamps nothing.
        return "n/a (baseline)"
    return "ok" if used and used != "CrewAI" else f"UNEXPECTED ({used})"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arms", nargs="*", choices=list(ALL_CONDITIONS),
                        help="Which conditions to run (default: CREWAI and NOCREW). "
                             "Order on the command line is ignored; the "
                             "starting arm rotates per project either way.")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--start-repeat", type=int, default=1)
    parser.add_argument("--projects", type=int, nargs="*")
    parser.add_argument("--redo-complete", action="store_true")
    parser.add_argument("--allow-mixed-models", action="store_true",
                        help="Add runs to a directory built with a different "
                             "model. Off by default: the result is a dataset "
                             "whose rows are not comparable.")
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    args = parser.parse_args()

    global CONDITIONS
    if args.arms:
        # Keep ALL_CONDITIONS' order so the rotation is reproducible whatever
        # order the arms were typed in.
        CONDITIONS = tuple(c for c in ALL_CONDITIONS if c in set(args.arms))

    _load_dotenv()
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    problem = _key_problem(api_key)
    if problem:
        print(f"error: {problem}", flush=True)
        return 1

    if not install_probe():
        print("error: could not patch a transport; token counts would be empty.", flush=True)
        return 1

    if run_trace.enabled():
        # Loud, because a trace changes what a run leaves behind and the
        # operator should see that it is on rather than discover it later.
        print(f"trace      ON ({run_trace.ENV_FLAG} set) -> trace.jsonl per run"
              if run_trace.install() else
              "trace      requested but crewai's event bus is unavailable",
              flush=True)

    selected = [p for p in PROJECTS if not args.projects or p["id"] in args.projects]
    args.out.mkdir(parents=True, exist_ok=True)
    order_log = args.out / "order.jsonl"
    repeats = range(args.start_repeat, args.start_repeat + args.repeats)
    total_runs = args.repeats * len(selected) * len(CONDITIONS)

    def already_done(condition: str, repeat: int, project_id: int) -> bool:
        if args.redo_complete:
            return False
        metrics = (args.out / condition / f"run_{repeat}" /
                   f"project_{project_id}" / "metrics.json")
        if not metrics.exists():
            return False
        try:
            return bool(json.loads(metrics.read_text()).get("completed"))
        except (OSError, ValueError):
            return False

    # Claude 5 models reject `temperature`, so both get_llm() and
    # direct_call_kwargs() omit it for them -- equally on both paths. Printing a
    # fixed "T=0.2" would have mislabelled every Claude 5 sweep.
    # Refuse to add runs to a directory built with another model.
    #
    # `already_done` skips a completed run, which is what makes a sweep
    # resumable -- and what makes it dangerous when the model has changed
    # since. Pointed at a directory holding runs from an earlier model, the
    # sweep would skip those, fill the gaps with the new one, and leave a
    # dataset whose rows are not comparable, each `metrics.json` quietly
    # naming a different `default_model`. The money is spent and the
    # comparison is void. A new --out is the whole fix, so the default is to
    # stop and say so.
    # The framework's version counts as much as the model's name. CrewAI is
    # the CREWAI arm, so a sweep resumed after an upgrade compares two
    # frameworks and calls them one. `metrics.json` already records
    # `crewai_version`, which is what makes this checkable at all.
    try:
        import crewai as _crewai
        _here_crewai = str(getattr(_crewai, "__version__", "") or "")
    except Exception:  # noqa: BLE001
        _here_crewai = ""
    # And the design token budget. It is the third thing that makes runs
    # incomparable and the last to be noticed: a 16000-token design run and a
    # 32000-token one differ in whether the largest artifact survives at all
    # -- measured, not supposed, on 2 Dec 2026, where the same project and arm
    # lost its design at 16000 and produced 65,250 characters of it at 32000.
    seen = {"default_model": {}, "crewai_version": {}, "design_max_tokens": {}}
    for metrics in sorted(args.out.glob("*/run_*/project_*/metrics.json")):
        try:
            stored = json.loads(metrics.read_text())
        except (OSError, ValueError):
            continue
        for field in seen:
            value = stored.get(field)
            if value:
                seen[field][str(value)] = seen[field].get(str(value), 0) + 1
    mismatches = []
    try:
        from core.constants import DESIGN_MAX_TOKENS as _here_design
        _here_design_s = str(_here_design)
    except Exception:  # noqa: BLE001
        _here_design_s = ""
    for field, here in (("default_model", _EVAL_MODEL),
                        ("crewai_version", _here_crewai),
                        ("design_max_tokens", _here_design_s)):
        if not here:
            continue          # nothing to compare against, so nothing to say
        foreign = {v: n for v, n in seen[field].items() if v != here}
        if foreign:
            mismatches.append((field, here, foreign))
    if mismatches and not args.allow_mixed_models:
        for field, here, foreign in mismatches:
            print(f"error: {args.out} already holds runs with a different "
                  f"{field}: "
                  + ", ".join(f"{v} x{n}" for v, n in sorted(foreign.items())),
                  flush=True)
            print(f"       this sweep would use {here} and skip those, "
                  "leaving one directory with two of them in it.", flush=True)
        print("       use a fresh --out, or --allow-mixed-models if that is "
              "really what you want.", flush=True)
        return 1

    _temp = "T=API default (model rejects temperature)" if "-5-" in _EVAL_MODEL else "T=0.2"
    from core.constants import DEFAULT_MAX_TOKENS as _dft, DESIGN_MAX_TOKENS as _dsg
    print(f"model      {_EVAL_MODEL}  ({_temp}, max_tokens {_dft} and "
          f"{_dsg} for design, on BOTH paths)", flush=True)
    print(f"out        {args.out}", flush=True)
    print(f"triples    repeats {repeats.start}-{repeats.stop - 1} x {len(selected)} "
          f"projects x {len(CONDITIONS)} conditions "
          f"({', '.join(CONDITIONS)}) = {total_runs} runs", flush=True)
    print(f"started    {_now()}\n", flush=True)

    completed = total = position = 0
    sweep_start = time.perf_counter()

    for repeat in repeats:
        for project in selected:
            pair = _order_for(repeat, project["id"])
            print(f"--- repeat {repeat}  project_{project['id']}  "
                  f"({project['domain']})  order: {' then '.join(pair)}", flush=True)

            for slot, condition in enumerate(pair, start=1):
                total += 1
                position += 1
                if already_done(condition, repeat, project["id"]):
                    completed += 1
                    print(f"    [{position:>2}/{total_runs}] {condition:<7} "
                          f"SKIP (already complete)", flush=True)
                    continue

                if not set_arm(condition):
                    print("\nerror: CrewAI is not installed, so the CREW arm "
                          "cannot run. Aborting rather than comparing two "
                          "identical arms.", flush=True)
                    return 1

                try:
                    reset_usage()
                    # Optional, off unless CREW_TRACE is set. Started here so the
                    # trace covers exactly the run the metrics beside it describe.
                    run_trace.start(args.out)
                    started_at = _now()
                    t0 = time.perf_counter()
                    if condition == B0:
                        result = run_baseline(project, api_key)
                    elif condition == FLOW:
                        result = run_flow_pipeline(project, api_key,
                                                   condition=condition)
                    elif condition == FLOW_CYCLES:
                        result = run_flow_cycles_pipeline(project, api_key,
                                                          condition=condition)
                    elif condition == CREWAI:
                        result = run_org_pipeline(project, api_key,
                                                  condition=condition)
                    elif condition == CREW_FULL:
                        result = run_crew_pipeline(project, api_key, full=True,
                                                   condition=condition)
                    elif condition == CREWAI_NATIVE:
                        # `memory=True` matches the CREWAI arm's configuration
                        # (OrgFlowPipeline's own default), so the intended
                        # difference between the two arms is only who owns the
                        # quality verdict -- plus the consequence of that,
                        # which is that the Flow has nothing left to route on
                        # and collapses to a single kickoff.
                        result = run_crew_pipeline(project, api_key, full=True,
                                                   memory=True,
                                                   native_guardrails=True,
                                                   condition=condition)
                    elif condition == CREWAI_MAX:
                        # The same configuration as CREWAI_NATIVE, plus every
                        # other CrewAI capability that can be on with it.
                        # `maximal` implies `native_guardrails`, so the task
                        # guardrail is part of this arm by definition; it is
                        # passed explicitly anyway, because a reader of this
                        # branch should not have to go and find the implication.
                        result = run_crew_pipeline(project, api_key, full=True,
                                                   memory=True,
                                                   native_guardrails=True,
                                                   maximal=True,
                                                   condition=condition)
                    elif condition == NOCREW_CYCLES:
                        # The same budget the CREWAI arm runs on, imported
                        # rather than repeated, so the two arms cannot drift
                        # apart on the number of passes.
                        from agents.org_flow import MAX_REPAIR_CYCLES
                        result = run_pipeline(project, api_key,
                                              skip_quality=False,
                                              condition=condition,
                                              repair_cycles=MAX_REPAIR_CYCLES)
                    else:
                        result = run_pipeline(project, api_key, skip_quality=False,
                                              condition=condition)
                    usage = snapshot()
                    result.condition = f"{condition}/run_{repeat}"
                    out = result.save(args.out)
                    (out / "usage.json").write_text(json.dumps(usage, indent=2), encoding="utf-8")
                    # The trace lands beside the two files it explains. metrics.json
                    # says what a run cost and whether it finished; this says what
                    # happened inside it, which is where every finding so far came
                    # from -- self-delegation, a 167-call tool loop, whether the
                    # specialists reached their tools at all.
                    traced = run_trace.finish(out / "trace.jsonl")
                    if traced:
                        (out / "trace_counts.json").write_text(
                            json.dumps(run_trace.counts(), indent=2), encoding="utf-8")

                    ok = result.completed
                    completed += int(ok)
                    path_check = _took_expected_path(out, condition)
                    with order_log.open("a", encoding="utf-8") as fh:
                        fh.write(json.dumps({
                            "position": position,
                            "repeat": repeat,
                            "project_id": project["id"],
                            "condition": condition,
                            "slot_in_pair": slot,
                            "started_at": started_at,
                            "wall_s": round(time.perf_counter() - t0, 2),
                            "total_latency_s": result.total_latency_s,
                            "completed": ok,
                            "path_check": path_check,
                            "usage": usage,
                            "errors": result.errors,
                            "model": _EVAL_MODEL,
                        }) + "\n")

                    print(f"    [{position:>2}/{total_runs}] {condition:<7} "
                          f"{'COMPLETE' if ok else 'INCOMPLETE'}  "
                          f"{result.total_latency_s:>6.1f}s  "
                          f"{usage['total_tokens']:>7} tok  path={path_check}", flush=True)
                    for agent, err in result.errors.items():
                        print(f"        FAILED {agent}: {err}", flush=True)

                    lowered = [err.lower() for err in result.errors.values()]
                    for markers, message in (
                        (_AUTH_MARKERS, "the API rejected the credentials"),
                        (_BILLING_MARKERS, "the API account is out of credit"),
                        (_HTTP_FATAL_MARKERS, "the API rejected the request (4xx)"),
                        (_NETWORK_MARKERS, "the API host is unreachable"),
                    ):
                        if any(m in err for err in lowered for m in markers):
                            print(f"\nerror: {message}. Aborting; completed runs are kept, "
                                  "so re-running the same command resumes.", flush=True)
                            return 1
                except Exception as exc:  # noqa: BLE001
                    # One run must not take the sweep down with it.
                    #
                    # Every step inside the pipelines already catches its
                    # own failures, so reaching here means something broke
                    # outside them -- saving, accounting, the trace. The
                    # cost of letting it propagate is the whole remaining
                    # sweep: hours of runs that were going to be paid for
                    # anyway, abandoned because run three of twenty hit an
                    # unexpected error. `already_done` means re-running the
                    # same command picks up exactly where this left off.
                    #
                    # KeyboardInterrupt is not an Exception and is not
                    # caught: a sweep the operator stops should stop.
                    print(f"    [{position:>2}/{total_runs}] {condition:<7} ERRORED  {type(exc).__name__}: {str(exc)[:120]}", flush=True)
                    try:
                        with order_log.open("a", encoding="utf-8") as fh:
                            fh.write(json.dumps({
                                "position": position,
                                "repeat": repeat,
                                "project_id": project["id"],
                                "condition": condition,
                                "slot_in_pair": slot,
                                "started_at": started_at,
                                "completed": False,
                                "harness_error": f"{type(exc).__name__}: {exc}"[:300],
                                "model": _EVAL_MODEL,
                            }) + "\n")
                    except Exception:  # noqa: BLE001
                        pass
                    continue

    print(f"\nfinished   {_now()}", flush=True)
    print(f"completed  {completed}/{total} runs in "
          f"{(time.perf_counter() - sweep_start) / 60:.1f} min", flush=True)
    print(f"order log  {order_log}", flush=True)
    return 0 if completed == total else 2


if __name__ == "__main__":
    raise SystemExit(main())
