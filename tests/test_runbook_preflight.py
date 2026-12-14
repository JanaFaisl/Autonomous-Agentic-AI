"""The runbook tells an operator to read a header. This keeps the header real.

A procedure document is a promise about code. `RUNBOOK.md` step 0 says the
effective design budget is in the line the driver prints before spending, that
`core/constants.py` is not where to read it, and that
`EVAL_DESIGN_MAX_TOKENS` defaults to 16000. If any of those stops being true
the instruction does not fail loudly -- it quietly sends the next operator to
the wrong place, which is exactly what cost $4.50 on 14 Dec 2026, when the
constant said 32000 and the sweep ran at 16000.

So each claim the step makes is pinned against the code it describes. Offline
and free: the driver's source is read, never run.
"""
from __future__ import annotations

import inspect
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

RUNBOOK = (ROOT / "evaluation" / "RUNBOOK.md").read_text(encoding="utf-8")


class TestTheHeaderTheRunbookSendsYouTo:

    def test_the_driver_prints_the_design_budget_before_it_spends(self):
        """The whole of step 0 rests on this line existing."""
        from evaluation import crew_vs_direct as cvd

        source = inspect.getsource(cvd.main)
        header = re.search(r'print\(f"model\s+\{.*?\n?.*?flush=True\)', source,
                           re.S)
        assert header, "the driver no longer prints a model header"
        line = header.group(0)
        assert "DESIGN_MAX_TOKENS" in source.split("print(f\"model")[0][-400:] \
            or "_dsg" in line, "the header no longer carries the design budget"
        assert "on BOTH paths" in line, (
            "the header no longer says the budget applies to both arms, which "
            "is one of the four things the runbook says to read in it")

    def test_the_header_is_printed_before_any_run_starts(self):
        """A header after the first call is a receipt, not a check."""
        from evaluation import crew_vs_direct as cvd

        source = inspect.getsource(cvd.main)
        header_at = source.index('print(f"model')
        # The first thing that spends is the run loop's call into the runner.
        spend = [m.start() for m in re.finditer(r"run_(pipeline|baseline|one)",
                                                source)]
        assert spend, "cannot find where the driver starts spending"
        assert header_at < min(spend), (
            "the header is printed after the first run begins; step 0 tells "
            "the operator to read it before anything is spent")

    def test_the_runbook_quotes_a_header_the_driver_could_print(self):
        """Both ends of the quote: the runbook's text and the driver's template.

        Checking only the runbook's side let the driver drop the design budget
        from its own header without failing anything, which is the one thing
        step 0 cannot survive.
        """
        from evaluation import crew_vs_direct as cvd

        source = inspect.getsource(cvd.main)
        template = re.search(r'f"model\s+\{_EVAL_MODEL\}\s+\(\{_temp\}, '
                             r'max_tokens \{(\w+)\} and "\s*\n\s*'
                             r'f"\{(\w+)\} for design, on BOTH paths\)"',
                             source)
        assert template, (
            "the driver's header template changed shape; the runbook quotes "
            "it verbatim, so update both or step 0 sends people to a line "
            "that no longer says what it claims")
        default_var, design_var = template.groups()
        assert "dft" in default_var and "dsg" in design_var, template.groups()

        quoted = re.search(r"^model\s+(\S+)\s+\(.*max_tokens (\d+) and (\d+) "
                           r"for design, on BOTH paths\)", RUNBOOK, re.M)
        assert quoted, "the runbook's quoted header no longer matches the format"
        from core.constants import DEFAULT_MAX_TOKENS

        assert int(quoted.group(2)) == DEFAULT_MAX_TOKENS


class TestTheClaimsStepZeroMakesAboutTheCode:

    def test_the_budget_is_rebound_from_the_environment_at_import(self):
        import evaluation.interleaved_runner as ir

        source = inspect.getsource(ir)
        assert "EVAL_DESIGN_MAX_TOKENS" in source
        assert re.search(r"_constants\.DESIGN_MAX_TOKENS\s*=", source), (
            "the runbook says the harness rebinds the constant; it no longer "
            "does, so the constant may now be safe to read and step 0 is wrong")

    def test_the_default_is_sixteen_thousand(self):
        """The number that made the mistake cost money rather than nothing."""
        import evaluation.interleaved_runner as ir

        found = re.search(r'EVAL_DESIGN_MAX_TOKENS",\s*"(\d+)"',
                          inspect.getsource(ir))
        assert found, "the default is no longer a literal"
        assert int(found.group(1)) == 16000
        assert "default **16000**" in RUNBOOK

    def test_the_constant_and_the_effective_value_really_do_differ(self):
        """The trap itself, reproduced: import, then read, and they disagree.

        Run in a subprocess because the rebinding is a global side effect of
        importing the harness, and a test that caused it would change what
        every later test in the session sees.
        """
        env = dict(os.environ)
        env.pop("EVAL_DESIGN_MAX_TOKENS", None)
        probe = subprocess.run(
            [sys.executable, "-c",
             "import core.constants as k; before = k.DESIGN_MAX_TOKENS;"
             " import evaluation.interleaved_runner;"
             " print(before, k.DESIGN_MAX_TOKENS)"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
        assert probe.returncode == 0, probe.stderr[-500:]
        before, after = probe.stdout.strip().split()[-2:]
        assert before != after, (
            "the constant and the effective value now agree, so step 0's "
            "warning is stale -- rewrite it rather than deleting it")
        assert int(after) == 16000

    def test_the_runbook_names_the_file_not_to_read_it_from(self):
        assert "core/constants.py" in RUNBOOK
        assert "core/constants.DESIGN_MAX_TOKENS" in RUNBOOK


class TestThePostSweepCheck:
    """The runbook's snippet reads two fields; stored runs must carry them."""

    def test_usage_json_carries_stop_reasons_and_the_peak(self):
        import json

        sampled = sorted((ROOT / "evaluation" / "runs_postfix_32k")
                         .rglob("usage.json"))
        assert sampled, "the sweep the runbook cites is missing"
        for u in sampled:
            j = json.loads(u.read_text())
            assert "stop_reasons" in j, u
            assert "max_output_tokens" in j, u

    def test_the_cited_sweep_really_had_no_truncation(self):
        """The runbook quotes "zero stops in 986 calls" as the worked example."""
        import json

        stops = calls = 0
        peaks = []
        for u in sorted((ROOT / "evaluation" / "runs_postfix_32k")
                        .rglob("usage.json")):
            j = json.loads(u.read_text())
            stops += j.get("stop_reasons", {}).get("max_tokens", 0)
            calls += j.get("calls", 0)
            peaks.append(j.get("max_output_tokens", 0))
        assert stops == 0, f"{stops} truncating stops in the cited sweep"
        assert calls == 986, calls
        assert max(peaks) == 18919, peaks
        assert sum(p > 16000 for p in peaks) == 4, (
            "four of six runs clearing the old cap is the runbook's point")
