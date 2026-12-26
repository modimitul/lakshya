"""Learnings: lessons, option-selling rules, checklists, worked examples and strategy tiers.

Everything is kept per owner, starts from the default content, and can be added to,
changed or deleted as new lessons come in.
"""

import datetime as dt

import pandas as pd
import streamlit as st

from core import state
from core.columns import data_editor as col_editor
from core.learnings import (
    CHECK_COLUMNS,
    CHECK_HEADERS,
    EXAMPLE_COLUMNS,
    NOTE_HEADERS,
    RULE_COLUMNS,
    RULE_HEADERS,
    SEED_VERSION,
    STATE_COLUMNS,
    STATE_HEADERS,
    TIER_COLUMNS,
    TIER_HEADERS,
    add_note,
    clean_notes,
    clean_text_table,
    clean_tiers,
    markdown_table,
    upgrade_learnings,
    V3_SECTION,
)
from core.metrics import to_excel_bytes

FRAMES = ("learnings", "learning_notes", "learning_rules", "learning_examples", "learning_checklist",
          "learning_states")

owner = state.user_name()
st.title("Learnings")
st.caption(f"Owner: **{owner}**. Your trading lessons in one place: read them before a new position, add a "
           "lesson as you learn it, and change or delete any row.")

for _msg in st.session_state.pop("learnings_flash", []):
    st.success(_msg)

# First visit (or first visit after an update): add the default content without touching what was typed.
_meta = state.get_meta()
_seed = int(_meta.get("learnings_seed", 1 if _meta.get("learnings_init") else 0))
if _seed < SEED_VERSION:
    _new, _seed = upgrade_learnings({k: state.get_frame(k) for k in FRAMES}, _seed)
    for _k, _v in _new.items():
        state.put_frame(_k, _v)
    state.put_meta({"learnings_init": True, "learnings_seed": _seed})

tiers = clean_tiers(state.get_frame("learnings"))
notes = clean_notes(state.get_frame("learning_notes"))
rules = clean_text_table(state.get_frame("learning_rules"), RULE_COLUMNS)
examples = clean_text_table(state.get_frame("learning_examples"), EXAMPLE_COLUMNS)
checks = clean_text_table(state.get_frame("learning_checklist"), CHECK_COLUMNS)
states = clean_text_table(state.get_frame("learning_states"), STATE_COLUMNS)

q = st.text_input("Search learnings", placeholder="e.g. 200 DMA, roll, circuit, wheel, Divi's …",
                  key="learn_search").strip().lower()


def _match(df: pd.DataFrame) -> pd.DataFrame:
    if not q or df.empty:
        return df
    blob = df.astype(str).apply(lambda r: " ".join(r).lower(), axis=1)
    return df[blob.str.contains(q, regex=False)]


def _flash_rerun(msg: str) -> None:
    st.session_state["learnings_flash"] = [msg]
    st.rerun()


def _edit_grid(frame_key: str, df: pd.DataFrame, columns: list[str], headers: dict, label: str,
               widths: dict | None = None, extra_cfg: dict | None = None) -> None:
    """Collapsible add/change/delete grid for a text table."""
    with st.expander(f"Edit {label} (add, change or delete rows)"):
        st.caption("Type straight into the cells. Use the **+** row at the bottom to add a row and the row "
                   "checkbox + bin icon to delete one, then press Save.")
        cfg = {c: st.column_config.TextColumn(headers[c], width=(widths or {}).get(c, "large")) for c in columns}
        cfg.update(extra_cfg or {})
        edited = col_editor(f"learn_{frame_key}", 
            df, key=f"{frame_key}_editor_{len(df)}_{abs(hash(tuple(df[columns[0]].astype(str)))) % 100000}",
            num_rows="dynamic", hide_index=True, width="stretch", column_config=cfg,
        )
        if st.button(f"Save {label}", type="primary", key=f"{frame_key}_save"):
            cleaned = clean_text_table(edited, columns)
            state.put_frame(frame_key, cleaned if not cleaned.empty else None)
            _flash_rerun(f"Saved {label} ({len(cleaned)} row(s)).")


t_lessons, t_rules, t_timing, t_check, t_examples, t_tiers = st.tabs(
    ["Lessons", "Option selling rules", "Stock put timing", "Options checklist", "Options learning examples",
     "Strategy tiers"])

# ================================================================== LESSONS ==
with t_lessons:
    st.subheader("Lessons learned")
    sections = list(dict.fromkeys(notes["section"][notes["section"] != ""]))
    with st.form("learn_add_form", clear_on_submit=True):
        st.markdown("**Add a new learning**")
        f1, f2 = st.columns([1, 2])
        n_date = f1.date_input("Date", value=dt.date.today(), format="DD/MM/YYYY", key="learn_new_date")
        n_section = f2.selectbox("Section", options=sections, index=None, accept_new_options=True,
                                 placeholder="Pick a section or type a new one", key="learn_new_section")
        n_topic = st.text_input("Topic", placeholder="e.g. Expiry-day rules", key="learn_new_topic")
        n_lesson = st.text_area("What I learned", height=100, key="learn_new_lesson",
                                placeholder="Write the lesson the way you want to read it next time.")
        if st.form_submit_button("Add learning", type="primary"):
            if not (n_topic.strip() or n_lesson.strip()):
                st.warning("Write a topic or a lesson first.")
            else:
                state.put_frame("learning_notes", add_note(notes, n_topic, n_lesson, n_date, n_section or ""))
                _flash_rerun(f"Added “{n_topic.strip() or n_lesson.strip()[:40]}”.")

    sec_pick = st.selectbox("Show section", ["All sections"] + sections + (["(no section)"] if (notes["section"] == "").any() else []),
                            key="learn_section_filter")
    shown = _match(notes)
    if sec_pick == "(no section)":
        shown = shown[shown["section"] == ""]
    elif sec_pick != "All sections":
        shown = shown[shown["section"] == sec_pick]
    if shown.empty:
        st.info("No lessons match." if (q or sec_pick != "All sections") else "No lessons yet — add one above.")
    else:
        for sec in dict.fromkeys(shown["section"]):
            part = shown[shown["section"] == sec]
            st.markdown(f"##### {sec or 'Other lessons'}")
            st.markdown(markdown_table(part, {"date": "Date", "topic": "Topic", "lesson": "Lesson"}))
        st.caption("Newest first; grouped by section.")

    with st.expander("Edit lessons (change or delete rows)"):
        n_edit = col_editor("learn_notes", 
            notes, key=f"learn_notes_editor_{len(notes)}_{abs(hash(tuple(notes['topic']))) % 100000}",
            num_rows="dynamic", hide_index=True, width="stretch",
            column_config={
                "date": st.column_config.DateColumn("Date", format="DD-MMM-YY"),
                "section": st.column_config.TextColumn("Section", width="medium"),
                "topic": st.column_config.TextColumn("Topic", width="medium"),
                "lesson": st.column_config.TextColumn("Lesson", width="large"),
            },
        )
        if st.button("Save lessons", type="primary", key="learn_notes_save"):
            cleaned = clean_notes(n_edit)
            state.put_frame("learning_notes", cleaned if not cleaned.empty else None)
            _flash_rerun(f"Saved the lessons ({len(cleaned)} row(s)).")

# ===================================================== OPTION SELLING RULES ==
with t_rules:
    st.subheader("Option selling rules")
    st.caption("Read before any new position. One consolidated table — add, change or delete rules below.")
    shown_r = _match(rules)
    if shown_r.empty:
        st.info("No rules match the search." if q else "No rules yet — add one below.")
    else:
        numbered = shown_r.copy()
        numbered.insert(0, "no", [str(i + 1) for i in shown_r.index])
        st.markdown(markdown_table(numbered, {"no": "#", **RULE_HEADERS}))
    with st.form("learn_rule_form", clear_on_submit=True):
        st.markdown("**Add a rule**")
        r1, r2 = st.columns([1, 2])
        r_cat = r1.selectbox("Category", options=list(dict.fromkeys(rules["category"])), index=None,
                             accept_new_options=True, placeholder="Pick or type a category", key="learn_rule_cat")
        r_rule = r2.text_input("Rule", key="learn_rule_text", placeholder="e.g. No new shorts on expiry day after 2 pm")
        r_detail = st.text_area("Detail / why", height=80, key="learn_rule_detail")
        if st.form_submit_button("Add rule", type="primary"):
            if not r_rule.strip():
                st.warning("Write the rule first.")
            else:
                cat = (r_cat or "").strip()
                new_row = pd.DataFrame([{"category": cat, "rule": r_rule.strip(), "detail": r_detail.strip()}])
                # keep rules of the same category together: insert after the category's last rule
                if cat and (rules["category"] == cat).any():
                    cut = rules.index[rules["category"] == cat][-1] + 1
                    merged = pd.concat([rules.iloc[:cut], new_row, rules.iloc[cut:]], ignore_index=True)
                else:
                    merged = pd.concat([rules, new_row], ignore_index=True)
                state.put_frame("learning_rules", clean_text_table(merged, RULE_COLUMNS))
                _flash_rerun(f"Added the rule “{r_rule.strip()[:50]}”.")
    _edit_grid("learning_rules", rules, RULE_COLUMNS, RULE_HEADERS, "rules",
               widths={"category": "medium", "rule": "large", "detail": "large"})

# ========================================================== STOCK PUT TIMING ==
with t_timing:
    st.subheader("Where a stock should be before you sell a put")
    st.caption("Four states a stock can be in. The Investment Book's 200 DMA tracker puts every stock in one of "
               "them each evening and marks the put-ready ones.")
    shown_s = _match(states)
    if shown_s.empty:
        st.info("No rows match the search." if q else "No states yet — add them in the edit grid below.")
    else:
        st.markdown(markdown_table(shown_s, STATE_HEADERS))
    timing_notes = _match(notes[notes["section"] == V3_SECTION])
    if not timing_notes.empty:
        st.markdown("##### Notes")
        for _, r in timing_notes.iterrows():
            st.markdown(f"**{r['topic']}** — {r['lesson']}")
        st.caption("These notes live in Lessons (section “Stock put timing”) — edit or add to them there. "
                   "The 7-point check is in Options checklist → Before any stock put.")
    _edit_grid("learning_states", states, STATE_COLUMNS, STATE_HEADERS, "stock states",
               widths={"state": "large", "example": "medium", "verdict": "large"})

# ========================================================== OPTIONS CHECKLIST ==
with t_check:
    st.subheader("Options checklist")
    shown_c = _match(checks)
    if shown_c.empty:
        st.info("No checklist items match the search." if q else "No checklist items yet — add them below.")
    for name in dict.fromkeys(shown_c["checklist"]):
        part = shown_c[shown_c["checklist"] == name]
        st.markdown(f"##### {name or 'Checklist'}")
        interactive = (part["pass_if"].str.strip().str.title().isin(["Yes", "No"])).any()
        if interactive:
            st.caption("Answer each question before placing the trade. Every answer must match the good answer.")
            answers, failed = {}, []
            notes_rows = part[~part["pass_if"].str.strip().str.title().isin(["Yes", "No"])]
            part = part[part["pass_if"].str.strip().str.title().isin(["Yes", "No"])]
            for i, row in part.iterrows():
                good = row["pass_if"].strip().title()
                ans = st.radio(row["item"], ["Yes", "No"], index=None, horizontal=True,
                               key=f"chk_{abs(hash((name, row['item']))) % 10**8}")
                answers[i] = ans
                if ans is not None and good in ("Yes", "No") and ans != good:
                    failed.append(row["item"])
            done = sum(a is not None for a in answers.values())
            if failed:
                st.error("Don't place the trade yet — fix these first:\n\n" + "\n".join(f"- {f}" for f in failed))
            elif done == len(answers):
                st.success(f"All {len(answers)} checks passed — the trade fits your rules."
                           + "".join(f" {n}" for n in notes_rows["item"]))
            else:
                st.info(f"{done} of {len(answers)} answered.")
            for n in notes_rows["item"]:
                st.caption(f"➜ {n}")
            if st.button("Clear answers", key=f"chk_clear_{abs(hash(name)) % 10**6}"):
                for i, row in part.iterrows():
                    st.session_state.pop(f"chk_{abs(hash((name, row['item']))) % 10**8}", None)
                st.rerun()
        elif "template" in name.lower():
            st.markdown(markdown_table(part.assign(write=""), {"item": "Field", "write": "Write here"}))
        else:
            st.markdown("\n".join(f"{n}. {it}" for n, it in enumerate(part["item"], start=1)))
    _edit_grid("learning_checklist", checks, CHECK_COLUMNS, CHECK_HEADERS, "checklist items",
               widths={"checklist": "medium", "item": "large"},
               extra_cfg={"pass_if": st.column_config.SelectboxColumn(
                   "Good answer", options=["Yes", "No", ""],
                   help="Yes/No turns the checklist into a pre-trade check; leave blank for a plain list.")})

# =================================================== OPTIONS LEARNING EXAMPLES ==
with t_examples:
    st.subheader("Options learning examples")
    shown_e = _match(examples)
    if shown_e.empty:
        st.info("No examples match the search." if q else "No examples yet — add one below.")
    for _, ex in shown_e.iterrows():
        with st.container(border=True):
            st.markdown(f"#### {ex['example']}")
            if ex["what"]:
                st.markdown(f"*{ex['what']}*")
            steps = [s.strip() for s in str(ex["how"]).split("\n") if s.strip()]
            if steps:
                st.markdown("\n".join(f"{n}. {s}" for n, s in enumerate(steps, start=1)))
            if ex["watch"]:
                st.markdown(f"⚠️ **Watch out:** {ex['watch']}")

    with st.expander("Add, change or delete an example"):
        names = list(examples["example"])
        pick = st.selectbox("Example", ["➕ New example"] + names, key="learn_ex_pick")
        cur = examples[examples["example"] == pick].iloc[0] if pick in names else None
        with st.form("learn_ex_form"):
            e_name = st.text_input("Name", value="" if cur is None else cur["example"])
            e_what = st.text_area("What it is", value="" if cur is None else cur["what"], height=70)
            e_how = st.text_area("How it works — one step per line", value="" if cur is None else cur["how"],
                                 height=150)
            e_watch = st.text_area("Watch out", value="" if cur is None else cur["watch"], height=70)
            c1, c2 = st.columns([1, 1])
            save = c1.form_submit_button("Save example", type="primary")
            delete = c2.form_submit_button("Delete example", disabled=cur is None)
        if save:
            if not e_name.strip():
                st.warning("Give the example a name.")
            else:
                row = {"example": e_name.strip(), "what": e_what.strip(), "how": e_how.strip(),
                       "watch": e_watch.strip()}
                ex2 = examples.copy()
                if cur is not None:
                    ex2.loc[ex2["example"] == pick, EXAMPLE_COLUMNS] = list(row.values())
                else:
                    ex2 = pd.concat([ex2, pd.DataFrame([row])], ignore_index=True)
                state.put_frame("learning_examples", clean_text_table(ex2, EXAMPLE_COLUMNS))
                _flash_rerun(f"Saved the example “{e_name.strip()}”.")
        if delete and cur is not None:
            ex2 = examples[examples["example"] != pick]
            state.put_frame("learning_examples", ex2 if not ex2.empty else None)
            _flash_rerun(f"Deleted the example “{pick}”.")

# ============================================================ STRATEGY TIERS ==
with t_tiers:
    st.subheader("Options strategy tiers")
    shown_t = _match(tiers)
    if shown_t.empty:
        st.info("No tier rows match the search." if q else "No tier rows yet — add them in the edit grid below.")
    else:
        st.markdown(markdown_table(shown_t, TIER_HEADERS))
    _edit_grid("learnings", tiers, TIER_COLUMNS, TIER_HEADERS, "tier table",
               widths={"tier": "medium"})

st.divider()
st.download_button(
    "Download learnings (Excel)",
    data=to_excel_bytes({
        "Lessons": notes.assign(date=notes["date"].dt.date).rename(columns=NOTE_HEADERS)[list(NOTE_HEADERS.values())],
        "Option selling rules": rules.rename(columns=RULE_HEADERS),
        "Stock put timing": states.rename(columns=STATE_HEADERS),
        "Options checklist": checks.rename(columns=CHECK_HEADERS),
        "Options examples": examples.rename(columns={"example": "Example", "what": "What it is",
                                                     "how": "How it works", "watch": "Watch out"}),
        "Strategy tiers": tiers.rename(columns=TIER_HEADERS),
    }),
    file_name=f"learnings_{state.current_user()}_{dt.date.today():%Y-%m-%d}.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    key="learn_download",
)
