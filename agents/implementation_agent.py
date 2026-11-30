"""Turns the specification package into a runnable application.

Why this exists
---------------
The objective is an organization that develops and deploys applications. Until
now the pipeline stopped at specifications: it emits nine JSON and SQL files
plus an `acceptance.test.js` of `test.todo()` lines, which assert nothing. The
app skeleton sitting in `generated_project/app` is not output -- it is
untracked, months older than the code, and no module writes those filenames.
So "implementation" was absent rather than partial, and this is the step that
closes it.

What it changes for the study
-----------------------------
Every other artifact can only be judged. A schema says whether the JSON is
well formed, traceability counts links, and the blind judge states a
preference -- all of which leave the central question open, because two
plausible specifications can differ and neither be wrong. Code is different:
it parses or it does not, starts or it does not, passes its tests or does not.
This is the first artifact in the pipeline with an objective quality measure,
and that matters more than the feature itself.

Deliberately NOT part of the measured six
-----------------------------------------
Adding a seventh task to `_agent_specs` would change CREW, CREW_FULL, NOCREW
and B0 at once, and the ten stored runs of each would stop being comparable
with anything run afterwards. This stage runs after the six instead, on their
output, so the evaluation stays intact and the capability is still there.

Safety
------
A path from a model is untrusted input. `safe_relative_path` rejects absolute
paths, parent traversal, Windows drives, UNC prefixes and symlinked parents,
and `write_files` refuses to write anything that resolves outside the target
directory. Generated code is written but never executed: `check_syntax` runs
`node --check` and `python -m py_compile`, which parse without running, and
nothing in this module starts a server or runs a test.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core.constants import (DEFAULT_MODEL, DIRECT_TIMEOUT_S, MAX_ITERATIONS,
                            MAX_EXECUTION_TIME, direct_call_kwargs, model_for)
from core.models import PYDANTIC_AVAILABLE
from core.utils import parse_json_from_text
from utils.io_suppression import suppress_stderr

try:
    import requests
except Exception:  # noqa: BLE001
    requests = None  # type: ignore[assignment]

try:
    from core.llm import CREWAI_AVAILABLE, Agent, Crew, Process, Task, get_llm
except Exception:  # noqa: BLE001
    CREWAI_AVAILABLE = False

if PYDANTIC_AVAILABLE:
    from core.models import ImplementationOutputModel
else:  # pragma: no cover - pydantic absent is a supported state
    ImplementationOutputModel = None  # type: ignore[assignment]

# Node with a SQLite-backed server and a static front end, because that is what
# the rest of the pipeline already assumes: the database agent emits SQLite and
# PostgreSQL DDL, and the test stubs are written for `node --test`. Choosing a
# stack the other artifacts do not mention would make the generated app
# unrelated to the specification it came from.
STACK = "node-express-sqlite"

ROLE_SPEC = {
    "role": "Implementation Engineer",
    "goal": ("Turn an approved specification package into a small, runnable "
             "application. Output the actual file contents, not a description "
             "of them."),
    "backstory": ("You are a pragmatic full-stack engineer. You write the "
                  "smallest program that genuinely satisfies the requirements, "
                  "you keep to the data model you were given, and you never "
                  "leave a function unimplemented or a TODO behind."),
}

_MAX_FILES = 40
_MAX_BYTES_PER_FILE = 200_000


# ---------------------------------------------------------------------------
# path safety
# ---------------------------------------------------------------------------
def safe_relative_path(raw: Any) -> Optional[str]:
    """A model-supplied path, or None when it must not be written.

    Rejects what a path from an untrusted source can carry: an absolute path,
    a parent traversal, a Windows drive or UNC prefix, a home shorthand, an
    empty or dot-only name, and anything with a null byte. Returns the
    normalised relative path when it is safe.
    """
    if not isinstance(raw, str):
        return None
    candidate = raw.strip().replace("\\", "/")
    if not candidate or "\0" in candidate:
        return None
    if candidate.startswith(("/", "~", "//")):
        return None
    if len(candidate) > 1 and candidate[1] == ":":        # C:\ or C:/
        return None
    parts: List[str] = []
    for part in candidate.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        parts.append(part)
    if not parts:
        return None
    return "/".join(parts)


def write_files(artifact: Dict[str, Any], target: Path) -> Dict[str, Any]:
    """Write a generated application under ``target``. Returns what happened.

    Every path is checked twice: once by ``safe_relative_path`` and once after
    resolution against the target, because a symlinked parent directory can
    carry a relative path outside the tree even when the string itself looks
    harmless.
    """
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    root = target.resolve()
    written: List[str] = []
    refused: List[Dict[str, str]] = []

    files = artifact.get("files") if isinstance(artifact, dict) else None
    if not isinstance(files, list):
        return {"written": [], "refused": [], "error": "no 'files' list"}

    for entry in files[:_MAX_FILES]:
        if not isinstance(entry, dict):
            refused.append({"path": str(entry)[:80], "why": "not an object"})
            continue
        rel = safe_relative_path(entry.get("path"))
        if rel is None:
            refused.append({"path": str(entry.get("path"))[:80],
                            "why": "unsafe or empty path"})
            continue
        content = entry.get("content")
        if not isinstance(content, str):
            refused.append({"path": rel, "why": "content is not a string"})
            continue
        if len(content.encode("utf-8", "replace")) > _MAX_BYTES_PER_FILE:
            refused.append({"path": rel, "why": "content too large"})
            continue
        destination = (root / rel)
        try:
            resolved_parent = destination.parent.resolve()
            # The decisive check: wherever the string pointed, the resolved
            # location has to sit inside the target tree.
            if root != resolved_parent and root not in resolved_parent.parents:
                refused.append({"path": rel, "why": "resolves outside target"})
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(content, encoding="utf-8")
            written.append(rel)
        except OSError as exc:
            refused.append({"path": rel, "why": f"{type(exc).__name__}"})

    return {"written": written, "refused": refused,
            "root": str(root),
            "skipped_over_limit": max(0, len(files) - _MAX_FILES)}


# ---------------------------------------------------------------------------
# verification -- parse, never run
# ---------------------------------------------------------------------------
def check_syntax(root: Path, written: List[str]) -> Dict[str, Any]:
    """Parse each generated file with its own language's checker.

    ``node --check`` and ``python -m py_compile`` parse without executing, so
    this says whether the model produced valid code without running a program
    nobody has read. Starting the application is a separate, explicit act.

    A checker that is not installed is reported as ``skipped`` rather than as
    a pass, because "we could not tell" and "it is fine" are different
    results and only one of them belongs in a paper.
    """
    out: Dict[str, Any] = {"checked": 0, "ok": [], "failed": [], "skipped": []}
    for rel in written:
        path = Path(root) / rel
        suffix = path.suffix.lower()
        if suffix in (".js", ".mjs", ".cjs"):
            cmd = ["node", "--check", str(path)]
        elif suffix == ".py":
            cmd = ["python3", "-m", "py_compile", str(path)]
        elif suffix == ".json":
            try:
                json.loads(path.read_text(encoding="utf-8"))
                out["checked"] += 1
                out["ok"].append(rel)
            except Exception as exc:  # noqa: BLE001
                out["checked"] += 1
                out["failed"].append({"path": rel, "error": str(exc)[:200]})
            continue
        else:
            out["skipped"].append({"path": rel, "why": "no checker for suffix"})
            continue
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=30)
        except FileNotFoundError:
            out["skipped"].append({"path": rel, "why": f"{cmd[0]} not installed"})
            continue
        except subprocess.TimeoutExpired:
            out["failed"].append({"path": rel, "error": "checker timed out"})
            out["checked"] += 1
            continue
        out["checked"] += 1
        if proc.returncode == 0:
            out["ok"].append(rel)
        else:
            detail = (proc.stderr or proc.stdout or "").strip()
            out["failed"].append({"path": rel, "error": detail[:300]})
    return out


# ---------------------------------------------------------------------------
# the agent
# ---------------------------------------------------------------------------
def build_prompt(requirements: Dict[str, Any], schema: Dict[str, Any],
                 design: Dict[str, Any]) -> str:
    """The task text. Asks for files, and says what counts as finished."""
    return f"""Implement a small, runnable application for this specification.

STACK: Node.js. An Express-style HTTP server over SQLite for the backend, and
a static HTML/CSS/JS front end. No build step, no framework install beyond
what package.json declares.

Return ONLY one JSON object, with no markdown and no prose:
{{
  "stack": "{STACK}",
  "entry_point": "backend/server.js",
  "run_instructions": ["npm install", "node backend/server.js"],
  "files": [
    {{"path": "backend/server.js", "content": "<the whole file>",
      "purpose": "HTTP API over SQLite"}}
  ]
}}

RULES
- Every path is relative, with no "..", and at most {_MAX_FILES} files.
- "content" is the complete file. Never abbreviate, never write a placeholder,
  never leave a TODO or an unimplemented function.
- Implement every feature in the requirements, with an endpoint and a screen
  for each one that needs them.
- Use exactly the tables and columns of the database schema below. Create them
  in SQL at startup if they do not exist.
- The front end must call the API you write, and must work when opened through
  the server.
- Include package.json with real dependencies, and a README with how to run it.

REQUIREMENTS
{json.dumps(requirements, ensure_ascii=False)[:14000]}

DATABASE SCHEMA
{json.dumps(schema, ensure_ascii=False)[:8000]}

DESIGN
{json.dumps(design, ensure_ascii=False)[:10000]}
"""


class ImplementationAgent:
    """Generates application code, on the crew path or the direct one.

    Same two-path shape as the other six agents -- a CrewAI agent when the
    framework is available, the Messages API when it is not -- so this stage
    behaves like the rest of the system rather than becoming a special case.
    """

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self.api_base = "https://api.anthropic.com/v1"
        self.headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        } if api_key else {}
        self.role_spec = dict(ROLE_SPEC)
        self.agent = None
        self.task = None
        self.crew = None

        if not CREWAI_AVAILABLE:
            return
        llm = get_llm("implementation")
        kwargs: Dict[str, Any] = {
            **self.role_spec,
            "verbose": False,
            "allow_delegation": False,
            "max_iter": MAX_ITERATIONS,
            "max_execution_time": MAX_EXECUTION_TIME,
        }
        if llm:
            kwargs["llm"] = llm
        try:
            with suppress_stderr():
                self.agent = Agent(**kwargs)
                self.task = Task(
                    name="implementation",
                    description="{implementation_prompt}",
                    expected_output=("A JSON object with stack, entry_point, "
                                     "run_instructions and files."),
                    agent=self.agent,
                    **({"output_json": ImplementationOutputModel}
                       if PYDANTIC_AVAILABLE else {}),
                )
                self.crew = Crew(agents=[self.agent], tasks=[self.task],
                                 process=Process.sequential, verbose=False)
        except Exception:  # noqa: BLE001
            self.agent = self.task = self.crew = None

    # ------------------------------------------------------------------
    def _direct_api_call(self, prompt: str) -> Dict[str, Any]:
        """The fallback path, same settings as every other direct call site."""
        if requests is None or not self.api_key:
            return {"error": "requests unavailable or no API key"}
        try:
            resp = requests.post(
                f"{self.api_base}/messages",
                headers=self.headers,
                json={
                    "model": model_for("implementation"),
                    **direct_call_kwargs("implementation"),
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=DIRECT_TIMEOUT_S,
            )
            if resp.status_code != 200:
                return {"error": f"API error {resp.status_code}: "
                                 f"{(resp.text or '')[:300]}"}
            data = resp.json()
            text = "\n".join(b.get("text", "")
                             for b in (data.get("content") or [])
                             if isinstance(b, dict) and b.get("type") == "text")
            return parse_json_from_text(text)
        except Exception as exc:  # noqa: BLE001
            return {"error": f"{type(exc).__name__}: {exc}"[:300]}

    def generate(self, requirements: Dict[str, Any], schema: Dict[str, Any],
                 design: Dict[str, Any]) -> Dict[str, Any]:
        """Produce the application artifact, validated against its schema."""
        prompt = build_prompt(requirements, schema, design)
        got: Dict[str, Any]

        if self.crew is not None:
            try:
                self.task.description = prompt
                with suppress_stderr():
                    result = self.crew.kickoff(
                        inputs={"implementation_prompt": prompt})
                got = {}
                output = (getattr(result, "tasks_output", None) or [None])[0]
                if isinstance(getattr(output, "json_dict", None), dict):
                    got = output.json_dict
                elif output is not None:
                    got = parse_json_from_text(str(output))
            except Exception as exc:  # noqa: BLE001
                got = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            if "error" in got or not got.get("files"):
                got = self._direct_api_call(prompt)
        else:
            got = self._direct_api_call(prompt)

        if not isinstance(got, dict) or "error" in got:
            return got if isinstance(got, dict) else {"error": "no output"}

        got.setdefault("stack", STACK)
        if PYDANTIC_AVAILABLE and ImplementationOutputModel is not None:
            try:
                ImplementationOutputModel(**got)
            except Exception as exc:  # noqa: BLE001
                return {"error": f"schema: {str(exc)[:300]}", "raw": got}
        return got


def generate_and_write(api_key: str, requirements: Dict[str, Any],
                       schema: Dict[str, Any], design: Dict[str, Any],
                       target: Path) -> Dict[str, Any]:
    """Generate, write safely, then parse-check. One call for the whole stage."""
    agent = ImplementationAgent(api_key)
    artifact = agent.generate(requirements, schema, design)
    if "error" in artifact:
        return {"artifact": artifact, "write": None, "syntax": None}
    write = write_files(artifact, target)
    syntax = check_syntax(Path(write["root"]), write["written"])
    return {"artifact": artifact, "write": write, "syntax": syntax}
