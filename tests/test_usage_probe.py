"""Tests for the HTTP-layer token probe.

The probe is an instrument, not a treatment: nothing it reports changes what
a run sends. That is exactly why it was worth testing -- an instrument that
miscounts produces numbers that look right. Every figure the paper gives for
the federated pipeline comes from here, and the probe had no tests at all.

The replies below are the shapes api.anthropic.com actually returns: a
message carries `usage`; a reply to /v1/messages/count_tokens carries a bare
`input_tokens` and no `content`.
"""
from __future__ import annotations

import pytest

from evaluation import usage_probe


class FakeResponse:
    """Just enough of a response for the probe: `.json()` and `.url`."""

    def __init__(self, payload, url="https://api.anthropic.com/v1/messages",
                 raises=False):
        self._payload = payload
        self.url = url
        self._raises = raises

    def json(self):
        if self._raises:
            raise ValueError("not JSON")
        return self._payload


MESSAGE = {
    "id": "msg_1",
    "stop_reason": "end_turn",
    "content": [{"type": "text", "text": "hello"}],
    "usage": {
        "input_tokens": 100,
        "output_tokens": 20,
        "cache_creation_input_tokens": 7,
        "cache_read_input_tokens": 3,
    },
}

COUNT_TOKENS = {"input_tokens": 4321}


@pytest.fixture(autouse=True)
def clean():
    usage_probe.reset()
    yield
    usage_probe.reset()


def test_a_message_counts_one_call_and_its_tokens():
    usage_probe._inspect(FakeResponse(MESSAGE))
    snap = usage_probe.snapshot()
    assert snap["calls"] == 1
    assert snap["input_tokens"] == 100
    assert snap["output_tokens"] == 20
    assert snap["cache_creation_input_tokens"] == 7
    assert snap["cache_read_input_tokens"] == 3
    # The total has to include the cache fields or a cached run looks cheap.
    assert snap["total_tokens"] == 130


def test_count_tokens_is_counted_apart_and_adds_no_tokens():
    """The preflight crewai 1.15.47 runs before every model call.

    It is billed at zero and is not a model call, so it must not touch
    `calls` or any token field -- but it is a real round trip, so it must not
    vanish either.
    """
    usage_probe._inspect(FakeResponse(
        COUNT_TOKENS, url="https://api.anthropic.com/v1/messages/count_tokens"))
    snap = usage_probe.snapshot()
    assert snap["count_tokens_calls"] == 1
    assert snap["calls"] == 0
    assert snap["input_tokens"] == 0
    assert snap["total_tokens"] == 0
    # And it is not evidence about which vendor served the run, either way.
    assert snap["hosts"] == {}


def test_a_run_mixing_both_keeps_them_separate():
    for _ in range(3):
        usage_probe._inspect(FakeResponse(
            COUNT_TOKENS,
            url="https://api.anthropic.com/v1/messages/count_tokens"))
        usage_probe._inspect(FakeResponse(MESSAGE))
    snap = usage_probe.snapshot()
    assert snap["calls"] == 3
    assert snap["count_tokens_calls"] == 3
    assert snap["input_tokens"] == 300
    assert snap["hosts"] == {"api.anthropic.com": 3}


def test_openai_shaped_usage_is_still_counted_but_names_its_host():
    """The point of recording hosts: a non-Anthropic reply is visible.

    The token fields accept `prompt_tokens`, so without the host record such
    a reply would be counted as though the model had been held fixed.
    """
    usage_probe._inspect(FakeResponse(
        {"usage": {"prompt_tokens": 11, "completion_tokens": 2}},
        url="https://api.openai.com/v1/chat/completions"))
    snap = usage_probe.snapshot()
    assert snap["calls"] == 1
    assert snap["hosts"] == {"api.openai.com": 1}


def test_a_reply_with_zero_tokens_is_not_a_call():
    usage_probe._inspect(FakeResponse(
        {"usage": {"input_tokens": 0, "output_tokens": 0}}))
    assert usage_probe.snapshot()["calls"] == 0


@pytest.mark.parametrize("response", [
    FakeResponse(None, raises=True),            # streamed or non-JSON
    FakeResponse([1, 2, 3]),                    # JSON, but not an object
    FakeResponse({"error": {"type": "overloaded_error"}}),
    FakeResponse({"input_tokens": "4321"}),     # not an int
    FakeResponse({"input_tokens": 9, "content": []}),  # a message, not a count
])
def test_nothing_else_is_counted(response):
    usage_probe._inspect(response)
    snap = usage_probe.snapshot()
    assert snap["calls"] == 0
    assert snap["count_tokens_calls"] == 0
    assert snap["total_tokens"] == 0


def test_reset_zeroes_every_field_including_the_new_one():
    usage_probe._inspect(FakeResponse(MESSAGE))
    usage_probe._inspect(FakeResponse(
        COUNT_TOKENS,
        url="https://api.anthropic.com/v1/messages/count_tokens"))
    usage_probe.reset()
    snap = usage_probe.snapshot()
    assert snap["hosts"] == {}
    assert all(snap[f] == 0 for f in usage_probe._FIELDS)


def test_inspecting_never_raises_and_never_alters_the_reply():
    class Hostile:
        url = "https://api.anthropic.com/v1/messages"

        def json(self):
            raise RuntimeError("boom")

    hostile = Hostile()
    usage_probe._inspect(hostile)        # must not propagate
    assert usage_probe.snapshot()["calls"] == 0


def test_both_httpx_transports_are_patched():
    """A model call on the async client would be invisible, not wrong-looking.

    `install()` is global and idempotent, so this restores what it replaces
    rather than leaving the patch on for the rest of the session.
    """
    import httpx

    before_sync = httpx.Client.send
    before_async = httpx.AsyncClient.send
    try:
        usage_probe._INSTALLED = False
        assert usage_probe.install() is True
        assert httpx.Client.send is not before_sync
        assert httpx.AsyncClient.send is not before_async
    finally:
        httpx.Client.send = before_sync
        httpx.AsyncClient.send = before_async
        usage_probe._INSTALLED = False


class TestWhyARepliedEnded:
    """A truncated artifact has to name its own cause.

    One CREWAI run lost its design artifact to a JSON document cut at 36,267
    characters, and nothing in the stored run could say whether the budget
    cut it (`max_tokens`, so raise the budget) or the model thought it had
    finished (`end_turn`, so the budget is innocent). These are what make
    that answerable.
    """

    def test_each_reply_contributes_one_stop_reason(self):
        usage_probe._inspect(FakeResponse(MESSAGE))
        usage_probe._inspect(FakeResponse(
            {**MESSAGE, "stop_reason": "max_tokens"}))
        snap = usage_probe.snapshot()
        assert snap["stop_reasons"] == {"end_turn": 1, "max_tokens": 1}
        assert sum(snap["stop_reasons"].values()) == snap["calls"]

    def test_the_peak_reply_is_kept_not_the_last(self):
        usage_probe._inspect(FakeResponse(
            {**MESSAGE, "usage": {"input_tokens": 1, "output_tokens": 9000}}))
        usage_probe._inspect(FakeResponse(
            {**MESSAGE, "usage": {"input_tokens": 1, "output_tokens": 12}}))
        assert usage_probe.snapshot()["max_output_tokens"] == 9000

    def test_a_count_tokens_reply_contributes_none(self):
        usage_probe._inspect(FakeResponse(
            COUNT_TOKENS,
            url="https://api.anthropic.com/v1/messages/count_tokens"))
        snap = usage_probe.snapshot()
        assert snap["stop_reasons"] == {}
        assert snap["max_output_tokens"] == 0

    def test_a_reply_without_the_field_is_named_not_dropped(self):
        payload = {k: v for k, v in MESSAGE.items() if k != "stop_reason"}
        usage_probe._inspect(FakeResponse(payload))
        assert usage_probe.snapshot()["stop_reasons"] == {"(absent)": 1}

    def test_reset_clears_both(self):
        usage_probe._inspect(FakeResponse(MESSAGE))
        usage_probe.reset()
        snap = usage_probe.snapshot()
        assert snap["stop_reasons"] == {}
        assert snap["max_output_tokens"] == 0
