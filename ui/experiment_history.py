"""The evaluation runs over the five projects, read back from disk.

The sessions in the owner console are visitors; these are the experiment --
the same pipeline driven by the harness across five fixed projects, several
arms and several repeats, with every run's metrics written beside its
artifacts. They belong on the same page because they answer the same two
questions, "what was built" and "what did it cost", for the other half of the
system's work.

Read from the files, not from a database. The harness writes `metrics.json`
per run and nothing imports it back; a copy in the store would be a second
source of truth that goes stale the moment a sweep is re-run or a directory
is deleted. The directory on disk is the record.

Three shapes of `metrics.json` exist, from three ages of the harness. Only
the newest carries `usage_per_task`, so token counts and cost are available
for those runs alone; the older ones have latency, completion and errors and
nothing more. That is said on the page per run rather than shown as a zero.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

# Where the harness writes. Every directory that holds runs starts this way,
# and nothing else in `evaluation/` does.
RUNS_PREFIX = "runs"
PARKED = "_parked"

_PROJECT_DIR = re.compile(r"^project_(\d+)$")

USAGE_FIELDS = ("input_tokens", "output_tokens",
                "cache_creation_input_tokens", "cache_read_input_tokens")


def evaluation_root() -> Path:
    """The harness's output directory, found from this file rather than cwd."""
    return Path(__file__).resolve().parents[1] / "evaluation"


def _split(path: Path, root: Path) -> Dict[str, str]:
    """Experiment, arm and run from a metrics path.

    The layout is not one fixed depth: `runs_three_way/CREW/run_1/project_3`
    has three levels above the project, `runs_lang/ar/B2/run_1` has four, and
    a parked run has only `_parked/project_2`. So the two components directly
    above the project directory are the arm and the run when they are there,
    and everything above them is the experiment.
    """
    parts = list(path.relative_to(root).parts[:-2])   # drop project_N/metrics
    if len(parts) >= 3:
        return {"experiment": "/".join(parts[:-2]),
                "arm": parts[-2], "run": parts[-1]}
    if len(parts) == 2:
        return {"experiment": parts[0], "arm": parts[1], "run": ""}
    return {"experiment": parts[0] if parts else "", "arm": "", "run": ""}


def usage_of(metrics: Dict[str, Any]) -> Optional[Dict[str, int]]:
    """A run's token counts, summed over its tasks. None when not recorded.

    None and a row of zeros are different claims: the older harness never
    wrote `usage_per_task` at all, which is not the same as a run that spent
    nothing.
    """
    per_task = metrics.get("usage_per_task")
    if not isinstance(per_task, dict) or not per_task:
        return None
    out = {f: 0 for f in USAGE_FIELDS}
    out["calls"] = 0
    found = False
    for task in per_task.values():
        if not isinstance(task, dict):
            continue
        found = True
        out["calls"] += int(task.get("calls") or 0)
        for field in USAGE_FIELDS:
            try:
                out[field] += max(0, int(task.get(field) or 0))
            except (TypeError, ValueError):
                pass
    return out if found else None


def error_messages(metrics: Dict[str, Any]) -> List[str]:
    """One line per failed step, however the harness recorded it."""
    errors = metrics.get("errors")
    if isinstance(errors, dict):
        return [f"{k}: {v}" for k, v in errors.items() if v]
    if isinstance(errors, list):
        return [str(e) for e in errors if e]
    if isinstance(errors, str) and errors.strip():
        return [errors.strip()]
    return []


def read_run(path: Path, root: Path) -> Optional[Dict[str, Any]]:
    """One run, or None when the file cannot be read as a run."""
    try:
        metrics = json.loads(path.read_text())
    except Exception:  # noqa: BLE001 -- a broken file is one missing run
        return None
    if not isinstance(metrics, dict):
        return None

    where = _split(path, root)
    match = _PROJECT_DIR.match(path.parent.name)
    project = int(match.group(1)) if match else int(metrics.get("project_id") or 0)

    usage = usage_of(metrics)
    model = str(metrics.get("default_model") or "")
    cost: Optional[float] = None
    if usage is not None and model:
        from core.usage_meter import cost_of
        cost = cost_of({"model": model, **usage})

    try:
        when = datetime.fromtimestamp(path.stat().st_mtime).strftime(
            "%Y-%m-%d %H:%M")
    except OSError:
        when = ""

    errors = error_messages(metrics)
    return {
        "experiment": where["experiment"],
        "arm": where["arm"],
        "run": where["run"],
        "project": project,
        "domain": str(metrics.get("domain") or ""),
        "complexity": str(metrics.get("complexity") or ""),
        "language": str(metrics.get("language") or ""),
        "model": model,
        "completed": bool(metrics.get("completed")),
        "latency_s": float(metrics.get("total_latency_s") or 0.0),
        "metered": usage is not None,
        "calls": (usage or {}).get("calls", 0),
        "tokens": sum((usage or {}).get(f, 0) for f in USAGE_FIELDS),
        "cost_usd": cost,
        "unpriced_model": model if (usage is not None and cost is None) else "",
        "when": when,
        "errors": errors,
        "fallbacks": sum(int(v or 0) for v in
                         (metrics.get("fallbacks") or {}).values()
                         if isinstance(metrics.get("fallbacks"), dict)),
        "path": str(path.parent),
    }


def runs(root: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Every run the harness has left on disk, newest first."""
    root = root or evaluation_root()
    if not root.is_dir():
        return []
    found: List[Dict[str, Any]] = []
    for entry in sorted(os.listdir(root)):
        if not (entry.startswith(RUNS_PREFIX) or entry == PARKED):
            continue
        directory = root / entry
        if not directory.is_dir():
            continue
        for path in directory.rglob("metrics.json"):
            run = read_run(path, root)
            if run is not None:
                found.append(run)
    found.sort(key=lambda r: (r["experiment"], r["arm"], r["run"],
                              r["project"]))
    return found


def group(runs_: List[Dict[str, Any]], key: str) -> Dict[str, Dict[str, Any]]:
    """Totals per experiment, arm or project. Keys keep their input order."""
    out: Dict[str, Dict[str, Any]] = {}
    for run in runs_:
        name = str(run.get(key, ""))
        bucket = out.setdefault(name, {
            "runs": 0, "completed": 0, "latency_s": 0.0, "calls": 0,
            "tokens": 0, "cost_usd": None, "metered": 0, "errors": 0,
            "projects": set(), "arms": set(), "models": set(),
            "last_run": "",
        })
        bucket["runs"] += 1
        bucket["completed"] += 1 if run["completed"] else 0
        bucket["latency_s"] += run["latency_s"]
        bucket["errors"] += 1 if run["errors"] else 0
        if run["project"]:
            bucket["projects"].add(run["project"])
        if run["arm"]:
            bucket["arms"].add(run["arm"])
        if run["model"]:
            bucket["models"].add(run["model"])
        if run["when"] > bucket["last_run"]:
            bucket["last_run"] = run["when"]
        if run["metered"]:
            bucket["metered"] += 1
            bucket["calls"] += run["calls"]
            bucket["tokens"] += run["tokens"]
            if run["cost_usd"] is not None:
                bucket["cost_usd"] = (bucket["cost_usd"] or 0.0) + run["cost_usd"]
    for bucket in out.values():
        bucket["projects"] = sorted(bucket["projects"])
        bucket["arms"] = sorted(bucket["arms"])
        bucket["models"] = sorted(bucket["models"])
    return out


def overview(runs_: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The totals above the experiments table."""
    metered = [r for r in runs_ if r["metered"]]
    priced = [r for r in metered if r["cost_usd"] is not None]
    return {
        "runs": len(runs_),
        "experiments": len({r["experiment"] for r in runs_}),
        "arms": len({r["arm"] for r in runs_ if r["arm"]}),
        "projects": sorted({r["project"] for r in runs_ if r["project"]}),
        "completed": sum(1 for r in runs_ if r["completed"]),
        "failed": sum(1 for r in runs_ if not r["completed"]),
        "latency_s": sum(r["latency_s"] for r in runs_),
        "metered": len(metered),
        "calls": sum(r["calls"] for r in metered),
        "tokens": sum(r["tokens"] for r in metered),
        "cost_usd": sum(r["cost_usd"] for r in priced) if priced else None,
        "unpriced_models": sorted({r["unpriced_model"] for r in runs_
                                   if r["unpriced_model"]}),
    }


def hours(seconds: float) -> str:
    """Wall clock, at the scale a sweep is actually read in."""
    seconds = int(seconds or 0)
    if seconds <= 0:
        return "—"
    if seconds < 90:
        return f"{seconds}s"
    if seconds < 5400:
        return f"{seconds // 60}m {seconds % 60}s"
    return f"{seconds // 3600}h {(seconds % 3600) // 60}m"
