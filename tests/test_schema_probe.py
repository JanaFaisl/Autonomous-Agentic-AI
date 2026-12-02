"""Tests for the structured-output schema probe.

The probe answers one question — will the API accept this pipeline's schemas
for structured output — and it has to answer it the same way the refusal
message counted, which is through the whole schema tree rather than at the top
level. The Design model has ten properties at the top and forty once its
components are walked into; counting the top level would have reported it safe.
"""
from evaluation.schema_probe import OPTIONAL_LIMIT, UNION_LIMIT, models, shape


class TestCounting:

    def test_nested_properties_are_counted(self):
        """Top-level counting is what would have missed the real problem."""
        schema = {
            "type": "object",
            "required": ["a"],
            "properties": {
                "a": {"type": "string"},
                "b": {"type": "string"},                      # optional
                "c": {"type": "object",
                      "required": [],
                      "properties": {"d": {"type": "string"},  # optional
                                     "e": {"type": "string"}}},  # optional
            },
        }
        assert shape(schema) == {"optional": 4, "unions": 0}

    def test_a_union_is_counted_wherever_it_sits(self):
        schema = {"type": "object", "required": ["a"], "properties": {
            "a": {"anyOf": [{"type": "string"}, {"type": "null"}]},
            "b": {"type": "array", "items": {
                "type": "object", "required": [],
                "properties": {"c": {"oneOf": [{"type": "string"},
                                               {"type": "integer"}]}}}},
        }}
        got = shape(schema)
        assert got["unions"] == 2
        assert got["optional"] == 2        # b, and c inside the array's items

    def test_an_empty_or_odd_schema_does_not_raise(self):
        assert shape({}) == {"optional": 0, "unions": 0}
        assert shape({"properties": "not a dict"}) == {"optional": 0, "unions": 0}
        assert shape({"properties": {}, "required": None}) == \
            {"optional": 0, "unions": 0}


class TestTheRealSchemas:

    def test_all_six_artifact_models_are_found(self):
        labels = [label for label, _ in models()]
        assert labels == ["requirements", "database_schema", "design",
                          "cycle_plan", "quality_report", "support_package"]

    def test_the_design_schema_is_the_one_over_the_limit(self):
        """Recorded because it decides whether the NOCREW arm can run.

        If a later change brings Design back under both limits, this test
        fails and should be updated — that is the point: the number is not
        allowed to drift unnoticed in either direction.
        """
        from core.direct_mode import schema_of
        over = []
        for label, model in models():
            counts = shape(schema_of(model))
            if counts["optional"] >= OPTIONAL_LIMIT or counts["unions"] >= UNION_LIMIT:
                over.append(label)
        assert over == ["design"], f"schemas over the named limits: {over}"

    def test_the_limits_are_the_ones_the_api_named(self):
        """Pinned so a drift has to be noticed and dated, not absorbed.

        The optional limit was 36 when an earlier refusal named it. Asked
        again on claude-sonnet-5-5 against /v1/messages on 2 Dec 2026, the
        refusal said 24:

            "Schemas contains too many optional parameters (40), which would
             make grammar compilation inefficient. Reduce the number of
             optional parameters in your tool schemas (limit: 24)."

        `requirements` counts 22, so the margin is two. If this test fails,
        the API has moved again -- re-ask it with
        `--online` (which uses /v1/messages) and update both the number and
        the quote, rather than loosening the assertion.
        """
        assert (OPTIONAL_LIMIT, UNION_LIMIT) == (24, 29)

    def test_requirements_still_fits_with_a_margin_worth_watching(self):
        """Two properties of headroom on the largest schema still enforced."""
        from core.direct_mode import fits, schema_of, shape

        from evaluation.schema_probe import models

        found = dict(models())
        counts = shape(schema_of(found["requirements"]))
        assert fits(schema_of(found["requirements"]))
        assert OPTIONAL_LIMIT - counts["optional"] == 2, (
            "the margin on `requirements` changed; one more optional property "
            "and the arm silently stops enforcing it")


class TestUnaskedIsNotRefused:
    """A probe that could not ask must not report a verdict.

    The first version returned False for "no API key" and counted it as a
    schema at risk, so every schema appeared on the at-risk list for a reason
    that had nothing to do with any schema. Three outcomes, not two.
    """

    def _reply(self, status, message):
        class _R:
            status_code = status
            text = message

            @staticmethod
            def json():
                return {"error": {"message": message}}
        return _R()

    def test_no_key_is_unasked(self, monkeypatch):
        from evaluation import schema_probe
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        ok, message = schema_probe.ask("m", {"type": "object"}, False)
        assert ok is None
        assert "not set" in message

    def test_an_empty_account_is_unasked(self, monkeypatch):
        """The account refuses before the schema is ever looked at."""
        from evaluation import schema_probe
        monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
        monkeypatch.setattr(
            "requests.post",
            lambda *a, **k: self._reply(
                400, "Your credit balance is too low to access the Anthropic API."))
        ok, message = schema_probe.ask("m", {"type": "object"}, False)
        assert ok is None
        assert "could not ask" in message

    def test_a_real_schema_refusal_is_a_refusal(self, monkeypatch):
        from evaluation import schema_probe
        monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
        monkeypatch.setattr(
            "requests.post",
            lambda *a, **k: self._reply(400, "too many optional parameters (36)"))
        ok, message = schema_probe.ask("m", {"type": "object"}, False)
        assert ok is False
        assert "too many optional" in message

    def test_acceptance_is_acceptance(self, monkeypatch):
        from evaluation import schema_probe
        monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
        monkeypatch.setattr("requests.post",
                            lambda *a, **k: self._reply(200, "{}"))
        ok, _ = schema_probe.ask("m", {"type": "object"}, False)
        assert ok is True

    def test_a_dead_network_is_unasked(self, monkeypatch):
        from evaluation import schema_probe

        def boom(*a, **k):
            raise OSError("no route to host")

        monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
        monkeypatch.setattr("requests.post", boom)
        ok, message = schema_probe.ask("m", {"type": "object"}, False)
        assert ok is None
        assert "could not reach" in message


def test_the_probe_works_end_to_end_against_a_stub():
    """Proves the instrument before anyone pays to run it.

    A stub on localhost answers the way the API does: it counts the schema
    the same way and refuses one over the limits with the same wording. The
    probe then has to report five acceptances and one refusal — which is the
    output the account will produce on the day it has credit.
    """
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from evaluation.schema_probe import OPTIONAL_LIMIT, ask, models, shape
    from core.direct_mode import schema_of

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            schema = (((body.get("output_config") or {}).get("format")
                       or {}).get("schema")) or {}
            counts = shape(schema)
            if counts["optional"] >= OPTIONAL_LIMIT:
                payload = {"error": {"message": "too many optional parameters "
                                                f"({counts['optional']})"}}
                code = 400
            else:
                payload, code = {"input_tokens": 12}, 200
            raw = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    import os
    saved = os.environ.get("ANTHROPIC_API_KEY")
    os.environ["ANTHROPIC_API_KEY"] = "stub-key"
    try:
        verdicts = {label: ask("claude-sonnet-5-5", schema_of(model), False, base)
                    for label, model in models()}
    finally:
        server.shutdown()
        if saved is None:
            os.environ.pop("ANTHROPIC_API_KEY", None)
        else:
            os.environ["ANTHROPIC_API_KEY"] = saved

    accepted = [k for k, (ok, _) in verdicts.items() if ok is True]
    refused = {k: msg for k, (ok, msg) in verdicts.items() if ok is False}
    assert sorted(refused) == ["design"]
    assert "too many optional parameters" in refused["design"]
    assert len(accepted) == 5
