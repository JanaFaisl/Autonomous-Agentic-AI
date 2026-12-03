"""A run must record the token budget it actually sent.

`core/constants.DESIGN_MAX_TOKENS` is 32000, but `evaluation/interleaved_runner`
overrides it to `EVAL_DESIGN_MAX_TOKENS` (default 16000) when imported, and
`evaluation/crew_vs_direct` imports that module for its run functions. So every
sweep runs design at 16000 while the constant reads 32000 -- which is fine, and
documented, as long as three things hold: both paths send the same value, the
value a run records is the value it sent, and the override still applies in the
import order a real run uses.

This was not hypothetical. Reading 32000 from `core/constants.py` led to a
pre-flight that stated the wrong budget, and a stored run was called a
provenance defect for recording the truth. The harness prints the effective
value before it spends anything; these tests make the invariant checkable
without reading output.

Each test runs in a subprocess, because the override is an import-time side
effect and cannot be undone inside a live interpreter.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _probe(code: str, env_extra: dict | None = None) -> dict:
    env = dict(os.environ)
    env.pop("EVAL_DESIGN_MAX_TOKENS", None)
    env["PYTHONPATH"] = ROOT
    env.update(env_extra or {})
    out = subprocess.run([sys.executable, "-c", code], capture_output=True,
                         text=True, cwd=ROOT, env=env)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


PROBE = """
import json
import evaluation.crew_vs_direct          # the harness every sweep runs through
import core.constants as c
import agents.design_agent as da          # imported lazily inside run functions
print(json.dumps({
    "constant": c.DESIGN_MAX_TOKENS,
    "direct_design": c.direct_call_kwargs("design")["max_tokens"],
    "direct_other": c.direct_call_kwargs("requirements")["max_tokens"],
    "design_agent_bound": getattr(da, "DESIGN_MAX_TOKENS", None),
}))
"""


def test_the_harness_import_sets_the_evaluation_budget():
    """Pinned because other code depends on this import side effect."""
    assert _probe(PROBE)["constant"] == 16000


def test_both_paths_send_the_same_design_budget():
    """The arms differ by the framework, never by what they put on the wire."""
    r = _probe(PROBE)
    assert r["direct_design"] == r["constant"]
    assert r["design_agent_bound"] == r["constant"], (
        "agents.design_agent binds DESIGN_MAX_TOKENS at import; if it is ever "
        "imported before the override, the crew path and the direct path would "
        "send different budgets and the measured gap would be ours"
    )


def test_a_run_records_the_budget_it_sent():
    """`PipelineResult.save` reads the constant, so the record follows the wire."""
    code = """
import json, tempfile, pathlib
import evaluation.crew_vs_direct
import core.constants as c
from evaluation.pipeline_runner import PipelineResult
with tempfile.TemporaryDirectory() as tmp:
    r = PipelineResult(condition="X", project_id=1, domain="d",
                       complexity="Medium", user_input="x")
    out = r.save(pathlib.Path(tmp))
    m = json.loads((out / "metrics.json").read_text())
print(json.dumps({"recorded": m["design_max_tokens"],
                  "effective": c.DESIGN_MAX_TOKENS,
                  "sent": c.direct_call_kwargs("design")["max_tokens"]}))
"""
    r = _probe(code)
    assert r["recorded"] == r["effective"] == r["sent"]


def test_the_env_override_reaches_every_reader():
    """EVAL_DESIGN_MAX_TOKENS=32000 is how runs_sonnet55_d32 was taken."""
    r = _probe(PROBE, {"EVAL_DESIGN_MAX_TOKENS": "32000"})
    assert r["constant"] == 32000
    assert r["direct_design"] == 32000
    assert r["design_agent_bound"] == 32000
    assert r["direct_other"] == 16000, "only design takes the design budget"


def test_the_app_keeps_the_larger_budget_when_no_harness_is_imported():
    """The override belongs to the evaluation, not to the Streamlit app."""
    r = _probe("""
import json
import core.constants as c
print(json.dumps({"constant": c.DESIGN_MAX_TOKENS,
                  "direct_design": c.direct_call_kwargs("design")["max_tokens"]}))
""")
    assert r["constant"] == 32000
    assert r["direct_design"] == 32000


def test_a_run_records_which_code_produced_it():
    """The repair loop changed in 4c22db4, so runs either side of it are not
    one dataset -- and nothing in the record said which side a run was on."""
    r = _probe("""
import json, re, tempfile, pathlib
import evaluation.crew_vs_direct
from evaluation.pipeline_runner import PipelineResult
with tempfile.TemporaryDirectory() as tmp:
    res = PipelineResult(condition="X", project_id=1, domain="d",
                         complexity="Low", user_input="x")
    out = res.save(pathlib.Path(tmp))
    m = json.loads((out / "metrics.json").read_text())
print(json.dumps({"commit": m.get("git_commit"), "dirty": m.get("git_dirty")}))
""")
    assert isinstance(r["commit"], str) and len(r["commit"]) == 40, r["commit"]
    assert isinstance(r["dirty"], bool)
