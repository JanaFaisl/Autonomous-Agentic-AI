"""Per-run event trace from CrewAI's own event bus, written beside the metrics.

Why this exists
---------------
Four instrumented CREW_FULL runs and about 3.85 million tokens produced no
record in the runs directory at all, because every one of them was driven by a
throwaway diagnostic script rather than by ``crew_vs_direct``. The harness
writes ``metrics.json`` and ``usage.json``, which say what a run cost and
whether it completed, and nothing about what happened inside it. Yet every
finding that mattered came from inside: that the manager was delegating to
itself, that one agent called ``check_foreign_keys`` 167 times with 30 distinct
inputs, that the specialists were reaching their tools at all. None of it is
visible in a cost figure.

So the trace belongs in the run directory, next to the two files it explains.

What it records
---------------
Task start/finish/failure, agent execution start and error, every tool call
with its arguments and result, model-call starts, and the tool cache's hits
and misses. All of it comes from ``crewai_event_bus``, so it is the framework
reporting on itself rather than our guesses about it.

Off by default. Set ``CREW_TRACE=1`` to turn it on; the cost is one JSONL file
per run and no model calls. Listeners are registered once per process, and a
run with tracing off still runs through the same code path with the buffer
closed, so an arm cannot be changed by whether it was traced.

Usage, per run::

    from evaluation import run_trace
    run_trace.install()
    run_trace.start()
    ...                              # one condition on one project
    run_trace.finish(out / "trace.jsonl")
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Dict, Optional, TextIO

ENV_FLAG = "CREW_TRACE"

_installed = False
_stream: Optional[TextIO] = None
_tmp: Optional[Path] = None
_t0 = 0.0
_last: Optional[Path] = None


def enabled() -> bool:
    """True when the operator asked for a trace."""
    return (os.getenv(ENV_FLAG) or "").strip().lower() not in ("", "0", "false", "no")


def _rec(kind: str, **fields: Any) -> None:
    """Append one event. Never raises: a tracer must not fail a run.

    The written file is the only record. An earlier version also kept a
    parallel in-memory tally, and the two disagreed -- the file had every
    line while the tally lagged -- so the tally is gone rather than
    debugged: `counts()` reads back what was actually written, and there is
    nothing left to drift.
    """
    if _stream is None:
        return
    try:
        _stream.write(json.dumps(
            {"t": round(time.time() - _t0, 1), "kind": kind, **fields},
            ensure_ascii=False, default=str) + "\n")
    except Exception:  # noqa: BLE001 -- deliberate, see the docstring
        pass


def _role(event: Any) -> Optional[str]:
    """The acting agent's role. ``agent_role`` is not always populated."""
    role = getattr(event, "agent_role", None)
    if role:
        return str(role)
    agent = getattr(event, "agent", None)
    return str(getattr(agent, "role", None)) if agent is not None else None


def install() -> bool:
    """Register the listeners once. Returns False when crewai is unavailable."""
    global _installed
    if _installed:
        return True
    try:
        from crewai.events import crewai_event_bus
        from crewai.events.types.agent_events import (AgentExecutionErrorEvent,
                                                      AgentExecutionStartedEvent)
        from crewai.events.types.llm_events import LLMCallStartedEvent
        from crewai.events.types.task_events import (TaskCompletedEvent,
                                                     TaskFailedEvent,
                                                     TaskStartedEvent)
        from crewai.events.types.tool_usage_events import (ToolUsageErrorEvent,
                                                           ToolUsageFinishedEvent,
                                                           ToolUsageStartedEvent)
    except Exception:  # noqa: BLE001 -- tracing is optional, the run is not
        return False

    @crewai_event_bus.on(TaskStartedEvent)
    def _task_started(_src: Any, event: Any) -> None:
        _rec("task.start", task=getattr(event, "task_name", None))

    @crewai_event_bus.on(TaskCompletedEvent)
    def _task_done(_src: Any, event: Any) -> None:
        _rec("task.done", task=getattr(event, "task_name", None))

    @crewai_event_bus.on(TaskFailedEvent)
    def _task_failed(_src: Any, event: Any) -> None:
        _rec("task.FAIL", task=getattr(event, "task_name", None),
             err=str(getattr(event, "error", ""))[:300])

    @crewai_event_bus.on(AgentExecutionStartedEvent)
    def _agent_started(_src: Any, event: Any) -> None:
        _rec("agent.start", role=_role(event),
             tools=[getattr(t, "name", str(t))
                    for t in (getattr(event, "tools", None) or [])])

    @crewai_event_bus.on(AgentExecutionErrorEvent)
    def _agent_error(_src: Any, event: Any) -> None:
        _rec("agent.ERROR", role=_role(event),
             err=str(getattr(event, "error", ""))[:300])

    @crewai_event_bus.on(ToolUsageStartedEvent)
    def _tool_started(_src: Any, event: Any) -> None:
        _rec("tool.start", by=_role(event), tool=getattr(event, "tool_name", None),
             args=str(getattr(event, "tool_args", ""))[:400])

    @crewai_event_bus.on(ToolUsageFinishedEvent)
    def _tool_done(_src: Any, event: Any) -> None:
        _rec("tool.done", by=_role(event), tool=getattr(event, "tool_name", None),
             cached=getattr(event, "from_cache", None),
             out=str(getattr(event, "output", ""))[:300])

    @crewai_event_bus.on(ToolUsageErrorEvent)
    def _tool_error(_src: Any, event: Any) -> None:
        _rec("tool.ERROR", tool=getattr(event, "tool_name", None),
             err=str(getattr(event, "error", ""))[:300])

    @crewai_event_bus.on(LLMCallStartedEvent)
    def _llm_call(_src: Any, _event: Any) -> None:
        _rec("llm.call")

    _install_cache_probe()
    _installed = True
    return True


def _install_cache_probe() -> bool:
    """Count tool-cache reads, writes and hits.

    `cache=True` is set on the crew, and one measured run reported
    ``from_cache: False`` on all 118 tool replies while the handler itself
    showed 15 hits of 56 reads -- so the event flag and the handler disagree.
    Counting at the handler settles which is right, per run, for free.
    """
    try:
        from crewai.agents.cache.cache_handler import CacheHandler
    except Exception:  # noqa: BLE001
        return False
    if getattr(CacheHandler, "_TRACE_PATCHED", False):
        return True
    add, read = CacheHandler.add, CacheHandler.read

    def traced_add(self: Any, tool: Any, input: Any, output: Any):  # noqa: A002
        _rec("cache.add", tool=str(tool)[:60])
        return add(self, tool, input, output)

    def traced_read(self: Any, tool: Any, input: Any):  # noqa: A002
        got = read(self, tool, input)
        _rec("cache.hit" if got is not None else "cache.miss", tool=str(tool)[:60])
        return got

    CacheHandler.add, CacheHandler.read = traced_add, traced_read
    CacheHandler._TRACE_PATCHED = True
    return True


def start(tmp_dir: Optional[Path] = None) -> None:
    """Begin a run's trace. Call immediately before the run, like reset()."""
    global _stream, _tmp, _t0, _last
    finish(None)
    _last = None
    _t0 = time.time()
    if not enabled():
        return
    base = Path(tmp_dir) if tmp_dir else Path(os.getenv("TMPDIR") or "/tmp")
    try:
        base.mkdir(parents=True, exist_ok=True)
        # Line buffered, and in a known place, so the trace can be read while
        # the run is still going -- the thing four earlier runs could not do.
        _tmp = base / "trace_current.jsonl"
        _stream = _tmp.open("w", buffering=1, encoding="utf-8")
    except Exception:  # noqa: BLE001
        _stream, _tmp = None, None


def counts(path: Optional[Path] = None) -> Dict[str, int]:
    """Event tallies for this run, read back from the trace it wrote."""
    target = Path(path) if path else _last
    if target is None or not Path(target).exists():
        return {}
    tally: Dict[str, int] = {}
    try:
        with Path(target).open(encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    kind = json.loads(line).get("kind")
                except Exception:  # noqa: BLE001 -- a torn last line
                    continue
                if kind:
                    tally[kind] = tally.get(kind, 0) + 1
    except Exception:  # noqa: BLE001
        return {}
    return dict(sorted(tally.items()))


def finish(dest: Optional[Path]) -> int:
    """Close the trace and move it next to the run's metrics. Returns events."""
    global _stream, _tmp, _last
    if _stream is not None:
        try:
            _stream.close()
        except Exception:  # noqa: BLE001
            pass
    landed = _tmp
    if dest is not None and _tmp is not None and _tmp.exists():
        try:
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            _tmp.replace(Path(dest))
            landed = Path(dest)
        except Exception:  # noqa: BLE001
            pass
    _stream, _tmp = None, landed
    _last = landed
    total = sum(v for k, v in counts(landed).items() if not k.startswith("cache."))
    _tmp = None
    return total
