"""The owner's console: every visitor's session, and what they asked us to build.

Run it on its own, never from `app.py`:

    OWNER_CONSOLE_PASSCODE=... venv/bin/streamlit run owner_console.py \
        --server.port 8502 --server.address 127.0.0.1

Why a second script rather than a tenth tab or a file under `pages/`: both of
those are served by the client-facing app. Streamlit discovers `pages/` next to
the entry script and adds every file there to that app's sidebar, and a tab in
`main_ui` sits beside the nine the client already uses. A separate entry point
is the only arrangement where the client's app has no route to this page at
all, which matters more here than anywhere, because the system has no
authentication module: nothing in the client app distinguishes the owner from
a visitor, so the console cannot be inside it.

The reading and summarising live in `ui/owner_history.py`. This file is only
the page.
"""
import json
import os

import streamlit as st
from dotenv import load_dotenv

from core.usage_meter import PRICES_READ_ON
from ui.experiment_history import group, hours, overview, runs as experiment_runs
from ui.owner_history import (STAGE_LABELS, STAGES, PASSCODE_ENV, corpus_summary,
                              history, matches, money, passcode_configured,
                              passcode_ok, thousands)

# Not override=True: a passcode already in the environment wins over the one
# in `.env`. That is the way round an operator expects -- it lets the console
# be started against another store or another passcode without editing a file
# that holds the API key -- and the client app's own `override=True` is
# unaffected, since this is a separate process.
load_dotenv()

st.set_page_config(page_title="Owner console", page_icon="🔒", layout="wide")


# ---------------------------------------------------------------------------
# The door
# ---------------------------------------------------------------------------

def _unlocked() -> bool:
    if st.session_state.get("owner_unlocked"):
        return True
    if not passcode_configured():
        st.error(
            f"**No passcode is set.** This console is readable by anyone who "
            f"can reach this port. Set `{PASSCODE_ENV}` in `.env` and restart "
            f"it, and serve it on `--server.address 127.0.0.1` so it is not "
            f"reachable from the network at all."
        )
        return True          # usable, but never quietly
    st.markdown("### 🔒 Owner console")
    st.caption("This page is not part of the client-facing app.")
    given = st.text_input("Passcode", type="password", key="owner_passcode")
    if st.button("Unlock", type="primary"):
        if passcode_ok(given):
            st.session_state.owner_unlocked = True
            st.rerun()
        else:
            st.error("Wrong passcode.")
    return False


if not _unlocked():
    st.stop()


# ---------------------------------------------------------------------------
# The record
# ---------------------------------------------------------------------------

def render_sessions() -> None:
    st.markdown("## 🗂️ Who came, and what they asked us to build")
    st.caption(
        "Every session the store holds, newest first. The client-facing app has no "
        "link to this page; it runs as a separate script on its own port."
    )

    rows, _ = history()

    if not rows:
        st.info("No session has produced anything yet.")
        return

    # Who the work belongs to, when it has been filed under a client at all.
    owner_of = {}
    try:
        from db.db_service import list_projects, project_sessions
        for project in list_projects() or []:
            for sid in project_sessions(project["id"]) or []:
                owner_of[sid] = f"{project.get('customer_name') or '?'} / {project['name']}"
    except Exception:  # noqa: BLE001 -- the portfolio is optional, the history is not
        owner_of = {}

    # ---- filters, applied before the totals so the totals describe what is shown
    with st.container():
        f1, f2, f3 = st.columns([3, 1, 1])
        with f1:
            needle = st.text_input(
                "Search", placeholder="app name, feature, role or session id",
                key="owner_search")
        with f2:
            only_named = st.checkbox("Reached requirements", value=False)
        with f3:
            only_complete = st.checkbox("Full pipeline", value=False)

    shown = [r for r in rows if matches(r, needle)]
    if only_named:
        shown = [r for r in shown if r["app_name"]]
    if only_complete:
        shown = [r for r in shown if r["complete"]]

    totals = corpus_summary(shown)

    m = st.columns(6)
    m[0].metric("Sessions", totals["sessions"])
    m[1].metric("Named an app", totals["named_apps"])
    m[2].metric("Full pipeline", totals["complete"])
    m[3].metric("Features asked for", totals["features_requested"])
    m[4].metric("Arabic / English", f"{totals['arabic']} / {totals['english']}")
    m[5].metric("Reviewed clean",
                f"{totals['clean_reviews']}/{totals['reviewed']}"
                if totals["reviewed"] else "—")

    s = st.columns(4)
    s[0].metric("Spend", money(totals["cost_usd"]))
    s[1].metric("Tokens", thousands(totals["tokens"]))
    s[2].metric("Model calls", totals["calls"] or "—")
    s[3].metric("Metered sessions", f"{totals['metered']}/{totals['sessions']}")

    if totals["unmetered"]:
        st.caption(
            f"{totals['unmetered']} of these ran before the meter existed: their "
            f"spend is unknown, which is not the same as zero, and the figures "
            f"above cover the {totals['metered']} that were measured."
        )
    if totals["unpriced_models"]:
        st.caption(
            "Not priced, so left out of the total: "
            + ", ".join(totals["unpriced_models"])
            + f" — not on the rate card read {PRICES_READ_ON}."
        )
    if totals["first_day"]:
        st.caption(
            f"{totals['first_day']} → {totals['last_day']}  ·  "
            f"{totals['abandoned_at_chat']} session(s) left the chat without "
            f"requirements  ·  {totals['with_transcript']} have a stored transcript"
        )

    if not totals["with_transcript"]:
        st.warning(
            "**No conversation is stored for any of these.** The chat lived in "
            "browser session state and was never written down, so what a visitor "
            "typed is gone; what they asked for survives as the requirements "
            "artifact. Sessions from now on do save the transcript."
        )

    st.markdown("---")

    # ---- the table ------------------------------------------------------------
    st.dataframe(
        [{
            "Session": r["session_id"],
            "App": r["app_name"] or ("— unnamed —" if r["stages"]
                                      else "— never left the chat —"),
            "Lang": r["language"] or "—",
            "Features": r["feature_count"],
            "Tables": r["tables"],
            "Reached": STAGE_LABELS.get(r["reached"], "chat only"),
            "Revisions": r["revisions"],
            "Failing checks": len(r["failing_checks"]),
            "Turns": r["turns"],
            "Tokens": thousands(r["tokens"]),
            "Cost": money(r["cost_usd"]),
            "Calls": r["calls"] or "—",
            "Client": owner_of.get(r["session_id"], "—"),
            "Last seen": r["last_seen"],
        } for r in shown],
        width="stretch", hide_index=True,
    )

    st.download_button(
        "📥 Download this history as JSON",
        data=json.dumps(
            [{k: v for k, v in r.items() if k != "artifacts"} for r in shown],
            indent=2, ensure_ascii=False),
        file_name="session_history.json", mime="application/json",
    )

    st.markdown("---")
    st.markdown("### Session by session")

    for r in shown:
        head = (f"{r['app_name'] or ('— unnamed —' if r['stages'] else '— never left the chat —')}  ·  "
                f"{STAGE_LABELS.get(r['reached'], 'chat only')}  ·  "
                f"{r['last_seen']}  ·  {r['session_id']}")
        with st.expander(head, expanded=False):
            c1, c2 = st.columns([3, 2])
            with c1:
                if r["features"]:
                    st.markdown(f"**What they wanted** ({r['feature_count']} features)")
                    for name in r["features"]:
                        st.write(f"• {name}")
                elif r["stages"]:
                    st.caption(
                        "A requirements artifact exists but lists no features, so "
                        "there is nothing here to say what they wanted."
                    )
                else:
                    st.caption(
                        "This session never got as far as a requirements artifact, "
                        "so there is no record of what they wanted."
                    )
                if r["roles"]:
                    st.markdown("**Who it was for**")
                    st.write(", ".join(r["roles"]))
            with c2:
                st.markdown("**How far it got**")
                for stage in STAGES:
                    mark = "✅" if stage in r["stages"] else "—"
                    st.write(f"{mark} {STAGE_LABELS[stage]}")
                if r["tables"]:
                    st.caption(f"{r['tables']} table(s) in the schema")
                if r["session_id"] in owner_of:
                    st.caption(f"Filed under {owner_of[r['session_id']]}")

            if r["metered"]:
                st.markdown(
                    f"**What it cost** — {money(r['cost_usd'])} over "
                    f"{r['calls']} model call(s), {thousands(r['tokens'])} tokens"
                    + (f"  ·  {', '.join(r['models'])}" if r["models"] else "")
                )
                if r["unpriced_models"]:
                    st.caption("Not priced: " + ", ".join(r["unpriced_models"]))
            else:
                st.caption(
                    "Nothing was metered for this session: it ran before the "
                    "meter existed, so its cost is unknown rather than zero."
                )

            if r["reviewed"]:
                if r["failing_checks"]:
                    st.error(
                        f"Quality gate refused: {', '.join(r['failing_checks'])}  ·  "
                        f"{r['issue_count']} issue(s), {r['required_fixes']} required fix(es)"
                    )
                else:
                    st.success(
                        f"Quality gate passed  ·  {r['issue_count']} issue(s) noted")

            if r["transcript"]:
                st.markdown("**The conversation**")
                for msg in r["transcript"]:
                    who = "🧑 visitor" if msg["role"] == "user" else "🤖 assistant"
                    st.markdown(f"**{who}:** {msg['content']}")
            else:
                st.caption("No transcript was stored for this session.")

            if r["artifacts"]:
                st.download_button(
                    "📥 Download this session's artifacts",
                    data=json.dumps(r["artifacts"], indent=2, ensure_ascii=False),
                    file_name=f"{r['session_id']}.json", mime="application/json",
                    key=f"dl_{r['session_id']}",
                )


    # ---------------------------------------------------------------------------
    # One session's artifacts in full
    #
    # Deliberately not inside the loop above. Streamlit renders an expander's
    # children whether or not it is open, so a `st.json` per artifact per session
    # put all 55 sessions' payloads into one document -- megabytes of DOM to show
    # a list of names. Picking one session renders one session.
    # ---------------------------------------------------------------------------

    st.markdown("---")
    st.markdown("### 🔍 Inspect one session's artifacts")

    inspectable = [r for r in shown if r["artifacts"]]
    if not inspectable:
        st.caption("None of the sessions shown produced an artifact to inspect.")
    else:
        picked_id = st.selectbox(
            "Session", options=[r["session_id"] for r in inspectable],
            format_func=lambda sid: next(
                f"{x['app_name'] or '— unnamed —'}  ·  {sid}"
                for x in inspectable if x["session_id"] == sid),
            key="owner_inspect",
        )
        picked = next(r for r in inspectable if r["session_id"] == picked_id)
        for kind in STAGES:
            payload = picked["artifacts"].get(kind)
            if isinstance(payload, dict) and payload:
                with st.expander(STAGE_LABELS[kind]):
                    st.json(payload)



def render_experiments() -> None:
    """The harness: the same pipeline over five fixed projects.

    The sessions tab is visitors; this one is the experiment. They answer
    the same two questions -- what was built, and what it cost -- for the
    two halves of this system's work, which is why they sit on one page.
    """
    st.markdown("## 🧪 Experiments over the five projects")

    _runs = experiment_runs()

    if not _runs:
        st.info("No run has been written to `evaluation/` yet.")
    else:
        o = overview(_runs)
        st.caption(
            f"Read from `evaluation/` on disk, which is where the harness writes "
            f"and the only record of it — {o['runs']} runs across "
            f"{o['experiments']} experiments and {o['arms']} arms, over projects "
            + ", ".join(str(p) for p in o["projects"]) + "."
        )

        e = st.columns(6)
        e[0].metric("Runs", o["runs"])
        e[1].metric("Completed", f"{o['completed']}/{o['runs']}")
        e[2].metric("Failed", o["failed"])
        e[3].metric("Wall clock", hours(o["latency_s"]))
        e[4].metric("Tokens", thousands(o["tokens"]))
        e[5].metric("Spend", money(o["cost_usd"]))

        if o["metered"] < o["runs"]:
            st.warning(
                f"**Only {o['metered']} of {o['runs']} runs recorded their "
                f"tokens.** The harness gained token accounting part way through, "
                f"so the earlier runs have latency, completion and errors and "
                f"nothing more — their spend is unknown, not zero, and the two "
                f"figures on the right cover the {o['metered']} that were metered."
            )
        if o["unpriced_models"]:
            st.caption(
                "Metered but not priced, so outside the spend above: "
                + ", ".join(o["unpriced_models"])
                + f" — not on the rate card read {PRICES_READ_ON}. Adding its "
                  "rates to `core/usage_meter.PRICES` prices those runs with no "
                  "other change."
            )

        # ---- per experiment ---------------------------------------------------
        _by_experiment = group(_runs, "experiment")
        st.dataframe(
            [{
                "Experiment": name,
                "Arms": ", ".join(b["arms"]) or "—",
                "Runs": b["runs"],
                "Completed": f"{b['completed']}/{b['runs']}",
                "Projects": ", ".join(str(p) for p in b["projects"]) or "—",
                "Wall clock": hours(b["latency_s"]),
                "Tokens": thousands(b["tokens"]),
                "Cost": money(b["cost_usd"]),
                "Last run": b["last_run"] or "—",
            } for name, b in sorted(_by_experiment.items())],
            width="stretch", hide_index=True,
        )

        # ---- per project, since five projects is the design -------------------
        st.markdown("#### By project")
        _by_project = group(_runs, "project")
        st.dataframe(
            [{
                "Project": name,
                "Runs": b["runs"],
                "Completed": f"{b['completed']}/{b['runs']}",
                "Runs with an error": b["errors"],
                "Wall clock": hours(b["latency_s"]),
                "Mean run": hours(b["latency_s"] / b["runs"]) if b["runs"] else "—",
                "Arms": len(b["arms"]),
            } for name, b in sorted(_by_project.items(),
                                    key=lambda kv: int(kv[0] or 0))],
            width="stretch", hide_index=True,
        )

        # ---- per arm ----------------------------------------------------------
        st.markdown("#### By arm")
        _by_arm = group([r for r in _runs if r["arm"]], "arm")
        st.dataframe(
            [{
                "Arm": name,
                "Runs": b["runs"],
                "Completed": f"{b['completed']}/{b['runs']}",
                "Wall clock": hours(b["latency_s"]),
                "Mean run": hours(b["latency_s"] / b["runs"]) if b["runs"] else "—",
                "Tokens": thousands(b["tokens"]),
                "Cost": money(b["cost_usd"]),
                "Models": ", ".join(b["models"]) or "—",
            } for name, b in sorted(_by_arm.items())],
            width="stretch", hide_index=True,
        )

        # ---- run by run -------------------------------------------------------
        st.markdown("#### Run by run")
        _pick = st.selectbox("Experiment", options=sorted(_by_experiment),
                             key="owner_experiment")
        _chosen = [r for r in _runs if r["experiment"] == _pick]
        st.dataframe(
            [{
                "Arm": r["arm"] or "—",
                "Run": r["run"] or "—",
                "Project": r["project"],
                "Domain": r["domain"] or "—",
                "Complexity": r["complexity"] or "—",
                "Lang": r["language"] or "—",
                "Done": "✅" if r["completed"] else "❌",
                "Time": hours(r["latency_s"]),
                "Tokens": thousands(r["tokens"]) if r["metered"] else "not metered",
                "Cost": money(r["cost_usd"]),
                "Fallbacks": r["fallbacks"],
                "Errors": "; ".join(r["errors"])[:80] or "—",
            } for r in sorted(_chosen, key=lambda r: (r["arm"], r["run"],
                                                      r["project"]))],
            width="stretch", hide_index=True,
        )

        st.download_button(
            "📥 Download every run as JSON",
            data=json.dumps(_runs, indent=2, ensure_ascii=False),
            file_name="experiment_runs.json", mime="application/json",
        )


# ---------------------------------------------------------------------------
# Two tabs, not one long page
#
# Appended to the bottom, the experiment sat under fifty-five session
# expanders and an artifact browser -- present, and unfindable. Both halves
# are top-level subjects, so each gets a tab. Neither may call `st.stop()`:
# inside a tab it halts the whole script and takes the other tab with it.
# ---------------------------------------------------------------------------

tab_sessions, tab_experiments = st.tabs(
    ["🗂️  Sessions", "🧪  Experiments"])

with tab_sessions:
    render_sessions()

with tab_experiments:
    render_experiments()
