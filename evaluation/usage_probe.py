"""Token accounting for both execution paths, patched at the HTTP layer.

Why this exists
---------------
Neither path reports its own token usage to the harness. The orchestrated path
hands the call to CrewAI, which keeps the accounting inside the framework; the
direct fallback reads the text out of the reply and discards the rest, ``usage``
included. The paper therefore has a token figure for the unified crew and the
single prompt, and none at all for the federated pipeline -- which is the one
condition a cost comparison most needs.

Both paths ultimately send one HTTPS request per model call to
api.anthropic.com, and every reply carries ``usage``. A probe at the transport
layer therefore counts tokens for whichever path a run takes, and -- unlike a
per-agent counter -- cannot miss a call site that forgot to report.

``requests`` covers the direct fallback (the six agents call
``requests.post``); ``httpx`` covers the Anthropic SDK that CrewAI drives.
Patching is idempotent. Replies are inspected, never altered, and every
inspection is wrapped, so a streamed or non-JSON reply is skipped rather than
consumed.

Usage::

    from evaluation.usage_probe import install, reset, snapshot
    install()
    reset()
    ...                      # run one condition
    usage = snapshot()       # {"calls": 6, "input_tokens": ..., ...}
"""
from __future__ import annotations

from typing import Any, Dict

_FIELDS = (
    "calls",
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)

_TOTALS: Dict[str, int] = {f: 0 for f in _FIELDS}
_INSTALLED = False


def reset() -> None:
    """Zero the counters. Call immediately before the run being measured."""
    for f in _FIELDS:
        _TOTALS[f] = 0


def snapshot() -> Dict[str, int]:
    """Counters since the last ``reset()``, plus a derived total.

    ``total_tokens`` counts cached input as well. It has to: crewai 1.15.22
    turned on prompt caching, which moves input out of ``input_tokens`` and
    into ``cache_creation_input_tokens`` without changing what was sent. The
    first CREW run on the new version reported 3 727 input + 13 207 output =
    16 934, while 56 046 further input tokens sat in the cache field -- a
    4.3x undercount, and one that would have made the framework look four
    times cheaper than the arm it is compared against purely by accounting.
    Runs recorded before the upgrade have zeros in both cache fields, so this
    sum leaves their figures untouched.

    A caveat for the cost table: these are token counts, not prices. A cache
    write bills at 1.25x the base input rate and a cache read at 0.1x, so a
    run that reuses a cache is cheaper in money than this total suggests.
    """
    out = dict(_TOTALS)
    out["total_tokens"] = (out["input_tokens"] + out["output_tokens"]
                           + out["cache_creation_input_tokens"]
                           + out["cache_read_input_tokens"])
    return out


def _record(payload: Any) -> None:
    if not isinstance(payload, dict):
        return
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return
    # Anthropic names them input/output; the OpenAI-shaped wrappers some
    # frameworks interpose name them prompt/completion. Accept both.
    inp = usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0
    out = usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0
    if not isinstance(inp, int) or not isinstance(out, int) or not (inp or out):
        return
    _TOTALS["calls"] += 1
    _TOTALS["input_tokens"] += inp
    _TOTALS["output_tokens"] += out
    for key in ("cache_creation_input_tokens", "cache_read_input_tokens"):
        value = usage.get(key)
        if isinstance(value, int):
            _TOTALS[key] += value


def _inspect(response: Any) -> None:
    try:
        _record(response.json())
    except Exception:
        # Streamed, empty, or non-JSON reply: nothing to count, and nothing
        # read, so the caller sees the response exactly as the library made it.
        pass


def install() -> bool:
    """Patch the two transports. Returns True if anything was patched."""
    global _INSTALLED
    if _INSTALLED:
        return True

    patched = False

    try:
        import requests

        _orig_post = requests.post

        def post(*args: Any, **kwargs: Any):
            response = _orig_post(*args, **kwargs)
            _inspect(response)
            return response

        requests.post = post  # type: ignore[assignment]
        patched = True
    except Exception:
        pass

    try:
        import httpx

        _orig_send = httpx.Client.send

        def send(self: Any, *args: Any, **kwargs: Any):
            response = _orig_send(self, *args, **kwargs)
            # stream=True leaves the body unread; _inspect declines it.
            if not kwargs.get("stream"):
                _inspect(response)
            return response

        httpx.Client.send = send  # type: ignore[assignment]
        patched = True
    except Exception:
        pass

    _INSTALLED = patched
    return patched
