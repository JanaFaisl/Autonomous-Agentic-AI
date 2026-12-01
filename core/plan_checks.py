"""Defects a cycle plan can be caught in without asking a model.

The plan the pipeline produces is not a list of titles. Every task carries an
``estimate``, a ``depends_on`` list, an ``assigned_agent`` and the
``feature_ids`` it implements, and the plan carries ``risks`` -- which is the
substance of project management. Nothing reads any of it. ``main_ui`` prints
``estimate`` and ``depends_on`` into two table columns, ``traceability`` maps
``feature_ids`` to features for the trace matrix, and there it ends: no one
asks whether the dependencies form a graph that can be executed at all.

So a plan whose tasks wait on each other in a circle, or wait on a task that
was never written, is produced, stored, displayed and shipped, and the system
reports it as a success. These checks are the same move
``core/design_checks.py`` makes for screens: cheap, model-free, and about
facts the artifact states about itself rather than about taste.

Reading only. Nothing here changes what any agent is asked for, so the figures
it produces can be computed over runs already on disk without invalidating
them -- which is the whole point of keeping it out of the prompts.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

# The roles the planning prompt names. A task assigned to anyone else cannot
# be picked up, because no such agent exists in the organization.
KNOWN_AGENTS = ("Developer", "Designer", "DBA")

# Story points the prompt asks for. Anything else is not a refusal to plan,
# but it is a number nobody agreed on, so it is reported separately from a
# missing estimate rather than lumped in with it.
FIBONACCI = (1, 2, 3, 5, 8)


def _tasks(plan: Any) -> List[Dict[str, Any]]:
    if not isinstance(plan, dict):
        return []
    return [t for t in (plan.get("tasks") or []) if isinstance(t, dict)]


def _task_ids(plan: Any) -> Set[str]:
    return {str(t.get("id") or "").strip()
            for t in _tasks(plan) if str(t.get("id") or "").strip()}


def dangling_dependencies(plan: Any) -> List[Dict[str, str]]:
    """Dependencies naming a task the plan does not contain.

    The commonest way a generated plan is unexecutable: a task waits for
    "T7" in a plan whose tasks stop at T6.
    """
    known = _task_ids(plan)
    out: List[Dict[str, str]] = []
    for task in _tasks(plan):
        tid = str(task.get("id") or "").strip()
        for dep in task.get("depends_on") or []:
            dep = str(dep).strip()
            if dep and dep not in known:
                out.append({"task": tid, "missing": dep})
    return out


def dependency_cycles(plan: Any) -> List[List[str]]:
    """Every cycle in the dependency graph, each as the ring of task ids.

    Depth-first with an explicit stack rather than recursion, so a plan with
    a long chain cannot overflow it. A task that depends on itself counts: it
    is a cycle of one and can never start either.
    """
    graph: Dict[str, List[str]] = {}
    known = _task_ids(plan)
    for task in _tasks(plan):
        tid = str(task.get("id") or "").strip()
        if not tid:
            continue
        graph.setdefault(tid, [])
        for dep in task.get("depends_on") or []:
            dep = str(dep).strip()
            if dep in known:                 # dangling ones are reported above
                graph[tid].append(dep)

    cycles: List[List[str]] = []
    seen: Set[str] = set()
    for start in graph:
        if start in seen:
            continue
        stack: List[Tuple[str, List[str]]] = [(start, [start])]
        while stack:
            node, path = stack.pop()
            for nxt in graph.get(node, []):
                if nxt in path:
                    ring = path[path.index(nxt):]
                    if sorted(ring) not in [sorted(c) for c in cycles]:
                        cycles.append(ring)
                    continue
                if nxt not in seen:
                    stack.append((nxt, path + [nxt]))
            seen.add(node)
    return cycles


def unknown_agents(plan: Any) -> List[Dict[str, str]]:
    """Tasks assigned to a role the organization does not have."""
    return [{"task": str(t.get("id") or ""),
             "assigned_agent": str(t.get("assigned_agent") or "")}
            for t in _tasks(plan)
            if str(t.get("assigned_agent") or "").strip()
            and str(t.get("assigned_agent")).strip() not in KNOWN_AGENTS]


def bad_estimates(plan: Any) -> List[Dict[str, Any]]:
    """Estimates that are missing, non-numeric, or not a point the plan uses.

    `reason` separates the two, because they mean different things: a missing
    estimate is a plan that declined to size the work, and an off-scale one is
    a plan that sized it in units nobody agreed on.
    """
    out: List[Dict[str, Any]] = []
    for task in _tasks(plan):
        tid = str(task.get("id") or "")
        value = task.get("estimate")
        if value is None or value == "":
            out.append({"task": tid, "estimate": None, "reason": "missing"})
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            out.append({"task": tid, "estimate": value,
                        "reason": "not a number"})
            continue
        if value <= 0:
            out.append({"task": tid, "estimate": value,
                        "reason": "not positive"})
        elif int(value) not in FIBONACCI:
            out.append({"task": tid, "estimate": value,
                        "reason": "off the scale the plan asks for"})
    return out


def unplanned_features(requirements: Any, plan: Any) -> List[str]:
    """Requirement feature ids no task claims to implement.

    `traceability` already builds the matrix the report shows; this answers
    the narrower question the planner is responsible for -- it is the planner
    that must leave no feature without a task.
    """
    if not isinstance(requirements, dict):
        return []
    wanted = []
    for feature in requirements.get("features") or []:
        if isinstance(feature, dict):
            fid = str(feature.get("id") or "").strip()
            if fid:
                wanted.append(fid)
    claimed: Set[str] = set()
    for task in _tasks(plan):
        for fid in task.get("feature_ids") or []:
            claimed.add(str(fid).strip())
    return [fid for fid in wanted if fid not in claimed]


def critical_path(plan: Any) -> Dict[str, Any]:
    """The longest chain of dependent work, and what it sums to.

    A plan's duration is not the sum of its estimates: independent tasks run
    beside each other. The chain that cannot be shortened is what a schedule
    is actually bounded by, and the plan already carries everything needed to
    compute it. Returns an empty path when the graph has a cycle, since a
    circular plan has no longest finite chain.
    """
    tasks = {str(t.get("id") or "").strip(): t for t in _tasks(plan)
             if str(t.get("id") or "").strip()}
    if not tasks or dependency_cycles(plan):
        return {"path": [], "points": 0, "tasks": len(tasks)}

    def points(tid: str) -> int:
        value = tasks.get(tid, {}).get("estimate")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0
        return max(0, int(value))

    best: Dict[str, Tuple[int, List[str]]] = {}

    def longest(tid: str) -> Tuple[int, List[str]]:
        if tid in best:
            return best[tid]
        best[tid] = (points(tid), [tid])          # guards re-entry
        top_cost, top_path = 0, []
        for dep in tasks[tid].get("depends_on") or []:
            dep = str(dep).strip()
            if dep in tasks:
                cost, path = longest(dep)
                if cost > top_cost:
                    top_cost, top_path = cost, path
        best[tid] = (top_cost + points(tid), top_path + [tid])
        return best[tid]

    winner = max((longest(tid) for tid in tasks), key=lambda r: r[0])
    return {"path": winner[1], "points": winner[0], "tasks": len(tasks)}


def defect_notes(plan: Any, requirements: Any = None) -> List[str]:
    """The defects above, written as instructions for a redo."""
    scale = ", ".join(str(p) for p in FIBONACCI)
    notes = [
        f"Task {d['task']} depends on {d['missing']}, which is not a task in "
        f"this plan. Either add that task or drop the dependency."
        for d in dangling_dependencies(plan)
    ]
    notes += [
        "Tasks " + " -> ".join(ring + [ring[0]]) + " depend on each other in "
        "a circle, so none of them can start. Break the loop."
        for ring in dependency_cycles(plan)
    ]
    notes += [
        f"Task {d['task']} is assigned to '{d['assigned_agent']}', which is "
        f"not one of {', '.join(KNOWN_AGENTS)}. Reassign it."
        for d in unknown_agents(plan)
    ]
    for d in bad_estimates(plan):
        shown = "" if d["estimate"] is None else f" ({d['estimate']!r})"
        notes.append(
            f"Task {d['task']} has an estimate that is {d['reason']}{shown}. "
            f"Give it one of {scale}."
        )
    notes += [
        f"Feature {fid} has no task implementing it. Add one."
        for fid in unplanned_features(requirements, plan)
    ]
    return notes


def summary(plan: Any, requirements: Any = None) -> Dict[str, Any]:
    """The counts, for a report or a crew tool."""
    cycles = dependency_cycles(plan)
    dangling = dangling_dependencies(plan)
    return {
        "tasks": len(_tasks(plan)),
        "risks": len((plan or {}).get("risks") or []) if isinstance(plan, dict) else 0,
        "dependency_cycles": len(cycles),
        "dangling_dependencies": len(dangling),
        "unknown_agents": len(unknown_agents(plan)),
        "bad_estimates": len(bad_estimates(plan)),
        "unplanned_features": len(unplanned_features(requirements, plan)),
        "executable": not cycles and not dangling,
        "critical_path": critical_path(plan),
    }
