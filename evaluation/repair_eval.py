"""Did a repair pass improve the artifacts? Measured deterministically.

This answers the measure pre-registered in `evaluation/MEASURES.md` entry 11,
and nothing else. It makes no API call, reads only stored runs, and is free to
run as often as you like.

Why it is not computed from the quality report
----------------------------------------------
The reviewer's issue count is an LLM verdict re-formed from scratch on every
pass, so a rise from one issue to three may mean the reviewer looked harder
rather than that the artifacts got worse. It cannot settle the question. The
deterministic sub-scores in `quality_eval.deterministic_quality` can -- coverage,
`fk_checkable`, `fk_integrity`, orphans, the composite -- but only if the version
a pass replaced still exists. Since `agents/org_flow._snapshot`, it does:
`design_cycle0` is the version the first pass overwrote, paired with
`quality_report_cycle0`, the verdict it was aimed at.

How a pass boundary is reconstructed
------------------------------------
A snapshot is taken immediately before an artifact is overwritten, so the
version of artifact K in force just before pass N is:

  * `K_cycleN` if it exists -- that is literally the version pass N replaced;
  * else the earliest `K_cycleM` with M > N -- K was not repaired at pass N, and
    that later snapshot is the version it still had then;
  * else the final `K.json` -- K was never repaired after N.

That reconstruction is exact, not an approximation, which is what makes the
before/after comparison a measurement rather than an estimate.

It lives beside `quality_eval.py` rather than inside it: that module produces
the paper's headline numbers, and this question should not be able to change
them. It imports the scorer from there, so there is one definition of the
sub-scores.

Usage
-----
    venv/bin/python3 -m evaluation.repair_eval --runs-dir evaluation/runs_managed
    venv/bin/python3 -m evaluation.repair_eval --runs-dir evaluation/runs_sonnet55_d32
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from evaluation.quality_eval import deterministic_quality

#: The artifacts a repair pass can target, and the key each one takes in the
#: run record `deterministic_quality` reads. `requirements` is never repaired.
REPAIRABLE = {
    "database_schema": "schema",
    "design": "design",
    "cycle_plan": "plan",
}

FINAL_FILE = {
    "requirements": "requirements.json",
    "database_schema": "database_schema.json",
    "design": "design.json",
    "cycle_plan": "cycle_plan.json",
}

#: Criterion 1, from MEASURES.md entry 11: the share of projects whose composite
#: must be non-decreasing across every pass. Fixed before the sweep; changing it
#: afterwards would make the criterion meaningless.
MIN_NONDECREASING_SHARE = 0.8

_SNAPSHOT = re.compile(r"^(database_schema|design|cycle_plan)_cycle(\d+)\.json$")


def _read(path: Path) -> Optional[Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def snapshots(run_dir: Path) -> Dict[str, Dict[int, Any]]:
    """{artifact key: {cycle: the version that pass replaced}}."""
    found: Dict[str, Dict[int, Any]] = {}
    for path in sorted(run_dir.glob("*_cycle*.json")):
        m = _SNAPSHOT.match(path.name)
        if not m:
            continue
        data = _read(path)
        if isinstance(data, dict) and data:
            found.setdefault(m.group(1), {})[int(m.group(2))] = data
    return found


def _version_at(key: str, pass_index: int, snaps: Dict[str, Dict[int, Any]],
                final: Dict[str, Any]) -> Any:
    """The version of ``key`` in force just before ``pass_index``."""
    per_key = snaps.get(key) or {}
    if pass_index in per_key:
        return per_key[pass_index]
    later = sorted(c for c in per_key if c > pass_index)
    if later:
        return per_key[later[0]]
    return final.get(key)


def _as_run(final: Dict[str, Any], substitutions: Dict[str, Any]) -> Dict[str, Any]:
    """A record shaped the way `deterministic_quality` reads one."""
    picked = {key: substitutions.get(key, final.get(key)) for key in FINAL_FILE}
    requirements = picked.get("requirements")
    schema = picked.get("database_schema")
    # The same merge `quality_eval.iter_runs` performs: the trace layer reads
    # the schema out of the requirements object, and without this a substituted
    # schema would score zero tables and the delta would be an artefact of the
    # harness rather than of the repair.
    if (isinstance(requirements, dict)
            and not isinstance(requirements.get("database_schema"), dict)
            and isinstance(schema, dict)):
        requirements = dict(requirements)
        requirements["database_schema"] = schema
    return {"requirements": requirements, "schema": schema,
            "design": picked.get("design"), "plan": picked.get("cycle_plan")}


def _checklist_regressions(run_dir: Path, passes: List[int]) -> List[str]:
    """Checklist fields a pass turned from true to false (criterion 3)."""
    reports: List[Tuple[str, Dict[str, Any]]] = []
    for cycle in passes:
        data = _read(run_dir / f"quality_report_cycle{cycle}.json")
        if isinstance(data, dict):
            reports.append((f"cycle{cycle}", data))
    final = _read(run_dir / "quality_report.json")
    if isinstance(final, dict):
        reports.append(("final", final))

    regressions: List[str] = []
    for (before_name, before), (after_name, after) in zip(reports, reports[1:]):
        b = before.get("checklist") or {}
        a = after.get("checklist") or {}
        for field, was in b.items():
            if was is True and a.get(field) is False:
                regressions.append(f"{field}: {before_name} -> {after_name}")
    return regressions


def score_run(run_dir: Path) -> Optional[Dict[str, Any]]:
    """The score series for one run, or None if it recorded no repair."""
    snaps = snapshots(run_dir)
    if not snaps:
        return None
    final = {key: _read(run_dir / name) for key, name in FINAL_FILE.items()}
    passes = sorted({c for per_key in snaps.values() for c in per_key})

    series: List[Dict[str, Any]] = []
    for pass_index in passes:
        subs = {key: _version_at(key, pass_index, snaps, final)
                for key in REPAIRABLE}
        scores = deterministic_quality(_as_run(final, subs))
        series.append({"label": f"before pass {pass_index}",
                       "composite": scores.get("composite"),
                       "fk_integrity": scores.get("fk_integrity"),
                       "fk_checkable": scores.get("fk_checkable"),
                       "not_orphaned": scores.get("not_orphaned")})
    after = deterministic_quality(_as_run(final, {}))
    series.append({"label": "after all passes",
                   "composite": after.get("composite"),
                   "fk_integrity": after.get("fk_integrity"),
                   "fk_checkable": after.get("fk_checkable"),
                   "not_orphaned": after.get("not_orphaned")})

    def _monotone(field: str) -> bool:
        values = [s[field] for s in series if s[field] is not None]
        return all(b <= a + 1e-9 for b, a in zip(values, values[1:]))

    return {
        "dir": run_dir,
        "passes": passes,
        "repaired": {key: sorted(per_key) for key, per_key in sorted(snaps.items())},
        "series": series,
        "composite_nondecreasing": _monotone("composite"),
        "fk_integrity_never_falls": _monotone("fk_integrity"),
        "checklist_regressions": _checklist_regressions(run_dir, passes),
    }


def collect(runs_dir: Path) -> List[Dict[str, Any]]:
    rows = []
    for metrics in sorted(runs_dir.rglob("metrics.json")):
        row = score_run(metrics.parent)
        if row:
            rows.append(row)
    return rows


def verdict(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The pre-registered criterion, applied as written. No other reading."""
    if not rows:
        return {"converged": None, "reason": "no run recorded a repair pass"}
    nondecreasing = sum(r["composite_nondecreasing"] for r in rows)
    share = nondecreasing / len(rows)
    fk_holds = all(r["fk_integrity_never_falls"] for r in rows)
    no_checklist_regression = all(not r["checklist_regressions"] for r in rows)
    return {
        "n_runs": len(rows),
        "composite_nondecreasing": f"{nondecreasing}/{len(rows)}",
        "share": round(share, 3),
        "criterion_1_share_met": share >= MIN_NONDECREASING_SHARE,
        "criterion_2_fk_integrity_never_falls": fk_holds,
        "criterion_3_no_checklist_regression": no_checklist_regression,
        "converged": (share >= MIN_NONDECREASING_SHARE and fk_holds
                      and no_checklist_regression),
    }


def _fmt(value: Optional[float]) -> str:
    return "   -  " if value is None else f"{value:6.3f}"


def report(rows: List[Dict[str, Any]], runs_dir: Path) -> None:
    if not rows:
        print(f"No run under {runs_dir} recorded a repair pass.\n"
              "Runs produced before agents/org_flow._snapshot existed hold no\n"
              "pre-repair versions, so this measure cannot be computed from\n"
              "them -- it needs a sweep taken after that change.")
        return
    for row in rows:
        print(f"\n{row['dir']}")
        print(f"  repaired: {row['repaired']}")
        print(f"  {'state':<20}{'composite':>10}{'fk_integ':>10}"
              f"{'fk_check':>10}{'orphans':>10}")
        for s in row["series"]:
            print(f"  {s['label']:<20}{_fmt(s['composite'])}"
                  f"{_fmt(s['fk_integrity'])}{_fmt(s['fk_checkable'])}"
                  f"{_fmt(s['not_orphaned'])}")
        flags = []
        if not row["composite_nondecreasing"]:
            flags.append("composite FELL")
        if not row["fk_integrity_never_falls"]:
            flags.append("fk_integrity FELL")
        if row["checklist_regressions"]:
            flags.append("checklist: " + "; ".join(row["checklist_regressions"]))
        print(f"  {'; '.join(flags) if flags else 'no regression'}")

    v = verdict(rows)
    print("\n" + "=" * 62)
    print("Pre-registered criterion (MEASURES.md entry 11)")
    print(f"  1. composite non-decreasing in >= {MIN_NONDECREASING_SHARE:.0%} "
          f"of runs: {v['composite_nondecreasing']} "
          f"({'met' if v['criterion_1_share_met'] else 'NOT met'})")
    print(f"  2. fk_integrity never falls: "
          f"{'met' if v['criterion_2_fk_integrity_never_falls'] else 'NOT met'}")
    print(f"  3. no checklist true -> false: "
          f"{'met' if v['criterion_3_no_checklist_regression'] else 'NOT met'}")
    print(f"\n  VERDICT: {'CONVERGES' if v['converged'] else 'DOES NOT CONVERGE'}")
    print("  Report this as it stands. The criterion was fixed before the data.")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runs-dir", type=Path, required=True)
    ap.add_argument("--json", action="store_true", help="machine-readable only")
    args = ap.parse_args()
    if not args.runs_dir.is_dir():
        print(f"error: {args.runs_dir} does not exist")
        return 1
    rows = collect(args.runs_dir)
    if args.json:
        print(json.dumps({"runs_dir": str(args.runs_dir),
                          "runs": [{k: (str(v) if k == "dir" else v)
                                    for k, v in r.items()} for r in rows],
                          "verdict": verdict(rows)}, indent=2))
    else:
        report(rows, args.runs_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
