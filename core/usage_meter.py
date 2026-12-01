"""What a session spent, metered at the HTTP layer and priced at read time.

Why here and not at the call sites
----------------------------------
The six agents each build their own ``requests.post`` to the Messages API and
read the text out of the reply, discarding ``usage``. Adding a line to each
would work until the seventh call site forgot, and there are already nine --
two of them inside one agent, one in a utility nobody would think to check.
Every one of them sends an HTTPS request whose reply carries ``usage``, so a
probe on the transport counts them all and cannot be forgotten.

This is the same argument ``evaluation/usage_probe.py`` makes for the harness,
and deliberately not the same code: that probe is a measuring instrument for
the thesis, with stored observations behind it. This one writes per-session
rows for the owner console. Keeping them apart means a change made for the app
cannot move a number in the experiment.

Prices
------
Tokens are stored; money is computed when it is read. A rate card changes and
stored rows do not, so freezing a cost into a row would leave the console
showing yesterday's prices for ever. The table below is dated, and a model
missing from it yields no cost at all rather than a plausible guess -- a
confident wrong number is worse here than a blank.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# USD per million tokens: (input, output, cache write, cache read).
#
# Input and output are the published rates, read 2026-12-01. Cache writes are
# derived at 1.25x input, which is the documented rule and holds across the
# card. Cache reads are published per model for the three marked below, and
# the newer ones break the old 0.1x-of-input rule -- Sonnet 5.5 reads at $0.10
# against a $2.00 input rate, which is 0.05x. The unmarked rows therefore
# carry a cache read derived at 0.1x: an assumption, not a quotation. It is
# the smallest term in any bill here and the two models this app actually
# calls, Opus 5.5 and Sonnet 5.5, are both published -- but a session served
# by one of the others has a cache-read component that is an estimate, and
# saying so in the table is cheaper than discovering it later.
PRICES: Dict[str, Tuple[float, float, float, float]] = {
    "claude-opus-5-5":   (4.00, 20.00, 5.00, 0.20),     # read: published
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),     # read: published
    "claude-fable-5-2":  (8.00, 40.00, 10.00, 0.20),    # read: published
    "claude-opus-5":     (5.00, 25.00, 6.25, 0.50),
    "claude-opus-4-8":   (5.00, 25.00, 6.25, 0.50),
    "claude-opus-4-7":   (5.00, 25.00, 6.25, 0.50),
    "claude-opus-4-6":   (5.00, 25.00, 6.25, 0.50),
    "claude-sonnet-5":   (2.00, 10.00, 2.50, 0.20),
    "claude-sonnet-4-6": (3.00, 15.00, 3.75, 0.30),
    "claude-haiku-5-5":  (0.10, 0.50, 0.125, 0.01),
    "claude-haiku-4-5":  (1.00, 5.00, 1.25, 0.10),
    "claude-fable-5-1":  (10.00, 50.00, 12.50, 1.00),
    "claude-fable-5":    (10.00, 50.00, 12.50, 1.00),
}

# The models whose cache-read rate is quoted rather than derived.
PUBLISHED_CACHE_READ = ("claude-opus-5-5", "claude-sonnet-5-5",
                        "claude-fable-5-2")

PRICES_READ_ON = "2026-12-01"


def price_of(model: str) -> Optional[Tuple[float, float, float, float]]:
    """Rates for a model, or None when it is not on the card.

    Matched on the exact id first, then on the id with a dated suffix removed
    (``claude-opus-5-5-20260401``), since the API echoes back whatever string
    the caller sent. Anything else is unknown, and unknown stays unknown.
    """
    name = (model or "").strip()
    if name in PRICES:
        return PRICES[name]
    for known in PRICES:
        if name.startswith(known + "-"):
            return PRICES[known]
    return None


def cost_of(row: Dict[str, Any]) -> Optional[float]:
    """USD for one grouped row, or None when its model is not on the card."""
    rates = price_of(str(row.get("model") or ""))
    if rates is None:
        return None
    inp, outp, write, read = rates
    return (
        int(row.get("input_tokens") or 0) / 1e6 * inp
        + int(row.get("output_tokens") or 0) / 1e6 * outp
        + int(row.get("cache_creation_input_tokens") or 0) / 1e6 * write
        + int(row.get("cache_read_input_tokens") or 0) / 1e6 * read
    )


def summarise(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """One session's calls, totalled.

    ``cost_usd`` covers only the models on the card, and ``unpriced_models``
    names the rest, so a total is never quietly short. ``tokens`` counts cached
    input too: a cache read is tokens the model was given, and leaving them out
    would make a cache-heavy session look smaller than it was -- while the cost
    beside it already prices them at the cache rate.
    """
    tokens = 0
    calls = 0
    cost = 0.0
    priced = False
    unpriced: List[str] = []
    for row in rows or []:
        calls += int(row.get("calls") or 0)
        tokens += sum(int(row.get(f) or 0) for f in (
            "input_tokens", "output_tokens",
            "cache_creation_input_tokens", "cache_read_input_tokens"))
        one = cost_of(row)
        if one is None:
            name = str(row.get("model") or "?")
            if name not in unpriced:
                unpriced.append(name)
        else:
            cost += one
            priced = True
    return {
        "calls": calls,
        "tokens": tokens,
        "cost_usd": cost if priced else None,
        "unpriced_models": unpriced,
        "models": sorted({str(r.get("model") or "?") for r in rows or []}),
    }


# ---------------------------------------------------------------------------
# The probe
# ---------------------------------------------------------------------------

_INSTALLED = False
_SESSION_OF: Optional[Callable[[], str]] = None


def _attribute(payload: Any) -> None:
    """Write one reply's usage against the session that is being served."""
    if _SESSION_OF is None or not isinstance(payload, dict):
        return
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return
    try:
        session_id = _SESSION_OF() or ""
    except Exception:  # noqa: BLE001
        return
    if not session_id:
        return
    try:
        from db.db_service import record_usage
        record_usage(session_id, str(payload.get("model") or "unknown"), usage)
    except Exception:  # noqa: BLE001 -- never let accounting break a reply
        logger.debug("usage not recorded", exc_info=True)


def _inspect(response: Any) -> None:
    try:
        _attribute(response.json())
    except Exception:  # noqa: BLE001
        # Streamed, empty or non-JSON: nothing counted, nothing consumed, and
        # the caller sees the response exactly as its library made it.
        pass


def install(session_of: Callable[[], str]) -> bool:
    """Patch the transports once. ``session_of`` names the session to bill."""
    global _INSTALLED, _SESSION_OF
    _SESSION_OF = session_of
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
    except Exception:  # noqa: BLE001
        pass

    try:
        import httpx
        _orig_send = httpx.Client.send

        def send(self: Any, *args: Any, **kwargs: Any):
            response = _orig_send(self, *args, **kwargs)
            if not kwargs.get("stream"):
                _inspect(response)
            return response

        httpx.Client.send = send  # type: ignore[assignment]
        patched = True
    except Exception:  # noqa: BLE001
        pass

    _INSTALLED = patched
    return patched
