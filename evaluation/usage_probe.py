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
    "count_tokens_calls",
)

_TOTALS: Dict[str, int] = {f: 0 for f in _FIELDS}
# Calls per host. The study holds the model fixed, but nothing in a stored run
# used to prove which vendor served it: metrics.json records our own constant,
# and the token fields below accept `prompt_tokens`, so an OpenAI reply would
# have been counted as if it were Anthropic's. That is not hypothetical --
# CrewAI builds an Agent with no `llm` as gpt-4.1-mini, and its planner
# defaults to gpt-5.4-mini, both regardless of which API key is present. This
# makes the claim checkable instead of assumed.
_HOSTS: Dict[str, int] = {}
# Why each reply ended, counted. A run that loses an artifact to a truncated
# JSON document cannot otherwise say so: `max_tokens` means the budget cut the
# answer off and raising it is the fix, while `end_turn` means the model
# thought it had finished and the budget is not the problem at all. One
# CREWAI run lost its design artifact to a document cut at 36,267 characters
# and nothing in the stored run could tell those two apart.
_STOPS: Dict[str, int] = {}
# The largest single reply's output, so the margin against the cap is visible
# without re-deriving it from the artifact's size.
_PEAK_OUTPUT = {"tokens": 0}
_INSTALLED = False


def reset() -> None:
    """Zero the counters. Call immediately before the run being measured."""
    for f in _FIELDS:
        _TOTALS[f] = 0
    _HOSTS.clear()
    _STOPS.clear()
    _PEAK_OUTPUT["tokens"] = 0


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

    ``count_tokens_calls`` is not part of ``calls`` and adds no tokens. It
    counts requests to ``/v1/messages/count_tokens``, which Anthropic does not
    bill. They appear only on the crew arms, and only from crewai 1.15.47:
    ``respect_context_window`` defaults to True, so before every model call
    the framework runs a preflight context-window check, and from 1.15.47 the
    Anthropic provider answers that check by asking the API instead of
    estimating four characters per token locally, as 1.15.22 did. The money is
    unchanged and the token totals are unchanged; the wall clock is not, which
    is why this is recorded rather than ignored. On CREW_FULL there is a
    second source: every tool result is measured the same way.
    """
    out: Dict[str, Any] = dict(_TOTALS)
    out["total_tokens"] = (out["input_tokens"] + out["output_tokens"]
                           + out["cache_creation_input_tokens"]
                           + out["cache_read_input_tokens"])
    # Which hosts actually served this run. Anything other than
    # api.anthropic.com means the model was not held fixed, whatever the
    # configuration said.
    out["hosts"] = dict(sorted(_HOSTS.items()))
    # `stop_reasons` is per reply, so it sums to `calls`. A non-zero
    # `max_tokens` entry is a cut answer, which is what turns "the artifact
    # would not parse" from a symptom into a cause.
    out["stop_reasons"] = dict(sorted(_STOPS.items()))
    out["max_output_tokens"] = _PEAK_OUTPUT["tokens"]
    return out


def _record(payload: Any) -> None:
    if not isinstance(payload, dict):
        return
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        # A reply to /v1/messages/count_tokens: `{"input_tokens": N}`, with no
        # `usage` wrapper and no `content`. It is a billed-at-zero request, so
        # it belongs in neither the token totals nor `calls` -- but it is a
        # real round trip to the vendor, and crewai 1.15.47 makes one before
        # every model call (see `count_tokens_calls` in snapshot()). Counting
        # it separately keeps `calls` meaning what it has always meant while
        # making the framework's new overhead visible instead of leaving it to
        # hide inside wall clock.
        if (isinstance(payload.get("input_tokens"), int)
                and "content" not in payload):
            _TOTALS["count_tokens_calls"] += 1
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
    # A reply with no `stop_reason` is counted under a name of its own
    # rather than dropped: the field is always present on a real message, so
    # its absence is itself worth seeing.
    reason = payload.get("stop_reason") or "(absent)"
    _STOPS[str(reason)] = _STOPS.get(str(reason), 0) + 1
    if out > _PEAK_OUTPUT["tokens"]:
        _PEAK_OUTPUT["tokens"] = out
    for key in ("cache_creation_input_tokens", "cache_read_input_tokens"):
        value = usage.get(key)
        if isinstance(value, int):
            _TOTALS[key] += value


def _host_of(response: Any) -> str:
    """The host that served a reply, for either transport. Never raises."""
    try:
        url = getattr(response, "url", None)
        host = getattr(url, "host", None)       # httpx.URL
        if host:
            return str(host)
        from urllib.parse import urlparse        # requests gives a plain str
        return urlparse(str(url)).hostname or "unknown"
    except Exception:
        return "unknown"


def _inspect(response: Any) -> None:
    try:
        payload = response.json()
        if isinstance(payload, dict) and isinstance(payload.get("usage"), dict):
            host = _host_of(response)
            _HOSTS[host] = _HOSTS.get(host, 0) + 1
        _record(payload)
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

        # And the async transport. No arm is known to use it -- a stubbed
        # CREWAI run matched the server's count exactly, 54 to 54, with only
        # the sync client patched -- but the cost of being wrong is silent
        # and one-directional: a model call on the async client would be
        # missing from every token figure, with nothing in the output to say
        # so. `hosts` would not catch it either, since it is filled from the
        # same inspection.
        _orig_asend = httpx.AsyncClient.send

        async def asend(self: Any, *args: Any, **kwargs: Any):
            response = await _orig_asend(self, *args, **kwargs)
            if not kwargs.get("stream"):
                _inspect(response)
            return response

        httpx.AsyncClient.send = asend  # type: ignore[assignment]
        patched = True
    except Exception:
        pass

    _INSTALLED = patched
    return patched
