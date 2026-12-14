"""A local stand-in for api.anthropic.com, so a whole run can be exercised
offline.

Why it exists
-------------
Every defect that has cost this project money looked fine in unit tests and
failed only once a real request went out: a forced `tool_choice` the current
models reject, a model id that had retired, a schema field spelled the way an
older beta spelled it. None of those is reachable by testing a function --
they live in the request body, and the request body is only assembled when a
whole arm runs.

So this answers one question, free of charge: does an arm reach the end --
six artifacts, metrics written, gate evaluated -- and what exactly does it
put on the wire while doing it? It is not a test of output quality. The
replies are the smallest values that satisfy the schema asked for, which is
enough to keep a pipeline moving and nothing like what a model would say.

Two transports, because the arms do not share one
-------------------------------------------------
The direct arms call ``requests.post`` against a hard-coded URL, so they are
stubbed in process by ``install_requests_stub``. The crew arms go through the
Anthropic SDK over httpx inside CrewAI, which cannot be redirected that way
but does honour ``ANTHROPIC_BASE_URL`` -- so ``StubServer`` serves them over
real HTTP. That second path is the one that matters: it exercises the
framework itself, including the ``/v1/messages/count_tokens`` preflight
1.15.47 added, which an in-process patch would never show.

What the server records is the point as much as what it answers:
``stats()["tool_choice_values"]`` is how a forced tool choice is caught
whoever put it there -- our code, CrewAI, or a dependency of CrewAI.
"""
from __future__ import annotations

import json
import random
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional

__all__ = ["instance_of", "StubServer", "install_requests_stub",
           "RequestsStub"]

_MAX_DEPTH = 12


def instance_of(schema: Any, depth: int = 0) -> Any:
    """The smallest value that satisfies ``schema``. Breadth over beauty.

    Every declared property is filled, not only the required ones: a strict
    schema marks them all required anyway, and a reader expecting an optional
    field should find it rather than discover a different bug.
    """
    if not isinstance(schema, dict) or depth > _MAX_DEPTH:
        return "x"
    if "const" in schema:
        return schema["const"]
    if schema.get("enum"):
        return schema["enum"][0]
    for key in ("anyOf", "oneOf", "allOf"):
        if schema.get(key):
            # A nullable field answered with null says nothing about whether
            # the caller can read it, so prefer a branch that is not null.
            branches = [b for b in schema[key]
                        if not (isinstance(b, dict) and b.get("type") == "null")]
            return instance_of((branches or schema[key])[0], depth + 1)
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), kind[0])
    if kind == "object" or (kind is None and "properties" in schema):
        return {name: instance_of(sub, depth + 1)
                for name, sub in (schema.get("properties") or {}).items()}
    if kind == "array":
        count = max(int(schema.get("minItems") or 0), 2)
        return [instance_of(schema.get("items") or {}, depth + 1)
                for _ in range(count)]
    if kind == "integer":
        return int(schema.get("minimum") or 1)
    if kind == "number":
        return float(schema.get("minimum") or 1)
    if kind == "boolean":
        return True
    if kind == "null":
        return None
    if schema.get("format") == "date":
        return "2026-01-01"
    if schema.get("format") == "date-time":
        return "2026-01-01T00:00:00Z"
    return str(schema.get("title") or "x")


def schema_in(body: Dict[str, Any]) -> Optional[Any]:
    """The JSON Schema a request asks for, by any of the spellings in use.

    ``output_config.format`` is what this project sends, ``output_format`` is
    what CrewAI sends under the structured-outputs beta, and a tool's
    ``input_schema`` is the older mechanism both have moved off.
    """
    config = body.get("output_config") or {}
    fmt = config.get("format") or {}
    if fmt.get("schema"):
        return fmt["schema"]
    legacy = body.get("output_format") or {}
    if isinstance(legacy, dict) and legacy.get("schema"):
        return legacy["schema"]
    for tool in body.get("tools") or []:
        if isinstance(tool, dict) and tool.get("input_schema"):
            return tool["input_schema"]
    return None


def reply_for(body: Dict[str, Any], seq: int,
              default_schema: Any = None) -> Dict[str, Any]:
    """A Messages API reply carrying an instance of the requested schema.

    ``default_schema`` is the shape to answer with when the request carries
    none. It is needed because a request can legitimately go out unenforced:
    the design schema is over the limits the API's refusals named, so the arm
    omits ``output_config`` for it -- and the real model still returns JSON,
    because the prompt tells it to. Without this the stand-in would answer
    that request with prose and the run would fail for a reason no live run
    has.
    """
    schema = schema_in(body)
    if schema is None:
        schema = default_schema
    text = (json.dumps(instance_of(schema)) if schema is not None
            # What a ReAct loop expects when no shape was demanded.
            else "Thought: I now can give a great answer\nFinal Answer: OK")
    rng = random.Random(seq)
    return {
        "id": f"msg_stub_{seq}",
        "type": "message",
        "role": "assistant",
        "model": body.get("model") or "stub",
        "content": [{"type": "text", "text": text}],
        "stop_reason": "end_turn",
        "usage": {"input_tokens": rng.randint(400, 900),
                  "output_tokens": rng.randint(200, 600),
                  "cache_creation_input_tokens": 0,
                  "cache_read_input_tokens": 0},
    }


class _StubResponse:
    """Enough of a ``requests`` response for the direct path to read."""

    def __init__(self, payload: Dict[str, Any], url: str):
        self.status_code = 200
        self.url = url
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self) -> Dict[str, Any]:
        return self._payload

    def raise_for_status(self) -> None:
        return None


class RequestsStub:
    """What the direct path sent, and the undo for the patch that saw it.

    ``calls`` is held here rather than read back off ``requests.post``,
    because anything else may wrap that attribute afterwards -- the token
    probe does exactly that -- and then the list is no longer reachable
    through it.
    """

    def __init__(self, calls: List[Dict[str, Any]], undo: Callable[[], None]):
        self.calls = calls
        self.undo = undo


def install_requests_stub(default_schema: Any = None) -> RequestsStub:
    """Answer ``requests.post`` in process.

    The direct agents hard-code ``https://api.anthropic.com/v1``, so there is
    no base URL to redirect; the transport is the only seam.
    """
    import requests

    def _prompt_text(body: Dict[str, Any]) -> str:
        """Every piece of text in one request body, system prompt included."""
        parts: List[str] = []
        system = body.get("system")
        if isinstance(system, str):
            parts.append(system)
        elif isinstance(system, list):
            parts += [str(b.get("text", "")) for b in system
                      if isinstance(b, dict)]
        for message in (body.get("messages") or []):
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            if isinstance(content, str):
                parts.append(content)
            elif isinstance(content, list):
                parts += [str(b.get("text", "")) for b in content
                          if isinstance(b, dict)]
        return "\n".join(parts)

    original_post = requests.post
    original_session_post = requests.Session.post
    calls: List[Dict[str, Any]] = []

    def post(url, *args: Any, **kwargs: Any):
        body = kwargs.get("json") or {}
        calls.append({"url": url, "model": body.get("model"),
                      "has_schema": schema_in(body) is not None,
                      "tool_choice": body.get("tool_choice"),
                      # The prompt as it went out. Recorded because a parity
                      # claim about what the two arms are told can only be
                      # checked on the text the model actually receives -- a
                      # test that greps the source for a shared helper passes
                      # while one arm sends an instruction the other does not.
                      # See evaluation/MEASURES.md section 8.
                      "text": _prompt_text(body)})
        return _StubResponse(reply_for(body, len(calls), default_schema), url)

    requests.post = post                                    # type: ignore[assignment]
    requests.Session.post = (                               # type: ignore[assignment]
        lambda self, url, *a, **k: post(url, *a, **k))

    def undo() -> None:
        requests.post = original_post                       # type: ignore[assignment]
        requests.Session.post = original_session_post       # type: ignore[assignment]

    return RequestsStub(calls, undo)


class StubServer:
    """The same stand-in over HTTP, on an ephemeral port. A context manager.

    Point ``ANTHROPIC_BASE_URL`` at :attr:`base_url` and the SDK -- and so
    CrewAI -- talks to this instead of the vendor.
    """

    def __init__(self, default_schema: Any = None) -> None:
        self.default_schema = default_schema
        self._lock = threading.Lock()
        self._counts = {"messages": 0, "count_tokens": 0, "other": 0}
        self._models: set = set()
        self._fields = {"temperature": 0, "thinking": 0, "tool_choice": 0,
                        "output_config": 0, "output_format": 0, "tools": 0}
        self._tool_choice_values: Dict[str, int] = {}
        self._tool_names: Dict[str, int] = {}
        self._paths: Dict[str, int] = {}
        server_self = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:
                return                      # keep the test output readable

            def _send(self, payload: Dict[str, Any]) -> None:
                raw = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:                      # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(length) or b"{}")
                except Exception:  # noqa: BLE001
                    body = {}
                server_self._record(self.path, body)
                if self.path.split("?")[0].endswith("/count_tokens"):
                    self._send({"input_tokens": 1234})
                    return
                with server_self._lock:
                    seq = server_self._counts["messages"]
                self._send(reply_for(body, seq, server_self.default_schema))

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        daemon=True)

    # -- recording ------------------------------------------------------
    def _record(self, path: str, body: Dict[str, Any]) -> None:
        bare = path.split("?")[0]
        with self._lock:
            self._paths[path] = self._paths.get(path, 0) + 1
            if bare.endswith("/count_tokens"):
                self._counts["count_tokens"] += 1
                return
            if not bare.endswith("/messages"):
                self._counts["other"] += 1
                return
            self._counts["messages"] += 1
            if body.get("model"):
                self._models.add(body["model"])
            for field in self._fields:
                if field == "tools":
                    continue
                if field in body:
                    self._fields[field] += 1
            if body.get("tools"):
                self._fields["tools"] += 1
                for tool in body["tools"]:
                    if isinstance(tool, dict):
                        name = str(tool.get("name"))
                        self._tool_names[name] = self._tool_names.get(name, 0) + 1
            choice = body.get("tool_choice")
            if choice is not None:
                key = json.dumps(choice, sort_keys=True)
                self._tool_choice_values[key] = (
                    self._tool_choice_values.get(key, 0) + 1)

    def stats(self) -> Dict[str, Any]:
        """Everything the server saw. Safe to call while it is running."""
        with self._lock:
            out: Dict[str, Any] = dict(self._counts)
            out.update(self._fields)
            out["models"] = sorted(self._models)
            out["tool_choice_values"] = dict(self._tool_choice_values)
            out["tool_names"] = dict(self._tool_names)
            out["paths"] = dict(self._paths)
            return out

    def forced_tool_choices(self) -> Dict[str, int]:
        """Only the ones the current models reject: a named or `any` choice."""
        return {k: n for k, n in self.stats()["tool_choice_values"].items()
                if json.loads(k).get("type") in ("tool", "any")}

    # -- lifecycle ------------------------------------------------------
    def __enter__(self) -> "StubServer":
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)
