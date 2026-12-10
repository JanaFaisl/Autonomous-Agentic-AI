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


def snapshot_sources(run_dir: Path) -> Dict[str, Dict[int, str]]:
    """{artifact key: {cycle: the filename that version was read from}}.

    Kept beside `snapshots` so a printed score can name the bytes behind it.
    `_version_at` falls back to a later snapshot and then to the final file, so
    without this a reader cannot tell which version produced a number -- and
    that is not academic: the first real run of this measure reported a fall
    whose cause could only be found by reconstructing the pairing by hand.
    """
    found: Dict[str, Dict[int, str]] = {}
    for path in sorted(run_dir.glob("*_cycle*.json")):
        m = _SNAPSHOT.match(path.name)
        if m:
            found.setdefault(m.group(1), {})[int(m.group(2))] = path.name
    return found


def _source_at(key: str, pass_index: int, sources: Dict[str, Dict[int, str]]) -> str:
    """The filename `_version_at` would read for this key and pass."""
    per_key = sources.get(key) or {}
    if pass_index in per_key:
        return per_key[pass_index]
    later = sorted(c for c in per_key if c > pass_index)
    if later:
        return per_key[later[0]]
    return FINAL_FILE.get(key, "?")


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

    sources = snapshot_sources(run_dir)

    def state(pass_index: Optional[int]) -> Dict[str, Any]:
        """Every sub-score for the artifacts in force just before `pass_index`.

        `pass_index is None` means after every pass, i.e. the final artifacts.
        All of `deterministic_quality` is kept, not the four it used to report:
        a composite is a blend of nine sub-scores, and a reader cannot tell a
        real regression from a rounding artefact without seeing which moved.
        """
        if pass_index is None:
            subs, label = {}, "after all passes"
            src = {key: FINAL_FILE[key] for key in REPAIRABLE}
        else:
            subs = {key: _version_at(key, pass_index, snaps, final)
                    for key in REPAIRABLE}
            label = f"before pass {pass_index}"
            src = {key: _source_at(key, pass_index, sources) for key in REPAIRABLE}
        scores = deterministic_quality(_as_run(final, subs))
        row = {"label": label, "sources": src}
        row.update({k: v for k, v in scores.items()})
        return row

    series: List[Dict[str, Any]] = [state(p) for p in passes] + [state(None)]
    for previous, current in zip(series, series[1:]):
        if previous.get("composite") is not None and current.get("composite") is not None:
            current["composite_delta"] = round(
                current["composite"] - previous["composite"], 4)
            current["moved"] = sorted(
                k for k in current
                if isinstance(current.get(k), float) and isinstance(previous.get(k), float)
                and k != "composite_delta"
                and abs(current[k] - previous[k]) > 1e-9)

    # A pass that replaced an artifact with an identical one repaired nothing.
    # It is still recorded as a repair by the snapshot machinery, so without
    # this the series carries passes that could not have moved any score, and
    # the criterion counts them as "did not improve".
    changed: Dict[str, Dict[int, bool]] = {}
    for key in sorted(snaps):
        for pass_index in sorted(snaps[key]):
            before = _version_at(key, pass_index, snaps, final)
            following = [c for c in passes if c > pass_index]
            after_version = (_version_at(key, following[0], snaps, final)
                             if following else final.get(key))
            changed.setdefault(key, {})[pass_index] = (
                json.dumps(before, sort_keys=True) !=
                json.dumps(after_version, sort_keys=True))

    # What each artifact's repair did on its own, holding the others at their
    # final versions. Without it a pass that repaired two artifacts gives one
    # composite move and no way to attribute it.
    attribution: Dict[str, Any] = {}
    final_composite = series[-1].get("composite")
    for key in sorted(snaps):
        first = min(snaps[key])
        only = {key: _version_at(key, first, snaps, final)}
        before_only = deterministic_quality(_as_run(final, only)).get("composite")
        attribution[key] = {
            "composite_before": before_only,
            "composite_after": final_composite,
            "delta": (None if before_only is None or final_composite is None
                      else round(final_composite - before_only, 4)),
            "changed_any_pass": any((changed.get(key) or {}).values()),
        }

    def _monotone(field: str) -> bool:
        values = [s[field] for s in series if s[field] is not None]
        return all(b <= a + 1e-9 for b, a in zip(values, values[1:]))

    return {
        "dir": run_dir,
        "passes": passes,
        "repaired": {key: sorted(per_key) for key, per_key in sorted(snaps.items())},
        "changed": changed,
        "no_op_passes": sorted(p for p in passes
                               if not any((changed.get(k) or {}).get(p)
                                          for k in changed)),
        "attribution": attribution,
        "series": series,
        # True when at least one pass actually replaced an artifact with a
        # different one. A run where every pass was refused or returned an
        # identical artifact satisfies the criterion vacuously -- nothing could
        # have improved or regressed -- so the verdict must be readable with
        # those runs separated out. This does not change the criterion.
        "has_real_change": any(ch for per_pass in changed.values()
                               for ch in per_pass.values()),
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
    # Reported beside the criterion, never folded into it. A refused repair
    # still writes its `*_cycleN` snapshot, so the pair it leaves is identical
    # before and after -- trivially non-decreasing, and it satisfies all three
    # criteria without any repair having happened. A sweep could therefore
    # read CONVERGES because repairs were refused rather than because repair
    # helps, and these fields are what make that visible.
    real = [r for r in rows if r.get("has_real_change")]
    real_nondecreasing = sum(r["composite_nondecreasing"] for r in real)
    return {
        "n_runs": len(rows),
        "n_with_real_change": len(real),
        "n_vacuous": len(rows) - len(real),
        "composite_nondecreasing_among_changed": (
            f"{real_nondecreasing}/{len(real)}" if real else "0/0"),
        "share_among_changed": (round(real_nondecreasing / len(real), 3)
                                if real else None),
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

        # Which passes touched which artifact, and whether the replacement
        # differed at all. A pass recorded as a repair that produced an
        # identical artifact cannot have moved any score, and reading the
        # series without knowing that is how a null gets read as a regression.
        for key, per_pass in sorted((row.get("changed") or {}).items()):
            marks = ", ".join(
                f"pass {p}: {'changed' if ch else 'NO CHANGE'}"
                for p, ch in sorted(per_pass.items()))
            print(f"  repaired {key:<17}{marks}")
        if row.get("no_op_passes"):
            print(f"  NOTE: pass(es) {row['no_op_passes']} changed no artifact "
                  f"at all -- nothing there could improve or regress.")

        print(f"  {'state':<20}{'composite':>10}{'delta':>9}{'fk_integ':>10}"
              f"{'fk_check':>10}{'orphans':>10}   from")
        for s in row["series"]:
            delta = s.get("composite_delta")
            src = s.get("sources") or {}
            # Only the artifacts this measure varies; requirements is constant.
            shown = ", ".join(src[k] for k in sorted(src)) if src else "-"
            print(f"  {s['label']:<20}{_fmt(s['composite'])}"
                  f"{('' if delta is None else f'{delta:+.4f}'):>9}"
                  f"{_fmt(s['fk_integrity'])}{_fmt(s['fk_checkable'])}"
                  f"{_fmt(s['not_orphaned'])}   {shown}")
            if s.get("moved"):
                print(f"  {'':<20}moved: {', '.join(s['moved'])}")

        attribution = row.get("attribution") or {}
        if attribution:
            print(f"  {'attribution':<20}{'composite':>10}{'delta':>9}"
                  f"   (this artifact varied, the others held final)")
            for key, a in sorted(attribution.items()):
                note = "" if a.get("changed_any_pass") else "   [no change in any pass]"
                print(f"  {'  ' + key:<20}{_fmt(a['composite_before'])}"
                      f"{('' if a['delta'] is None else f"{a['delta']:+.4f}"):>9}{note}")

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
    # The criterion counts runs, and a run whose every pass was refused or
    # returned an identical artifact passes it without repairing anything.
    print(f"\n  of {v['n_runs']} run(s): {v['n_with_real_change']} changed an "
          f"artifact, {v['n_vacuous']} vacuous (refused or identical)")
    print(f"  among the runs that changed something: "
          f"{v['composite_nondecreasing_among_changed']} non-decreasing")
    if v["n_vacuous"]:
        print("  A vacuous run satisfies all three criteria with no repair "
              "having happened.\n  The verdict above counts it; do not quote "
              "the verdict without this line.")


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
