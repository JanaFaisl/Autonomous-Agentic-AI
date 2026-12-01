"""Tests for pricing and for the probe that attributes a reply to a session.

The money arithmetic is checked against hand-computed figures rather than
against the code's own formula, so a transposed rate or a misplaced factor of
a thousand fails here instead of appearing in the console as a plausible
number.
"""
import pytest

from core.usage_meter import (PRICES, PRICES_READ_ON, PUBLISHED_CACHE_READ,
                              cost_of, price_of, summarise)
from ui.owner_history import money, thousands


def _row(model, **counts):
    row = {"model": model, "calls": 1, "input_tokens": 0, "output_tokens": 0,
           "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    row.update(counts)
    return row


class TestPrices:

    def test_a_known_model_is_priced(self):
        assert price_of("claude-opus-5-5") == (4.00, 20.00, 5.00, 0.20)
        assert price_of("claude-sonnet-5-5") == (2.00, 10.00, 2.50, 0.10)

    def test_a_dated_id_resolves_to_its_family(self):
        """The API echoes back whatever id was sent, suffix and all."""
        assert price_of("claude-opus-5-5-20260401") == price_of("claude-opus-5-5")

    def test_an_unknown_model_is_unknown_not_guessed(self):
        assert price_of("gpt-3.5-turbo") is None
        assert price_of("") is None
        assert price_of("claude-something-new") is None
        assert cost_of(_row("gpt-3.5-turbo", input_tokens=10_000_000)) is None

    def test_a_prefix_that_is_not_a_family_does_not_match(self):
        """"claude-opus-5" must not swallow "claude-opus-5-5"'s traffic."""
        assert price_of("claude-opus-5") == (5.00, 25.00, 6.25, 0.50)
        assert price_of("claude-opus-5-5") != price_of("claude-opus-5")

    def test_every_rate_card_entry_is_ordered_sanely(self):
        for model, (inp, out, write, read) in PRICES.items():
            assert out > inp, model          # output always costs more
            assert write > inp, model        # a cache write carries a premium
            assert read < inp, model         # a cache read is the discount
            assert read > 0, model

    def test_the_card_says_when_it_was_read(self):
        assert PRICES_READ_ON == "2026-12-01"

    def test_the_models_this_app_calls_have_published_cache_rates(self):
        """Their cache-read rate is quoted, not derived from the old rule.

        `.env` sets DEFAULT_MODEL to Opus 5.5 and the design, database and
        quality agents to Sonnet 5.5, so these two carry every bill the
        console shows; the rest of the card is there for stored history.
        """
        assert "claude-opus-5-5" in PUBLISHED_CACHE_READ
        assert "claude-sonnet-5-5" in PUBLISHED_CACHE_READ
        for model in PUBLISHED_CACHE_READ:
            assert model in PRICES


class TestCost:

    def test_one_million_in_and_out(self):
        assert cost_of(_row("claude-sonnet-5-5",
                            input_tokens=1_000_000,
                            output_tokens=1_000_000)) == pytest.approx(12.00)

    def test_a_realistic_session(self):
        """500k in + 100k out on Opus 5.5: 500k*$4/M + 100k*$20/M = $4.00."""
        assert cost_of(_row("claude-opus-5-5",
                            input_tokens=500_000,
                            output_tokens=100_000)) == pytest.approx(4.00)

    def test_cached_input_is_priced_at_its_own_rate(self):
        """Not at the input rate, which is the whole point of caching.

        A million cache reads on Sonnet 5.5 costs $0.10, not $2.00 -- pricing
        them as ordinary input would overstate a cache-heavy session twentyfold.
        """
        assert cost_of(_row("claude-sonnet-5-5",
                            cache_read_input_tokens=1_000_000)) \
            == pytest.approx(0.10)
        assert cost_of(_row("claude-sonnet-5-5",
                            cache_creation_input_tokens=1_000_000)) \
            == pytest.approx(2.50)

    def test_nothing_spent_costs_nothing(self):
        assert cost_of(_row("claude-opus-5-5")) == 0.0


class TestSummarise:

    def test_several_models_add_up(self):
        got = summarise([
            _row("claude-opus-5-5", calls=2, input_tokens=1_000_000),
            _row("claude-sonnet-5-5", calls=3, output_tokens=1_000_000),
        ])
        assert got["calls"] == 5
        assert got["tokens"] == 2_000_000
        assert got["cost_usd"] == pytest.approx(4.00 + 10.00)
        assert got["models"] == ["claude-opus-5-5", "claude-sonnet-5-5"]
        assert got["unpriced_models"] == []

    def test_an_unpriced_model_is_named_not_silently_dropped(self):
        got = summarise([
            _row("claude-opus-5-5", input_tokens=1_000_000),
            _row("gpt-3.5-turbo", input_tokens=9_000_000),
        ])
        assert got["cost_usd"] == pytest.approx(4.00)   # the priced part only
        assert got["tokens"] == 10_000_000              # but all the tokens
        assert got["unpriced_models"] == ["gpt-3.5-turbo"]

    def test_nothing_priceable_means_no_total_rather_than_zero(self):
        got = summarise([_row("gpt-3.5-turbo", input_tokens=1_000_000)])
        assert got["cost_usd"] is None

    def test_no_calls_at_all(self):
        got = summarise([])
        assert got == {"calls": 0, "tokens": 0, "cost_usd": None,
                       "unpriced_models": [], "models": []}

    def test_cached_input_counts_as_tokens_given_to_the_model(self):
        got = summarise([_row("claude-opus-5-5",
                              cache_read_input_tokens=1_000_000)])
        assert got["tokens"] == 1_000_000


class TestDisplay:

    def test_never_measured_shows_a_dash_not_a_zero(self):
        assert money(None) == "—"
        assert thousands(None) == "—"
        assert thousands(0) == "—"

    def test_a_fraction_of_a_cent_is_still_shown(self):
        """One chat turn costs well under a cent; rounding hides it."""
        assert money(0.0032) == "$0.0032"
        assert money(0.0) == "$0.00"

    def test_larger_amounts_read_as_money(self):
        assert money(12.5) == "$12.50"
        assert money(1234.5) == "$1,234.50"
        assert thousands(1234567) == "1,234,567"


class TestTheProbe:
    """What the HTTP patch does with a reply, without touching a database."""

    @pytest.fixture(autouse=True)
    def _recorded(self, monkeypatch):
        import core.usage_meter as meter
        import db.db_service as db_mod
        seen = []
        monkeypatch.setattr(db_mod, "record_usage",
                            lambda sid, model, usage: seen.append(
                                (sid, model, dict(usage))) or True)
        # Restored after each test, so a provider set here cannot follow the
        # probe into another test's run.
        monkeypatch.setattr(meter, "_SESSION_OF", None, raising=False)
        return seen

    def _reply(self, payload):
        class _R:
            def json(self_inner):
                if isinstance(payload, Exception):
                    raise payload
                return payload
        return _R()

    def test_a_reply_with_usage_is_billed_to_the_current_session(self, _recorded):
        import core.usage_meter as meter
        meter._SESSION_OF = lambda: "session_42"
        meter._inspect(self._reply({"model": "claude-opus-5-5",
                                    "usage": {"input_tokens": 9}}))
        assert _recorded == [("session_42", "claude-opus-5-5",
                              {"input_tokens": 9})]

    def test_a_reply_without_usage_is_not_a_model_call(self, _recorded):
        import core.usage_meter as meter
        meter._SESSION_OF = lambda: "session_42"
        meter._inspect(self._reply({"ok": True}))
        meter._inspect(self._reply({"usage": "not a dict"}))
        assert _recorded == []

    def test_a_streamed_or_broken_reply_is_skipped_not_raised(self, _recorded):
        import core.usage_meter as meter
        meter._SESSION_OF = lambda: "session_42"
        meter._inspect(self._reply(ValueError("no json here")))
        assert _recorded == []

    def test_with_no_session_nothing_is_attributed(self, _recorded):
        """Better an uncounted call than one billed to the wrong visitor."""
        import core.usage_meter as meter
        meter._SESSION_OF = lambda: ""
        meter._inspect(self._reply({"model": "m", "usage": {"input_tokens": 9}}))
        meter._SESSION_OF = None
        meter._inspect(self._reply({"model": "m", "usage": {"input_tokens": 9}}))
        assert _recorded == []

    def test_a_reply_that_names_no_model_is_still_counted(self, _recorded):
        """The tokens were spent either way; the cost is what goes unknown."""
        import core.usage_meter as meter
        meter._SESSION_OF = lambda: "s"
        meter._inspect(self._reply({"usage": {"input_tokens": 9}}))
        assert _recorded == [("s", "unknown", {"input_tokens": 9})]


class TestTheProbeOnRealHTTP:
    """The patch fires on a real request, over both transports.

    The unit tests above feed `_inspect` a stub reply, which proves the
    accounting but not that the patch is in the path a library actually
    takes. The six agents go out through `requests.post`; the chat agent
    goes through the Anthropic SDK, which rides on httpx -- and the SDK
    calls `httpx.Client.send` with `stream=` as a keyword computed from the
    request, so the guard that skips streamed bodies is exactly the code
    that could silently skip every SDK call instead.

    A stub server on localhost answers with a Messages-shaped reply, so no
    API key and no credit are involved.
    """

    @pytest.fixture
    def stub(self):
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer

        reply = {
            "id": "msg_stub", "type": "message", "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": "hi"}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 1234, "output_tokens": 56,
                      "cache_creation_input_tokens": 0,
                      "cache_read_input_tokens": 789},
        }

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_address[1]}"
        server.shutdown()

    @pytest.fixture
    def metered(self, monkeypatch):
        """Install the probe, and put both transports back afterwards."""
        import httpx
        import requests

        import core.usage_meter as meter
        import db.db_service as db_mod

        seen = []
        monkeypatch.setattr(db_mod, "record_usage",
                            lambda sid, model, usage: seen.append(
                                (sid, model, dict(usage))) or True)
        monkeypatch.setattr(requests, "post", requests.post)
        monkeypatch.setattr(httpx.Client, "send", httpx.Client.send)
        monkeypatch.setattr(meter, "_INSTALLED", False, raising=False)
        monkeypatch.setattr(meter, "_SESSION_OF", None, raising=False)
        assert meter.install(lambda: "session_probe") is True
        return seen

    def test_a_requests_post_is_metered(self, stub, metered):
        import requests
        requests.post(f"{stub}/v1/messages", json={"x": 1}, timeout=5)
        assert metered == [("session_probe", "claude-opus-5-5",
                            {"input_tokens": 1234, "output_tokens": 56,
                             "cache_creation_input_tokens": 0,
                             "cache_read_input_tokens": 789})]

    def test_an_sdk_call_is_metered(self, stub, metered):
        import anthropic
        client = anthropic.Anthropic(api_key="not-a-real-key", base_url=stub)
        client.messages.create(model="claude-opus-5-5", max_tokens=16,
                               messages=[{"role": "user", "content": "hi"}])
        assert len(metered) == 1
        session_id, model, usage = metered[0]
        assert (session_id, model) == ("session_probe", "claude-opus-5-5")
        assert usage["input_tokens"] == 1234
        assert usage["cache_read_input_tokens"] == 789

    def test_the_reply_reaches_the_caller_unchanged(self, stub, metered):
        """Metering reads the body; it must not consume or alter it."""
        import requests
        reply = requests.post(f"{stub}/v1/messages", json={}, timeout=5)
        assert reply.status_code == 200
        assert reply.json()["content"][0]["text"] == "hi"
