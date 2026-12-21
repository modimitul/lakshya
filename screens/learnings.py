"""Learnings: strategy tiers and dated lessons, kept per owner and added to over time."""

import datetime as dt

import pandas as pd
import streamlit as st

from core import state
from core.learnings import (
    NOTE_HEADERS,
    TIER_COLUMNS,
    TIER_HEADERS,
    add_note,
    clean_notes,
    clean_tiers,
    default_notes,
    default_tiers,
    markdown_table,
)
from core.metrics import to_excel_bytes

owner = state.user_name()
st.title("Learnings")
st.caption(f"Owner: **{owner}**. Your trading lessons in one place. Read them here, add a new lesson as you "
           "learn it, and change or delete any row in the edit grids.")

for _msg in st.session_state.pop("learnings_flash", []):
    st.success(_msg)

# First visit for this owner: start from the default content, saved so it can be edited.
if not state.get_meta().get("learnings_init"):
    if state.get_frame("learnings") is None:
        state.put_frame("learnings", default_tiers())
    if state.get_frame("learning_notes") is None:
        state.put_frame("learning_notes", default_notes())
    state.put_meta({"learnings_init": True})

tiers = clean_tiers(state.get_frame("learnings"))
notes = clean_notes(state.get_frame("learning_notes"))

q = st.text_input("Search learnings", placeholder="e.g. iron condor, naked put, November …",
                  key="learn_search").strip().lower()


def _match(df: pd.DataFrame) -> pd.DataFrame:
    if not q or df.empty:
        return df
    blob = df.astype(str).apply(lambda r: " ".join(r).lower(), axis=1)
    return df[blob.str.contains(q, regex=False)]


# ------------------------------------------------------------ strategy tiers --
st.subheader("Options strategy tiers")
shown_t = _match(tiers)
if shown_t.empty:
    st.info("No tier rows match the search." if q else "No tier rows yet — add them in the edit grid below.")
else:
    st.markdown(markdown_table(shown_t, TIER_HEADERS))

with st.expander("Edit the tier table (add, change or delete rows)"):
    st.caption("Type straight into the cells. Use the **+** row at the bottom to add a tier and the row "
               "checkbox + bin icon to delete one. Press **Save tier table** when done.")
    t_edit = st.data_editor(
        tiers, key=f"learn_tiers_editor_{len(tiers)}_{abs(hash(tuple(tiers['tier']))) % 100000}",
        num_rows="dynamic", hide_index=True, width="stretch",
        column_config={c: st.column_config.TextColumn(TIER_HEADERS[c], width="large" if c != "tier" else "medium")
                       for c in TIER_COLUMNS},
    )
    if st.button("Save tier table", type="primary", key="learn_tiers_save"):
        cleaned = clean_tiers(t_edit)
        state.put_frame("learnings", cleaned if not cleaned.empty else None)
        st.session_state["learnings_flash"] = [f"Saved the tier table ({len(cleaned)} row(s))."]
        st.rerun()

st.divider()

# ---------------------------------------------------------- dated lessons ----
st.subheader("Lessons for my book")
with st.form("learn_add_form", clear_on_submit=True):
    st.markdown("**Add a new learning**")
    f1, f2 = st.columns([1, 3])
    n_date = f1.date_input("Date", value=dt.date.today(), format="DD/MM/YYYY", key="learn_new_date")
    n_topic = f2.text_input("Topic", placeholder="e.g. Iron condor exits, Expiry-day rules", key="learn_new_topic")
    n_lesson = st.text_area("What I learned", height=100, key="learn_new_lesson",
                            placeholder="Write the lesson the way you want to read it next time.")
    if st.form_submit_button("Add learning", type="primary"):
        if not (n_topic.strip() or n_lesson.strip()):
            st.warning("Write a topic or a lesson first.")
        else:
            state.put_frame("learning_notes", add_note(notes, n_topic, n_lesson, n_date))
            st.session_state["learnings_flash"] = [f"Added “{n_topic.strip() or n_lesson.strip()[:40]}”."]
            st.rerun()

shown_n = _match(notes)
if shown_n.empty:
    st.info("No lessons match the search." if q else "No lessons yet — add your first one above.")
else:
    st.markdown(markdown_table(shown_n, NOTE_HEADERS))
    st.caption("Newest first.")

with st.expander("Edit lessons (change or delete rows)"):
    n_edit = st.data_editor(
        notes, key=f"learn_notes_editor_{len(notes)}_{abs(hash(tuple(notes['topic']))) % 100000}",
        num_rows="dynamic", hide_index=True, width="stretch",
        column_config={
            "date": st.column_config.DateColumn("Date", format="DD-MMM-YY"),
            "topic": st.column_config.TextColumn("Topic", width="medium"),
            "lesson": st.column_config.TextColumn("Lesson", width="large"),
        },
    )
    if st.button("Save lessons", type="primary", key="learn_notes_save"):
        cleaned = clean_notes(n_edit)
        state.put_frame("learning_notes", cleaned if not cleaned.empty else None)
        st.session_state["learnings_flash"] = [f"Saved the lessons ({len(cleaned)} row(s))."]
        st.rerun()

st.divider()
st.download_button(
    "Download learnings (Excel)",
    data=to_excel_bytes({
        "Strategy tiers": tiers.rename(columns=TIER_HEADERS),
        "Lessons": notes.assign(date=notes["date"].dt.date).rename(columns=NOTE_HEADERS)[list(NOTE_HEADERS.values())],
    }),
    file_name=f"learnings_{state.current_user()}_{dt.date.today():%Y-%m-%d}.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    key="learn_download",
)
