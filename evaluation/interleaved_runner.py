"""Interleaved B2 vs B3 sweep: the paired topology comparison, run as a paired design.

Why this exists
---------------
The paper's original 35 runs were collected one condition at a time: B0 and B2 on
13 August, B3 and B1 on 17 August (the dates are recoverable from the saved
artifacts' own ``timestamp`` fields). Latency against a hosted API drifts between
days, so every B2-vs-B3 and B1-vs-B2 contrast in that data is confounded with the
day it was measured on -- and those are exactly the two contrasts the paper draws
conclusions from.

This driver removes that confound the only way a wall-clock measurement can: it
runs both conditions back to back on the same project, in one session, and
alternates which one goes first so neither systematically benefits from a warm or
a cold connection.

Usage
-----
    python3 evaluation/interleaved_runner.py --repeats 2

Writes to ``evaluation/runs_interleaved`` (never the paper's ``evaluation/runs``)
in the same layout the reporting script expects, plus ``order.jsonl``, which
records the start time and position of every run so the interleaving can be
audited after the fact rather than taken on trust.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# The model must be fixed BEFORE core.constants is first imported: it reads
# DEFAULT_MODEL at import time, and get_llm() closes over that module constant.
# Leaving the per-agent overrides in place would silently mix model families
# across agents, so they are blanked below.
#
# Pinning is right; the hardcoded fallback was not. This read
# `os.environ.get("EVAL_MODEL", "claude-sonnet-4-5")` and then *overwrote*
# DEFAULT_MODEL with it, so `.env` could not reach a sweep at all: setting
# DEFAULT_MODEL there changed the application and left every run on
# claude-sonnet-4-5 -- which retired on 30 November 2026. A sweep started
# after that date would have failed on its first call, after the credit was
# bought and for a reason nothing on screen would have explained.
#
# `.env` is loaded here because this runs at import, before anything else
# gets the chance, and the order is now explicit: EVAL_MODEL pins the
# experiment when someone wants a model other than the project's; otherwise
# the project's own DEFAULT_MODEL is what runs.
try:
    from dotenv import load_dotenv as _load_env
    _load_env(ROOT / ".env")
except Exception:  # noqa: BLE001 -- the environment may already carry it
    pass

_EVAL_MODEL = (os.environ.get("EVAL_MODEL")
               or os.environ.get("DEFAULT_MODEL")
               or "claude-sonnet-5-5")
os.environ["DEFAULT_MODEL"] = _EVAL_MODEL

# Blank EVERY MODEL_* override, not an enumerated list of six.
#
# `model_for(agent)` reads `MODEL_<AGENT>`, so the set of names that can
# divert an agent is whatever the callers happen to pass. An enumerated list
# has to be kept in step with them by hand, and it was not: the direct path
# also asks for `MODEL_CHAT`, and once the crew path started resolving its LLM
# per agent it began asking for the task keys -- MODEL_DATABASE_SCHEMA,
# MODEL_CYCLE_PLAN, MODEL_QUALITY_REPORT, MODEL_SUPPORT_PACKAGE -- none of
# which the list covered. Nothing diverged, because none of those are set in
# the environment today, so the arms were in fact run on one model. But the
# guarantee rested on an absence rather than on this loop, and a single
# `export MODEL_QUALITY_REPORT=...` would have put one agent of one arm on a
# different model with nothing in the output to show it.
for _name in [k for k in os.environ if k.startswith("MODEL_")]:
    os.environ[_name] = ""  # falsy -> model_for() falls back to DEFAULT_MODEL

from evaluation.pipeline_runner import (  # noqa: E402
    _AUTH_MARKERS,
    _key_problem,
    _load_dotenv,
    run_baseline,
    run_crew_pipeline,
    run_pipeline,
)
from evaluation.projects import PROJECTS  # noqa: E402

# The 35 evaluated runs predate DESIGN_MAX_TOKENS and gave every agent 16000,
# which is what the paper documents. Restore that here so the new numbers are
# directly comparable with Table 5 rather than only internally consistent.
# get_llm() re-reads this attribute per call, and the agents are imported lazily
# inside the run functions, so patching the module now reaches both paths.
import core.constants as _constants  # noqa: E402

# This runs on IMPORT, and `evaluation/crew_vs_direct` imports this module for
# `run_pipeline` and friends -- so it inherits this budget too, for every arm of
# every sweep. That is intended (both harnesses must agree with the stored runs)
# but it is a side effect of an import, so: do not make this lazy, do not move
# it into a function, and do not remove the import from crew_vs_direct without
# applying the same value there. `tests/test_design_budget_provenance.py` locks
# the consequence that matters -- what a run records equals what it sends.
_DESIGN_MAX_TOKENS = int(os.environ.get("EVAL_DESIGN_MAX_TOKENS", "16000"))
_constants.DESIGN_MAX_TOKENS = _DESIGN_MAX_TOKENS

OUT_DIR = ROOT / "evaluation" / "runs_interleaved"

# A dropped network marks every remaining run as failed within seconds, which
# destroys the sweep without collecting anything. Treat it like the auth abort:
# stop, so the operator can restart once connectivity is back and the resume
# logic picks up where this left off.
_BILLING_MARKERS = (
    "credit balance is too low",
    "plans & billing",
    "insufficient_quota",
    "billing",
)

# Agents inside the system under test report some failures as a bare status with
# no body, so the billing markers above cannot match them. A request-level HTTP
# failure is not transient: it will repeat on every remaining run. Aborting on a
# false positive costs one restart; not aborting costs the rest of the sweep.
_HTTP_FATAL_MARKERS = (
    "api error 400", "api error 401", "api error 403",
    "http 400", "http 401", "http 403",
)

_NETWORK_MARKERS = (
    "nameresolutionerror",
    "failed to resolve",
    "max retries exceeded",
    "connection error",
    "connection refused",
    "connection aborted",
    "temporary failure in name resolution",
)


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _run_one(condition: str, project: dict, api_key: str):
    if condition == "B3":
        return run_crew_pipeline(project, api_key)
    if condition == "B0":
        return run_baseline(project, api_key)
    return run_pipeline(project, api_key, skip_quality=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=2, help="Repeats per project to run now.")
    parser.add_argument("--start-repeat", type=int, default=1,
                        help="First repeat index. Use this to extend an existing sweep "
                             "instead of overwriting its run_N directories.")
    parser.add_argument("--redo-complete", action="store_true",
                        help="Re-run even those runs whose saved metrics say they "
                             "completed. The default resumes: complete runs are kept "
                             "and only missing or failed ones are executed, so a sweep "
                             "interrupted by a network outage can be restarted with the "
                             "same command.")
    parser.add_argument("--with-b0", action="store_true",
                        help="Also run the single-prompt baseline after each pair, so the "
                             "B0 multipliers come from the same session as B2 and B3.")
    parser.add_argument("--projects", type=int, nargs="*", help="Project ids (default: all five).")
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    args = parser.parse_args()

    _load_dotenv()
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    problem = _key_problem(api_key)
    if problem:
        print(f"error: {problem}", flush=True)
        return 1

    selected = [p for p in PROJECTS if not args.projects or p["id"] in args.projects]
    args.out.mkdir(parents=True, exist_ok=True)
    order_log = args.out / "order.jsonl"

    repeats = range(args.start_repeat, args.start_repeat + args.repeats)
    conditions = ["B2", "B3"] + (["B0"] if args.with_b0 else [])
    per_pair = len(conditions)
    total_runs = args.repeats * len(selected) * per_pair

    def already_done(condition: str, repeat: int, project_id: int) -> bool:
        """True when this run is on disk and its own metrics say it completed.

        A run killed mid-flight still leaves a directory behind, so existence
        alone is not enough: the saved ``completed`` flag is what decides.
        """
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

    resumable = sum(already_done(c, r, p["id"])
                    for r in repeats for p in selected for c in conditions)
    if resumable:
        print(f"resuming   {resumable} of {total_runs} runs already complete "
              f"on disk; only the rest will be executed", flush=True)

    print(f"model      {_EVAL_MODEL}  (T=0.2, max_tokens 16000, "
          f"design max_tokens {_DESIGN_MAX_TOKENS})", flush=True)
    print(f"out        {args.out}", flush=True)
    print(f"pairs      repeats {args.start_repeat}-{args.start_repeat + args.repeats - 1} "
          f"x {len(selected)} projects x {per_pair} conditions = {total_runs} runs", flush=True)
    print(f"conditions {' '.join(conditions)}"
          f"{'   (B0 runs after each pair, so it never splits it)' if args.with_b0 else ''}",
          flush=True)
    print(f"started    {_now()}\n", flush=True)

    sweep_start = time.perf_counter()
    completed = total = 0
    position = 0

    for repeat in repeats:
        for project in selected:
            # Alternate which condition leads, so position within the pair is
            # balanced across the sweep rather than fixed to one condition.
            pair = ("B2", "B3") if (repeat + project["id"]) % 2 == 0 else ("B3", "B2")
            if args.with_b0:
                # B0 goes after the pair, never between its two runs: that keeps
                # the B2/B3 adjacency identical to repeats 1-2 while still
                # measuring the baseline in the same session.
                pair = pair + ("B0",)
            print(f"--- repeat {repeat}  project_{project['id']}  "
                  f"({project['domain']})  order: {' then '.join(pair)}", flush=True)

            for slot, condition in enumerate(pair, start=1):
                total += 1
                position += 1
                if already_done(condition, repeat, project["id"]):
                    completed += 1
                    print(f"    [{position:>2}/{total_runs}] {condition}  "
                          f"SKIP (already complete)", flush=True)
                    continue
                started_at = _now()
                t0 = time.perf_counter()
                result = _run_one(condition, project, api_key)
                result.condition = f"{condition}/run_{repeat}"
                out = result.save(args.out)

                ok = result.completed
                completed += int(ok)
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
                        "errors": result.errors,
                        "model": _EVAL_MODEL,
                    }) + "\n")

                status = "COMPLETE" if ok else "INCOMPLETE"
                print(f"    [{position:>2}/{total_runs}] "
                      f"{condition}  {status}  {result.total_latency_s:>6.1f}s  -> {out}", flush=True)
                for agent, err in result.errors.items():
                    print(f"        FAILED {agent}: {err}", flush=True)

                if any(m in err.lower() for err in result.errors.values() for m in _AUTH_MARKERS):
                    print("\nerror: the API rejected the credentials. Aborting; the rest "
                          "would fail identically.", flush=True)
                    return 1

                if any(m in err.lower() for err in result.errors.values()
                       for m in _BILLING_MARKERS):
                    print("\nerror: the API account is out of credit. Aborting; the rest "
                          "would fail identically.\n       Top up, then re-run the same "
                          "command: completed runs are kept and only the missing ones "
                          "execute.", flush=True)
                    return 1

                if any(m in err.lower() for err in result.errors.values()
                       for m in _HTTP_FATAL_MARKERS):
                    print("\nerror: the API rejected the request (4xx). Aborting; this "
                          "does not clear itself.\n       Fix the cause, then re-run the "
                          "same command: completed runs are kept and only the missing "
                          "ones execute.", flush=True)
                    return 1

                if any(m in err.lower() for err in result.errors.values()
                       for m in _NETWORK_MARKERS):
                    print("\nerror: the API host is unreachable. Aborting rather than "
                          "burning the remaining runs.\n       Re-run the same command "
                          "once the network is back: completed runs are kept and only "
                          "the missing ones execute.", flush=True)
                    return 1

    elapsed = time.perf_counter() - sweep_start
    print(f"\nfinished   {_now()}", flush=True)
    print(f"completed  {completed}/{total} runs in {elapsed / 60:.1f} min", flush=True)
    print(f"order log  {order_log}", flush=True)
    return 0 if completed == total else 2


if __name__ == "__main__":
    raise SystemExit(main())
