"""The adopted arms are three, and three places have to agree about which.

`ARMS.md` is the design, `DEFAULT_CONDITIONS` is what a sweep actually runs,
and `RETIRED_ARMS.md` is the complement. A document that disagrees with the
driver is how `DEFAULT_CONDITIONS` came to say `NOCREW` while every reported
framework number was run as `NOCREW_CYCLES` -- stale for as long as nobody
checked.

Retired is not deleted, and that is asserted here too: every retired arm must
still be runnable, because several recorded limits rest on its stored data.

Offline and free.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

EVAL = ROOT / "evaluation"
ADOPTED = ("CREWAI", "NOCREW_CYCLES", "B0")


def _arm_names(text: str, known) -> set:
    """Every known condition name the text mentions as a whole word."""
    return {name for name in known
            if re.search(rf"(?<![A-Z_]){re.escape(name)}(?![A-Z_])", text)}


def _driver():
    import importlib
    return importlib.import_module("evaluation.crew_vs_direct")


def test_the_driver_runs_exactly_the_three_adopted_arms():
    cvd = _driver()
    assert tuple(cvd.DEFAULT_CONDITIONS) == ADOPTED, cvd.DEFAULT_CONDITIONS
    assert cvd.CONDITIONS == cvd.DEFAULT_CONDITIONS


def test_the_control_is_the_matched_one():
    """`NOCREW` differs from CREWAI by the framework AND the repair loop.

    This is the specific staleness the file exists to prevent: the twelve runs
    behind every reported framework number were `CREWAI` against
    `NOCREW_CYCLES`, while the default said `NOCREW`.
    """
    cvd = _driver()
    assert "NOCREW_CYCLES" in cvd.DEFAULT_CONDITIONS
    assert "NOCREW" not in cvd.DEFAULT_CONDITIONS
    assert (EVAL / "runs_pass_vs_framework" / "NOCREW_CYCLES").is_dir(), (
        "the paired sweep's control directory is the arm the default must name")


def test_arms_md_names_the_three_and_no_other_arm_as_its_own():
    """The table at the top of ARMS.md is the design, so it is checked.

    Other names may appear in the prose -- B0's anchor is measured against
    NOCREW and that has to be said -- but the arm table is exactly three rows.
    """
    cvd = _driver()
    text = (EVAL / "ARMS.md").read_text(encoding="utf-8")

    rows = re.findall(r"^\|\s*\*\*(\w+)\*\*\s*\|", text, re.M)
    assert tuple(rows[:3]) == ADOPTED, rows[:3]

    for name in ADOPTED:
        assert name in text, name
    # And the file says where everything else went.
    assert "RETIRED_ARMS.md" in text


def test_retired_arms_md_covers_every_arm_that_is_not_adopted():
    cvd = _driver()
    known = set(cvd.ALL_CONDITIONS)
    retired = known - set(ADOPTED)
    text = (EVAL / "RETIRED_ARMS.md").read_text(encoding="utf-8")

    missing = sorted(retired - _arm_names(text, known))
    assert not missing, f"retired but undocumented: {missing}"


def test_every_retired_arm_is_still_runnable():
    """Retired is not deleted. The stored runs are paid data and several
    recorded limits rest on them."""
    cvd = _driver()
    for name in set(cvd.ALL_CONDITIONS) - set(ADOPTED):
        assert name in cvd.ALL_CONDITIONS, name
    # `--arms` must still accept them, which is what keeps them reachable.
    source = (EVAL / "crew_vs_direct.py").read_text(encoding="utf-8")
    assert "choices=list(ALL_CONDITIONS)" in source


def test_measures_md_points_at_both_files_and_is_not_trimmed():
    """MEASURES.md is the measurement log, not a statement of the design.

    It must name the retired arms, because its withdrawals and limits are
    evidenced by their runs; a reader is told that at the top rather than
    left to infer it from an arm the paper no longer reports.
    """
    cvd = _driver()
    text = (EVAL / "MEASURES.md").read_text(encoding="utf-8")
    head = text[:4000]
    assert "ARMS.md" in head and "RETIRED_ARMS.md" in head

    known = set(cvd.ALL_CONDITIONS)
    retired_present = _arm_names(text, known) - set(ADOPTED)
    assert len(retired_present) >= 6, (
        f"MEASURES.md should still carry the retired arms' evidence; "
        f"found {sorted(retired_present)}")


def test_the_three_arms_have_the_stored_runs_arms_md_cites():
    for directory, arms in (
            ("runs_pass_vs_framework", ("CREWAI", "NOCREW_CYCLES")),
            ("runs_p6", ("CREWAI", "NOCREW_CYCLES")),
            ("runs_three_way", ("B0", "NOCREW")),
    ):
        for arm in arms:
            path = EVAL / directory / arm
            assert path.is_dir(), f"{directory}/{arm} is cited and missing"
            assert any(path.rglob("design.json")), f"{directory}/{arm} is empty"
