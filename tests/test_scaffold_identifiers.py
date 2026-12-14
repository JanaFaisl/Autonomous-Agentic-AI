"""The generated frontend must compile: valid, unique identifiers and safe CSS.

These pin four defects a review reproduced in the exported scaffold. None was
visible in the app, because the Design tab's live preview sanitises colours and
`validate_scaffold` only ever ran `node --check` over `backend/*.js` -- so a
design that previewed correctly could ship a frontend that does not build.
"""
from __future__ import annotations

import re

import pytest

from core.utils import extract_hex
from utils.code_scaffold import build_scaffold_files
from utils.self_heal import validate_scaffold

SCHEMA = {"tables": [{"name": "users",
                      "columns": [{"name": "id", "type": "integer", "pk": True}]}]}


def _scaffold(screen_names, colors=None, project_name="Demo"):
    screens = [{"name": n, "purpose": "p", "key_components": []}
               for n in screen_names]
    design = {"screens": screens, "color_scheme": colors or {}}
    return build_scaffold_files({"project_name": project_name, "features": []},
                                design, SCHEMA)


def _page_imports(files):
    return re.findall(r'^\s*import\s+([A-Za-z0-9_$]+)\s+from\s+"\./pages/',
                      files["frontend/src/App.jsx"], re.MULTILINE)


def _routes(files):
    return re.findall(r'<Route path="([^"]*)"', files["frontend/src/App.jsx"])


# ---------------------------------------------------------------------------
# Identifiers
# ---------------------------------------------------------------------------

def test_a_screen_starting_with_a_digit_is_a_valid_identifier():
    """"2FA Setup" produced `import 2FASetup`, a syntax error."""
    files = _scaffold(["Home", "2FA Setup"])
    for name in _page_imports(files):
        assert re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", name), name


def test_screens_differing_only_in_case_get_distinct_components():
    """"login" and "Login" both became `Login`: two imports, one file."""
    files = _scaffold(["Home", "login", "Login"])
    names = _page_imports(files)
    assert len(names) == len(set(names)), names
    pages = [k for k in files if k.startswith("frontend/src/pages/")]
    assert len(pages) == 3, pages


def test_no_page_is_called_app():
    """App.jsx defines `App`; a page of that name imported over it."""
    files = _scaffold(["Home", "App"])
    assert "App" not in _page_imports(files)


def test_every_imported_page_file_is_generated():
    files = _scaffold(["Home", "login", "Login", "App", "2FA Setup"])
    for name in _page_imports(files):
        assert f"frontend/src/pages/{name}.jsx" in files, name


def test_routes_are_unique_and_the_first_screen_is_the_root():
    files = _scaffold(["Home", "login", "Login"])
    routes = _routes(files)
    assert routes[0] == "/"
    assert len(routes) == len(set(routes)), routes


def test_a_screen_with_no_ascii_letters_still_gets_a_component():
    """Arabic screen names fall back to Screen<N> rather than an empty name."""
    files = _scaffold(["الرئيسية", "تسجيل الدخول"])
    names = _page_imports(files)
    assert len(names) == 2
    for name in names:
        assert re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", name), name


# ---------------------------------------------------------------------------
# Colours and markup
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw,expected", [
    ("#4A90E2 (blue)", "#4A90E2"),
    ("#abc", "#aabbcc"),          # expanded: callers append a 2-digit alpha
    ("coral", "FALLBACK"),
    ("red; } body{display:none", "FALLBACK"),
    ("", "FALLBACK"),
    (None, "FALLBACK"),
])
def test_extract_hex_only_returns_a_css_safe_colour(raw, expected):
    assert extract_hex(raw, "FALLBACK") == expected


def test_generated_css_never_carries_a_free_text_colour():
    files = _scaffold(["Home"], colors={
        "primary": "#4A90E2 (blue)", "secondary": "coral",
        "background": "red; } body{display:none"})
    css = files["frontend/src/index.css"]
    assert "(blue)" not in css
    assert "display:none" not in css
    assert "coraldd" not in css
    # A hex plus the appended alpha must be 8 digits, never 5.
    for value in re.findall(r"#[A-Fa-f0-9]+", css):
        assert len(value) in (4, 7, 9), value


def test_the_document_title_is_escaped():
    files = _scaffold(["Home"], project_name='A <script>alert(1)</script>')
    html = files["frontend/index.html"]
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


# ---------------------------------------------------------------------------
# The validator that never looked at the frontend
# ---------------------------------------------------------------------------

def test_validate_scaffold_passes_a_scaffold_built_from_hostile_names():
    files = _scaffold(["Home", "2FA Setup", "login", "Login", "App"])
    assert validate_scaffold(files) == []


def test_validate_scaffold_catches_each_frontend_defect():
    """Without this the fixes above could regress silently: node --check only
    ever saw backend/*.js, so no frontend file was validated at all."""
    bad = {
        "frontend/src/App.jsx": (
            'import 2FASetup from "./pages/2FASetup.jsx";\n'
            'import Login from "./pages/Login.jsx";\n'
            'import Login from "./pages/Login.jsx";\n'
            'import App from "./pages/App.jsx";\n'
            'import Missing from "./pages/Missing.jsx";\n'
        ),
        "frontend/src/pages/2FASetup.jsx": "x",
        "frontend/src/pages/Login.jsx": "x",
        "frontend/src/pages/App.jsx": "x",
    }
    checks = {p["check"] for p in validate_scaffold(bad)}
    assert "page imports are valid identifiers" in checks
    assert "page imports are unique" in checks
    assert "no page is named App" in checks
    assert "every imported page exists" in checks


def test_a_node_check_that_cannot_run_is_reported_not_raised(monkeypatch):
    """`subprocess.run(..., timeout=20)` raised TimeoutExpired straight into
    the Streamlit handler."""
    import subprocess

    import utils.self_heal as sh

    monkeypatch.setattr(sh.shutil, "which", lambda _name: "/usr/bin/node")

    def boom(*_a, **_k):
        raise subprocess.TimeoutExpired(cmd="node --check", timeout=20)

    monkeypatch.setattr(sh.subprocess, "run", boom)
    problems = sh.validate_scaffold({"backend/server.js": "const x = 1;"})
    assert any(p["check"].endswith("could be checked") for p in problems)
