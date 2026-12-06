"""Facilio Account Radar dashboard (Streamlit). Run: ``streamlit run dashboard/app.py``.

Read-only except for draft review (edit / approve / reject). Nothing is ever sent from here.
Missing data is shown as "not found"/"not disclosed"; every score shows its breakdown.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import streamlit as st
from sqlalchemy.orm import Session

from radar.config import get_settings
from radar.dashboard_data import (
    drafts_for_review,
    eval_accuracy_rows,
    evidence_rows,
    fit_detail,
    funnel_rows,
    ranked_rows,
    render_page_png,
    signal_rows,
)
from radar.db.session import make_session_factory
from radar.pipeline import brief_markdown_from_row, review_draft

st.set_page_config(page_title="Account Radar", page_icon="📡", layout="wide")


@st.cache_resource
def session_factory():  # type: ignore[no-untyped-def]
    return make_session_factory(get_settings().database_url)


def session() -> Session:
    return session_factory()()


NOW = datetime.now(UTC)
PAGES = [
    "Funnel",
    "Ranked accounts",
    "Account detail",
    "Signals",
    "Briefs & drafts",
    "Extraction quality",
]
page = st.sidebar.radio(
    "Page", PAGES, index=PAGES.index(st.session_state.get("page", "Ranked accounts"))
)
st.sidebar.caption("Drafts are for human review only. Nothing is sent from this system.")


def funnel_page() -> None:
    st.header("Funnel")
    with session() as s:
        rows = funnel_rows(s)
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    st.bar_chart(pd.DataFrame(rows).set_index("stage")["count"])


def ranked_page() -> None:
    st.header("Ranked accounts (top 25)")
    with session() as s:
        rows = ranked_rows(s, NOW)
    if not rows:
        st.info("No scored accounts yet. Run `radar score fit --all`.")
        return
    df = pd.DataFrame(rows)
    c1, c2 = st.columns(2)
    sectors = c1.multiselect("Sector", sorted(df["sector"].unique()))
    tiers = c2.multiselect("Tier", ["A", "B", "C"])
    if sectors:
        df = df[df["sector"].isin(sectors)]
    if tiers:
        df = df[df["tier"].isin(tiers)]
    st.dataframe(df.drop(columns=["company_id"]), hide_index=True, use_container_width=True)
    choice = st.selectbox("Open account", df["company"].tolist())
    if choice and st.button("Show evidence"):
        st.session_state["company_id"] = int(df[df["company"] == choice]["company_id"].iloc[0])
        st.session_state["page"] = "Account detail"
        st.rerun()


def detail_page() -> None:
    st.header("Account detail")
    with session() as s:
        ranked = ranked_rows(s, NOW, limit=1000)
        if not ranked:
            st.info("No scored accounts yet.")
            return
        names = {r["company"]: r["company_id"] for r in ranked}
        default_id = st.session_state.get("company_id", ranked[0]["company_id"])
        default_name = next((n for n, i in names.items() if i == default_id), ranked[0]["company"])
        name = st.selectbox("Company", list(names), index=list(names).index(default_name))
        cid = names[name]
        fit = fit_detail(s, cid)
        filing, ev_rows = evidence_rows(s, cid)
    if fit:
        st.metric("Fit score", fit["score"], help=f"Tier {fit['tier']} · {fit['version']}")
        st.write(fit["reason"])
        with st.expander("Score breakdown (click to see every factor)", expanded=True):
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "factor": f["factor"],
                            "points": f["points"],
                            "max": f["max_points"],
                            "note": f["note"] or "",
                            "inputs": str(f["inputs"]),
                            "evidence ids": ", ".join(map(str, f["evidence_ids"])),
                        }
                        for f in fit["factors"]
                    ]
                ),
                hide_index=True,
                use_container_width=True,
            )
    if filing is None:
        st.warning("No filing for this company.")
        return
    st.caption(f"Source: {filing.doc_type} {filing.fiscal_year} — {filing.source_url}")
    df = pd.DataFrame(ev_rows)
    st.dataframe(df, hide_index=True, use_container_width=True)
    found = [r for r in ev_rows if r["page"]]
    if not found:
        return
    label = st.selectbox(
        "Show the source page for a field", [f"{r['field']} (p.{r['page']})" for r in found]
    )
    row = found[[f"{r['field']} (p.{r['page']})" for r in found].index(label)]
    if row["validated"].startswith("WARNING"):
        st.warning(f"Not validated: {row['validation_notes']}")
    st.markdown(
        f"**Quote (p.{row['page']}):** “{row['quote']}”  \n"
        f"Confidence {row['confidence']} · prompt {row['prompt_version']} · "
        f"model {row['model']}"
    )
    png = render_page_png(filing.file_path, int(row["page"]))
    if png:
        st.image(png, caption=f"PDF page {row['page']}")
    else:
        st.info("PDF file not available on this machine.")


def signals_page() -> None:
    st.header("Signals (timing recomputed now)")
    show_irrelevant = st.checkbox("Show irrelevant items")
    with session() as s:
        rows = signal_rows(s, NOW, include_irrelevant=show_irrelevant)
    if not rows:
        st.info("No signals yet. Run `radar signals run --top25`.")
        return
    st.dataframe(
        pd.DataFrame([r.__dict__ for r in rows]),
        hide_index=True,
        use_container_width=True,
        column_config={"url": st.column_config.LinkColumn("url")},
    )


def drafts_page() -> None:
    st.header("Briefs & drafts — human review")
    with session() as s:
        items = drafts_for_review(s)
        if not items:
            st.info("No drafts yet.")
            return
        for draft, brief, company in items:
            title = f"#{draft.id} {company.name} — {draft.status}" + (
                " — VALIDATION FAILED" if draft.validation_status == "failed" else ""
            )
            with st.expander(title, expanded=draft.status == "pending_review"):
                st.markdown(brief_markdown_from_row(s, brief))
                if draft.validation_errors:
                    st.error("Validation errors: " + "; ".join(draft.validation_errors))
                if draft.hubspot_task_id:
                    st.caption(f"HubSpot task id: {draft.hubspot_task_id}")
                subject = st.text_input("Subject", draft.subject or "", key=f"s{draft.id}")
                body = st.text_area("Body", draft.body or "", height=220, key=f"b{draft.id}")
                note = st.text_input("Reviewer note", draft.reviewer_note or "", key=f"n{draft.id}")
                st.caption(f"{draft.word_count} words (limit: under 100). Not sent by this app.")
                c1, c2, c3 = st.columns(3)
                decision = None
                if c1.button(
                    "Approve", key=f"a{draft.id}", disabled=draft.validation_status == "failed"
                ):
                    decision = "approved"
                if c2.button("Reject", key=f"r{draft.id}"):
                    decision = "rejected"
                if c3.button("Save edits", key=f"e{draft.id}"):
                    decision = draft.status
                if decision:
                    review_draft(
                        s,
                        draft.id,
                        decision,
                        note or None,
                        datetime.now(UTC),
                        body=body,
                        subject=subject,
                    )
                    s.commit()
                    st.success(f"Draft {draft.id}: {decision}")
                    st.rerun()


def quality_page() -> None:
    st.header("Extraction quality (eval_accuracy)")
    with session() as s:
        rows = eval_accuracy_rows(s)
    if not rows:
        st.info(
            "No labelled filings evaluated yet. Run `radar eval label-import` and "
            "`radar eval run --prompt-version v1`."
        )
        return
    df = pd.DataFrame(rows)
    st.dataframe(df, hide_index=True, use_container_width=True)
    versions = sorted(df["prompt_version"].unique())
    if len(versions) > 1:
        st.subheader("Prompt versions compared (value accuracy)")
        st.dataframe(
            df.pivot(index="field", columns="prompt_version", values="value"),
            use_container_width=True,
        )


{
    "Funnel": funnel_page,
    "Ranked accounts": ranked_page,
    "Account detail": detail_page,
    "Signals": signals_page,
    "Briefs & drafts": drafts_page,
    "Extraction quality": quality_page,
}[page]()
