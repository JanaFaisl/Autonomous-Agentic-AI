"""One CREWAI run, then the numbers needed to decide whether to buy ten more.

Why a pilot rather than the sweep
---------------------------------
The CREWAI arm has never run against a real model. Everything known about its
cost is projected from two measured arms: CREW took 227-388 s and 66-120k
tokens per run, CREW_FULL took 1115 s and 273k -- so the hierarchical manager
roughly tripled the time and doubled the cost. CREWAI is hierarchical in all
four of its kickoffs, with memory, tools, a gate and a repair pass on top, and
nobody knows where that lands.

A full sweep is ten runs. This is one. It costs a tenth and answers the
questions that decide whether the ten are affordable:

  * how long one run actually takes, and therefore the sweep, sequentially and
    five ways parallel;
  * how many model calls and tokens it spent, from the HTTP probe rather than
    CrewAI's own counter (which over-reports roughly sevenfold);
  * which crews were kicked off, whether the gate refused, and whether the
    repair pass fired -- the mechanisms the arm exists to exercise;
  * whether `manager_degraded` is set, meaning our bounded manager failed to
    build and CrewAI's unbounded one ran instead. A run carrying that flag is
    not the configuration the arm claims, and no figure may be built from it.

What it does not do
-------------------
It does not write to the sweep's output directory, so a pilot can never be
mistaken for a measured run or counted in a statistic. It goes to
`evaluation/runs_pilot_crewai/` and that directory should stay out of the
paper's dataset.

Usage
-----
    python -m evaluation.pilot_crewai                  # project 1
    python -m evaluation.pilot_crewai --projects 3     # another project
    python -m evaluation.pilot_crewai --report-only    # re-read the last one
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Optional, Set

from evaluation.projects import PROJECTS as _PROJECTS

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

OUT_DIR = ROOT / "evaluation" / "runs_pilot_crewai"

# Five projects, two repeats: what the real sweep costs, for the projection.
SWEEP_RUNS = 10
PARALLEL_WAYS = 5


def _fmt_time(seconds: float) -> str:
    seconds = int(round(seconds))
    if seconds < 90:
        return f"{seconds}s"
    minutes, rest = divmod(seconds, 60)
    if minutes < 90:
        return f"{minutes}m {rest}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"


def _read(out: Path) -> tuple[dict, dict]:
    metrics = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    usage = {}
    if (out / "usage.json").is_file():
        usage = json.loads((out / "usage.json").read_text(encoding="utf-8"))
    return metrics, usage


def report(out: Path, produced: Optional[Set[str]] = None) -> int:
    """Print the readout. Returns a shell exit code.

    `produced` is the set of artifact keys THIS run returned. Pass it; the
    disk is not a substitute. `save()` writes only non-error artifacts, so a
    run that failed partway leaves the previous run's files sitting in the
    directory, and counting files then reports them as this run's. That is
    not hypothetical: a run whose credit ran out after two artifacts printed
    "artifacts 6/6" directly above "completed False", because four of the six
    files were a day old.

    Counting the popped `artifacts` key instead was the earlier bug in the
    other direction -- `save()` removes it from metrics.json, so reading it
    there reported 0/6 for a run that had produced all six. The run's own
    result object is the only honest source, hence this parameter.
    """
    try:
        metrics, usage = _read(out)
    except (OSError, ValueError) as exc:
        print(f"could not read the pilot at {out}: {exc}")
        return 1

    seconds = float(metrics.get("total_latency_s") or 0)
    from evaluation.pipeline_runner import ARTIFACT_FILES
    if produced is None:
        # --report-only: there is no run to ask, so fall back to the disk and
        # say so, rather than printing a count that looks authoritative.
        artifacts = {key: filename for key, filename in ARTIFACT_FILES.items()
                     if (out / filename).is_file()}
        from_disk = True
    else:
        artifacts = {key: filename for key, filename in ARTIFACT_FILES.items()
                     if key in produced}
        from_disk = False
    crews = metrics.get("crews") or {}
    errors = metrics.get("errors") or {}
    calls = usage.get("calls")
    tokens = usage.get("total_tokens")
    hosts = usage.get("hosts") or {}

    line = "=" * 68
    print(f"\n{line}\nCREWAI PILOT -- {metrics.get('condition')} "
          f"project {metrics.get('project_id')} ({metrics.get('domain')}, "
          f"{metrics.get('complexity')})\n{line}")

    print(f"\n  wall clock      {_fmt_time(seconds)}")
    print(f"  artifacts       {len(artifacts)}/6"
          + ("" if len(artifacts) == 6 else "   <-- INCOMPLETE")
          + ("   (counted from files on disk, which may predate this run)"
             if from_disk else ""))
    print(f"  completed       {metrics.get('completed')}")
    if calls is not None:
        print(f"  model calls     {calls}        (HTTP probe, not CrewAI's counter)")
    if tokens is not None:
        print(f"  tokens          {tokens:,}")
        if artifacts:
            print(f"  per artifact    {tokens // len(artifacts):,}")

    print("\n  CREWS")
    for index, kickoff in enumerate(crews.get("kickoffs") or [], 1):
        print(f"    {index}. {kickoff}")
    print(f"    gate: {crews.get('gate') or '-'}        "
          f"repair passes: {crews.get('passes', 0)}")
    if crews.get("repaired"):
        print(f"    repaired: {crews['repaired']}")

    if crews.get("history"):
        print("\n  HISTORY")
        for entry in crews["history"]:
            print(f"    {entry}")

    # The two flags that decide whether the run counts at all.
    print("\n  VALIDITY")
    # Every arm is supposed to hold the model fixed. An Agent built without an
    # llm silently resolves to gpt-4.1-mini, and the probe accepts
    # `prompt_tokens`, so OpenAI replies would be counted as Anthropic's. The
    # host list is the only place that shows it.
    strangers = sorted(h for h in hosts if "anthropic" not in str(h))
    if strangers:
        print(f"    HOSTS: {strangers} -- a second vendor was called. This arm")
        print("      is supposed to hold the model fixed, so this run is not")
        print("      comparable with NOCREW. Find the Agent built without an")
        print("      llm before doing anything else.")
    elif hosts:
        print(f"    hosts: {sorted(hosts)}  (one vendor, as required)")
    if metrics.get("manager_degraded"):
        print("    manager_degraded: TRUE -- our bounded manager did not build,")
        print("      so CrewAI's unbounded one ran. This run is NOT the")
        print("      configuration the arm claims. Fix that before the sweep;")
        print("      no figure may be built from a run carrying this flag.")
    else:
        print("    manager_degraded: no  (the bounded manager ran)")
    if errors:
        print("    errors:")
        for key, value in errors.items():
            print(f"      {key}: {str(value)[:140]}")
    else:
        print("    errors: none")

    tools = metrics.get("tool_usage") or {}
    if tools.get("total_calls") is not None:
        print(f"\n  TOOLS           {tools.get('total_calls')} calls")
        if tools.get("over_budget"):
            print(f"    over budget:  {tools['over_budget']}  "
                  f"<-- the guard shaped this run, not only the crew")
        if tools.get("repeated_identical_input"):
            print(f"    looping:      {tools['repeated_identical_input']}")

    # ----------------------------------------------------------------
    incomplete = len(artifacts) < 6 or bool(errors)

    print(f"\n{line}\nWHAT THE SWEEP WOULD COST\n{line}")
    if incomplete:
        # A projection multiplies this run by ten. A run that stopped after
        # two of six artifacts projects a sweep a third of its real size, and
        # the figure reads just as confidently as a good one. The failed run
        # that prompted this printed "39m 47s" and "~1,840,590 tokens" off
        # two artifacts' worth of work.
        print("\n  No projection: this run did not finish, so multiplying it")
        print("  by ten would describe a sweep that nobody is going to buy.")
        print("  Fix what the VERDICT names, re-run the pilot, then read this.")
    elif seconds <= 0:
        print("  no timing recorded, so no projection")
        return 0
    else:
        sequential = seconds * SWEEP_RUNS
        parallel = seconds * (SWEEP_RUNS / PARALLEL_WAYS)
        print(f"\n  {SWEEP_RUNS} runs sequentially      {_fmt_time(sequential)}")
        print(f"  {PARALLEL_WAYS} parallel processes    {_fmt_time(parallel)}"
              "   <-- one process per project")
        if tokens:
            print(f"  tokens for the sweep    ~{tokens * SWEEP_RUNS:,}")
        print("\n  Run it five ways with:")
        # Driven from PROJECTS, so adding a project cannot leave this line
        # printing a command that silently skips it.
        _ids = " ".join(str(_p["id"]) for _p in _PROJECTS)
        print(f"    for p in {_ids}; do venv/bin/python3 -m evaluation.crew_vs_direct \\")
        print("      --arms CREWAI --repeats 2 --projects $p & done; wait")
    parallel = seconds * (SWEEP_RUNS / PARALLEL_WAYS)

    print(f"\n{line}\nVERDICT\n{line}\n")
    if incomplete:
        print("  The pilot did not finish cleanly.")
        blob = json.dumps(errors, ensure_ascii=False).lower()
        # The first version of this said to go and raise a ceiling whatever
        # had happened. The run that prompted the rewrite had its API credit
        # run out: three of its four kickoffs were refused in under four
        # seconds, which is the opposite of a timeout, and no ceiling would
        # have changed anything.
        if "credit balance is too low" in blob or "quota" in blob:
            print("  The API refused the calls: the account is out of credit.")
            print("  Nothing here is a code or a ceiling problem. Top it up")
            print("  and run the pilot again; the sweep needs it too.")
        elif "rate limit" in blob or "429" in blob:
            print("  The API rate-limited the run. Re-run it, or run the")
            print("  sweep with fewer parallel processes than "
                  f"{PARALLEL_WAYS}.")
        elif "authentication" in blob or "401" in blob or "api key" in blob:
            print("  The API rejected the key. Check ANTHROPIC_API_KEY in")
            print("  .env, then run the pilot again.")
        elif "timed out" in blob or "timeout" in blob:
            print("  A kickoff ran out of time. Read the HISTORY above: it")
            print("  names the ceiling that was hit, and that ceiling is what")
            print("  to raise or lower -- not the repair budget.")
        else:
            print("  Read the HISTORY and the errors above. A kickoff that ran")
            print("  out of time names the ceiling it hit; one that was")
            print("  refused names the refusal.")
    elif seconds > 2400:
        print(f"  {_fmt_time(seconds)} per run makes the sweep "
              f"{_fmt_time(parallel)} even five ways parallel.")
        print("  Worth lowering before paying ten times for it:")
        print("    MANAGER_MAX_ITER (core/constants.py, now 12) -- CrewAI's")
        print("      executor sets max_method_calls = max_iter * 10, so this")
        print("      is the single biggest lever on a hierarchical run;")
        print("    FULL_DESIGN_MAX_EXECUTION_TIME (now 1400s) -- design is the")
        print("      longest artifact and the usual place a run stalls.")
    elif seconds > 900:
        print(f"  {_fmt_time(seconds)} per run is in line with CREW_FULL's")
        print(f"  measured 1115s. The sweep is {_fmt_time(parallel)} five ways")
        print("  parallel, which is affordable. Go ahead.")
    else:
        print(f"  {_fmt_time(seconds)} per run is faster than CREW_FULL's")
        print("  measured 1115s -- the Flow's smaller crews cost less than one")
        print(f"  big hierarchical kickoff. The sweep is {_fmt_time(parallel)}")
        print("  five ways parallel. Go ahead.")
    # This used to say NOCREW needed nothing because its ten observations were
    # stored and matched the code. They are stored, but the design prompt and
    # the component catalog are shared by both arms, so a change to either
    # leaves those observations describing code that no longer exists. The
    # readout must not tell the reader they are buying half a sweep when the
    # shared layer has moved under them.
    print("\n  NOCREW: its ten observations are stored, but they only count if")
    print("  nothing shared has changed since -- the design prompt, the")
    print("  component catalog and the design checks are used by BOTH arms.")
    print("  Check `git log` over agents/design_agent.py and core/design_*.py")
    print("  against those runs' dates; if anything landed after them, you are")
    print("  buying twenty runs, not ten.\n")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--projects", type=int, default=1,
                        help="which project to pilot (default 1)")
    parser.add_argument("--out", type=Path, default=OUT_DIR)
    parser.add_argument("--report-only", action="store_true",
                        help="re-read the last pilot without running anything")
    args = parser.parse_args()

    out = args.out / "CREWAI" / "run_pilot" / f"project_{args.projects}"

    if args.report_only:
        return report(out)

    from evaluation.pipeline_runner import _key_problem
    import os

    # The .env loader the rest of the harness uses, so a key in .env works
    # here too rather than only in the shell.
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except Exception:  # noqa: BLE001 -- python-dotenv is optional
        pass

    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    problem = _key_problem(api_key)
    if problem:
        print(f"error: {problem}")
        return 2

    from evaluation.crew_vs_direct import set_arm
    from evaluation.projects import PROJECTS
    from evaluation.pipeline_runner import run_org_pipeline
    from evaluation.usage_probe import install as install_probe
    from evaluation.usage_probe import reset as reset_usage, snapshot
    from evaluation import run_trace

    project = next((p for p in PROJECTS if p["id"] == args.projects), None)
    if project is None:
        print(f"error: no project {args.projects}; ids are "
              f"{[p['id'] for p in PROJECTS]}")
        return 2

    if not set_arm("CREWAI"):
        print("error: CrewAI is not installed, so the CREWAI arm cannot run.")
        return 2

    install_probe()
    reset_usage()
    # The trace is what every finding so far came from -- self-delegation, a
    # 167-call tool loop, whether the specialists reached their tools at all.
    # On a pilot it is worth having unconditionally.
    os.environ.setdefault("CREW_TRACE", "1")
    # install() before start(): start() only opens the file, install() is what
    # subscribes to CrewAI's event bus. The first pilot called start() alone
    # and wrote a trace of zero lines -- so the one question the run raised
    # (tools attached, zero tool calls: did the model decline them, or did
    # CrewAI never offer them?) was the one question its trace could not
    # answer. The sweep driver has always called both.
    if not run_trace.install():
        print("warning: the tracer could not subscribe to CrewAI's event bus; "
              "this run will have no trace.")
    run_trace.start(args.out)

    # Nothing from a previous pilot may survive into this one. `save()` writes
    # only non-error artifacts, so without this a run that fails partway
    # leaves the last run's files in place, and every reader of the directory
    # -- this readout, a verification script, a person -- takes them for the
    # new run's. Guarded to the pilot directory: a caller who redirects --out
    # somewhere else gets a warning instead of a deletion.
    try:
        inside = out.resolve().is_relative_to(OUT_DIR.resolve())
    except (OSError, ValueError):  # noqa: BLE001 -- unresolvable path
        inside = False
    if inside:
        stale = sorted(f.name for f in out.glob("*.json")) if out.is_dir() else []
        shutil.rmtree(out, ignore_errors=True)
        if stale:
            print(f"Cleared {len(stale)} file(s) from the last pilot: "
                  f"{', '.join(stale)}")
    elif out.is_dir() and any(out.glob("*.json")):
        print(f"warning: {out} is outside {OUT_DIR} so it was NOT cleared. "
              "Files from an earlier run may still be there, and anything "
              "this run fails to produce will keep the old version.")

    print(f"Running ONE CREWAI run on project {project['id']} "
          f"({project['domain']}, {project['complexity']}).")
    print(f"Ceilings: 240s per call, 600s per agent (1400s for design), "
          f"3600s per crew, 4500s for the whole run.")
    print("Output goes to a pilot directory, never to the sweep's.\n")

    result = run_org_pipeline(project, api_key, condition="CREWAI")
    result.condition = "CREWAI/run_pilot"
    written = result.save(args.out)
    (written / "usage.json").write_text(json.dumps(snapshot(), indent=2),
                                        encoding="utf-8")
    traced = run_trace.finish(written / "trace.jsonl")
    if traced:
        (written / "trace_counts.json").write_text(
            json.dumps(run_trace.counts(written / "trace.jsonl"), indent=2),
            encoding="utf-8")

    # The run's own account of what it produced, not the directory's.
    return report(written, produced=set(result.artifacts))


if __name__ == "__main__":
    raise SystemExit(main())
