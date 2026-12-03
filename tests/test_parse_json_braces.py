"""Pins what core.utils.parse_json_from_text does with braces inside strings.

The extractor counts `{` and `}` without tracking string literals. These tests
record the CURRENT behaviour exactly, including the wrong results, so that when
the parser is fixed the change shows up here as an explicit diff. Do not read
the "wrong" expectations as desired behaviour. The parser sits on the arms'
parse path, and a fix can flip run completion in arms without schema
enforcement, so it needs a deliberate decision.
"""
from core.utils import parse_json_from_text


def test_control_object_without_a_brace_in_a_string_parses():
    assert parse_json_from_text('{"a": "use brace", "b": 1}') == {"a": "use brace", "b": 1}


def test_balanced_braces_inside_a_string_happen_to_parse():
    assert parse_json_from_text('{"a": "use {x} here", "b": 1}') == {"a": "use {x} here", "b": 1}


def test_KNOWN_WEAKNESS_closing_brace_in_a_string_value_is_an_error():
    out = parse_json_from_text('{"a": "use } brace", "b": 1}')
    assert "Unterminated string" in out["error"]
    assert "a" not in out and "b" not in out


def test_KNOWN_WEAKNESS_closing_brace_in_a_nested_string_is_an_error():
    out = parse_json_from_text('{"o": {"k": ["fine", "bad } here"]}, "b": 1}')
    assert out["error"].startswith("JSON parsing error")
    assert "o" not in out


def test_KNOWN_WEAKNESS_opening_brace_in_a_string_falls_back_to_last_brace():
    # `{` never balances, so the extractor falls back to text.rfind("}"), which
    # happens to be the right end here. This works by accident.
    assert parse_json_from_text('{"a": "x { y", "b": 1}') == {"a": "x { y", "b": 1}


def test_KNOWN_WEAKNESS_trailing_prose_after_unbalanced_brace_is_swept_in():
    out = parse_json_from_text('{"a": "x { y"} and then }')
    assert "error" in out
